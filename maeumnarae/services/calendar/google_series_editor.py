"""Google 반복 회차의 대상 검증, 범위별 변경과 분할 복구."""

import asyncio
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from maeumnarae.core.dates import KST
from maeumnarae.core.google_api_models import GoogleEventWrite, GoogleSplit
from maeumnarae.services.calendar.google_api import GoogleApiError
from maeumnarae.services.calendar.google_api_events import event_body, valid_etag
from maeumnarae.services.calendar.google_event_editor import GoogleEventEditor, GoogleWriteResult, _removed, _writable
from maeumnarae.services.calendar.google_recurrence import (
    EDIT_SCOPES, GoogleOccurrence, GooglePeriod, occurrences, split_rules, validate_recurrence,
)


def _require(condition, code='series'):
    if not condition:
        raise GoogleApiError(code)


def _day(value, zone):
    return value if type(value) is date else value.astimezone(zone).date()


def _draft(event):
    return GoogleEventWrite(summary=event.summary, location=event.location, description=event.description,
                            start=event.start_value, end=event.end_value, start_zone=event.start_zone,
                            end_zone=event.end_zone, recurrence=event.recurrence or None)


def _digest(value):
    # Google이 날짜 오프셋이나 RRULE 속성 순서를 바꿔 반환할 수 있다.
    body = event_body(value, create=True)
    rule, = body['recurrence']
    body['recurrence'] = sorted(rule.removeprefix('RRULE:').split(';'))
    return sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _matches(split, event):
    try:
        return (event.remote_event_id == split.tail_id and event.status == 'confirmed'
                and (not split.tail_etag or event.etag == split.tail_etag)
                and _digest(_draft(event)) == split.tail_digest)
    except ValueError:
        return False


def _trimmed(split, parent):
    if len(parent.recurrence) != 1 or not parent.recurrence[0].startswith('RRULE:'):
        return False
    return sorted(parent.recurrence[0][6:].split(';')) == sorted(split.head_rule[6:].split(';'))


def read_period(repo, calendar, start, end):
    rows = repo.events(calendar, start=start, end=end)
    pending = repo.pending_split(calendar)
    if pending and any(e.remote_event_id == pending.parent_id and e.etag == pending.parent_etag for e in rows):
        # 분할 도중 앱이 종료된 뒤 두 원본이 함께 내려와도 같은 회차를 두 번 보여 주지 않는다.
        rows = [e for e in rows if not _matches(pending, e)]
    period = occurrences(calendar, rows, start=start, end=end)
    if pending:
        return GooglePeriod(period.items, str(GoogleApiError('split')))
    return period


async def _no_exceptions(api, repo, calendar, *parents):
    _require(calendar.sync_token)
    for parent in parents:
        _require(not await asyncio.to_thread(repo.has_exceptions, calendar, parent))
    # 원본 버전만으로는 다른 기기에서 예외가 추가된 사실을 알 수 없다.
    changes = await api.list_events(calendar, incremental=True)
    _require(not any(e.recurring_event_id in parents for e in changes.events))


async def _instance(api, calendar, item):
    zone = ZoneInfo(calendar.time_zone)
    day = _day(item.start, zone)
    first = datetime.combine(day, time.min, zone)
    instances = await api.list_instances(calendar, item.master.remote_event_id,
                                         start=first, end=first + timedelta(days=1))
    matches = [e for e in instances if e.original_start == item.original_start]
    _require(len(matches) == 1)
    event = matches[0]
    _require(event.status == 'confirmed' and valid_etag(event.etag))
    _require((event.start_value, event.end_value) == (item.start, item.end)
             and all(getattr(event, key) == getattr(item.event, key) for key in ('summary', 'location', 'description')),
             'conflict')
    if item.is_exception:
        _require((event.remote_event_id, event.etag) == (item.event.remote_event_id, item.event.etag), 'conflict')
    return event


