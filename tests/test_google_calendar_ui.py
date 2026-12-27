"""화면과 홈의 공유 경로. 임시 SQLCipher DB, 합성 자료와 모의 응답만 쓴다."""

import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import httpx
from nicegui import Client, ui
from pydantic import SecretBytes

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.core.google_api_models import GoogleEventWrite
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.services.calendar.calendar_dates import events_by_date
from maeumnarae.services.calendar.calendar_window import CalendarWindow
from maeumnarae.services.calendar.fullcalendar_events import calendar_event, event_key
from maeumnarae.services.calendar.google_api_events import calendar_input, event_input
from maeumnarae.services.calendar.google_display import GoogleDisplay, writable
from maeumnarae.services.calendar.google_sync import GoogleSyncService
from maeumnarae.views.calendar import calendar_event_editor, google_accounts, google_api_editor
from maeumnarae.views.calendar.calendar_view import CalendarView
from maeumnarae.widgets.calendar import CalendarWidget
from tests.test_case_management import DatabaseTest, snapshot
from tests.test_google_api import CALENDAR, EVENT, ok, page
from tests.test_google_api_storage import LOCAL, local_data
from tests.test_google_auth import CLIENT, SCOPES, response

DAY = date(2026, 3, 1)
PERIOD = DAY, DAY + timedelta(days=30)


