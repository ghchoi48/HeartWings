"""배포 전 통합 검사. 임시 SQLCipher DB, 가상 계정과 합성 일정만 쓴다."""
import asyncio
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch

import httpx
from pydantic import SecretBytes

from maeumnarae.core import live_database as live
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.core.google_api_models import GoogleEventWrite
from maeumnarae.core.models import CalendarEventInput, CalendarInput
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.repositories.calendar.google_calendar_repo import GoogleCalendarRepository
from maeumnarae.services.calendar import _google_oauth, google_calendar, google_sync
from maeumnarae.services.calendar.calendar_window import CalendarWindow, month_periods
from maeumnarae.services.calendar.google_api_events import calendar_input
from maeumnarae.services.data_management import automatic_backup
from maeumnarae.views.calendar import google_api_editor
from tests.test_case_management import DatabaseTest, PASSWORD, seed, snapshot
from tests.test_google_api import CALENDAR, EVENT, ok, page
from tests.test_google_api_storage import LOCAL
from tests.test_google_auth import CLIENT, SCOPES, response

DAY = date(2026, 3, 1)
MONTH = DAY, date(2026, 3, 31)
ICS = (b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:ics-only\r\nSUMMARY:ics-only\r\n'
       b'DTSTART;VALUE=DATE:20260301\r\nDTEND;VALUE=DATE:20260302\r\nRRULE:FREQ=WEEKLY;COUNT=4\r\n'
       b'EXDATE;VALUE=DATE:20260308\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n')


class PackagingTests(TestCase):
    def test_source_and_frozen_inputs_reject_private_files(self):
        release = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'packaging/release_sources.py'))
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for name in release['TOP_FILES']:
                (root / name).write_text('example')
            assets = root / 'resources/licenses'
            assets.mkdir(parents=True)
            (assets / 'manifest.json').write_text('{}')
            for name in ('.env', 'local.db', 'local.db-wal', 'app.log'):
                (assets / name).write_text('private')
            self.assertEqual(len(release['resource_data'](root)), 1)
            self.assertEqual(len(release['collect_inputs'](root)), len(release['TOP_FILES']) + 1)
            for name, content in [('client_secret_test.JSON', '{}'), ('credentials.json', '{}'),
                                  ('token.pickle', 'example'), ('renamed.txt', json.dumps({'refresh_token': 'fake'})),
                                  ('example.json', json.dumps({'installed': {'client_secret': 'fake'}})),
                                  ('sample.py', '123456-' + 'example.apps.googleusercontent.com')]:
                path = assets / name
                path.write_text(content)
                for method in ('resource_data', 'collect_inputs'):
                    with self.subTest(method=method, name=name), self.assertRaises(RuntimeError) as error:
                        release[method](root)
                    self.assertNotIn(content, str(error.exception))
                path.unlink()