def _split_draft(master, item, value):
    head, tail = split_rules(master, item.original_start)
    prefix = GoogleEventWrite(recurrence=head)
    if value is None:
        return prefix, None
    _require(not value.recurrence or len(value.recurrence) == 1 and value.recurrence[0].startswith('RRULE:'))
    new = GoogleEventWrite(
        summary=value.summary if value.summary is not None else master.summary,
        location=value.location if value.location is not None else master.location,
        description=value.description if value.description is not None else master.description,
        start=value.start or item.start, end=value.end or item.end,
        start_zone=value.start_zone or master.start_zone, end_zone=value.end_zone or master.end_zone,
        recurrence=tail if value.recurrence in (None, master.recurrence) else value.recurrence,
    )
    zone = None if master.all_day else ZoneInfo(master.start_zone)
    _require(_day(new.start, zone) == _day(item.start, zone))
    _require(new.summary and new.start_zone == master.start_zone and new.end_zone == master.end_zone)
    event_body(new, create=True)
    return prefix, new


async def _publish_split(repo, calendar, split, parent, tail, status):
    current, saved = await asyncio.to_thread(repo.commit_changes, calendar, [parent, tail], split=split)
    return GoogleWriteResult(status, current, saved)


async def _trim(api, repo, calendar, split, parent, tail):
    draft = GoogleEventWrite(recurrence=(split.head_rule,))
    try:
        head = await api._change_recurring(calendar, parent, draft)
    except GoogleApiError as error:
        if not error.uncertain:
            # 명시적으로 거절된 경우에만 새 원본을 조건부로 제거할 수 있다.
            failed = split.model_copy(update={'phase': 'reverting'})
            await asyncio.to_thread(repo.save_split, calendar, failed, previous=split)
            split = failed
        return await _inspect_split(api, repo, calendar, split, compensate=not error.uncertain)
    if not _trimmed(split, head):
        return await _inspect_split(api, repo, calendar, split)
    return await _publish_split(repo, calendar, split, head, tail, 'saved')


async def _inspect_split(api, repo, calendar, split, *, finish=False, compensate=False):
    """재조회만으로 판정할 수 없으면 복구 기록을 남긴다. POST는 반복하지 않는다."""
    pending = GoogleWriteResult('unknown', calendar)
    if finish or compensate:
        await _no_exceptions(api, repo, calendar, split.parent_id, split.tail_id)
    parent = await api.recurring_target(calendar, split.parent_id, splitting=True)
    try:
        tail = await api.recurring_target(calendar, split.tail_id, splitting=True)
    except GoogleApiError as error:
        if (error.code in ('gone', 'missing') and split.phase == 'reverting'
                and parent.etag == split.parent_etag):
            await api.check_write(calendar, recurring=True)
            return await _publish_split(repo, calendar, split, parent, _removed(split.tail_id), 'rolled_back')
        return pending
    if not _matches(split, tail):
        return pending
    if _trimmed(split, parent):
        return await _publish_split(repo, calendar, split, parent, tail, 'saved')
    if parent.etag != split.parent_etag:
        return pending
    if split.phase == 'reverting' and compensate and split.tail_etag:
        removed = await api._change_recurring(calendar, tail, None)
        return await _publish_split(repo, calendar, split, parent, removed, 'rolled_back')
    if finish and split.phase != 'reverting':
        ready = split.model_copy(update={'phase': 'trimming', 'tail_etag': tail.etag})
        if ready != split:
            await asyncio.to_thread(repo.save_split, calendar, ready, previous=split)
        return await _trim(api, repo, calendar, ready, parent, tail)
    return pending


async def check_split(api, repo, calendar, *, finish=False):
    _writable(calendar)
    split = await asyncio.to_thread(repo.pending_split, calendar)
    _require(split, 'input')
    await api.check_write(calendar, recurring=True)
    return await _inspect_split(api, repo, calendar, split, finish=finish, compensate=finish)


