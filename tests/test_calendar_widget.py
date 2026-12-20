import asyncio
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from nicegui import Client, ui
from nicegui.testing.user_interaction import UserInteraction

from maeumnarae.core.database import Database
from maeumnarae.core.dates import KST
from maeumnarae.core.models import (
    CalendarEventInput, CalendarInput, EducationEventInput, GroupCounselingInput,
    SpecialEducationInput, StudentInput, TeacherInput,
)
from maeumnarae.repositories.calendar.google_calendar_repo import GoogleCalendarRepository
from maeumnarae.repositories.calendar.school_calendar_repo import SchoolCalendarRepository
from maeumnarae.repositories.journals.education_event_repo import EducationEventRepository
from maeumnarae.repositories.journals.group_counseling_repo import GroupCounselingRepository
from maeumnarae.repositories.journals.special_education_repo import SpecialEducationRepository
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.repositories.students.teacher_repo import TeacherRepository
from maeumnarae.services.calendar import calendar_window
from maeumnarae.services.calendar.calendar_reservations import save_reservation
from maeumnarae.services.calendar.fullcalendar_events import CalendarEventSummary
from maeumnarae.services.calendar.school_calendar import NEIS_CALENDAR_ID, events_from_rows
from maeumnarae.services.school.neis import NeisError
from maeumnarae.views.calendar.calendar_view import CalendarView
from maeumnarae.views.shell import app_layout
from maeumnarae.widgets import calendar


async def immediate(function, *args, **kwargs):
    return function(*args, **kwargs)


class CalendarWidgetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.db = Database('test', Path(folder) / 'widget.db')
        self.db.initialize()
        self.addCleanup(self.db.lock)
        self.client = Client(ui.page('/test-calendar-widget'))
        self.addCleanup(self.client.delete)
        self.enterContext(self.client.content)
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.enterContext(patch.object(ui, 'notify'))
        self.download = self.enterContext(patch('maeumnarae.services.calendar.google_calendar.download'))
        self.fetch = self.enterContext(patch('maeumnarae.services.calendar.school_calendar.fetch_school_schedule'))
        self.editor = self.enterContext(patch.object(calendar, 'open_event_editor'))
        self.google = self.enterContext(patch.object(calendar, 'show_google_event'))
        self.school = self.enterContext(patch.object(calendar, 'show_school_event'))
        self.start = datetime(2025, 1, 5, 9, tzinfo=KST)
        self.day = self.start.date()
        self.widget = calendar.CalendarWidget(SimpleNamespace(
            home=SimpleNamespace(database=self.db), on_calendar=None, is_active=lambda: True,
            on_open=AsyncMock(), on_open_linked=AsyncMock()))
        self.widget.anchor = self.widget.selected = self.day
        self.widget.build()
        self.repo = self.widget.repository
        self.detail = self.enterContext(patch.object(self.widget.window, 'event_detail',
                                                     wraps=self.widget.window.event_detail))

    def add_custom(self):
        custom = self.repo.create(CalendarInput(name='개인 일정'))
        self.repo.save_event(CalendarEventInput(calendar_id=custom.id, title='예약', starts_at=self.start,
                             duration_minutes=1440, location='private-room', content='private-note'))
        with self.db.session(write=True) as connection:
            connection.execute("UPDATE calendar_events SET author='private-author'")

    def add_linked(self):
        checked = self.start.isoformat()
        ics = (b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:test\r\nDTSTART:20250105T010000Z\r\n'
               b'SUMMARY:Cached\r\nDESCRIPTION:private-google\r\nLOCATION:private-place\r\n'
               b'END:VEVENT\r\nEND:VCALENDAR\r\n')
        GoogleCalendarRepository(self.db).save(CalendarInput(name='연동'),
            'https://calendar.google.com/calendar/ical/test/private-aa/basic.ics', ics, checked)
        self.download.return_value = ics.replace(b'Cached', b'Updated')
        settings = SchoolSettingsRepository(self.db)
        school = settings.save(settings.get())
        self.repo.set_visible(NEIS_CALENDAR_ID, True)
        row = {'AA_YMD': '20250105', 'EVENT_NM': '행사', 'EVENT_CNTNT': 'private-neis'}
        SchoolCalendarRepository(self.db).store(school, self.day, self.day, events_from_rows([row]), checked)
        self.fetch.return_value = [dict(row, EVENT_NM='새 행사')]

    def entries(self):
        return {entry.source: entry for entry in self.widget.events[self.day]}

    def check_summaries(self):
        self.assertNotIn('private-', repr(self.widget.events))
        for entries in self.widget.events.values():
            for entry in entries:
                self.assertIsInstance(entry, CalendarEventSummary)
                for field in ('content', 'location', 'author'):
                    self.assertFalse(hasattr(entry, field))
        self.assertNotIn('private-', repr(self.widget._agenda_snapshot))
        payload = json.dumps([e._to_dict() for e in self.client.elements.values()], ensure_ascii=False)
        self.assertNotIn('private-', payload)
        self.assertEqual(self.widget.month.props['events'], [])
        self.assertIn(str(self.day), self.widget.month.props['markers'])
        self.detail.assert_not_called()
        return payload

    async def test_cached_and_refreshed_agenda_only_reads_details_on_click(self):
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        self.add_custom()
        self.add_linked()
        render = self.widget.render
        payloads = []

        def capture():
            render()
            payloads.append(self.check_summaries())

        with (
            patch.object(self.widget, 'render', capture),
            patch.object(self.repo, 'events', wraps=self.repo.events) as local,
            patch.object(calendar_window, 'load_google_events', wraps=calendar_window.load_google_events) as google,
            patch.object(calendar_window, 'load_school_events', wraps=calendar_window.load_school_events) as school,
        ):
            await self.widget.force_reload()
            self.assertFalse(local.call_args.kwargs['include_details'])
            for loader in (google, school):
                # The feed commits a new revision. Its verification read must stay offline.
                self.assertEqual([c.kwargs['cache_only'] for c in loader.call_args_list], [True, False, True])
                self.assertTrue(all(c.kwargs['summary_only'] for c in loader.call_args_list))
        self.assertIn('Cached', payloads[0])
        self.assertIn('Updated', payloads[1])
        self.assertIn('새 행사', payloads[1])
        await self.widget.choose(self.day + timedelta(days=1))
        self.assertIn('예약', self.check_summaries())
        await self.widget.choose(self.day)
        self.check_summaries()
        for source, title in [('custom', '예약'), ('google_ics', 'Updated'), ('neis', '새 행사')]:
            button = next(e for e in self.widget._agenda_region.descendants() if isinstance(e, ui.button)
                          and any(isinstance(label, ui.label) and title in label.text for label in e.descendants()))
            UserInteraction(SimpleNamespace(client=self.client), {button}, title).click()
            await asyncio.sleep(0)
            self.detail.assert_called_once_with(self.entries()[source])
            self.detail.reset_mock()
        custom = self.editor.await_args.args[-1]
        self.assertEqual((custom.content, custom.location, custom.author),
                         ('private-note', 'private-room', 'private-author'))
        self.assertEqual(self.google.call_args.args[0].content, 'private-google')
        self.assertEqual(self.school.call_args.args[0].content, 'private-neis')
        self.download.assert_called_once()
        self.fetch.assert_called_once()

    def build_layout(self, client):
        with (client.content, patch.object(ui, 'timer'), patch.object(app_layout, 'AutoLock'),
              patch.object(app_layout, 'AutomaticBackupMonitor'), patch.object(app_layout, 'TranscriptView')):
            repo = SimpleNamespace(database=self.db)
            layout = app_layout.AppLayout(repo, repo, repo)
            layout.clear_transcripts = lambda: None
            layout.build(ui.column(), ui.column(), ui.column())
            home = layout.home_view
            home.state = dict(instances={'A': 'calendar', 'B': 'calendar'}, revision=1,
                              layouts={'24': [dict(id=name, x=i * 8, y=0, w=8, h=13)
                                              for i, name in enumerate(('A', 'B'))]})
            home.render()
            for card in home.cards.values():
                card.mount()
                card.view.selected = card.view.anchor = self.day
                self.assertIs(card.view.window, layout.calendar_window)
                self.assertIs(card.view.repository, layout.calendar_repository)
            return layout

    async def test_layout_clients_are_isolated_and_removal_does_not_cancel_other_views(self):
        self.add_linked()
        other = Client(ui.page('/test-second-calendar'))
        self.addCleanup(other.delete)
        first, second = self.build_layout(self.client), self.build_layout(other)
        window = first.calendar_window
        self.assertIsNot(window, second.calendar_window)
        a, b = first.home_view.cards.values()
        b.view.selected += timedelta(days=1)
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed(function, *args, **kwargs):
            if function == window.linked_summaries:
                started.set()
                await release.wait()
            return function(*args, **kwargs)

        with (patch('nicegui.run.io_bound', delayed), patch.object(window, 'prepare'),
              patch.object(window, 'read', wraps=window.read) as read,
              patch.object(window, 'linked_summaries', wraps=window.linked_summaries) as linked):
            a.task = asyncio.create_task(a.view.reload())
            await asyncio.wait_for(started.wait(), 5)
            with self.client.content, patch.object(ui, 'timer'):
                await first.navigate('calendar')
            full = first.calendar_view
            self.assertIs(full.window, window)
            full.anchor = full.selected = self.day
            full.visible_range = calendar_window.month_periods(self.day)[0]
            waiting = asyncio.create_task(full.reload())
            await asyncio.sleep(0)
            self.assertTrue(full.refreshing)
            self.assertIsNone(second.calendar_window.get(full.visible_range))
            await second.calendar_window.load(full.visible_range)
            self.assertIsNot(second.calendar_window.get(full.visible_range), window.get(full.visible_range))
            second.calendar_window.stop()
            first.home_view.cards.pop('A').delete()
            with self.assertRaises(asyncio.CancelledError):
                await a.task
            release.set()
            await waiting
            self.assertEqual(sum(not c.kwargs.get('cache_only') for c in linked.call_args_list), 1)
            self.assertEqual(read.call_count, 2)
            self.assertIn('Updated', [e.title for e in full.entries.values()])
            self.assertNotIn('Updated', [e.title for e in a.view.events[self.day]])
            self.assertEqual(b.view.selected, self.day + timedelta(days=1))
            self.assertFalse(window.pending)
        self.download.assert_called_once()
        self.fetch.assert_called_once()

    async def test_same_force_refresh_shares_requests_and_reports_warnings_per_view(self):
        self.add_linked()
        self.fetch.side_effect = NeisError('모의 오류')
        window = self.widget.window
        self.widget.context.calendar_window = window
        with self.client.content, patch.object(ui, 'timer'):
            other = calendar.CalendarWidget(self.widget.context)
            other.anchor = other.selected = self.day + timedelta(days=1)
            other.build()
            full = CalendarView(self.repo, AsyncMock(), window=window)
            full.anchor = full.selected = self.day
            full.build()
        with (patch.object(window, 'prepare'), patch.object(window, 'read', wraps=window.read) as read,
              patch.object(calendar_window, 'load_google_events', wraps=calendar_window.load_google_events) as google,
              patch.object(calendar_window, 'load_school_events', wraps=calendar_window.load_school_events) as school):
            await asyncio.gather(self.widget.force_reload(), other.force_reload(), full.force_reload())
            self.assertEqual(read.call_count, 2)
            for loader in (google, school):
                self.assertEqual([c.args[4] for c in loader.call_args_list if not c.kwargs['cache_only']], [True])
        self.download.assert_called_once()
        self.fetch.assert_called_once()
        self.assertEqual(ui.notify.call_count, 3)
        self.assertTrue(all('모의 오류' in c.args[0] for c in ui.notify.call_args_list))
        self.assertEqual((self.widget.selected, other.selected, full.selected),
                         (self.day, self.day + timedelta(days=1), self.day))
        self.assertFalse(self.widget.loading or other.loading or full.refreshing)

    async def test_card_acknowledges_own_cache_writes_but_reacts_to_later_edits(self):
        self.add_linked()
        layout = self.build_layout(self.client)
        card = layout.home_view.cards['A']
        card.visible = True
        initial = self.db.topic_versions(card.topic_names), None
        await card.refresh('reload', initial)
        self.assertNotEqual(initial, card.versions)
        with patch('nicegui.background_tasks.create', asyncio.create_task):
            card.update()
            self.assertIsNone(card.task)
            self.fetch.assert_called_once()
            self.repo.set_visible(NEIS_CALENDAR_ID, False)
            card.update()
            await card.task
        self.assertFalse(any(e.source == 'neis' for e in card.view.events[self.day]))
        self.fetch.assert_called_once()

    async def test_prefetch_range_and_force_are_independent(self):
        window = self.widget.window
        periods = calendar_window.month_periods(self.day)
        with (patch.object(calendar_window.background_tasks, 'create', asyncio.create_task),
              patch.object(window, 'read', wraps=window.read) as read):
            window.prepare(self.day)
            await asyncio.gather(window.task, self.widget.reload())
            self.assertEqual(read.call_count, len(periods))
            await self.widget.shift(8)
            self.assertEqual(window.periods, periods)
            self.assertTrue(all(window.get(period) for period in periods))
            read.reset_mock()
            period = calendar_window.month_periods(self.widget.anchor)[0]
            self.add_custom()
            self.assertIsNone(window.get(period))
            await asyncio.gather(window.load(period), window.load(period, force=True))
            self.assertCountEqual([c.kwargs['force'] for c in read.call_args_list], [False, True])

    async def test_late_refresh_cannot_restore_hidden_or_deleted_events_or_publish_after_lock(self):
        self.add_custom()
        self.add_linked()
        window = self.widget.window
        period = calendar_window.month_periods(self.day)[0]
        linked = window.linked_summaries

        def hide_and_delete(calendars, *args, **kwargs):
            if kwargs.get('cache_only'):
                return linked(calendars, *args, **kwargs)
            old = self.entries()
            self.repo.set_visible(NEIS_CALENDAR_ID, False)
            GoogleCalendarRepository(self.db).delete(-old['google_ics'].calendar_id - 2)
            self.repo.delete(old['custom'].calendar_id)
            return [old['google_ics'], old['neis']], '폐기할 메시지'

        with patch.object(window, 'linked_summaries', hide_and_delete):
            await self.widget.reload()
        self.assertFalse(self.widget.events)
        self.assertFalse(window.get(period)[1] or window.get(period)[3])
        ui.notify.assert_not_called()

        def lock_during_refresh(*args, **kwargs):
            self.db.lock()
            return [], '폐기할 메시지'

        with patch.object(window, 'linked_summaries', lock_during_refresh):
            await self.widget.reload()
        self.assertTrue(self.db.is_locked)
        self.assertIsNone(window.get(period))
        ui.notify.assert_not_called()

    async def test_hidden_and_deleted_entries_cannot_open(self):
        self.add_custom()
        self.add_linked()
        await self.widget.reload()
        for entry in self.entries().values():
            self.repo.set_visible(entry.calendar_id, False)
            await self.widget.open_event(entry)
        self.google.assert_not_called()
        self.school.assert_not_called()
        self.editor.assert_not_awaited()
        self.add_custom()
        await self.widget.reload()
        entry = self.entries()['custom']
        with self.db.session(write=True, topic='calendar') as connection:
            connection.execute('DELETE FROM calendar_events WHERE id=?', (entry.id,))
        await self.widget.open_event(entry)
        self.editor.assert_not_awaited()

    async def test_latest_content_and_visibility_at_click_time(self):
        self.add_custom()
        await self.widget.reload()
        entry = self.entries()['custom']
        with self.db.session(write=True, topic='calendar') as connection:
            connection.execute("UPDATE calendar_events SET content='private-updated' WHERE id=?", (entry.id,))
        await self.widget.open_event(entry)
        self.assertEqual(self.editor.await_args.args[-1].content, 'private-updated')
        self.editor.reset_mock()

        def hide_after_read(summary):
            result = self.detail(summary)
            self.repo.set_visible(summary.calendar_id, False)
            return result

        with patch.object(self.widget.window, 'event_detail', hide_after_read):
            await self.widget.open_event(entry)
        self.editor.assert_not_awaited()
        self.assertNotIn(entry, self.widget.events.get(self.day, ()))

    async def test_discard_result_after_navigation_or_lock(self):
        self.add_custom()
        await self.widget.reload()
        entry = self.entries()['custom']
        def read_then_lock(summary):
            result = self.detail(summary)
            self.db.lock()
            return result

        async def read_then_navigate(function, *args):
            result = function(*args)
            await self.widget.choose(self.day + timedelta(days=1))
            return result

        with patch('nicegui.run.io_bound', read_then_navigate):
            await self.widget.open_event(entry)
        await self.widget.choose(self.day)
        with patch.object(self.widget.window, 'event_detail', read_then_lock):
            await self.widget.open_event(entry)
        await self.widget.open_event(entry)
        self.assertEqual(self.detail.call_count, 2)
        self.editor.assert_not_awaited()

    async def test_journals_keep_their_original_open_callbacks(self):
        student = StudentRepository(self.db).create(StudentInput(name='학생', grade=1, classroom='1'))
        teacher = TeacherRepository(self.db).save(TeacherInput(name='교사'))
        group = GroupCounselingRepository(self.db).save(GroupCounselingInput(name='집단'))
        case = SpecialEducationRepository(self.db).save(SpecialEducationInput(
            student_id=student.id, title='교육', law='학교폭력예방법'))
        for kind, owner, case_id in [('individual', student.id, None), ('group', group.id, None),
                                     ('consultation', teacher.id, None), ('special_education', student.id, case.id)]:
            save_reservation(self.db, kind=kind, owner_id=owner, case_id=case_id, starts_at=self.start,
                             title='private-title', duration_minutes=50, content='private-record')
        EducationEventRepository(self.db).save(EducationEventInput(
            event_date=self.day, title='교내 교육', content='private-education', location='private-hall'))
        await self.widget.reload()
        self.check_summaries()
        entries = self.entries()
        self.assertEqual(entries['group'].owner_id, group.id)
        self.assertEqual(entries['consultation'].owner_id, teacher.id)
        individual = entries['counseling']
        await self.widget.open_event(individual)
        self.widget.on_open.assert_awaited_once_with(individual.id)
        for source in ('group', 'consultation', 'special_education', 'education_event'):
            await self.widget.open_event(entries[source])
            self.widget.on_open_linked.assert_awaited_with(entries[source])
        self.repo.set_visible(individual.calendar_id, False)
        await self.widget.open_event(individual)
        self.widget.on_open.assert_awaited_once()
        self.detail.assert_not_called()
