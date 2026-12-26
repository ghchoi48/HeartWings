"""Google 전용 편집 한 건. 초안과 결과 확인용 식별자는 열린 편집기에서만 유지한다."""

import asyncio
from dataclasses import dataclass
from typing import Literal

from maeumnarae.core.google_api_models import GoogleApiCalendar, GoogleApiEvent, GoogleEventInput, GoogleEventWrite
from maeumnarae.services.calendar._google_oauth import SCOPES
from maeumnarae.services.calendar.google_api import GoogleApiError
from maeumnarae.services.calendar.google_api_events import WRITE_ROLES, event_body, valid_etag
from maeumnarae.services.calendar.google_auth import GoogleAuthError


@dataclass(frozen=True, repr=False)
class GoogleWriteResult:
    status: Literal['saved', 'deleted', 'already_deleted', 'conflict', 'unknown', 'cache_pending', 'cancelled',
                    'rolled_back']
    calendar: GoogleApiCalendar
    event: GoogleApiEvent | None = None
    draft: GoogleEventWrite | None = None


def _writable(calendar):
    if (type(calendar) is not GoogleApiCalendar or not calendar.visible or not calendar.sync_enabled
            or calendar.access_role not in WRITE_ROLES
            or not set(SCOPES).issubset(calendar.account.granted_scopes.split())):
        raise GoogleApiError('permission')
    if calendar.error_code:
        raise GoogleApiError(calendar.error_code)


def _editable(event, calendar):
    if (type(event) is not GoogleApiEvent or event.api_calendar_id != calendar.id or not event.can_edit
            or event.status == 'cancelled' or event.event_type != 'default' or not valid_etag(event.etag)
            or event.recurrence or event.recurring_event_id or event.original_start is not None):
        raise GoogleApiError('permission')


def _removed(remote_id):
    return GoogleEventInput(remote_event_id=remote_id, status='cancelled')