async def _split(api, repo, calendar, parent, head, new):
    split = GoogleSplit(api_calendar_id=calendar.id, parent_id=parent.remote_event_id, parent_etag=parent.etag,
                        head_rule=head.recurrence[0], tail_id=uuid4().hex, tail_digest=_digest(new))
    await asyncio.to_thread(repo.save_split, calendar, split)
    try:
        try:
            tail = await api._create_tail(calendar, new, split.tail_id)
        except GoogleApiError as error:
            if error.uncertain:
                return await _inspect_split(api, repo, calendar, split)
            await asyncio.to_thread(repo.commit_changes, calendar, [], split=split)
            raise
        if not _matches(split, tail):
            return GoogleWriteResult('unknown', calendar)
        ready = split.model_copy(update={'tail_etag': tail.etag})
        await asyncio.to_thread(repo.save_split, calendar, ready, previous=split)
        # 생성 응답 뒤에도 새 일정이 삭제되거나 변경됐을 수 있다. 두 원본을 재확인한다.
        return await _inspect_split(api, repo, calendar, ready, finish=True)
    except Exception as error:
        if isinstance(error, GoogleApiError) and (error.code == 'permission' or error.retry_after):
            raise
        if not await asyncio.to_thread(repo.pending_split, calendar):
            raise
        return GoogleWriteResult('unknown', calendar)