class GoogleUiTests(DatabaseTest, IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.repo = CalendarRepository(self.db)
        self.requests = []
        self.responses = []

    async def asyncSetUp(self):
        self.service = GoogleSyncService(self.db, CLIENT, transport=httpx.MockTransport(self.send))
        self.addAsyncCleanup(self.service.close)
        self.google = self.service.repo
        self.window = CalendarWindow(self.repo, self.service)
        self.addCleanup(self.window.stop)

    async def send(self, request):
        self.requests.append(request)
        if request.url.host == 'oauth2.googleapis.com':
            return response()
        return self.responses.pop(0)

    def add(self, name='a', role='owner', event=EVENT):
        account = self.google.save_account(name, name * 40, SCOPES, SecretBytes(b'test'))
        item = self.google.save_calendar(account, calendar_input(dict(CALENDAR, accessRole=role)))
        return self.google.commit_sync(item, [event_input(event, role)], full=True, next_token='secret', query_version=1)

    def read(self):
        _, entries, _, _, display = self.window.read(PERIOD)
        return display, [e for e in entries if e.source == 'google_api']

    async def test_google_connect_button_is_opt_in(self):
        for options in ({}, {'show_google_connect': True}):
            with self.subTest(options=options):
                client = Client(ui.page('/'))
                self.addCleanup(client.delete)
                with client, patch.object(ui, 'timer'):
                    CalendarView(self.repo, None, window=self.window, **options).build()
                labels = [e.text for e in client.elements.values() if isinstance(e, ui.button)]
                self.assertEqual(labels.count('구글 계정 연결'), 1 if options else 0)
                self.assertIn('오프라인 캘린더 추가', labels)
                self.assertIn('주소로 구독하기 · 읽기 전용', labels)
        self.assertFalse(self.requests)

    async def test_choose_multiple_calendars(self):
        original = self.add()
        account = original.account
        display, _ = self.read()
        choices = [calendar_input(dict(CALENDAR, summary='갱신됨'))]
        choices.extend(calendar_input(dict(CALENDAR, id=name)) for name in ('one', 'two', 'skip'))
        buttons = []
        button = ui.button

        def capture(text, *, on_click):
            element = button(text, on_click=on_click)
            buttons.append((element, on_click))
            return element

        async def waiting(_, operation):
            return await operation

        client = Client(ui.page('/'))
        self.addCleanup(client.delete)

        async def choose():
            with client:
                await google_accounts.choose_calendar(self.service, account, display)

        with patch.object(ui, 'button', capture), patch.object(google_accounts, 'waiting', waiting), \
                patch.object(self.service, 'calendar_choices', AsyncMock(return_value=choices)), \
                patch.object(google_accounts.run, 'io_bound', asyncio.to_thread):
            task = asyncio.create_task(choose())
            await asyncio.sleep(0)
            if task.done():
                await task
            checks = [e for e in client.elements.values() if isinstance(e, ui.checkbox)]
            self.assertEqual(len(checks), 4)
            self.assertEqual(len(buttons), 2)
            submit, click = buttons[-1]
            self.assertFalse(submit.enabled)
            checks[3].value = True
            self.assertTrue(submit.enabled)
            checks[3].value = False
            self.assertFalse(submit.enabled)
            checks[1].value = checks[2].value = True
            self.assertEqual(submit.text, '2개 추가')
            checks[0].value = True
            self.assertEqual(submit.text, '2개 추가 · 1개 정보 갱신')
            click()
            await asyncio.wait_for(task, 2)
        saved = {c.remote_id: c.name for c in self.google.calendars(account)}
        self.assertEqual(saved, {original.remote_id: '갱신됨', 'one': '동명', 'two': '동명'})

    async def test_calendar_batch_rolls_back_on_invalid_item(self):
        original = self.add()
        with self.assertRaises(ValueError):
            self.google.save_calendars(original.account, [calendar_input(dict(CALENDAR, id='new')), original])
        self.assertEqual(list(self.google.calendars(original.account)), [original])

    async def test_offline_and_unconnected(self):
        before = snapshot(self.db, LOCAL)
        self.assertEqual(self.read(), (GoogleDisplay(), []))
        await self.service.request_refresh()
        self.assertFalse(self.requests)
        self.assertEqual(CalendarWindow(self.repo).read(PERIOD), self.window.read(PERIOD))
        self.assertEqual(snapshot(self.db, LOCAL), before)
        with self.assertRaises(DatabaseError):
            CalendarWindow(CalendarRepository(self.open('other')), self.service)

    async def test_same_id_and_name_subscription_preserved(self):
        local_data(self.db)
        with self.db.session(write=True) as con:
            con.execute("UPDATE google_calendar_subscriptions SET visible=0,url=?", (
                'https://calendar.google.com/calendar/ical/shared%2Bid%40example.invalid/private-example/basic.ics',))
        a, b = self.add(), self.add('b', 'reader')
        self.assertEqual(b.id, 2)
        self.repo.set_visible(2, False)
        before = snapshot(self.db, LOCAL)
        display, items = self.read()
        self.assertEqual(display.subscriptions, {CALENDAR['id']})
        self.assertEqual(display.accounts, (a.account, b.account))
        self.assertEqual([e.read_only for e in items], [False, True])
        self.assertEqual([writable(c) for c in display.calendars], [True, False])
        self.assertFalse(any(e.source == 'custom' for e in self.window.read((date(2026, 4, 1),) * 2)[1]))
        self.google.set_preferences(b, visible=False, sync_enabled=True)
        self.assertEqual([e.calendar_id for e in self.read()[1]], [a.id])
        await self.service.auth.disconnect(a.account)
        self.assertFalse(self.read()[1])
        self.assertEqual(before, snapshot(self.db, LOCAL))
        self.assertFalse(self.requests)

    async def test_name_alone_is_not_duplicate(self):
        local_data(self.db)
        self.add()
        self.assertFalse(self.read()[0].subscriptions)
        self.assertFalse(self.requests)

    async def test_grid_and_widget_period_keys_and_private_fields(self):
        self.add(event=dict(EVENT, recurrence=['RRULE:FREQ=WEEKLY'], description='private-body'))
        display, items = self.read()
        self.assertEqual(len(items), 5)
        self.assertEqual(len({event_key(e) for e in items}), 5)
        self.assertFalse(set(map(event_key, items)) & set(map(event_key, self.read()[1])))
        payload = calendar_event(items[0])
        self.assertFalse(payload['editable'])
        self.assertEqual((payload['start'], payload['end']), ('2026-03-01', '2026-03-03'))
        for marker in ('private-body', 'secret', EVENT['etag'], EVENT['id'], CALENDAR['id']):
            self.assertNotIn(marker, str(payload))
        agenda = events_by_date(items, [DAY, DAY + timedelta(days=2)])
        self.assertEqual(agenda[DAY], [items[0]])
        self.assertFalse(agenda[DAY + timedelta(days=2)])
        self.assertFalse(self.requests)

    async def test_pause_color_network_permission_and_reconnect(self):
        cal = self.add()
        with self.assertRaises(ValueError):
            self.google.set_preferences(cal, visible=True, sync_enabled=True, color='red;display:none')
        paused = self.google.set_preferences(cal, visible=True, sync_enabled=False, color='#ff1122')
        display, (item,) = self.read()
        self.assertTrue(item.read_only)
        self.assertEqual(item.color, '#ff1122')
        self.assertIn('중지', display.status())
        active = self.google.set_preferences(paused, visible=True, sync_enabled=True)
        failed = self.google.record_error(active, 'network')
        display, (item,) = self.read()
        self.assertIn('인터넷', display.status())
        with patch.object(google_api_editor, 'details', AsyncMock()) as detail, patch.object(self.service, 'edit') as edit:
            await calendar_event_editor.open_event_editor(self.repo, [], DAY, AsyncMock(), item, service=self.service)
            detail.assert_awaited_once()
            edit.assert_not_called()
        self.google.record_error(failed, 'permission')
        self.assertFalse(self.read()[1])
        self.google.require_reconnect(active.account)
        self.assertIn('다시 연결', self.read()[0].status())
        self.assertFalse(self.requests)

    async def test_shared_load_and_manual_refresh(self):
        self.add()
        with patch('maeumnarae.services.calendar.calendar_window.run.io_bound', asyncio.to_thread):
            first, second = await asyncio.gather(self.window.load(PERIOD), self.window.load(PERIOD))
            self.assertIs(first[1], second[1])
            await self.window.refresh(PERIOD, first)
            self.assertFalse(self.requests)
            self.responses.append(page([dict(EVENT, summary='새 제목')], nextSyncToken='next'))
            await asyncio.gather(self.service.request_refresh(), self.service.request_refresh())
            async with asyncio.timeout(5):
                while self.service.syncing:
                    await asyncio.sleep(0.01)
            self.assertEqual(len([r for r in self.requests if r.url.path.endswith('/events')]), 1)
            self.assertEqual((await self.window.load(PERIOD))[1][1][0].title, '새 제목')

    async def test_same_editor_from_home_and_grid_no_local_lookup(self):
        self.add()
        display, (entry,) = self.read()
        view = CalendarView(self.repo, None, window=self.window)
        widget = CalendarWidget(SimpleNamespace(calendar_window=self.window, on_calendar=None, on_open=None,
                                                on_open_linked=None, is_active=None))
        widget.body = SimpleNamespace(is_deleted=False)
        widget.events = {widget.selected: [entry]}
        widget.google = view.google = display
        with patch.object(calendar_event_editor, 'open_google_event', AsyncMock()) as google, \
                patch.object(self.repo, 'save_event') as local, patch.object(calendar_event_editor, 'reservation_options') as cases:
            await view.open_event(entry)
            await widget.open_event(entry)
            self.assertEqual(google.await_count, 2)
            for call in google.await_args_list:
                self.assertIs(call.kwargs['entry'], entry)
                self.assertIs(call.args[0], self.service)
            local.assert_not_called()
            cases.assert_not_called()

    async def test_conflict_review_requires_another_submission(self):
        self.add()
        _, (item,) = self.read()
        latest = dict(EVENT, etag='"latest"', summary='다른 수정')
        self.responses.extend([ok(**CALENDAR), ok(**latest), ok(**latest)])
        draft = GoogleEventWrite(summary='내 수정')
        calls = []

        async def form(editor, calendar, original, initial, scope, *, review):
            calls.append((original.summary, initial.summary, review))
            if not review:
                return await editor.save(draft), draft

        with patch.object(google_api_editor, 'edit_form', form), \
                patch.object(google_api_editor, 'compare_changes', AsyncMock(return_value='review')), \
                patch.object(google_api_editor.ui, 'notify', side_effect=AssertionError):
            await google_api_editor.open_google_event(self.service, item.occurrence.calendar, DAY, AsyncMock(), entry=item)
        self.assertEqual(calls[-1], ('다른 수정', '내 수정', True))
        self.assertFalse(any(r.method != 'GET' and r.url.host != 'oauth2.googleapis.com' for r in self.requests))

    def test_draft_only_allowed_fields_and_dates(self):
        def field(value):
            return SimpleNamespace(value=value)
        times = SimpleNamespace(day=field(str(DAY)), end_day=field(str(DAY)), all_day=field(True),
                                start=field('09:00'), end=field('10:00'), student=field('private'))
        draft = google_api_editor.draft_values('연수', '학교', '안내', times, 'WEEKLY')
        self.assertEqual(draft.model_dump(exclude_none=True), dict(summary='연수', location='학교', description='안내',
                         start=DAY, end=DAY + timedelta(days=1), recurrence=('RRULE:FREQ=WEEKLY',)))
        times.all_day.value = False
        timed = google_api_editor.draft_values('연수', '', '', times)
        self.assertEqual(timed.start, datetime(2026, 3, 1, 9, tzinfo=KST))
        self.assertEqual(timed.start_zone, 'Asia/Seoul')
        times.end.value = '08:00'
        with self.assertRaises(ValueError):
            google_api_editor.draft_values('연수', '', '', times)
