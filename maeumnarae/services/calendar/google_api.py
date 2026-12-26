"""연결된 한 계정의 Calendar v3 클라이언트. 캐시 반영과 화면 작업은 호출자가 맡는다."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
from hashlib import sha256
from urllib.parse import quote
from uuid import uuid4

from maeumnarae.core.google_api_models import (
    GoogleAccount, GoogleApiCalendar, GoogleCalendarInput, GoogleEventInput, GoogleEventWrite,
)
from maeumnarae.services.calendar import _google_api_http as http
from maeumnarae.services.calendar._google_api_http import GoogleApiError
from maeumnarae.services.calendar.google_api_events import (
    CALENDAR_FIELDS, EVENT_FIELDS, READ_ROLES, WRITE_ROLES, calendar_input, editable_fields, event_body, event_input,
    valid_etag,
)
from maeumnarae.services.calendar.google_auth import GoogleAuthError, GoogleAuthService

_LIST = 'users/me/calendarList'
_MAX_PAGES = 500
_MAX_TOTAL = 32_000_000
_SYNC_PAGES = 4096
_SYNC_TOTAL = 512_000_000


@dataclass(frozen=True, repr=False)
class GoogleEventList:
    events: tuple[GoogleEventInput, ...]
    next_sync_token: str
    access_role: str
    time_zone: str


def _safe(method):
    @wraps(method)
    async def call(*args, **kwargs):
        try:
            return await method(*args, **kwargs)
        except (GoogleAuthError, GoogleApiError):
            raise
        except Exception:
            raise GoogleApiError('invalid') from None
    return call


def _segment(value):
    if not isinstance(value, str) or value in ('', '.', '..') or not value.isprintable() or value.strip() != value:
        raise GoogleApiError('input')
    return quote(value, safe='')


def _events(calendar):
    if type(calendar) is not GoogleApiCalendar or calendar.access_role not in READ_ROLES:
        raise GoogleApiError('permission')
    return f'calendars/{_segment(calendar.remote_id)}/events'


def _body(value, *, create=False):
    try:
        return event_body(value, create=create)
    except ValueError:
        raise GoogleApiError('input') from None


def _token(value):
    if not isinstance(value, str) or not value.strip():
        raise GoogleApiError('invalid')
    return value


def _event(item, role, event_id):
    event = event_input(item, role)
    if event.remote_event_id != event_id:
        raise GoogleApiError('invalid')
    return event


def _batch(items, role, parent):
    events = [event_input(item, role) for item in items]
    if parent and any(event.recurring_event_id != parent for event in events):
        raise GoogleApiError('invalid')
    return events


class GoogleApiClient:
    """인증 서비스와 같은 이벤트 루프에서 사용한다. 다른 계정의 선택·토큰은 받지 않는다."""

    def __init__(self, auth: GoogleAuthService, account: GoogleAccount, *, transport=None):
        self._auth = auth
        self._account = account
        self._transport = transport

    async def _request(self, calendar, method, path, params, **kwargs):
        return await http.request(self._auth, self._account, calendar, self._transport,
                                  method, path, params, **kwargs)

    async def _pages(self, calendar, path, params, *, streaming=False):
        seen = set()
        total = 0
        for _ in range(_SYNC_PAGES if streaming else _MAX_PAGES):
            page, size = await self._request(calendar, 'GET', path, params)
            total += size
            if total > (_SYNC_TOTAL if streaming else _MAX_TOTAL) or not isinstance(page.get('items', []), list):
                raise GoogleApiError('invalid')
            yield page
            if 'nextPageToken' not in page:
                return
            token = _token(page['nextPageToken'])
            marker = sha256(token.encode()).digest()
            if marker in seen or 'nextSyncToken' in page:
                raise GoogleApiError('invalid')
            seen.add(marker)
            params = {**params, 'pageToken': token}
            del page
        raise GoogleApiError('invalid')

    @_safe
    async def list_calendars(self) -> tuple[GoogleCalendarInput, ...]:
        params = dict(maxResults=100, fields=f'nextPageToken,items({CALENDAR_FIELDS})')
        result = []
        async for page in self._pages(None, _LIST, params):
            for item in page.get('items', []):
                value = calendar_input(item)
                if value:
                    result.append(value)
        return tuple(result)

    @_safe
    async def get_calendar(self, remote_id: str) -> GoogleCalendarInput:
        """기존 목록 읽기 권한으로 계정별 표시 이름·색·접근 역할을 함께 조회한다."""
        if remote_id == 'primary':
            raise GoogleApiError('input')
        data, _ = await self._request(None, 'GET', f'{_LIST}/{_segment(remote_id)}', dict(fields=CALENDAR_FIELDS))
        value = calendar_input(data)
        if not value:
            raise GoogleApiError('permission')
        if value.remote_id != remote_id:
            raise GoogleApiError('invalid')
        return value

    async def _event_pages(self, calendar, path, params, parent=None, receive=None):
        fields = f'nextPageToken,accessRole,timeZone,items({EVENT_FIELDS})'
        if parent is None:
            fields += ',nextSyncToken'
        params.update(fields=fields, maxResults=250, showDeleted=True)
        events = []
        next_token = None
        async for page in self._pages(calendar, path, params, streaming=receive is not None):
            role = page['accessRole']
            if role != calendar.access_role or page['timeZone'] != calendar.time_zone:
                raise GoogleApiError('permission')
            if len(page.get('items', [])) > params['maxResults']:
                raise GoogleApiError('invalid')
            batch = await asyncio.to_thread(_batch, page.get('items', []), role, parent)
            if receive is None:
                events.extend(batch)
            else:
                await receive(batch)
            next_token = page.get('nextSyncToken')
            del page, batch
        await self._auth.check_access(self._account, calendar)
        if parent:
            return tuple(events)
        return GoogleEventList(tuple(events), _token(next_token), role, calendar.time_zone)

    async def _list(self, calendar, incremental, receive=None):
        params = dict(singleEvents=False)
        if incremental:
            params['syncToken'] = _token(calendar.sync_token)
        return await self._event_pages(calendar, _events(calendar), params, receive=receive)

    @_safe
    async def list_events(self, calendar: GoogleApiCalendar, *, incremental=False) -> GoogleEventList:
        return await self._list(calendar, incremental)

    @_safe
    async def download_events(self, calendar: GoogleApiCalendar, receive, *, incremental=False) -> str:
        """페이지별로 임시 적재한다. 마지막 토큰을 반환하기 전에는 게시할 수 없다."""
        result = await self._list(calendar, incremental, receive)
        return result.next_sync_token

    @_safe
    async def list_instances(self, calendar: GoogleApiCalendar, parent_id: str, *,
                             start: datetime, end: datetime) -> tuple[GoogleEventInput, ...]:
        if not all(isinstance(value, datetime) and value.utcoffset() is not None for value in (start, end)):
            raise GoogleApiError('input')
        start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        if start >= end:
            raise GoogleApiError('input')
        path = f'{_events(calendar)}/{_segment(parent_id)}/instances'
        params = dict(timeMin=start.isoformat(), timeMax=end.isoformat())
        return await self._event_pages(calendar, path, params, parent_id)

    @_safe
    async def get_event(self, calendar: GoogleApiCalendar, event_id: str) -> GoogleEventInput:
        path = f'{_events(calendar)}/{_segment(event_id)}'
        data, _ = await self._request(calendar, 'GET', path, dict(fields=EVENT_FIELDS))
        return _event(data, calendar.access_role, event_id)

    @_safe
    async def check_write(self, calendar, *, recurring=False):
        if type(calendar) is not GoogleApiCalendar or calendar.access_role not in WRITE_ROLES:
            raise GoogleApiError('permission')
        await self._auth.check_access(self._account, calendar)
        if calendar.error_code in ('network', 'permission'):
            raise GoogleApiError(calendar.error_code)
        try:
            if recurring:
                fields = CALENDAR_FIELDS + ',defaultReminders(method),notificationSettings(notifications(method))'
                data, _ = await self._request(None, 'GET', f'{_LIST}/{_segment(calendar.remote_id)}',
                                              dict(fields=fields))
                current = calendar_input(data)
                if not current or current.remote_id != calendar.remote_id:
                    raise GoogleApiError('permission')
                if current.access_role not in WRITE_ROLES:
                    raise GoogleApiError('permission', 403)
                if current.time_zone != calendar.time_zone or current.access_role != calendar.access_role:
                    raise GoogleApiError('conflict')
                if (any(r.get('method') != 'popup' for r in data.get('defaultReminders', []))
                        or data.get('notificationSettings', {}).get('notifications')):
                    raise GoogleApiError('series')
            else:
                current = await self.get_calendar(calendar.remote_id)
        except GoogleApiError as error:
            if error.code in ('missing', 'gone', 'permission'):
                raise GoogleApiError('permission', error.status or 403) from None
            raise
        if current.access_role not in WRITE_ROLES:
            raise GoogleApiError('permission', 403)

    @_safe
    async def recurring_target(self, calendar, event_id, *, splitting=False):
        """편집 직전에만 부가 설정을 검사한다. 캐시에 넣거나 복사하지 않는다."""
        path = f'{_events(calendar)}/{_segment(event_id)}'
        fields = EVENT_FIELDS + ',reminders(useDefault,overrides(method))'
        if splitting:
            fields += (',visibility,transparency,colorId,attachments(mimeType),conferenceData(conferenceSolution(key)),'
                       'extendedProperties,source(title)')
        data, _ = await self._request(calendar, 'GET', path, dict(fields=fields))
        event = _event(data, calendar.access_role, event_id)
        if event.status == 'cancelled':
            raise GoogleApiError('gone')
        reminders = data.get('reminders', {})
        if (not (event.recurrence or event.recurring_event_id) or not editable_fields(data, calendar.access_role)
                or reminders.get('overrides') or event.status != 'confirmed'):
            raise GoogleApiError('series')
        if splitting and (not reminders.get('useDefault', True)
                          or data.get('visibility', 'default') != 'default'
                          or data.get('transparency', 'opaque') != 'opaque'
                          or any(k in data for k in ('colorId', 'attachments', 'conferenceData',
                                                     'extendedProperties', 'source'))):
            raise GoogleApiError('series')
        return event

    @_safe
    async def _change_recurring(self, calendar, target, draft):
        """호출자가 원본·회차와 편집 범위를 검증한 후에만 버전 조건으로 변경한다."""
        if (not valid_etag(target.etag) or not (target.recurrence or target.recurring_event_id)
                or calendar.access_role not in WRITE_ROLES):
            raise GoogleApiError('series')
        path = f'{_events(calendar)}/{_segment(target.remote_event_id)}'
        if draft is None:
            await self._request(calendar, 'DELETE', path, {}, etag=target.etag)
            return GoogleEventInput(remote_event_id=target.remote_event_id, status='cancelled',
                                    recurring_event_id=target.recurring_event_id, original_start=target.original_start,
                                    all_day=target.all_day)
        body = event_body(draft, current=target)
        if not body:
            return target
        event = await self._save(calendar, 'PATCH', path, target.remote_event_id, body, target.etag)
        if (event.recurring_event_id != target.recurring_event_id or event.original_start != target.original_start
                or bool(event.recurrence) != bool(target.recurrence)):
            raise GoogleApiError('invalid', uncertain=True)
        return event

    @_safe
    async def _create_tail(self, calendar, draft, event_id):
        body = _body(draft, create=True)
        if not body.get('recurrence') or calendar.access_role not in WRITE_ROLES:
            raise GoogleApiError('series')
        return await self._save(calendar, 'POST', _events(calendar), event_id, dict(body, id=event_id))

    async def _editable(self, calendar, event_id, etag):
        if not valid_etag(etag):
            raise GoogleApiError('conflict')
        await self.check_write(calendar)
        current = await self.get_event(calendar, event_id)
        if current.status == 'cancelled':
            raise GoogleApiError('gone')
        if current.etag != etag:
            raise GoogleApiError('conflict')
        if not current.can_edit or current.recurring_event_id:
            raise GoogleApiError('permission')
        return current

    async def _save(self, calendar, method, path, event_id, body, etag=None):
        try:
            data, _ = await self._request(calendar, method, path, dict(fields=EVENT_FIELDS), body=body, etag=etag)
        except GoogleApiError as error:
            if error.uncertain:
                error.event_id = event_id
            raise
        try:
            event = _event(data, calendar.access_role, event_id)
            if event.status == 'cancelled' or not valid_etag(event.etag):
                raise ValueError
            return event
        except ValueError:
            error = GoogleApiError('invalid', uncertain=True)
            error.event_id = event_id
            raise error from None

    @_safe
    async def create_event(self, calendar: GoogleApiCalendar, value: GoogleEventWrite) -> GoogleEventInput:
        body = _body(value, create=True)
        await self.check_write(calendar, recurring=value.recurrence is not None)
        body['id'] = uuid4().hex
        return await self._save(calendar, 'POST', _events(calendar), body['id'], body)

    @_safe
    async def update_event(self, calendar: GoogleApiCalendar, event_id: str, value: GoogleEventWrite, *,
                           etag: str) -> GoogleEventInput:
        _body(value)
        if value.recurrence is not None:
            raise GoogleApiError('input')
        current = await self._editable(calendar, event_id, etag)
        if value.start is not None and isinstance(value.start, datetime) == current.all_day:
            raise GoogleApiError('input')
        body = event_body(value, current=current)
        if not body:
            return current
        path = f'{_events(calendar)}/{_segment(event_id)}'
        return await self._save(calendar, 'PATCH', path, event_id, body, etag)

    @_safe
    async def delete_event(self, calendar: GoogleApiCalendar, event_id: str, *, etag: str):
        await self._editable(calendar, event_id, etag)
        await self._request(calendar, 'DELETE', f'{_events(calendar)}/{_segment(event_id)}', {}, etag=etag)
