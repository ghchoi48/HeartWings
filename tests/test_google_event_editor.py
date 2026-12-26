"""일반 Google 일정 쓰기. 임시 SQLCipher DB와 합성 HTTP 응답만 사용한다."""

import asyncio
from datetime import date, timedelta
import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from pydantic import SecretBytes

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.google_api_models import GoogleEventWrite
from maeumnarae.core.models import CalendarEventInput, CalendarInput
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.services.calendar.google_api import GoogleApiError
from maeumnarae.services.calendar.google_api_events import calendar_input, event_input
from maeumnarae.services.calendar.google_sync import GoogleSyncService
from tests.test_case_management import DatabaseTest, snapshot
from tests.test_google_api import CALENDAR, EVENT, START, WRITE, error, ok, page
from tests.test_google_api_storage import LOCAL, local_data
from tests.test_google_auth import CLIENT, SCOPES, response

DRAFT = GoogleEventWrite(summary='private-draft')
LATEST = dict(EVENT, summary='최신', etag='"new"')
TIMED = dict(EVENT, start=dict(dateTime='2026-03-01T09:00:00+09:00', timeZone='Asia/Seoul'),
             end=dict(dateTime='2026-03-01T10:00:00+09:00', timeZone='Asia/Seoul'))


class EditorTests(DatabaseTest, IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.requests = []
        self.responses = []

    async def asyncSetUp(self):
        self.service = GoogleSyncService(self.db, CLIENT, transport=httpx.MockTransport(self.send))
        self.addAsyncCleanup(self.service.close)
        self.repo = self.service.repo
        self.account = self.repo.save_account('sub', '별칭', SCOPES, SecretBytes(b'refresh'))
        self.calendar = self.repo.save_calendar(self.account, calendar_input(CALENDAR))

    async def send(self, request):
        if request.url.host == 'oauth2.googleapis.com':
            return response()
        self.requests.append(request)
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return await result(request) if callable(result) else result

    def seed(self, item=EVENT):
        self.calendar = self.repo.commit_sync(self.calendar, [event_input(item, self.calendar.access_role)],
                                              full=True, next_token='old', query_version=1)
        return self.repo.events(self.calendar)[0]

    async def editor(self, item=EVENT):
        event = self.seed(item)
        return await self.service.edit(self.calendar, event)

    def methods(self):
        return [r.method for r in self.requests]

    async def rejected(self, action, code='permission'):
        with self.assertRaises(GoogleApiError) as caught:
            await action
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn('private', str(caught.exception))

    async def test_all_day_create_original_then_incremental_and_isolation(self):
        before = local_data(self.db)
        other = self.repo.save_account('other', '다른 계정', SCOPES, SecretBytes(b'other'))
        second = self.repo.save_calendar(other, calendar_input(CALENDAR))
        self.seed()
        editor = await self.service.edit(self.calendar)

        async def created(request):
            return ok(**dict(LATEST, id=json.loads(request.content)['id']))

        self.responses.extend([ok(**CALENDAR), created, page([], nextSyncToken='new')])
        result = await editor.save(WRITE)
        self.assertEqual(result.status, 'saved')
        self.assertEqual((result.event.summary, result.event.etag, result.event.end_value),
                         ('최신', LATEST['etag'], date(2026, 3, 3)))
        self.assertEqual(result.calendar.revision, self.calendar.revision + 1)
        self.assertEqual(result.calendar.last_success_at, self.calendar.last_success_at)
        self.assertEqual(result.calendar.sync_token, 'old')
        self.assertEqual(self.repo.event(result.calendar, result.event.id), result.event)
        self.assertFalse(self.repo.events(second))
        request = self.requests[-1]
        self.assertIn('/calendars/' + CALENDAR['id'] + '/events', request.url.path)
        self.assertRegex(result.event.remote_event_id, '^[0-9a-f]{32}$')
        self.assertEqual(json.loads(request.content), dict(id=result.event.remote_event_id, summary=WRITE.summary,
                                                          start=EVENT['start'], end=EVENT['end']))
        await self.rejected(editor.save(WRITE), 'duplicate')
        current = await self.service.sync(result.calendar)
        self.assertEqual(self.requests[-1].url.params['syncToken'], 'old')
        self.assertEqual(len(self.repo.events(current)), 2)
        self.assertEqual(snapshot(self.db, LOCAL), before)
        self.assertNotIn('private', repr(result) + repr(editor))

    async def test_timed_create_and_change_only_end_preserving_zone(self):
        self.calendar = self.repo.save_calendar(self.account, calendar_input(dict(CALENDAR, accessRole='writer')))
        editor = await self.service.edit(self.calendar)

        async def created(request):
            return ok(**dict(TIMED, id=json.loads(request.content)['id']))

        self.responses.extend([ok(**CALENDAR), created])
        result = await editor.save(GoogleEventWrite(summary=WRITE.summary, start=START, end=START + timedelta(hours=1),
                                                    start_zone='Asia/Seoul', end_zone='Asia/Seoul'))
        self.assertEqual(json.loads(self.requests[-1].content)['start'], TIMED['start'])
        editor = await self.service.edit(result.calendar, result.event)
        remote = dict(TIMED, id=result.event.remote_event_id)
        end = dict(dateTime='2026-03-01T11:00:00+09:00', timeZone='Asia/Seoul')
        self.responses.extend([ok(**CALENDAR), ok(**remote), ok(**dict(remote, end=end, etag='"next"'))])
        updated = await editor.save(GoogleEventWrite(start=START, end=START + timedelta(hours=2)))
        self.assertEqual(json.loads(self.requests[-1].content), {'end': end})
        self.assertEqual(updated.event.end_value, START + timedelta(hours=2))

    async def test_all_day_patch_omits_unchanged_and_unmanaged_fields(self):
        item = dict(EVENT, reminders={'useDefault': True}, conferenceData={'conferenceId': 'private-link'},
                    attachments=[{'title': 'private-file'}], extendedProperties={'private': {'key': 'private'}})
        editor = await self.editor(item)
        end = {'date': '2026-03-04'}
        self.responses.extend([ok(**CALENDAR), ok(**item), ok(**dict(LATEST, end=end))])
        result = await editor.save(GoogleEventWrite(summary=WRITE.summary, location='', start=WRITE.start,
                                                    end=date(2026, 3, 4)))
        request = self.requests[-1]
        self.assertEqual((request.method, request.headers['If-Match']), ('PATCH', EVENT['etag']))
        self.assertEqual(json.loads(request.content), {'end': end})
        self.assertEqual((result.event.summary, result.event.end_value), ('최신', date(2026, 3, 4)))

    async def test_no_change_no_patch(self):
        editor = await self.editor()
        self.responses.extend([ok(**CALENDAR), ok(**EVENT)])
        await editor.save(WRITE)
        self.assertEqual(self.methods(), ['GET', 'GET'])

    async def test_delete_confirmation_success_and_disconnect(self):
        editor = await self.editor()
        for answer in (False, 1, 'true'):
            self.assertEqual((await editor.delete(confirmed=answer)).status, 'cancelled')
        self.assertFalse(self.requests)

        async def remove(request):
            self.assertEqual(len(self.repo.events(self.calendar)), 1)
            return httpx.Response(204)

        self.responses.extend([ok(**CALENDAR), ok(**EVENT), remove])
        result = await editor.delete(confirmed=True)
        self.assertEqual(result.status, 'deleted')
        self.assertFalse(self.repo.events(result.calendar))
        self.assertEqual(self.requests[-1].headers['If-Match'], EVENT['etag'])
        self.repo.disconnect_calendar(result.calendar)
        self.assertEqual(self.methods(), ['GET', 'GET', 'DELETE'])

    async def test_already_deleted_after_permission_check(self):
        for status in (404, 410):
            editor = await self.editor()
            self.responses.extend([ok(**CALENDAR), ok(**EVENT), error(status), ok(**CALENDAR)])
            result = await editor.delete(confirmed=True)
            self.assertEqual(result.status, 'already_deleted')
            self.assertFalse(self.repo.events(result.calendar))
            self.calendar = result.calendar

    async def test_lost_access_is_not_a_deleted_event(self):
        editor = await self.editor()
        self.responses.extend([ok(**CALENDAR), error(404), error(404)])
        await self.rejected(editor.delete(confirmed=True))
        current = self.repo.calendars(self.account)[0]
        self.assertEqual(current.error_code, 'permission')
        self.assertFalse(self.repo.events(current))
        self.assertEqual(self.methods(), ['GET'] * 3)
        with self.db.session() as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM google_api_events').fetchone()[0], 1)

    async def test_412_review_only_sends_fresh_explicit_changes(self):
        editor = await self.editor()
        self.responses.extend([ok(**CALENDAR), ok(**EVENT), error(412), ok(**LATEST)])
        result = await editor.save(DRAFT)
        self.assertEqual((result.status, result.draft, result.event.summary), ('conflict', DRAFT, '최신'))
        self.assertEqual(self.repo.events(result.calendar), [result.event])
        reviewed = await editor.resolve('review')
        self.assertEqual(self.methods(), ['GET', 'GET', 'PATCH', 'GET'])
        self.responses.extend([ok(**CALENDAR), ok(**LATEST), ok(**dict(LATEST, location='검토', etag='"last"'))])
        saved = await reviewed.save(GoogleEventWrite(location='검토'))
        self.assertEqual(self.requests[-1].headers['If-Match'], LATEST['etag'])
        self.assertEqual(json.loads(self.requests[-1].content), {'location': '검토'})
        self.assertEqual(saved.event.summary, '최신')

    async def test_delete_412_cancel_and_preflight_conflict_apply_latest(self):
        editor = await self.editor()
        self.responses.extend([ok(**CALENDAR), ok(**EVENT), error(412), ok(**LATEST)])
        result = await editor.delete(confirmed=True)
        self.assertEqual(result.status, 'conflict')
        self.assertIsNone(await editor.resolve('cancel'))
        other = await self.service.edit(result.calendar, result.event)
        self.responses.extend([ok(**CALENDAR), ok(**EVENT), ok(**EVENT)])
        conflict = await other.save(DRAFT)
        self.assertEqual((await other.resolve('latest')).etag, EVENT['etag'])
        self.assertEqual(conflict.draft, DRAFT)
        self.assertEqual(self.methods(), ['GET', 'GET', 'DELETE', 'GET', 'GET', 'GET', 'GET'])

    async def test_unknown_create_and_double_click_only_read_same_id(self):
        editor = await self.service.edit(self.calendar)
        entered, release = asyncio.Event(), asyncio.Event()

        async def lost(request):
            entered.set()
            await release.wait()
            raise httpx.ReadTimeout('private')

        self.responses.extend([ok(**CALENDAR), lost, error(404), ok(**CALENDAR)])
        save = asyncio.create_task(editor.save(WRITE))
        await asyncio.wait_for(entered.wait(), 3)
        await self.rejected(editor.save(WRITE), 'duplicate')
        release.set()
        self.assertEqual((await save).status, 'unknown')
        remote_id = json.loads(self.requests[1].content)['id']
        await self.rejected(editor.save(WRITE), 'duplicate')
        self.responses.append(ok(**dict(EVENT, id=remote_id)))
        self.assertEqual((await editor.check_result()).status, 'saved')
        self.assertEqual(self.methods(), ['GET', 'POST', 'GET', 'GET', 'GET'])
        for i in (2, 4):
            self.assertTrue(self.requests[i].url.path.endswith('/' + remote_id))

    async def test_duplicate_id_mismatched_result_is_not_success(self):
        editor = await self.service.edit(self.calendar)

        async def different(request):
            return ok(**dict(LATEST, id=json.loads(self.requests[1].content)['id']))

        self.responses.extend([ok(**CALENDAR), error(409), different])
        result = await editor.save(WRITE)
        self.assertEqual(result.status, 'unknown')
        self.assertEqual(self.methods(), ['GET', 'POST', 'GET'])

    async def test_timeout_patch_and_delete_never_resend(self):
        editor = await self.editor()
        self.responses.extend([ok(**CALENDAR), ok(**EVENT), httpx.ReadTimeout('private'), ok(**LATEST)])
        updated = await editor.save(GoogleEventWrite(summary='최신'))
        self.assertEqual(updated.status, 'saved')
        editor = await self.service.edit(updated.calendar, updated.event)
        self.responses.extend([ok(**CALENDAR), ok(**LATEST), error(503), error(410), ok(**CALENDAR)])
        result = await editor.delete(confirmed=True)
        self.assertEqual(result.status, 'deleted')
        self.assertFalse(self.repo.events(result.calendar))
        self.assertEqual(self.methods().count('DELETE'), 1)
        self.assertEqual(self.methods().count('PATCH'), 1)

    async def test_cache_error_refetches_latest_without_patch(self):
        editor = await self.editor()
        commit = self.repo.commit_event
        attempts = []

        def fail_once(calendar, remote):
            attempts.append(remote.summary)
            if len(attempts) == 1:
                raise DatabaseError('private')
            return commit(calendar, remote)

        self.responses.extend([ok(**CALENDAR), ok(**EVENT), ok(**dict(EVENT, summary=DRAFT.summary)), ok(**LATEST)])
        with patch.object(self.repo, 'commit_event', side_effect=fail_once):
            result = await editor.save(DRAFT)
        self.assertEqual(attempts, [DRAFT.summary, '최신'])
        self.assertEqual(self.repo.events(result.calendar)[0].summary, '최신')
        self.assertEqual(self.methods(), ['GET', 'GET', 'PATCH', 'GET'])

    async def test_persistent_cache_error_is_separate_from_remote_failure(self):
        editor = await self.editor()
        self.responses.extend([ok(**CALENDAR), ok(**EVENT), httpx.Response(204), error(410), ok(**CALENDAR)])
        with patch.object(self.repo, 'commit_event', side_effect=DatabaseError('private')):
            result = await editor.delete(confirmed=True)
        self.assertEqual(result.status, 'cache_pending')
        self.assertTrue(self.repo.events(self.calendar))
        self.responses.extend([error(404), ok(**CALENDAR)])
        self.assertEqual((await editor.check_result()).status, 'deleted')
        self.assertEqual(self.methods().count('DELETE'), 1)

    async def test_reject_local_foreign_forged_hidden_and_detached(self):
        event = self.seed()
        local = CalendarEventInput(calendar_id=1, title='local-marker', starts_at=START)
        await self.rejected(self.service.edit(self.calendar, local))
        await self.rejected(self.service.edit(calendar_input(CALENDAR)))
        await self.rejected(self.service.edit(self.calendar, event.model_copy(update={'remote_event_id': 'other'})),
                            'conflict')
        editor = await self.service.edit(self.calendar)
        await self.rejected(editor.save(local), 'input')
        other = self.repo.save_account('second', '둘', SCOPES, SecretBytes(b'other'))
        second = self.repo.save_calendar(other, calendar_input(CALENDAR))
        await self.rejected(self.service.edit(second, event))
        foreign = GoogleSyncService(self.open('foreign'), CLIENT, transport=httpx.MockTransport(self.send))
        self.addAsyncCleanup(foreign.close)
        account = foreign.repo.save_account('sub', '별칭', SCOPES, SecretBytes(b'refresh'))
        target = foreign.repo.save_calendar(account, calendar_input(CALENDAR))
        with self.assertRaises(DatabaseError):
            await self.service.edit(target)
        hidden = self.repo.set_preferences(second, visible=False, sync_enabled=True)
        await self.rejected(self.service.edit(hidden))
        paused = self.repo.set_preferences(hidden, visible=True, sync_enabled=False)
        await self.rejected(self.service.edit(paused))
        self.repo.disconnect_calendar(self.calendar)
        await self.rejected(editor.save(WRITE), 'request')
        self.assertFalse(self.requests)

    async def test_roles_scope_offline_and_remote_downgrade(self):
        for role in ('reader', 'writerWithoutPrivateAccess'):
            current = self.repo.save_calendar(self.account, calendar_input(dict(CALENDAR, accessRole=role)))
            await self.rejected(self.service.edit(current))
        other = self.repo.save_account('other', '둘', 'openid', SecretBytes(b'other'))
        await self.rejected(self.service.edit(self.repo.save_calendar(other, calendar_input(CALENDAR))))
        current = self.repo.save_calendar(self.account, calendar_input(CALENDAR))
        offline = self.repo.record_error(current, 'network')
        await self.rejected(self.service.edit(offline), 'network')
        self.assertFalse(self.requests)
        current = self.repo.clear_cache(offline)
        editor = await self.service.edit(current)
        self.responses.append(ok(**dict(CALENDAR, accessRole='reader')))
        await self.rejected(editor.save(WRITE))
        self.assertEqual(self.methods(), ['GET'])

    async def test_cached_and_remote_invitation_lock_special_type_series_and_instance(self):
        for changes in (dict(locked=True), dict(attendees=[{}]), dict(attendeesOmitted=True),
                        dict(organizer={'self': False}), dict(eventType='birthday'), dict(etag=None),
                        dict(recurrence=['RRULE:FREQ=DAILY']),
                        dict(recurringEventId='master', originalStartTime=EVENT['start'])):
            item = dict(EVENT, **changes)
            event = self.seed(item)
            await self.rejected(self.service.edit(self.calendar, event))
            if changes.get('etag', True):
                editor = await self.editor()
                self.responses.extend([ok(**CALENDAR), ok(**item)])
                await self.rejected(editor.delete(confirmed=True))
        self.assertEqual(set(self.methods()), {'GET'})

    async def test_sync_during_edit_keeps_original_version(self):
        editor = await self.editor()
        self.responses.extend([page([LATEST], nextSyncToken='next'), ok(**CALENDAR), ok(**LATEST), ok(**LATEST)])
        await self.service.sync(self.calendar)
        result = await editor.save(DRAFT)
        self.assertEqual((result.status, result.calendar.sync_token, result.draft), ('conflict', 'next', DRAFT))
        self.assertEqual(self.methods(), ['GET'] * 4)

    async def test_lock_during_post_drops_response(self):
        editor = await self.service.edit(self.calendar)

        async def lock(request):
            self.db.lock()
            await asyncio.sleep(0)
            return ok(**dict(EVENT, id=json.loads(request.content)['id']))

        self.responses.extend([ok(**CALENDAR), lock])
        with self.assertRaises((asyncio.CancelledError, GoogleApiError)):
            await editor.save(WRITE)
        self.assertEqual(self.methods(), ['GET', 'POST'])
        reopened = self.open(create=False)
        with reopened.session() as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM google_api_events').fetchone()[0], 0)

    async def test_offline_crud_no_google_calls_and_ics_unchanged(self):
        local_data(self.db)
        before = snapshot(self.db, LOCAL)
        event = self.seed()
        repo = CalendarRepository(self.db)
        calendar = repo.create(CalendarInput(name='오프라인'))
        value = CalendarEventInput(calendar_id=calendar.id, title='local-marker', starts_at=START)
        repo.save_event(value)
        entry, = repo.events(START.date(), START.date(), [calendar.id])
        self.assertEqual(entry.title, value.title)
        repo.save_event(value.model_copy(update={'title': '수정'}), entry.id)
        self.assertEqual(repo.custom_event(calendar.id, entry.id).title, '수정')
        DeletionRepository(self.db).delete('event', entry.id)
        self.assertIsNone(repo.custom_event(calendar.id, entry.id))
        repo.delete(calendar.id)
        self.assertEqual(snapshot(self.db, LOCAL), before)
        self.assertEqual(self.repo.events(self.calendar), [event])
        self.assertFalse(self.requests)

    async def test_running_engine_confirms_write_with_incremental_list(self):
        editor = await self.editor()
        self.responses.extend([page([], nextSyncToken='before'), ok(**CALENDAR), ok(**EVENT),
                               ok(**LATEST), page([LATEST], nextSyncToken='after')])
        self.service.start()
        async with asyncio.timeout(5):
            while not self.requests or self.service._tasks:
                await asyncio.sleep(0.01)
            result = await editor.save(GoogleEventWrite(summary='최신'))
            while len(self.requests) < 5 or self.service._tasks:
                await asyncio.sleep(0.01)
        current = self.repo.calendars(self.account)[0]
        self.assertEqual((result.calendar.sync_token, current.sync_token), ('before', 'after'))
        self.assertEqual(self.requests[-1].url.params['syncToken'], 'before')
        self.assertEqual(self.methods(), ['GET', 'GET', 'GET', 'PATCH', 'GET'])
        self.assertEqual(self.repo.events(current), [result.event])

    async def test_create_cache_failure_read_by_id_then_stop(self):
        editor = await self.service.edit(self.calendar)

        async def created(request):
            return ok(**dict(EVENT, id=json.loads(request.content)['id']))

        async def latest(request):
            return ok(**dict(LATEST, id=request.url.path.split('/')[-1]))

        self.responses.extend([ok(**CALENDAR), created, latest])
        commit = self.repo.commit_event
        with patch.object(self.repo, 'commit_event') as mocked:
            def retry(calendar, event):
                if mocked.call_count == 1:
                    raise DatabaseError('private')
                return commit(calendar, event)
            mocked.side_effect = retry
            result = await editor.save(WRITE)
        self.assertEqual(result.event.remote_event_id, json.loads(self.requests[1].content)['id'])
        self.assertEqual(result.event.summary, LATEST['summary'])
        await self.rejected(editor.check_result(), 'input')
        self.assertEqual(self.methods(), ['GET', 'POST', 'GET'])
