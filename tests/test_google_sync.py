"""실제 계정·외부 통신 없이 열린 임시 SQLCipher DB와 모의 Google 응답만 사용한다."""

import asyncio
import json
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from pydantic import SecretBytes

from maeumnarae.repositories.calendar.google_api_repo import GoogleSyncBatch
from maeumnarae.services.calendar import google_api, google_sync
from maeumnarae.services.calendar.google_api import GoogleApiClient, GoogleApiError
from maeumnarae.services.calendar.google_api_events import calendar_input, event_input
from maeumnarae.services.calendar.google_auth import GoogleAuthService
from maeumnarae.services.data_management import backup_files, independent_backup
from tests.test_case_management import DatabaseTest, PASSWORD, snapshot
from tests.test_google_api import CALENDAR, EVENT, WRITE, error, ok, page
from tests.test_google_api_storage import LOCAL, local_data
from tests.test_google_auth import CLIENT, SCOPES, response


class SyncTests(DatabaseTest, IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.transport = httpx.MockTransport(self.send)
        self.auth = GoogleAuthService(self.db, CLIENT, transport=self.transport)
        self.repo = self.auth.repo
        self.calendar = self.select(self.repo)
        self.account = self.calendar.account
        self.requests = []
        self.responses = []
        self.handler = None
        self.auth_error = None

    async def asyncSetUp(self):
        self.service = self.engine(self.db)

    def engine(self, database):
        service = google_sync.GoogleSyncService(database, CLIENT, transport=self.transport)
        self.addAsyncCleanup(service.close)
        return service

    @staticmethod
    def select(repo, subject='sub'):
        account = repo.save_account(subject, '별칭', SCOPES, SecretBytes(subject.encode()))
        return repo.save_calendar(account, calendar_input(CALENDAR))

    async def send(self, request):
        if request.url.host == 'oauth2.googleapis.com':
            if self.auth_error:
                raise self.auth_error
            token = 'second' if b'refresh_token=second' in request.content else 'first'
            return response(access_token=token, refresh_token=token)
        self.requests.append(request)
        if self.handler:
            return await self.handler(request)
        return self.responses.pop(0)

    def saved(self, calendar=None, version=1):
        return self.repo.commit_sync(calendar or self.calendar, [event_input(EVENT, 'owner')], full=True,
                                     next_token='old', query_version=version)

    def changes(self, item):
        return {e.remote_event_id: e for e in self.repo.events(item)}

    def delayed(self, *, ignore_cancel=False):
        entered, release = asyncio.Event(), asyncio.Event()

        async def wait(request):
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                if not ignore_cancel:
                    raise
            return page([EVENT], nextSyncToken='late')

        self.handler = wait
        return entered, release

    async def wait_idle(self, service=None):
        service = service or self.service
        async with asyncio.timeout(5):
            while service._tasks or not self.requests:
                await asyncio.sleep(0.01)

    async def test_initial_multiple_pages_final_token_and_no_local_data(self):
        original = local_data(self.db)
        master = dict(EVENT, recurrence=['RRULE:FREQ=WEEKLY'])
        cancelled = dict(id='exception', status='cancelled', recurringEventId=EVENT['id'],
                         originalStartTime={'date': '2026-03-08'})
        self.responses.extend([page([cancelled], nextPageToken='1'), page([], nextPageToken='2'),
                               page([master], nextSyncToken='last')])
        result = await self.service.sync(self.calendar)
        self.assertEqual((result.sync_token, result.sync_status), ('last', 'ready'))
        items = self.changes(result)
        self.assertEqual(len(items), 2)
        self.assertEqual(items['exception'].status, 'cancelled')
        self.assertEqual(items[EVENT['id']].recurrence, ('RRULE:FREQ=WEEKLY',))
        self.assertEqual(snapshot(self.db, LOCAL), original)
        self.assertEqual([r.url.params.get('pageToken') for r in self.requests], [None, '1', '2'])
        for request in self.requests:
            self.assertEqual((request.method, request.content), ('GET', b''))
            self.assertNotIn('syncToken', request.url.params)
            self.assertNotIn('local-marker', str(request.url))
            self.assertNotIn('ics-marker', str(request.url))

    async def test_incremental_options_add_modify_delete_and_unchanged(self):
        self.responses.extend([page([EVENT, dict(EVENT, id='removed')], nextSyncToken='t1'),
                               page([dict(EVENT, summary='수정'), dict(id='removed')], nextPageToken='n'),
                               page([dict(EVENT, id='added')], nextSyncToken='t2'),
                               page([], nextSyncToken='t3')])
        first = await self.service.sync(self.calendar)
        second = await self.service.sync(first)
        items = self.changes(second)
        self.assertEqual(set(items), {'added', EVENT['id']})
        self.assertEqual(items[EVENT['id']].summary, '수정')
        last = await self.service.sync(second)
        self.assertEqual((last.sync_token, self.changes(last)), ('t3', items))
        options = []
        for request, token in zip(self.requests, [None, 't1', 't1', 't2'], strict=True):
            params = dict(request.url.params)
            self.assertEqual(params.pop('syncToken', None), token)
            params.pop('pageToken', None)
            self.assertEqual(set(params), {'fields', 'singleEvents', 'maxResults', 'showDeleted'})
            self.assertEqual((params['singleEvents'], params['showDeleted']), ('false', 'true'))
            options.append(params)
        self.assertTrue(all(p == options[0] for p in options))

    async def test_series_deletion_cleans_late_exception_and_last_id_wins(self):
        first = self.saved()
        self.responses.extend([page([{'id': EVENT['id']}, dict(EVENT, id='other')], nextPageToken='p'),
                               page([dict(id='cancel', status='cancelled', recurringEventId=EVENT['id'],
                                          originalStartTime={'date': '2026-03-08'}),
                                     dict(EVENT, id='other', summary='최종')], nextSyncToken='new')])
        result = await self.service.sync(first)
        self.assertEqual([(e.remote_event_id, e.summary) for e in self.repo.events(result)], [('other', '최종')])

    async def test_410_discards_pages_replaces_missing_only_after_success(self):
        first = self.saved()
        self.responses.extend([page([dict(EVENT, id='discard')], nextPageToken='n'), error(410),
                               page([], nextPageToken='full'), page([dict(EVENT, id='new')], nextSyncToken='end')])
        result = await self.service.sync(first)
        self.assertEqual((result.sync_token, set(self.changes(result))), ('end', {'new'}))
        self.assertEqual([r.url.params.get('syncToken') for r in self.requests], ['old', 'old', None, None])

    async def test_failed_full_resync_preserves_cache_and_restarts_without_expired_token(self):
        first = self.saved()
        before = self.changes(first)
        self.responses.extend([error(410), page([dict(EVENT, id='partial')], nextPageToken='1'), error(400),
                               page([], nextSyncToken='new')])
        failed = await self.service.sync(first)
        self.assertEqual((self.changes(failed), failed.last_success_at), (before, first.last_success_at))
        self.assertIsNone(failed.sync_token)
        result = await self.service.sync(failed)
        self.assertNotIn('syncToken', self.requests[-1].url.params)
        self.assertEqual((result.sync_token, self.changes(result)), ('new', {}))

    async def test_interrupted_initial_and_incremental_bad_final_page_and_size(self):
        self.responses.extend([page([EVENT], nextPageToken='1'), error(400)])
        failed = await self.service.sync(self.calendar)
        self.assertEqual((failed.sync_token, failed.last_success_at, self.changes(failed)), (None, None, {}))
        first = self.saved(failed)
        old = self.changes(first)
        for final in (page([]), page([{}], nextSyncToken='bad'), error(400)):
            self.responses.extend([page([{'id': EVENT['id']}], nextPageToken='p'), final])
            first = await self.service.sync(first)
            self.assertEqual((first.sync_token, first.error_code, self.changes(first)), ('old', 'invalid', old))
        self.responses.append(page([], nextSyncToken='bad'))
        with patch.object(google_api, '_SYNC_TOTAL', 10):
            first = await self.service.sync(first)
        self.assertEqual((first.sync_token, self.changes(first)), ('old', old))

    async def test_query_version_forces_full_and_commit_failure_rolls_back(self):
        first = self.saved(version=2)
        before = self.changes(first)
        with self.db.session(write=True) as con:
            con.execute("""CREATE TRIGGER fail_token BEFORE UPDATE OF sync_token ON google_api_calendars
                           WHEN NEW.sync_token='new' BEGIN SELECT RAISE(ABORT, 'private'); END""")
        self.responses.append(page([dict(EVENT, id='new')], nextSyncToken='new'))
        await self.service.sync(first)
        self.assertNotIn('syncToken', self.requests[0].url.params)
        current = self.repo.calendars(self.account)[0]
        self.assertEqual((current.sync_token, self.changes(current)), ('old', before))

    async def test_multiple_windows_refresh_once_and_waiter_cancellation(self):
        peer = self.engine(await asyncio.to_thread(self.open, create=False))
        entered, release = self.delayed()
        caller = asyncio.create_task(self.service.sync(self.calendar))
        await asyncio.wait_for(entered.wait(), 3)
        caller.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await caller
        others = [asyncio.create_task(peer.sync(self.calendar)), asyncio.create_task(self.service.refresh())]
        await asyncio.sleep(0.05)
        release.set()
        single, many = await asyncio.gather(*others)
        self.assertEqual(many, (single,))
        self.assertEqual((single.sync_token, len(self.requests)), ('late', 1))

    async def test_late_result_cannot_overwrite_newer_edit_or_visibility(self):
        for hide in (False, True):
            current = self.repo.calendars(self.account)[0]
            entered, release = self.delayed()
            pending = asyncio.create_task(self.service.sync(current))
            await asyncio.wait_for(entered.wait(), 3)
            if hide:
                latest = self.repo.set_preferences(current, visible=False, sync_enabled=True)
            else:
                latest = self.repo.commit_sync(current, [event_input(dict(EVENT, summary='최신'), 'owner')],
                                               full=True, next_token='latest', query_version=1)
            release.set()
            self.assertIsNone(await pending)
            self.assertEqual(self.repo.calendars(self.account), [latest])
            if not hide:
                self.assertEqual(self.repo.events(latest)[0].summary, '최신')
        self.assertEqual(await self.service.refresh(), ())
        self.assertEqual(len(self.requests), 2)

    async def test_lock_during_response_and_database_switch(self):
        other = await asyncio.to_thread(self.open, 'other')
        other_repo = GoogleAuthService(other, CLIENT, transport=self.transport).repo
        target = self.select(other_repo)
        self.assertEqual(target.id, self.calendar.id)
        self.assertIsNone(await self.service.sync(target))
        entered, _ = self.delayed(ignore_cancel=True)
        self.service.start()
        await asyncio.wait_for(entered.wait(), 3)
        await asyncio.to_thread(self.db.lock)
        await self.wait_idle()
        self.assertTrue(self.service._closed)
        self.assertEqual(other_repo.calendars(target.account), [target])
        self.assertEqual(other_repo.events(target), [])
        reopened = await asyncio.to_thread(self.open, create=False)
        self.assertIsNone(GoogleAuthService(reopened, CLIENT).repo.sync_targets()[0].sync_token)

    async def test_shutdown_during_download_and_manual_refresh_after_stop(self):
        entered, _ = self.delayed()
        self.service.start()
        await asyncio.wait_for(entered.wait(), 3)
        await asyncio.wait_for(google_sync.shutdown_google_sync(), 2)
        self.assertFalse(self.service._tasks)
        self.assertEqual(await self.service.refresh(), ())
        self.assertEqual(self.repo.calendars(self.account), [self.calendar])

    async def test_cancel_during_commit_rolls_back_and_cleans_stage(self):
        entered, release = threading.Event(), threading.Event()
        original = GoogleSyncBatch.check
        paths = []

        def blocked(batch, calendar):
            if not paths:
                paths.append(batch._stage.path)
                original(batch, calendar)
            else:
                entered.set()
                release.wait(3)
                original(batch, calendar)

        self.responses.extend([page([EVENT], nextPageToken='p'), page([dict(EVENT, id='2')], nextSyncToken='n')])
        with patch.object(GoogleSyncBatch, 'check', blocked):
            self.service.start()
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                self.service.stop()
                await asyncio.sleep(0)
            finally:
                release.set()
            await self.service.close()
        self.assertFalse(paths[0].exists())
        self.assertEqual(self.repo.calendars(self.account), [self.calendar])
        self.assertFalse(self.repo.events(self.calendar))

    async def test_accounts_isolated_even_on_failure_and_same_remote_id(self):
        other = self.select(self.repo, 'second')
        third = self.repo.save_calendar(self.account, calendar_input(dict(CALENDAR, id='other')))
        self.repo.set_preferences(third, visible=True, sync_enabled=False)

        async def separate(request):
            if request.headers['authorization'] == 'Bearer first':
                return error(400)
            return page([dict(EVENT, summary='계정 2')], nextSyncToken='token2')

        self.handler = separate
        first, second = await self.service.refresh()
        self.assertEqual((first.error_code, self.changes(first)), ('invalid', {}))
        self.assertEqual((second.account, second.sync_token), (other.account, 'token2'))
        self.assertEqual(self.repo.events(second)[0].summary, '계정 2')
        self.assertEqual(len(self.requests), 2)

    async def test_disconnect_cancels_only_that_account(self):
        other = self.select(self.repo, 'second')
        entered, release = self.delayed()
        pending = asyncio.create_task(self.service.refresh())
        await asyncio.wait_for(entered.wait(), 3)
        await self.auth.disconnect(self.account)
        release.set()
        results = await asyncio.wait_for(pending, 3)
        self.assertEqual([c.account for c in results], [other.account])
        self.assertEqual(self.repo.accounts(), [other.account])

    async def test_auth_connection_failure_read_only_and_online_recovery(self):
        current = self.saved()
        before = self.changes(current)
        self.auth_error = httpx.ConnectError('private')
        failed = await self.service.sync(current)
        self.assertEqual((failed.error_code, self.changes(failed)), ('network', before))
        api = GoogleApiClient(self.auth, self.account, transport=self.transport)
        for call in (api.create_event(failed, WRITE), api.update_event(failed, EVENT['id'], WRITE, etag='"abc"'),
                     api.delete_event(failed, EVENT['id'], etag='"abc"')):
            with self.assertRaises(GoogleApiError) as caught:
                await call
            self.assertEqual(caught.exception.code, 'network')
        self.assertFalse(self.requests)
        self.auth_error = None
        self.responses.append(page([], nextSyncToken='back'))
        self.service.start()
        self.service.wake()
        self.service.wake()
        await self.wait_idle()
        result = self.repo.calendars(self.account)[0]
        self.assertEqual((result.sync_token, result.error_code, self.changes(result)), ('back', None, before))
        self.assertEqual(len(self.requests), 1)

    async def test_restore_holds_sync_until_plan_closed(self):
        backup = await asyncio.to_thread(independent_backup.create, self.db, self.root / 'copy.mnbak', PASSWORD)
        plan = await asyncio.to_thread(backup_files.prepare_restore, self.db, backup, PASSWORD)
        try:
            self.assertEqual(await self.service.refresh(), ())
            self.assertFalse(self.requests)
        finally:
            plan.close()
        self.responses.append(page([], nextSyncToken='after'))
        self.assertEqual((await self.service.refresh())[0].sync_token, 'after')

    async def test_three_minutes_and_sleep_resume_across_windows(self):
        self.assertEqual(google_sync.REFRESH_SECONDS, 180)
        peer = self.engine(self.db)
        self.responses.extend([page([], nextSyncToken=f't{i}') for i in range(3)])
        with patch.object(google_sync, 'time') as clock, patch.object(google_sync, '_TICK', 0.02):
            clock.time.return_value = 100
            clock.monotonic.return_value = 100
            self.service.start()
            peer.start()
            await self.wait_idle()
            clock.monotonic.return_value = 279
            await asyncio.sleep(0.06)
            self.assertEqual(len(self.requests), 1)
            clock.monotonic.return_value = 280
            async with asyncio.timeout(3):
                while len(self.requests) < 2 or self.service._tasks or peer._tasks:
                    await asyncio.sleep(0.01)
            # 절전 동안 단조 시계가 정지한 경우를 모의한다.
            clock.time.return_value = 500
            async with asyncio.timeout(3):
                while len(self.requests) < 3 or self.service._tasks or peer._tasks:
                    await asyncio.sleep(0.01)
            await asyncio.sleep(0.04)
            await self.service.close()
            await peer.close()
        self.assertEqual([r.url.params.get('syncToken') for r in self.requests], [None, 't0', 't1'])

    async def test_retry_after_survives_wake_and_manual_refresh(self):
        self.responses.extend([error(429, **{'Retry-After': '240'}), page([], nextSyncToken='later')])
        with patch.object(google_sync, 'time') as clock:
            clock.monotonic.return_value = 100
            failed = await self.service.sync(self.calendar)
            self.assertEqual(failed.error_code, 'limit')
            clock.monotonic.return_value = 300
            self.service.wake()
            self.assertIsNone(await self.service.sync(failed))
            self.assertEqual(await self.service.refresh(), ())
            self.assertEqual(len(self.requests), 1)
            clock.monotonic.return_value = 341
            self.assertEqual((await self.service.sync(failed)).sync_token, 'later')

    async def test_network_retry_jitter_and_recovery_without_online_signal(self):
        async def network(request):
            raise httpx.ConnectError('private-error')

        self.handler = network
        first = self.saved()
        before = self.changes(first)
        with patch.object(google_sync, 'time') as clock, patch.object(google_sync.random, 'uniform', return_value=2):
            clock.monotonic.return_value = 100
            with patch.object(asyncio, 'sleep') as sleep, patch.object(google_sync.random, 'random', return_value=0.25):
                failed = await self.service.sync(first)
            self.assertEqual([c.args[0] for c in sleep.await_args_list], [1.25, 2.25, 4.25])
            self.assertEqual((failed.error_code, failed.sync_token, self.changes(failed)), ('network', 'old', before))
            self.handler = None
            self.responses.append(page([], nextSyncToken='recovered'))
            clock.monotonic.return_value = 116
            self.assertEqual(await self.service._scan(automatic=True), [])
            clock.monotonic.return_value = 117
            jobs = await self.service._scan(automatic=True)
            result, = await asyncio.gather(*jobs)
            self.assertEqual((result.error_code, result.sync_token), (None, 'recovered'))

    async def test_permission_change_refetches_metadata_and_rebuilds_once(self):
        first = self.saved()
        self.responses.extend([ok(items=[], accessRole='reader', timeZone='Asia/Seoul', nextSyncToken='ignore'),
                               ok(**dict(CALENDAR, accessRole='reader')),
                               ok(items=[EVENT], accessRole='reader', timeZone='Asia/Seoul', nextSyncToken='reader')])
        result = await self.service.sync(first)
        self.assertEqual((result.access_role, result.sync_token), ('reader', 'reader'))
        self.assertFalse(self.repo.events(result)[0].can_edit)
        self.assertNotIn('syncToken', self.requests[-1].url.params)

    async def test_access_denied_then_failed_calendar_lookup_hides_data(self):
        first = self.saved()
        self.responses.extend([error(403), error(400), page([], nextSyncToken='restored')])
        failed = await self.service.sync(first)
        self.assertEqual((failed.error_code, failed.sync_token), ('permission', None))
        self.assertFalse(self.repo.events(failed))
        restored = await self.service.sync(failed)
        self.assertEqual(restored.sync_token, 'restored')
        self.assertNotIn('syncToken', self.requests[-1].url.params)

    async def test_access_denied_hides_old_details_until_full_success(self):
        first = self.saved()
        event, = self.repo.events(first)
        self.responses.extend([error(404), error(404), error(400), page([], nextSyncToken='new')])
        failed = await self.service.sync(first)
        self.assertEqual(failed.error_code, 'permission')
        self.assertFalse(self.repo.events(failed))
        with self.assertRaises(google_sync.DatabaseError):
            self.repo.event(failed, event.id)
        failed = await self.service.sync(failed)
        self.assertFalse(self.repo.events(failed))
        restored = await self.service.sync(failed)
        self.assertEqual((restored.sync_token, restored.error_code), ('new', None))
        self.assertNotIn('syncToken', self.requests[-1].url.params)

    async def test_large_stream_encrypted_staging_and_cleanup(self):
        # 합계 32 MB를 넘겨도 페이지를 만들 때마다 이전 페이지의 모델은 해제한다.
        paths = set()
        inspect = GoogleSyncBatch.append

        def append(batch, items):
            inspect(batch, items)
            if batch._stage:
                self.assertFalse(batch._first)
                if not paths:
                    paths.add(batch._stage.path)
                    data = batch._stage.path.read_bytes()
                    self.assertNotIn(b'SQLite format', data)
                    self.assertNotIn(b'private-title', data)

        async def stream(index):
            items = [dict(EVENT, id=f'e{index}-{n}', description='x' * 8192) for n in range(250)]
            token = dict(nextSyncToken='large') if index == 16 else dict(nextPageToken=str(index + 1))
            yield json.dumps(dict(items=items, accessRole='owner', timeZone='Asia/Seoul', **token)).encode()

        async def large(request):
            index = int(request.url.params.get('pageToken', 0))
            return httpx.Response(200, content=stream(index))

        self.handler = large
        with patch.object(GoogleSyncBatch, 'append', append):
            result = await self.service.sync(self.calendar)
        self.assertEqual((result.sync_token, len(self.requests)), ('large', 17))
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths.pop().exists())
        with self.db.session() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM google_api_events').fetchone()[0], 4250)

    async def test_no_configuration_or_selection_never_calls_google(self):
        with patch.dict('os.environ', {'MAEUMNARAE_GOOGLE_CLIENT_ID': ''}):
            self.assertIsNone(google_sync.start_google_sync(self.db))
        self.repo.set_preferences(self.calendar, visible=False, sync_enabled=True)
        self.assertEqual(await self.service.refresh(), ())
        self.assertFalse(self.requests)

    async def test_disconnect_during_access_refresh_does_not_wait_for_network(self):
        entered = asyncio.Event()

        async def blocked(request):
            entered.set()
            await asyncio.Event().wait()

        service = google_sync.GoogleSyncService(self.db, CLIENT, transport=httpx.MockTransport(blocked))
        self.addAsyncCleanup(service.close)
        service.start()
        await asyncio.wait_for(entered.wait(), 3)
        await asyncio.wait_for(self.auth.disconnect(self.account), 2)
        self.assertFalse(self.repo.accounts())
        self.assertFalse(self.requests)

    async def test_one_calendar_failure_does_not_block_same_account(self):
        second = self.repo.save_calendar(self.account, calendar_input(dict(CALENDAR, id='second')))

        async def separate(request):
            if '/second/events' in request.url.path:
                return page([EVENT], nextSyncToken='second')
            return error(400)

        self.handler = separate
        first, other = await self.service.refresh()
        self.assertEqual((first.error_code, other.id, other.sync_token), ('invalid', second.id, 'second'))
        self.assertEqual(len(self.repo.events(other)), 1)

    async def test_new_generation_ignores_old_response_and_restarts(self):
        entered, release = self.delayed(ignore_cancel=True)
        self.service.start()
        await asyncio.wait_for(entered.wait(), 3)
        with self.db.session_guard():
            self.db._invalidate_sessions(keep_current=True)
        self.handler = None
        self.responses.append(page([], nextSyncToken='fresh'))
        release.set()
        self.service.wake()
        async with asyncio.timeout(3):
            while len(self.requests) < 2 or self.service._tasks:
                await asyncio.sleep(0.01)
        current, = self.service.repo.sync_targets()
        self.assertEqual(current.sync_token, 'fresh')
        self.assertFalse(self.service.repo.events(current))
        self.assertNotIn('syncToken', self.requests[-1].url.params)
