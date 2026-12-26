"""Calendar v3 전송·변환 검사. 임시 암호화 DB, 합성 응답과 모의 전송기만 사용한다."""

import asyncio
from datetime import date, datetime, timezone
import json
import logging
import ssl
import traceback
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx
from pydantic import SecretBytes

from maeumnarae.core.google_api_models import GoogleEventWrite
from maeumnarae.services.calendar import _google_api_http as http
from maeumnarae.services.calendar.google_api import GoogleApiClient, GoogleApiError
from maeumnarae.services.calendar.google_api_events import calendar_input, event_body, event_input
from maeumnarae.services.calendar.google_auth import GoogleAuthError, GoogleAuthService
from tests.test_case_management import DatabaseTest, snapshot
from tests.test_google_api_storage import LOCAL, local_data
from tests.test_google_auth import CLIENT, SCOPES, response

CALENDAR = dict(id='shared+id@example.invalid', summary='동명', backgroundColor='#123abc',
                accessRole='owner', timeZone='Asia/Seoul')
EVENT = dict(id='test-id', status='confirmed', etag='"abc"', summary='private-title',
             start={'date': '2026-03-01'}, end={'date': '2026-03-03'})
WRITE = GoogleEventWrite(summary='private-title', start=date(2026, 3, 1), end=date(2026, 3, 3))
START = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = datetime(2026, 4, 1, tzinfo=timezone.utc)


def ok(**data):
    return httpx.Response(200, json=data)


def page(items, **kwargs):
    return ok(items=items, accessRole='owner', timeZone='Asia/Seoul', **kwargs)


def error(status, reason='private-reason', **headers):
    return httpx.Response(status, headers=headers, json={
        'error': {'message': 'private-error', 'errors': [{'reason': reason}]},
    })


class ConversionTests(TestCase):
    def test_all_day_keeps_exclusive_end_and_ignores_unknown_fields(self):
        value = event_input(dict(EVENT, futureProperty='private-other', extendedProperties={'x': 'private'}), 'owner')
        self.assertTrue(value.can_edit and value.all_day)
        self.assertIs(type(value.start_value), date)
        self.assertEqual(value.end_value, date(2026, 3, 3))
        self.assertNotIn('private-other', value.model_dump_json())
        self.assertNotIn('private', repr(value) + repr(WRITE))
        self.assertEqual(event_body(WRITE, create=True), {k: EVENT[k] for k in ('summary', 'start', 'end')})

    def test_utc_zone_and_dst(self):
        event = dict(EVENT, start=dict(dateTime='2026-03-08T01:30:00', timeZone='America/New_York'),
                     end=dict(dateTime='2026-03-08T03:30:00-04:00', timeZone='America/New_York'))
        value = event_input(event, 'writer')
        self.assertEqual(value.start_value.isoformat(), '2026-03-08T06:30:00+00:00')
        self.assertEqual(value.end_value.isoformat(), '2026-03-08T07:30:00+00:00')
        self.assertEqual(value.start_zone, 'America/New_York')
        body = event_body(GoogleEventWrite(start=value.start_value, end=value.end_value,
                                          start_zone=value.start_zone, end_zone=value.end_zone))
        self.assertEqual(body['start']['dateTime'], '2026-03-08T01:30:00-05:00')
        self.assertEqual(body['end'], event['end'])
        zone = ZoneInfo('Asia/Seoul')
        self.assertEqual(event_body(GoogleEventWrite(start=START.astimezone(zone), end=END))['start'],
                         {'dateTime': '2026-03-01T09:00:00+09:00', 'timeZone': 'Asia/Seoul'})

    def test_invalid_times_are_not_guessed(self):
        for start in (dict(date='2026-03-01', dateTime='2026-03-01T00:00:00Z'), dict(date='2026-02-30'),
                      dict(dateTime='2026-03-08T02:30:00', timeZone='America/New_York'),
                      dict(dateTime='2026-11-01T01:30:00', timeZone='America/New_York'),
                      dict(dateTime='2026-03-01T00:00:00'), dict(dateTime='private-time')):
            with self.assertRaisesRegex(ValueError, '응답'):
                event_input(dict(EVENT, start=start, end=dict(dateTime='2027-01-01T00:00:00Z')), 'owner')
        for args in (dict(start=START, end=date(2026, 3, 3)), dict(start=END, end=START),
                     dict(start=START.replace(tzinfo=None), end=END), dict(start=START), dict(author='private')):
            with self.assertRaises(ValueError):
                GoogleEventWrite(**args)

    def test_recurrence_exceptions_and_deletions(self):
        rules = ['RRULE:FREQ=WEEKLY', 'EXDATE;VALUE=DATE:20260308']
        master = event_input(dict(EVENT, recurrence=rules), 'owner')
        self.assertEqual(master.recurrence, tuple(rules))
        self.assertFalse(master.can_edit)
        for item in (dict(id='gone'), dict(id='gone', status='cancelled', summary='private-cancelled')):
            deleted = event_input(item, 'owner')
            self.assertEqual((deleted.status, deleted.summary, deleted.start_value), ('cancelled', '', None))
        cancelled = event_input(dict(id='abc', status='cancelled', recurringEventId='parent',
                                     originalStartTime={'date': '2026-03-01'}), 'owner')
        self.assertEqual((cancelled.recurring_event_id, cancelled.original_start), ('parent', date(2026, 3, 1)))
        moved = event_input(dict(EVENT, recurringEventId='parent',
                                 originalStartTime={'dateTime': '2026-03-01T09:00:00+09:00'}), 'writer')
        self.assertEqual(moved.original_start, START)
        with self.assertRaises(ValueError):
            event_input(dict(id='abc', status='cancelled', recurringEventId='parent'), 'owner')

    def test_read_only_fields_and_types(self):
        for extra in (dict(eventType='futureType'), dict(locked=True), dict(attendees=[{}]), dict(attendeesOmitted=True),
                      dict(privateCopy=True), dict(etag='*'), dict(summary=''), dict(organizer={'self': False}),
                      dict(endTimeUnspecified=True)):
            self.assertFalse(event_input(dict(EVENT, **extra), 'owner').can_edit)
        for role in ('reader', 'writerWithoutPrivateAccess', 'unknown'):
            self.assertFalse(event_input(EVENT, role).can_edit)