class GoogleEventEditor:
    """한 창에서 저장·삭제는 한 번만 허용한다. 충돌 후에는 최신본을 검토해 새 편집을 연다."""

    def __init__(self, service):
        self._service = service
        self._calendar = None
        self._original = None
        self._remote_id = None
        self._draft = None
        self._started = False
        self._busy = False
        self._outcome = None
        self._conflict = None

    @classmethod
    async def open(cls, service, calendar, event):
        _writable(calendar)
        calendar = await asyncio.to_thread(service.repo.current_calendar, calendar)
        _writable(calendar)
        if event is not None:
            _editable(event, calendar)
            if await asyncio.to_thread(service.repo.event, calendar, event.id) != event:
                raise GoogleApiError('conflict')
        editor = cls(service)
        editor._calendar = calendar
        editor._original = event
        editor._remote_id = event.remote_event_id if event else None
        return editor

    async def resolve(self, choice: Literal['latest', 'review', 'cancel']):
        """검토를 선택하면 저장하지 않은 새 편집기를 반환한다. 삭제도 다시 확인해야 한다."""
        result = self._conflict
        if not result or self._busy or choice not in ('latest', 'review', 'cancel'):
            raise GoogleApiError('input')
        self._busy = True
        try:
            if choice == 'review':
                selected = await self._service.edit(result.calendar, result.event)
            elif choice == 'latest':
                current = await asyncio.to_thread(self._service.repo.current_calendar, result.calendar)
                selected = await asyncio.to_thread(self._service.repo.event, current, result.event.id)
            else:
                selected = None
        finally:
            self._busy = False
        self._conflict = self._outcome = self._draft = None
        return selected

    async def save(self, value: GoogleEventWrite):
        try:
            event_body(value, create=self._original is None)
            if self._original and value.recurrence is not None:
                raise ValueError
        except ValueError:
            raise GoogleApiError('input') from None
        return await self._submit(value)

    async def delete(self, *, confirmed=False):
        if not self._original:
            raise GoogleApiError('input')
        if confirmed is not True:
            return GoogleWriteResult('cancelled', self._calendar, self._original)
        return await self._submit(None)

    async def check_result(self):
        """시간 초과·캐시 오류 후에는 같은 ID로 조회만 한다."""
        if self._busy or self._conflict or not self._remote_id or not self._outcome:
            raise GoogleApiError('input')
        return await self._run(self._recover)

    async def _submit(self, draft):
        if self._started:
            raise GoogleApiError('duplicate')
        self._started = True
        self._draft = draft
        return await self._run(self._write)

    async def _run(self, operation):
        self._busy = True
        try:
            return await self._service._run_edit(self._calendar, operation)
        except (GoogleApiError, GoogleAuthError):
            raise
        except Exception:
            raise GoogleApiError('request') from None
        finally:
            self._busy = False

    async def _write(self, api, repo, calendar):
        _writable(calendar)
        original = self._original
        try:
            if original is None:
                remote = await api.create_event(calendar, self._draft)
                self._remote_id = remote.remote_event_id
            elif self._draft is None:
                await api.delete_event(calendar, self._remote_id, etag=original.etag)
                remote = _removed(self._remote_id)
            else:
                remote = await api.update_event(calendar, self._remote_id, self._draft, etag=original.etag)
        except GoogleApiError as error:
            if error.uncertain:
                self._remote_id = error.event_id or self._remote_id
                self._outcome = 'unknown'
            elif original and error.code == 'conflict':
                self._outcome = 'conflict'
            elif original and error.code in ('missing', 'gone'):
                # 일정 주소의 404만으로는 캘린더 접근 상실과 구별할 수 없다.
                await api.check_write(calendar)
                self._outcome = 'already_deleted'
                remote = _removed(self._remote_id)
            else:
                raise
        else:
            self._outcome = 'saved' if self._draft else 'deleted'

        if self._outcome in ('conflict', 'unknown'):
            return await self._recover(api, repo, calendar)
        try:
            return await self._publish(repo, calendar, remote, self._outcome)
        except Exception:
            # 서버가 이미 처리했다. 로컬 기록만 실패해도 쓰기를 반복하지 않는다.
            return await self._recover(api, repo, calendar)

    async def _recover(self, api, repo, calendar):
        if calendar.error_code == 'permission':
            raise GoogleApiError('permission')
        try:
            remote = await api.get_event(calendar, self._remote_id)
        except GoogleApiError as error:
            if error.code == 'permission':
                raise
            if error.code not in ('missing', 'gone'):
                return self._pending(calendar)
            await api.check_write(calendar)
            remote = _removed(self._remote_id)

        status = self._outcome
        if remote.status == 'cancelled':
            if not self._original and status == 'unknown':
                return self._pending(calendar)
            status = 'deleted' if self._draft is None and status != 'conflict' else 'already_deleted'
        elif status == 'unknown':
            # 같은 ID가 있어도 입력 내용과 다르면 성공으로 단정하지 않는다.
            if self._draft and not event_body(self._draft, current=remote):
                status = 'saved'
            elif self._original and remote.etag != self._original.etag:
                status = 'conflict'
        elif status in ('deleted', 'already_deleted'):
            status = 'conflict'
        try:
            return await self._publish(repo, calendar, remote, status)
        except Exception:
            return self._pending(calendar)

    def _pending(self, calendar):
        status = 'cache_pending' if self._outcome in ('saved', 'deleted', 'already_deleted') else 'unknown'
        return GoogleWriteResult(status, calendar, draft=self._draft)

    async def _publish(self, repo, calendar, remote, status):
        current, event = await asyncio.to_thread(repo.commit_event, calendar, remote)
        draft = self._draft if status in ('conflict', 'unknown', 'already_deleted') else None
        result = GoogleWriteResult(status, current, event, draft)
        if status == 'conflict':
            self._conflict = result
        if status != 'unknown':
            self._outcome = self._draft = None
        return result