class GoogleSeriesEditor(GoogleEventEditor):
    """이 일정만은 회차, 모든 일정은 원본, 이후 일정은 선택한 날을 새 시작으로 편집한다."""

    @classmethod
    async def open(cls, service, calendar, item, scope):
        _writable(calendar)
        _require(type(item) is GoogleOccurrence and item.calendar == calendar and item.master
                 and scope in EDIT_SCOPES and item.master.event_type == 'default' and valid_etag(item.master.etag))
        day = _day(item.start, KST)
        period = await service.occurrences(calendar, start=day, end=day + timedelta(days=1))
        item = next((row for row in period.items if row == item), None)
        _require(item, 'conflict')
        _require(not await asyncio.to_thread(service.repo.pending_split, calendar), 'split')
        master = item.master
        if scope == 'following':
            _require(len(master.recurrence) == 1 and master.recurrence[0].startswith('RRULE:'))
            if item.original_start == master.start_value:
                scope = 'all'
        if scope != 'one':
            _require(not item.is_exception and not await asyncio.to_thread(
                service.repo.has_exceptions, calendar, master.remote_event_id))
            try:
                validate_recurrence(master.recurrence, master.start_value, master.start_zone)
                if scope == 'following':
                    await asyncio.to_thread(split_rules, master, item.original_start)
            except ValueError:
                raise GoogleApiError('series') from None
        editor = cls(service)
        editor._calendar = calendar
        editor._original = master
        editor._item = item
        editor._scope = scope
        editor._target = await editor._run(editor._pin) if scope == 'one' else master
        editor._remote_id = editor._target.remote_event_id
        return editor

    async def _pin(self, api, repo, calendar):
        return await _instance(api, calendar, self._item)

    async def save(self, value):
        _require(type(value) is GoogleEventWrite, 'input')
        try:
            value = GoogleEventWrite.model_validate(value)
            _require(value.start is None or self._target.all_day == (type(value.start) is date))
            _require(self._scope != 'one' or value.recurrence is None)
            _require(value.summary is None or value.summary.strip(), 'input')
            _require(any(getattr(value, k) is not None for k in ('summary', 'location', 'description',
                                                                  'start', 'recurrence')), 'input')
            if self._scope == 'all':
                # 추가·제외 날짜를 끼고 시작이나 규칙을 바꾸면 예외가 엉뚱한 날에 적용될 수 있다.
                if len(self._original.recurrence) > 1 or not self._original.recurrence[0].startswith('RRULE:'):
                    _require(value.recurrence is None and value.start is None)
                value = value.model_copy(update={'recurrence': value.recurrence or self._original.recurrence})
                event_body(value, current=self._original)
        except GoogleApiError:
            raise
        except ValueError:
            raise GoogleApiError('input') from None
        return await self._submit(value)

    async def _write(self, api, repo, calendar):
        _writable(calendar)
        _require(not await asyncio.to_thread(repo.pending_split, calendar), 'split')
        await api.check_write(calendar, recurring=True)
        following = self._scope == 'following'
        master = await api.recurring_target(calendar, self._original.remote_event_id,
                                            splitting=following and self._draft is not None)
        _require(master.etag == self._original.etag and master.recurrence == self._original.recurrence, 'conflict')
        draft = self._draft
        if self._scope == 'one':
            target = await api.recurring_target(calendar, self._remote_id)
            _require(target.recurring_event_id == master.remote_event_id
                     and target.original_start == self._item.original_start and target.etag == self._target.etag,
                     'conflict')
            if draft and not event_body(draft, current=target):
                return GoogleWriteResult('saved', calendar, self._item.event)
        else:
            target = master
            await _no_exceptions(api, repo, calendar, master.remote_event_id)
            if following:
                try:
                    draft, tail = await asyncio.to_thread(_split_draft, master, self._item, draft)
                except ValueError:
                    raise GoogleApiError('series') from None
                if tail:
                    self._outcome = 'split'
                    result = await _split(api, repo, calendar, master, draft, tail)
                    if result.status != 'unknown':
                        self._draft = self._outcome = None
                    return result
        self._submitted = draft
        self._outcome = 'saved' if self._draft else 'deleted'
        try:
            remote = await api._change_recurring(calendar, target, draft)
        except GoogleApiError as error:
            if not error.uncertain and error.code != 'conflict':
                raise
            self._outcome = 'unknown' if error.uncertain else 'conflict'
            return await self._recover(api, repo, calendar)
        try:
            return await self._publish(repo, calendar, remote, self._outcome)
        except Exception:
            return await self._recover(api, repo, calendar)

    async def _recover(self, api, repo, calendar):
        if self._outcome == 'split':
            result = await check_split(api, repo, calendar)
            if result.status != 'unknown':
                self._draft = self._outcome = None
            return result
        try:
            remote = await api.get_event(calendar, self._remote_id)
            if remote.status == 'cancelled':
                _require(self._submitted is None)
                if self._scope == 'one':
                    _require(remote.recurring_event_id == self._original.remote_event_id
                             and remote.original_start == self._item.original_start)
                status = 'deleted'
            else:
                _require(remote.recurring_event_id == self._target.recurring_event_id
                         and remote.original_start == self._target.original_start)
                if self._submitted and not event_body(self._submitted, current=remote):
                    status = 'saved' if self._draft else 'deleted'
                elif remote.etag != self._target.etag:
                    status = 'conflict'
                else:
                    return self._pending(calendar)
            return await self._publish(repo, calendar, remote, status)
        except GoogleApiError as error:
            if error.code == 'permission':
                raise
            if error.code in ('missing', 'gone') and self._submitted is None:
                await api.check_write(calendar)
                target = self._target
                removed = _removed(self._remote_id).model_copy(update={
                    'recurring_event_id': target.recurring_event_id, 'original_start': target.original_start,
                    'all_day': target.all_day,
                })
                return await self._publish(repo, calendar, removed, 'deleted')
        except Exception:
            pass
        return self._pending(calendar)

    async def resolve(self, choice):
        if choice != 'review':
            return await super().resolve(choice)
        result = self._conflict
        _require(result and not self._busy, 'input')
        self._busy = True
        try:
            day = _day(result.event.start_value if self._scope == 'one' else self._item.start, KST)
            period = await self._service.occurrences(result.calendar, start=day, end=day + timedelta(days=1))
            matches = [item for item in period.items if item.event == result.event
                       and item.original_start == self._item.original_start]
            _require(len(matches) == 1)
            editor = await self._service.edit_occurrence(result.calendar, matches[0], scope=self._scope)
            self._conflict = self._outcome = self._draft = None
            return editor
        finally:
            self._busy = False