class ClientTests(DatabaseTest, IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.requests = []
        self.responses = []
        self.tokens = []
        self.transport = httpx.MockTransport(self.send)
        self.auth = GoogleAuthService(self.db, CLIENT, transport=self.transport)
        self.repo = self.auth.repo
        self.account = self.repo.save_account('sub', '별칭', SCOPES, SecretBytes(b'private-refresh'))
        self.calendar = self.repo.save_calendar(self.account, calendar_input(CALENDAR))
        self.api = GoogleApiClient(self.auth, self.account, transport=self.transport)
        self.sleep = self.enterContext(patch.object(http.asyncio, 'sleep'))
        self.enterContext(patch.object(http.random, 'random', return_value=0.25))

    async def send(self, request):
        if request.url.host == 'oauth2.googleapis.com':
            self.tokens.append(request)
            return response(access_token=f'private-access-{len(self.tokens)}')
        self.requests.append(request)
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        if callable(result):
            return await result(request)
        return result

    async def failure(self, action, code):
        with self.assertRaises(GoogleApiError) as caught:
            await action
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    async def test_calendar_pages_roles_and_detail(self):
        self.responses.extend([
            ok(items=[CALENDAR], nextPageToken='private-next'),
            ok(items=[dict(CALENDAR, accessRole=r, id=r) for r in
                      ('writer', 'reader', 'writerWithoutPrivateAccess', 'freeBusyReader', 'future')]
               + [dict(CALENDAR, hidden=True), dict(CALENDAR, deleted=True)]),
            ok(**dict(CALENDAR, summaryOverride='내 이름')),
        ])
        choices = await self.api.list_calendars()
        self.assertEqual([c.access_role for c in choices], ['owner', 'writer', 'reader', 'writerWithoutPrivateAccess'])
        self.assertEqual(len({c.name for c in choices}), 1)
        self.assertEqual(self.requests[1].url.params['pageToken'], 'private-next')
        self.assertEqual((await self.api.get_calendar(CALENDAR['id'])).name, '내 이름')
        self.assertIn(b'users/me/calendarList/shared%2Bid%40example.invalid?', self.requests[-1].url.raw_path)
        self.assertEqual(self.repo.calendars(self.account), [self.calendar])
        self.assertTrue(all(r.url.scheme == 'https' and r.url.host == 'www.googleapis.com' for r in self.requests))

    async def test_full_and_incremental_empty_middle_page(self):
        self.responses.extend([page([EVENT], nextPageToken='first'), page([], nextPageToken='second'),
                               page([{'id': 'removed', 'status': 'cancelled'}], nextSyncToken='private-sync')])
        result = await self.api.list_events(self.calendar)
        self.assertEqual([x.remote_event_id for x in result.events], ['test-id', 'removed'])
        self.assertNotIn('private', repr(result))
        self.assertIsNone(self.repo.calendars(self.account)[0].sync_token)
        saved = self.repo.commit_sync(self.calendar, result.events, full=True,
                                      next_token=result.next_sync_token, query_version=1)
        self.responses.extend([page([], nextPageToken='another'), page([], nextSyncToken='new')])
        change = await self.api.list_events(saved, incremental=True)
        self.assertEqual((change.events, change.next_sync_token), ((), 'new'))
        for i, request in enumerate(self.requests):
            params = request.url.params
            self.assertEqual((params['singleEvents'], params['showDeleted']), ('false', 'true'))
            self.assertEqual(params.get('syncToken'), 'private-sync' if i >= 3 else None)
            self.assertFalse(set(params) - {'fields', 'singleEvents', 'showDeleted', 'maxResults', 'pageToken', 'syncToken'})
            self.assertNotIn('email', params['fields'])

    async def test_reject_bad_page_and_response_limits(self):
        for responses in ([page([])], [page([], nextPageToken='p'), page([], nextPageToken='p')],
                          [page([], nextPageToken='p', nextSyncToken='x')], [page([{}], nextSyncToken='x')],
                          [httpx.Response(200, content=b'private-body')], [ok(items='private')],
                          [httpx.Response(200, headers={'Content-Encoding': 'other'})]):
            self.responses.extend(responses)
            await self.failure(self.api.list_events(self.calendar), 'invalid')
        self.responses.append(page([], nextSyncToken='x'))
        with patch.object(http, 'MAX_BYTES', 8):
            await self.failure(self.api.list_events(self.calendar), 'invalid')
        self.responses.append(ok(accessRole='reader', timeZone='Asia/Seoul', items=[], nextSyncToken='x'))
        await self.failure(self.api.list_events(self.calendar), 'permission')
        self.sleep.assert_not_awaited()

    async def test_instances_and_single_event(self):
        item = dict(EVENT, recurringEventId='series', originalStartTime={'date': '2026-02-01'})
        self.responses.extend([page([], nextPageToken='p'), page([item]), ok(**item), page([EVENT])])
        result = await self.api.list_instances(self.calendar, 'series', start=START, end=END)
        self.assertEqual(result, (await self.api.get_event(self.calendar, EVENT['id']),))
        self.assertEqual(result[0].original_start, date(2026, 2, 1))
        self.assertTrue(self.requests[0].url.path.endswith('/events/series/instances'))
        self.assertEqual(self.requests[1].url.params['timeMax'], END.isoformat())
        await self.failure(self.api.list_instances(self.calendar, 'series', start=START, end=END), 'invalid')
        await self.failure(self.api.list_instances(self.calendar, 'series', start=END, end=START), 'input')

    async def test_create_allowlist_no_local_or_ics_data(self):
        before = local_data(self.db)

        async def created(request):
            return ok(**dict(EVENT, id=json.loads(request.content)['id']))

        self.responses.extend([ok(**CALENDAR), created])
        value = await self.api.create_event(self.calendar, WRITE)
        request = self.requests[-1]
        self.assertEqual(request.method, 'POST')
        self.assertRegex(value.remote_event_id, r'^[0-9a-f]{32}$')
        self.assertEqual(json.loads(request.content), dict(id=value.remote_event_id, summary=EVENT['summary'],
                                                          start=EVENT['start'], end=EVENT['end']))
        self.assertEqual(snapshot(self.db, LOCAL), before)
        for other in (dict(summary='local-marker'), event_input(EVENT, 'owner'), GoogleEventWrite(summary='text')):
            await self.failure(self.api.create_event(self.calendar, other), 'input')
        self.assertEqual(len(self.requests), 2)

    async def test_patch_and_delete_version(self):
        self.responses.extend([ok(**CALENDAR), ok(**EVENT, location='지울 장소'), ok(**dict(EVENT, etag='"updated"')),
                               ok(**CALENDAR), ok(**EVENT), httpx.Response(204)])
        result = await self.api.update_event(self.calendar, EVENT['id'], GoogleEventWrite(location='', description='새 글'),
                                             etag=EVENT['etag'])
        self.assertEqual(result.etag, '"updated"')
        await self.api.delete_event(self.calendar, EVENT['id'], etag=EVENT['etag'])
        patch_request, deletion = self.requests[2::3]
        self.assertEqual((patch_request.method, deletion.method), ('PATCH', 'DELETE'))
        self.assertEqual(json.loads(patch_request.content), {'location': '', 'description': '새 글'})
        self.assertEqual(deletion.content, b'')
        for request in (patch_request, deletion):
            self.assertEqual(request.headers['If-Match'], EVENT['etag'])

    async def test_no_mutation_on_change_or_read_only(self):
        for tag in ('', '*', '"abc"\r\nOther: header'):
            await self.failure(self.api.delete_event(self.calendar, EVENT['id'], etag=tag), 'conflict')
        self.assertFalse(self.requests)
        for change, code in ((dict(etag='"changed"'), 'conflict'), (dict(locked=True), 'permission'),
                             (dict(eventType='birthday'), 'permission'), (dict(status='cancelled'), 'gone')):
            self.responses.extend([ok(**CALENDAR), ok(**dict(EVENT, **change))])
            await self.failure(self.api.delete_event(self.calendar, EVENT['id'], etag=EVENT['etag']), code)
        self.responses.extend([ok(**CALENDAR), ok(**EVENT), ok(**dict(CALENDAR, accessRole='reader'))])
        await self.failure(self.api.update_event(self.calendar, EVENT['id'], GoogleEventWrite(start=START, end=END),
                                                 etag=EVENT['etag']), 'input')
        await self.failure(self.api.create_event(self.calendar, WRITE), 'permission')
        self.assertTrue(all(request.method == 'GET' for request in self.requests))

    async def test_wrong_account_unselected_hidden_and_stale(self):
        other = self.repo.save_account('other', '별칭', SCOPES, SecretBytes(b'other-refresh'))
        other_calendar = self.repo.save_calendar(other, calendar_input(CALENDAR))
        hidden = self.repo.set_preferences(self.calendar, visible=False, sync_enabled=True)
        for calendar in (other_calendar, self.calendar, hidden, hidden.model_copy(update={'visible': True})):
            with self.assertRaises(GoogleAuthError):
                await self.api.list_events(calendar)
        await self.failure(self.api.list_events(calendar_input(CALENDAR)), 'permission')
        self.assertFalse(self.requests or self.tokens)

    async def test_read_only_paused_and_other_database(self):
        for role in ('reader', 'writerWithoutPrivateAccess'):
            calendar = self.repo.save_calendar(self.account, calendar_input(dict(CALENDAR, accessRole=role)))
            await self.failure(self.api.create_event(calendar, WRITE), 'permission')
        paused = self.repo.set_preferences(calendar, visible=True, sync_enabled=False)
        other = GoogleAuthService(self.open('second'), CLIENT, transport=self.transport)
        account = other.repo.save_account('sub', '별칭', SCOPES, SecretBytes(b'other-refresh'))
        foreign = other.repo.save_calendar(account, calendar_input(CALENDAR))
        for target in (paused, foreign):
            with self.assertRaises(GoogleAuthError):
                await self.api.get_event(target, EVENT['id'])
        self.assertFalse(self.requests or self.tokens)

    async def test_disconnect_during_page_rejects_result(self):
        async def disconnect(request):
            self.repo.disconnect_calendar(self.calendar)
            return page([EVENT], nextPageToken='private-next')

        self.responses.append(disconnect)
        with self.assertRaises(GoogleAuthError):
            await self.api.list_events(self.calendar)
        self.assertEqual(len(self.requests), 1)

    async def test_refresh_once(self):
        self.responses.extend([error(401), ok(items=[]), error(401), error(401)])
        await self.api.list_calendars()
        await self.failure(self.api.list_calendars(), 'auth')
        self.assertEqual([r.headers['Authorization'] for r in self.requests],
                         [f'Bearer private-access-{i}' for i in (1, 2, 2, 3)])
        self.sleep.assert_not_awaited()

    async def test_retry_jitter_after_and_cap(self):
        self.responses.extend([error(403, 'userRateLimitExceeded'), error(429, **{'Retry-After': '5'}),
                               error(503), error(500)])
        await self.failure(self.api.list_calendars(), 'server')
        self.assertEqual([call.args for call in self.sleep.await_args_list], [(1.25,), (5,), (4.25,)])
        self.responses.extend([error(403, 'rateLimitExceeded'), httpx.ConnectError('private-host'),
                               httpx.ReadTimeout('private-timeout'), ok(items=[])])
        self.assertEqual(await self.api.list_calendars(), ())
        self.assertEqual(len(self.requests), 8)

    async def test_permanent_errors_and_410_context(self):
        for status, reason, code in ((400, '', 'request'), (403, 'forbidden', 'permission'),
                                     (403, 'quotaExceeded', 'quota'), (404, '', 'missing'), (410, '', 'gone'),
                                     (412, '', 'conflict'), (501, '', 'server')):
            self.responses.append(error(status, reason))
            await self.failure(self.api.get_event(self.calendar, 'event'), code)
        self.responses.extend([error(410), error(302, Location='https://example.invalid/'), ssl.SSLError('private')])
        saved = self.repo.commit_sync(self.calendar, [], full=True, next_token='token', query_version=1)
        await self.failure(self.api.list_events(saved, incremental=True), 'expired')
        await self.failure(self.api.list_calendars(), 'request')
        await self.failure(self.api.list_calendars(), 'tls')
        self.sleep.assert_not_awaited()

    async def test_ambiguous_create_never_replayed(self):
        for failure, code in ((error(409), 'duplicate'), (error(500), 'server'), (httpx.ReadTimeout('x'), 'timeout'),
                              (httpx.ConnectError('x'), 'network'), (ok(id='wrong'), 'invalid')):
            self.responses.extend([ok(**CALENDAR), failure])
            result = await self.failure(self.api.create_event(self.calendar, WRITE), code)
            self.assertTrue(result.uncertain)
            self.assertEqual(result.event_id, json.loads(self.requests[-1].content)['id'])
        self.assertEqual(sum(r.method == 'POST' for r in self.requests), 5)
        self.sleep.assert_not_awaited()

    async def test_create_auth_rejection_reuses_id(self):
        async def created(request):
            return ok(**dict(EVENT, id=json.loads(request.content)['id']))

        self.responses.extend([ok(**CALENDAR), error(401), created])
        await self.api.create_event(self.calendar, WRITE)
        first, second = self.requests[1:]
        self.assertEqual(first.content, second.content)
        self.assertNotEqual(first.headers['Authorization'], second.headers['Authorization'])

    async def test_patch_conflict_and_delete_limit_are_final(self):
        self.responses.extend([ok(**CALENDAR), ok(**EVENT), error(412), ok(**CALENDAR), ok(**EVENT), error(429)])
        await self.failure(self.api.update_event(self.calendar, EVENT['id'], GoogleEventWrite(summary='변경'),
                                                 etag=EVENT['etag']), 'conflict')
        await self.failure(self.api.delete_event(self.calendar, EVENT['id'], etag=EVENT['etag']), 'limit')
        self.assertEqual([r.method for r in self.requests], ['GET', 'GET', 'PATCH', 'GET', 'GET', 'DELETE'])
        self.sleep.assert_not_awaited()

    async def test_redaction(self):
        event_id = 'private-id'
        self.responses.extend([error(403), ok(**dict(EVENT, start='private-data'))])
        with self.assertNoLogs(level=logging.WARNING):
            for code in ('permission', 'invalid'):
                try:
                    await self.api.get_event(self.calendar, event_id)
                except GoogleApiError as exc:
                    self.assertEqual(exc.code, code)
                    message = traceback.format_exc() + repr(exc)
                    self.assertNotIn('private-', message)
                    self.assertNotIn(CALENDAR['id'], message)
                else:
                    self.fail('오류가 필요합니다.')

    async def test_cancellation_does_not_continue(self):
        entered = asyncio.Event()

        async def wait(request):
            entered.set()
            await asyncio.Event().wait()

        self.responses.append(wait)
        pending = asyncio.create_task(self.api.list_calendars())
        await asyncio.wait_for(entered.wait(), timeout=3)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual(len(self.requests), 1)