class ReleaseTests(DatabaseTest, IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = await asyncio.to_thread(self.open)
        self.local = CalendarRepository(self.db)
        self.calls = []
        self.responses = []
        self.service = google_sync.GoogleSyncService(self.db, CLIENT, transport=httpx.MockTransport(self.send))
        self.addAsyncCleanup(self.service.close)
        self.repo = self.service.repo
        self.window = CalendarWindow(self.local, self.service)
        self.addCleanup(self.window.stop)
        self.enterContext(patch('maeumnarae.services.calendar.calendar_window.run.io_bound', asyncio.to_thread))

    async def send(self, request):
        self.calls.append(request)
        if request.url.host == 'oauth2.googleapis.com':
            return response()
        reply = self.responses.pop(0)
        return reply(request) if callable(reply) else reply

    def select(self, subject='first'):
        account = self.repo.save_account(subject, subject, SCOPES, SecretBytes(b'synthetic'))
        return self.repo.save_calendar(account, calendar_input(CALENDAR))

    async def test_sync_registration_after_login_form_is_removed(self):
        from nicegui import Client, ui
        from maeumnarae.application import _start_calendar_sync

        client = Client(ui.page('/test-login'))
        try:
            with client, ui.column() as root, ui.card() as login:
                root.clear()
                self.assertTrue(login.is_deleted)
                with patch.dict(os.environ, MAEUMNARAE_GOOGLE_CLIENT_ID=CLIENT), \
                        patch.object(client, 'run_javascript') as javascript:
                    service = _start_calendar_sync(root, self.db)
                self.assertIsNotNone(service)
                self.addAsyncCleanup(service.close)
                javascript.assert_called_once()
                self.assertTrue(any(e.type == 'google_network_online'
                                    for e in client.layout._event_listeners.values()))
        finally:
            client.delete()
        self.assertTrue(service._closed)

    async def test_runtime_setting_shutdown_and_no_duplicate_daily_backup(self):
        db = await asyncio.to_thread(live.open_live_database, PASSWORD, self.root / 'backup' / 'test.db',
                                     create=True, recovery_material=live.issue_recovery_material(PASSWORD))
        self.addCleanup(db.lock)
        # 환경 변수 외 파일은 읽지 않는다. 연결이 없는 DB의 시작·종료에는 통신이 필요 없다.
        (db.path.parent / 'credentials.json').write_text('{}')
        with patch.dict(os.environ, MAEUMNARAE_GOOGLE_CLIENT_ID=''):
            self.assertIsNone(google_sync.start_google_sync(db))
        with patch.dict(os.environ, MAEUMNARAE_GOOGLE_CLIENT_ID=CLIENT):
            service = google_sync.start_google_sync(db)
        self.addAsyncCleanup(service.close)
        self.assertEqual(await service.refresh(), ())
        await google_sync.shutdown_google_sync()
        self.assertTrue(service._runner.done())
        with self.assertRaises(DatabaseError):
            await service.auth.accounts()
        service = google_sync.GoogleSyncService(db, CLIENT, transport=httpx.MockTransport(self.send))
        self.addAsyncCleanup(service.close)
        account = service.repo.save_account('sample', '학교', SCOPES, SecretBytes(b'synthetic'))
        cal = service.repo.save_calendar(account, calendar_input(CALENDAR))
        self.responses.extend([page([EVENT], nextSyncToken='one'), page([], nextSyncToken='two')])
        now = datetime(2026, 3, 1, 10, tzinfo=KST)
        first = await service.sync(cal)
        created = await asyncio.to_thread(automatic_backup.run_automatic_backup, db, now=now)
        self.assertEqual(created['status'], 'created')
        current = await service.sync(first)
        self.assertEqual(current.sync_token, 'two')
        later = await asyncio.to_thread(automatic_backup.run_automatic_backup, db, now=now + timedelta(minutes=3))
        self.assertEqual(later['status'], 'not_due')

    async def test_local_calendar_and_recurring_ics_last_good_offline(self):
        with patch.dict(os.environ, MAEUMNARAE_GOOGLE_CLIENT_ID=''):
            self.assertIsNone(google_sync.start_google_sync(self.db))
        item = self.local.create(CalendarInput(name='교내 일정'))
        self.local.update(item.id, CalendarInput(name='교내 일정 수정'))
        self.assertIn('교내 일정 수정', [c.name for c in self.local.list()])
        self.local.save_event(CalendarEventInput(calendar_id=item.id, title='local-only',
                                                 starts_at=datetime(2026, 3, 1, 10, tzinfo=KST)))
        feeds = GoogleCalendarRepository(self.db)
        url = 'https://calendar.google.com/calendar/ical/demo/private-example/basic.ics'
        with patch.object(google_calendar, 'get_bytes', side_effect=[ICS, OSError('private-example')]) as get:
            key = feeds.save(CalendarInput(name='주소 구독'), url, google_calendar.download(url),
                             datetime.now(KST).isoformat())
            loaded = await self.window.load(MONTH)
            _, (_, local, _, remote, _), message = await self.window.refresh(MONTH, loaded, force=True)
            self.assertEqual([e.starts_at.day for e in remote], [1, 15, 22])
            self.assertEqual([e.title for e in local], ['local-only'])
            self.assertIn('마지막 정상', message)
            self.assertNotIn('private-example', message)
            self.assertEqual(get.call_count, 2)
            self.assertFalse(get.call_args.kwargs['follow_redirects'])
        self.local.delete(item.id)
        self.assertFalse(self.window.read(MONTH)[1])
        self.assertEqual(feeds.get(key)['ics'], ICS)
        feeds.delete(key)
        self.assertFalse(feeds.list())
        self.assertFalse(await self.service.refresh())
        self.assertFalse(self.calls)

    async def test_login_select_remote_and_local_round_trip_with_case_data(self):
        seed(self.db)
        self.local.create(CalendarInput(name='local-only'))
        original = snapshot(self.db, LOCAL + ('counseling_cases', 'counseling', 'students'))
        self.responses.extend([ok(sub='synthetic'), ok(items=[CALENDAR]), page([], nextSyncToken='one')])
        with patch.object(_google_oauth, 'authorize', AsyncMock(return_value={'code': 'synthetic'})):
            account = await self.service.auth.connect('학교')
        self.assertEqual(await self.service.refresh(), ())
        choice, = await self.service.calendar_choices(account)
        cal = await self.service.sync(self.repo.save_calendar(account, choice))
        remote = {}

        def create(request):
            remote.update(json.loads(request.content), etag='"created"')
            return ok(**remote)

        self.responses.extend([ok(**CALENDAR), create])
        editor = await self.service.edit(cal)
        saved = await editor.save(GoogleEventWrite(summary='업무', start=DAY, end=DAY + timedelta(days=1)))
        self.assertEqual(set(remote), {'summary', 'start', 'end', 'id', 'etag'})
        remote.update(summary='웹 변경', etag='"web"')
        self.responses.append(page([remote], nextSyncToken='two'))
        updated = await self.service.sync(saved.calendar)
        _, (_, entries, _, _, _) = await self.window.load(MONTH)
        entry, = [e for e in entries if e.source == 'google_api']
        self.assertEqual(entry.title, '웹 변경')
        self.assertNotIn(entry.title, repr(entry))
        self.responses.extend([ok(**CALENDAR), ok(**remote), ok(**dict(remote, summary='앱 변경', etag='"app"'))])
        editor = await self.service.edit(updated, entry.occurrence.event)
        changed = await editor.save(GoogleEventWrite(summary='앱 변경'))
        self.assertEqual(json.loads(self.calls[-1].content), {'summary': '앱 변경'})
        self.assertEqual(self.calls[-1].headers['If-Match'], '"web"')
        self.responses.extend([ok(**CALENDAR), ok(**dict(remote, summary='앱 변경', etag='"app"')), httpx.Response(204)])
        editor = await self.service.edit(changed.calendar, changed.event)
        deleted = await editor.delete(confirmed=True)
        self.assertFalse(self.repo.events(deleted.calendar))
        await self.service.auth.disconnect(account)
        writes = [r.method for r in self.calls if r.url.host == 'www.googleapis.com' and r.method != 'GET']
        self.assertEqual(writes, ['POST', 'PATCH', 'DELETE'])
        for request in self.calls:
            for marker in ('가상학생', 'local-only', '비밀표식', '접수원문', '동명', '최초작성자'):
                self.assertNotIn(marker, str(request.url) + request.content.decode())
        self.assertEqual(original, snapshot(self.db, tuple(original)))
        self.assertFalse(self.responses)

    async def test_empty_delta_reuses_screen_without_accepting_stale_commits(self):
        self.responses.extend([page([EVENT], nextSyncToken='first'), page([], nextSyncToken='second')])
        first = await self.service.sync(self.select())
        loaded = await self.window.load(MONTH)
        previous = self.db.shared_write_revision
        current = await self.service.sync(first)
        self.assertGreater(self.db.shared_write_revision, previous)
        self.assertEqual(current.sync_token, 'second')
        self.assertEqual(self.service.last_success(first), current.last_success_at)
        self.assertIs((await self.window.load(MONTH))[1], loaded[1])
        with self.assertRaises(DatabaseError):
            self.repo.commit_sync(first, [], full=False, next_token='late', query_version=1)
        item, = loaded[1][1]
        with patch.object(google_api_editor, 'edit_form', AsyncMock(return_value=None)) as form:
            await google_api_editor.open_google_event(self.service, first, DAY, AsyncMock(), entry=item)
            self.assertEqual(form.await_args.args[1], current)
        paused = self.repo.set_preferences(first, visible=True, sync_enabled=False)
        self.assertEqual(paused.sync_token, 'second')
        self.assertIsNone(self.window.get(MONTH))
        self.assertTrue((await self.window.load(MONTH))[1][1][0].read_only)
        self.db.lock()
        self.assertIsNone(self.window.get(MONTH))
        self.assertIsNone(await self.window.load(MONTH))
        self.assertFalse(CalendarWindow(CalendarRepository(self.open('other'))).read(MONTH)[1])

    async def test_large_pages_navigation_and_duplicate_requests(self):
        first = self.select()
        second = self.select('second')
        third = self.repo.save_calendar(second.account, calendar_input(dict(CALENDAR, id='repeat')))
        for calendar, count in ((first, 1000), (second, 10000), (third, 200)):
            def batch(request):
                offset = int(request.url.params.get('pageToken', 0))
                stop = min(count, offset + 250)
                extra = {'recurrence': ['RRULE:FREQ=DAILY']} if calendar == third else {}
                items = [dict(EVENT, id=f'event-{i}', summary=f'{calendar.id}-{i}', **extra)
                         for i in range(offset, stop)]
                return page(items, **({'nextPageToken': str(stop)} if stop < count else {'nextSyncToken': 'next'}))

            pages = (count + 249) // 250
            self.responses.extend([batch] * pages)
            results = await asyncio.gather(*(self.service.sync(calendar) for _ in range(10)))
            self.assertEqual(len(set(results)), 1)
            self.assertEqual(results[0].sync_status, 'ready')
            self.assertFalse(self.responses)
        loaded = await self.window.load(MONTH)
        entries = loaded[1][1]
        self.assertEqual(len(entries), 1000 + 10000 + 6200)
        self.assertTrue(all(e.title.startswith(f'{e.calendar_id}-') for e in entries))
        self.assertEqual(len([r for r in self.calls if r.url.path.endswith('/events')]), 45)
        before = len(self.calls)
        self.window.periods = month_periods(DAY)
        for _ in range(4):
            for period in self.window.periods:
                self.assertIsNotNone(await self.window.load(period))
        self.assertLessEqual(len(self.window.snapshots), 10)
        self.assertEqual(len(self.calls), before)
        self.responses.extend([page([], nextSyncToken='same') for _ in range(3)])
        with patch.object(self.repo, 'events', side_effect=AssertionError):
            self.assertEqual(len(await self.service.refresh()), 3)
            self.assertIs((await self.window.load(MONTH))[1], loaded[1])
        self.assertEqual(len(self.calls) - before, 3)
        self.window.stop()
        self.assertFalse(self.window.snapshots)
        self.assertFalse(self.window.pending)
