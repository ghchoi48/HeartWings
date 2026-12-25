"""STEP 9. 기존 개인상담과 사용자 일정, 추수 예약, 알림, 복원 회귀 검사."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from maeumnarae.core import database as schema, live_database as live
from maeumnarae.core.case_models import CaseStateInput, FollowupInput
from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.core.models import CalendarEventInput, CalendarInput
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.repositories.calendar.google_calendar_repo import GoogleCalendarRepository
from maeumnarae.repositories.home.home_repo import HomeRepository
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.closing_repo import ClosingRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.journals.followup_repo import FollowupRepository
from maeumnarae.repositories.reports.reporting_repo import ReportingRepository
from maeumnarae.services.calendar.calendar_reservations import save_reservation
from maeumnarae.services.calendar.fullcalendar_events import calendar_event
from maeumnarae.services.case_management.followups import Appointment, PlanDetails, quick_date
from maeumnarae.services.data_management import backup_files, independent_backup, partial_backup, partial_backup_files
from maeumnarae.services.data_management.restore_source import full_columns
from maeumnarae.views.shell.followup_reminders import FollowupReminders
from tests.test_case_management import DatabaseTest, PASSWORD, seed, snapshot
from tests.test_report_screen import immediate


START = datetime(2028, 2, 29, 23, 30, tzinfo=KST)
DAY = START.date()


class FollowupTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.other, self.case = CaseRepository(self.db).summaries(1)
        self.repo = FollowupRepository(self.db, self.case)
        self.home = HomeRepository(self.db)
        self.journals = CounselingRepository(self.db)
        self.calendar = CalendarRepository(self.db)
        self.local = next(c.id for c in self.calendar.list() if c.source == 'counseling')
        self.details = PlanDetails(plan='민감확인', reminder=True, notes='비고표식', result='결과표식')

    def save(self, original=None, *, start=START, status='scheduled', key=None, details=None):
        target = Appointment(starts_at=start, duration_minutes=45, method='전화상담', status=status)
        return self.repo.save(details or self.details, target, request_key=key or uuid4(), original=original)

    def test_week_month_year_and_invalid_dates(self):
        self.assertEqual(quick_date(DAY, '1w'), date(2028, 3, 7))
        self.assertEqual(quick_date(DAY, '2w'), date(2028, 3, 14))
        self.assertEqual(quick_date(date(2028, 1, 31), '1m'), DAY)
        self.assertEqual(quick_date(date(2026, 11, 30), '3m'), date(2027, 2, 28))
        with self.assertRaises(ValueError):
            quick_date(DAY, '4m')
        with self.assertRaises(ValueError):
            Appointment(starts_at=START.replace(tzinfo=None), duration_minutes=45)

    def test_retries_multiple_plans_rollback_and_no_case_transition(self):
        closed = self.repo.save_state(CaseStateInput(status='closed', status_changed_on=DAY, closed_on=DAY))
        before = snapshot(self.db, ('case_followups', 'counseling'))
        with patch.object(self.repo, '_write', side_effect=ConflictError('저장 실패')), self.assertRaises(ConflictError):
            self.save()
        self.assertEqual(snapshot(self.db, before), before)
        key = uuid4()
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(lambda _: self.save(key=key), range(2))
        self.assertEqual(a, b)
        moved = self.save(a, start=START + timedelta(days=7), status='postponed')
        self.assertEqual(self.save(key=key), moved)
        self.assertEqual(moved.journal.id, a.journal.id)
        with self.assertRaises(ConflictError):
            self.save(b)
        second = self.save(start=START + timedelta(days=14))
        self.assertEqual(self.repo.plans(), [moved, second])
        self.assertEqual(self.journals.count(student_id=1, case_id=1), 3)
        self.assertEqual(self.repo.state(), closed)
        self.assertEqual(ClosingRepository(self.db, self.case).summary()['sessions'], 1)
        self.assertFalse(FollowupRepository(self.db, self.other).plans())

    def test_calendar_move_complete_delete_and_manual_relink(self):
        plan = self.save()
        self.calendar.local_period(DAY, DAY)
        event, = self.calendar.events(DAY, DAY, [self.local], 'scheduled')
        self.assertEqual((event.id, event.source), (plan.journal.id, 'counseling'))
        self.assertIn('추수 상담', calendar_event(event)['title'])
        self.assertEqual(calendar_event(event, hide_names=True)['title'], '')
        stale = self.journals.get(event.id)
        start = datetime(2028, 3, 1, 0, 5, tzinfo=KST)
        self.calendar.reschedule(event, start, start + timedelta(minutes=30))
        self.assertIsNone(self.calendar.prepared_period(DAY, DAY))
        self.assertFalse(self.calendar.events(DAY, DAY, [self.local]))
        with self.assertRaises(ConflictError):
            self.save(plan)
        with self.assertRaises(ConflictError):
            self.journals.update(event.id, stale, expected=stale)
        current, = self.repo.plans()
        self.assertEqual((current.record.planned_on, current.journal.duration_minutes), (start.date(), 30))
        self.assertEqual(self.home.followup_reminders(start.date()), {plan.record.id})
        journal = self.journals.get(event.id)
        self.journals.update(event.id, journal.model_copy(update=dict(status='completed', content_markdown='기존 본문')))
        done, = self.repo.plans()
        self.assertEqual(done.status, 'completed')
        self.assertFalse(self.home.pending_followups())
        self.assertEqual(ClosingRepository(self.db, self.case).summary()['sessions'], 2)
        self.assertEqual(ReportingRepository(self.db).daily_counts(DAY, start.date(), 'completed'), {start.date(): 1})
        self.save(done, start=start, status='completed')
        self.assertEqual(self.journals.get(event.id).content_markdown, '기존 본문')
        self.journals.delete(event.id)
        unlinked, = self.repo.plans()
        self.assertEqual((unlinked.status, unlinked.record.result), ('unlinked', '결과표식'))
        self.assertFalse(self.home.pending_followups())
        self.assertFalse(self.calendar.events(start.date(), start.date(), [self.local]))
        self.save(unlinked)
        self.assertEqual(len(self.repo.plans()), 1)

    def test_link_scope_stale_selection_and_preserved_journal(self):
        other = FollowupRepository(self.db, self.other)
        for invalid in [other.available()[0], FollowupRepository(self.db, CaseRepository(self.db).summaries(2)[0]).available()[0]]:
            with self.assertRaises(ConflictError):
                self.repo.save(self.details, invalid, request_key=uuid4())
        choice, = self.repo.available()
        self.journals.update(1, self.journals.get(1).model_copy(update={'title': '원본 수정'}))
        with self.assertRaises(ConflictError):
            self.repo.save(self.details, choice, request_key=uuid4())
        choice, = self.repo.available()
        before = self.journals.get(1)
        linked = self.repo.save(self.details, choice, request_key=uuid4())
        with self.assertRaises(ConflictError):
            self.repo.save(self.details, choice, request_key=uuid4())
        self.assertEqual(linked.status, 'completed')
        self.repo.save(PlanDetails(result='메모만 수정'), Appointment(
            starts_at=before.starts_at, duration_minutes=before.duration_minutes, method=before.counseling_method,
            status='completed'), original=linked, request_key=uuid4())
        self.assertEqual(self.journals.get(1), before)
        self.assertEqual(ClosingRepository(self.db, self.case).summary()['sessions'], 1)
        self.assertFalse(self.repo.available())

    def test_replace_reservation_with_completed_journal(self):
        plan = self.save()
        choice, = self.repo.available()
        linked = self.repo.save(self.details, choice, original=plan, request_key=uuid4())
        self.assertEqual(linked.record.id, plan.record.id)
        self.assertEqual(self.journals.get(plan.journal.id).status, 'cancelled')
        self.assertFalse(self.home.pending_followups())
        self.assertEqual(ClosingRepository(self.db, self.case).summary()['sessions'], 1)

    def test_read_only_google_and_local_privacy(self):
        google = GoogleCalendarRepository(self.db)
        google.save(CalendarInput(name='구독'), 'https://calendar.google.com/calendar/ical/demo/private-test/basic.ics',
                    '구독사본', '2026-01-01')
        before = google.list()
        with patch('maeumnarae.services.calendar.google_calendar.get_bytes') as fetch:
            plan = self.save()
            self.save(plan, status='postponed')
            self.calendar.local_period(DAY, DAY)
            fetch.assert_not_called()
        self.assertEqual(google.list(), before)
        self.assertFalse(self.calendar.events(DAY, DAY, [-3]))
        self.assertFalse(snapshot(self.db, ['calendar_events'])['calendar_events'])
        item = self.journals.get(plan.journal.id)
        self.assertEqual((item.title, item.follow_up, item.content_markdown), ('추수 상담', '', ''))
        for field in ('민감확인', '결과표식', '비고표식'):
            self.assertNotIn(field, str(self.home.pending_followups()))
            self.assertNotIn(field, str(self.calendar.events(DAY, DAY, [self.local])))

    def test_due_dates_reminders_once_and_lock(self):
        async def check():
            monitor = FollowupReminders(self.home, lambda: True)
            with patch('nicegui.ui.notify') as notify, patch('nicegui.run.io_bound', immediate), \
                    patch('maeumnarae.views.shell.followup_reminders.today_kst', return_value=DAY):
                self.save(start=START - timedelta(days=1), status='postponed')
                self.save(start=START + timedelta(minutes=30))
                self.save(details=PlanDetails(reminder=False))
                cancelled = self.save()
                self.save(cancelled, status='cancelled')
                self.save(status='completed')
                await monitor.check()
                notify.assert_not_called()
                due = self.save(start=START.replace(hour=0, minute=0))
                self.assertEqual(self.home.followup_reminders(DAY), {due.record.id})
                await monitor.check()
                await monitor.check()
                self.save(due)
                await monitor.check()
                self.assertEqual(notify.call_count, 1)
                self.assertEqual(notify.call_args.args, ('오늘 확인할 일정이 있습니다. 캘린더를 확인하세요.',))
                self.save()
                self.db.lock()
                await monitor.check()
                self.assertEqual(notify.call_count, 1)
        asyncio.run(check())

    def test_existing_custom_calendar_and_regular_reservations(self):
        personal = self.calendar.create(CalendarInput(name='개인 일정'))
        self.calendar.save_event(CalendarEventInput(calendar_id=personal.id, starts_at=START, title='자료 정리',
                                                    duration_minutes=20, content='내용'))
        normal = save_reservation(self.db, kind='individual', owner_id=1, case_id=self.case.id,
                                  title='일반 예약', starts_at=START, duration_minutes=20, content='<자료>')
        custom, = self.calendar.events(DAY, DAY, [personal.id])
        regular, = self.calendar.events(DAY, DAY, [self.local])
        self.assertEqual((regular.id, regular.display_name), (normal.id, '가상학생가'))
        self.assertEqual(normal.content_markdown, '&lt;자료&gt;')
        self.assertEqual(self.calendar.events(DAY, DAY, [personal.id, self.local], 'scheduled'), [regular])
        self.assertFalse(self.home.pending_followups())
        for item in (regular, custom):
            self.calendar.reschedule(item, START - timedelta(hours=1), START)
            with self.assertRaises(DatabaseError):
                self.calendar.reschedule(item, START - timedelta(hours=1), START)
        self.assertEqual(self.calendar.custom_event(personal.id, custom.id).content, '내용')
        self.assertEqual(self.journals.get(normal.id).duration_minutes, 60)
        self.assertEqual([j.id for j in self.home.scheduled_journals(now=START)], [normal.id])
        self.calendar.set_visible(personal.id, False)
        self.assertIsNone(self.calendar.custom_event(personal.id, custom.id))
        self.calendar.delete(personal.id)
        self.assertEqual(len(self.calendar.events(DAY, DAY, [self.local])), 1)

    def test_managed_backup_and_replay(self):
        key = uuid4()
        plan = self.save(status='postponed', key=key)
        for kind in ('full', 'counseling_school'):
            source = independent_backup.create(self.db, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
            target = live.open_live_database(PASSWORD, self.root / kind / 'test.db', create=True,
                                             recovery_material=live.issue_recovery_material(PASSWORD))
            self.addCleanup(target.lock)
            restore = backup_files.prepare_restore(target, source, PASSWORD, expected_kind=kind)
            try:
                backup_files.apply_restore(target, restore, current_password=PASSWORD)
                repo = FollowupRepository(self.open(kind, create=False), self.case)
                self.assertEqual(repo.plans(), [plan])
                original_request = Appointment(starts_at=START, duration_minutes=45, method='전화상담', status='postponed')
                self.assertEqual(repo.save(self.details, original_request, request_key=key), plan)
                self.assertEqual(repo.plans(), [plan])
            finally:
                restore.close()

    def test_v15_upgrade_and_old_backups_keep_unlinked_plans(self):
        ddl = tuple(sql for sql in schema.SCHEMA if sql not in (*schema.FOLLOWUP_SCHEMA, *schema.REPORT_SCHEMA, *schema.TEMPLATE_SCHEMA, *schema.DIAGRAM_SCHEMA))
        with patch.multiple(schema, SCHEMA=ddl, SCHEMA_VERSION=15), patch.object(live, 'SCHEMA_VERSION', 15), \
                patch.multiple(partial_backup, SCHEMA_VERSION=15, COLUMNS=full_columns(15)), \
                patch.object(partial_backup_files, 'SCHEMA_VERSION', 15):
            old = self.open('old', legacy=True)
            seed(old)
            case = CaseRepository(old).summaries(1)[-1]
            CaseDataRepository(old, case).save_followup(FollowupInput(plan='이전 계획', planned_on=DAY))
            partial = backup_files.create_local_backup(old, kind='counseling_school')
            legacy = self.root / 'legacy.db'
            legacy.write_bytes(partial_backup.create_partial_backup(old, 'counseling_school'))
            old.lock()

        def check(db):
            self.integrity(db)
            plan, = FollowupRepository(db, case).plans()
            self.assertEqual((plan.record.plan, plan.record.planned_on, plan.status), ('이전 계획', DAY, 'unlinked'))
            self.assertFalse(plan.record.reminder)
            self.assertFalse(HomeRepository(db).pending_followups())
        for source in (old.path, partial, legacy):
            restore = backup_files.prepare_restore(self.db, source, PASSWORD,
                                                   expected_kind='full' if source == old.path else 'counseling_school')
            try:
                check(restore.candidate)
            finally:
                restore.close()
        check(self.open('old', create=False, legacy=True))
