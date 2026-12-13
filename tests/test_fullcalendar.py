import asyncio
import json
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.core.models import (
    CalendarEvent, CalendarEventInput, CalendarInput, GroupCounselingInput, SpecialEducationInput,
    StudentInput, TeacherInput,
)
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.repositories.calendar.google_calendar_repo import GoogleCalendarRepository
from maeumnarae.repositories.calendar.school_calendar_repo import SchoolCalendarRepository
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.repositories.journals.group_counseling_repo import GroupCounselingRepository
from maeumnarae.repositories.journals.special_education_repo import SpecialEducationRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.repositories.students.teacher_repo import TeacherRepository
from maeumnarae.services.calendar.calendar_reservations import save_reservation
from maeumnarae.services.calendar.calendar_window import CalendarWindow, month_periods
from maeumnarae.services.calendar.school_calendar import events_from_rows, NEIS_CALENDAR_ID
from maeumnarae.services.calendar.fullcalendar_events import calendar_event, calendar_moment, inclusive_days
from maeumnarae.services.reports.reporting import KST


class CalendarIntegrationTests(unittest.TestCase):
    def test_cached_summaries_and_on_demand_details(self):
        with TemporaryDirectory() as folder:
            db = Database('test', Path(folder) / 'calendar.db')
            db.initialize()
            repo = CalendarRepository(db)
            window = CalendarWindow(repo)
            start = datetime(2027, 1, 5, 9, tzinfo=KST)
            day = start.date()
            custom = repo.create(CalendarInput(name='개인 일정'))
            repo.save_event(CalendarEventInput(calendar_id=custom.id, title='예약', starts_at=start,
                                               location='상담실', content='상세 본문'))
            google = GoogleCalendarRepository(db)
            ics = (b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:test\r\nDTSTART:20270105T010000Z\r\n'
                   b'SUMMARY:Google\r\nDESCRIPTION:private\r\nLOCATION:room\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n')
            google.save(CalendarInput(name='연동'), 'https://calendar.google.com/calendar/ical/test/private-aa/basic.ics',
                        ics, start.isoformat())
            settings = SchoolSettingsRepository(db)
            school = settings.save(settings.get())
            repo.set_visible(NEIS_CALENDAR_ID, True)
            school_events = events_from_rows([{'AA_YMD': '20270105', 'EVENT_NM': '행사', 'EVENT_CNTNT': '설명'}])
            SchoolCalendarRepository(db).store(school, day, day, school_events, start.isoformat())
            _, local, _, remote = window.read((day, day))
            expected = {'custom': '상세 본문', 'google_ics': 'private', 'neis': '설명'}
            self.assertEqual({e.source for e in local + remote}, set(expected))
            for summary in local + remote:
                for field in ('content', 'location', 'author'):
                    self.assertFalse(hasattr(summary, field))
                detail = window.event_detail(summary)
                self.assertEqual(detail.content, expected[summary.source])
                self.assertEqual(calendar_event(summary), calendar_event(detail))
                repo.set_visible(summary.calendar_id, False)
                self.assertIsNone(window.event_detail(summary))

    def test_rolling_month_cache(self):
        async def navigate(repo):
            window = CalendarWindow(repo)
            december = date(2026, 12, 31)
            january = date(2027, 1, 1)
            with patch('maeumnarae.services.calendar.calendar_window.background_tasks.create', asyncio.create_task), \
                 patch('maeumnarae.services.calendar.calendar_window.run.io_bound', asyncio.to_thread), \
                 patch.object(window, 'read', wraps=window.read) as read:
                window.prepare(december)
                await window.task
                self.assertEqual(read.call_count, 7)
                self.assertTrue(all(window.get(p) for p in month_periods(december)))
                window.prepare(january)
                await window.task
                self.assertEqual(read.call_count, 8)
                self.assertEqual(set(window.snapshots), set(month_periods(january)))
                period = month_periods(january)[0]
                custom = repo.create(CalendarInput(name='개인 일정'))
                repo.save_event(CalendarEventInput(calendar_id=custom.id, title='새 일정',
                               starts_at=datetime(2027, 1, 1, 9, tzinfo=KST)))
                self.assertIsNone(window.get(period))
                window.prepare(january)
                await window.task
                self.assertEqual([e.title for e in window.get(period)[1]], ['새 일정'])
                window.stop()
                self.assertIsNone(window.get(period))

        with TemporaryDirectory() as folder:
            db = Database('test', Path(folder) / 'calendar.db')
            db.initialize()
            asyncio.run(navigate(CalendarRepository(db)))

    def test_display_range_privacy_and_keys(self):
        start = datetime(2026, 11, 29, 15, tzinfo=timezone.utc)
        entry = CalendarEvent(id=1, calendar_id=1, source='counseling', status='scheduled',
                              title='private', display_name='private', content='private', starts_at=start,
                              duration_minutes=1440, calendar_name='상담 일정', color='#00aaaa')
        event = calendar_event(entry, hide_names=True)
        self.assertNotIn('private', json.dumps(event))
        self.assertTrue(event['editable'])
        self.assertEqual(calendar_moment(event['start'], False), start)
        self.assertEqual(event['end'], '2026-12-01T00:00:00+09:00')
        for days in (1, 3):
            other = entry.model_copy(update=dict(source='custom', all_day=True, duration_minutes=days * 1440))
            payload = calendar_event(other)
            self.assertNotEqual(payload['id'], event['id'])
            self.assertEqual(inclusive_days(payload['start'], payload['end']),
                             (date(2026, 11, 30), date(2026, 11, 30) + timedelta(days=days - 1)))

    def test_reschedule_original_rows_and_reject_stale_edits(self):
        with TemporaryDirectory() as folder:
            db = Database('test', Path(folder) / 'calendar.db')
            db.initialize()
            repo = CalendarRepository(db)
            student = StudentRepository(db).create(StudentInput(name='학생', grade=1, classroom='1'))
            teacher = TeacherRepository(db).save(TeacherInput(name='교사'))
            group = GroupCounselingRepository(db).save(GroupCounselingInput(name='집단'))
            case = SpecialEducationRepository(db).save(SpecialEducationInput(
                student_id=student.id, title='교육', law='학교폭력예방법'))
            start = datetime(2026, 11, 30, 10, tzinfo=KST)
            for kind, owner, case_id in [('individual', student.id, None), ('group', group.id, None),
                                         ('consultation', teacher.id, None), ('special_education', student.id, case.id)]:
                save_reservation(db, kind=kind, owner_id=owner, case_id=case_id,
                                 starts_at=start, title=kind, duration_minutes=50, content='기록')
            custom = repo.create(CalendarInput(name='개인 일정'))
            repo.save_event(CalendarEventInput(calendar_id=custom.id, starts_at=start, title='내 일정'))
            ids = [c.id for c in repo.list()]
            entries = repo.events(start.date(), start.date(), ids)
            self.assertEqual(len(entries), 5)
            moved = start + timedelta(hours=2)
            for entry in entries:
                with self.subTest(source=entry.source):
                    repo.reschedule(entry, moved, moved + timedelta(minutes=35))
                    with self.assertRaises(DatabaseError):
                        repo.reschedule(entry, start, moved)
            refreshed = repo.events(start.date(), start.date(), ids)
            self.assertEqual(len(refreshed), 5)
            self.assertTrue(all(e.starts_at == moved and e.duration_minutes == 35 for e in refreshed))
            counseling = next(e for e in refreshed if e.source == 'counseling')
            with self.assertRaises(DatabaseError):
                repo.reschedule(counseling, start, start + timedelta(days=2))
            with db.session(write=True, topic='journal') as connection:
                connection.execute("UPDATE counseling SET status='completed' WHERE id=?", (counseling.id,))
            with self.assertRaises(DatabaseError):
                repo.reschedule(counseling, start, moved)
            with db.session() as connection:
                record = connection.execute('SELECT content_markdown, status FROM counseling WHERE id=?',
                                            (counseling.id,)).fetchone()
                self.assertEqual(tuple(record), ('기록', 'completed'))
