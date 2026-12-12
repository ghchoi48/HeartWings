import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

from nicegui import Client, ui
from nicegui.testing.user_interaction import UserInteraction

from maeumnarae.core.database import DatabaseError
from maeumnarae.views.journals.consultation_view import ConsultationView
from maeumnarae.views.journals.counseling_view import CounselingView
from maeumnarae.views.journals.group_counseling_view import GroupCounselingView
from maeumnarae.views.journals.journal_pagination import PAGE_SIZE, load_page
from maeumnarae.views.journals.psychological_test_view import PsychologicalTestView
from maeumnarae.views.journals.special_education_view import SpecialEducationView


class PaginationTest(TestCase):
    def test_boundaries(self):
        size = PAGE_SIZE
        for total, requested, expected, pages in [
            (0, size, 0, 1), (1, -size, 0, 1), (size, size, 0, 1),
            (size + 1, size, size, 2), (2 * size, 3 * size, size, 2),
            (2 * size + 1, 3 * size, 2 * size, 3),
        ]:
            with self.subTest(total=total):
                records = Mock(return_value=[])
                self.assertEqual(load_page(records, lambda: total, requested), ([], expected, pages))
                records.assert_called_once_with(limit=size, offset=expected)


async def immediate(func, *args, **kwargs):
    return func(*args, **kwargs)


class JournalListTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Client(ui.page('/test-journal-list'))
        self.addCleanup(self.client.delete)
        self.enterContext(patch('nicegui.ui.timer'))
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        now = datetime.now(timezone.utc)
        self.entry = SimpleNamespace(
            id=7, starts_at=now, status='completed', category='상담', duration_minutes=30,
            counseling_area='학업', consultation_area='진로', title='일지', test_date=now.date(),
            test_time=None, target='학생',
        )

    def make_view(self, kind):
        repo = Mock()
        view = kind(repo, repo) if kind is CounselingView else kind(repo)
        if isinstance(view, CounselingView):
            view.counseling = repo
            view.selected_case = SimpleNamespace(id=9, title='교육')
        elif kind is ConsultationView:
            view.consultations = repo
        else:
            view.repository = repo
        with self.client.content:
            view.build()
        view.selected = SimpleNamespace(id=5)
        if kind is GroupCounselingView:
            repo.list_logs = repo.list
            repo.count_logs = repo.count
        repo.count.return_value = PAGE_SIZE + 1
        repo.list.return_value = [self.entry]
        return view, repo

    async def test_views_page_and_refresh(self):
        for kind in (CounselingView, SpecialEducationView, GroupCounselingView,
                     ConsultationView, PsychologicalTestView):
            with self.subTest(kind=kind):
                view, repo = self.make_view(kind)
                logs = view.logs
                if kind is PsychologicalTestView:
                    view.journal_selection.select(self.entry.id)
                await view.load_logs()
                args, kwargs = ((), dict(student_id=5, case_id=9)) if isinstance(
                    view, CounselingView) else ((5,), {})
                repo.count.assert_called_once_with(*args, **kwargs)
                repo.list.assert_called_once_with(*args, **kwargs, limit=PAGE_SIZE, offset=0)
                self.assertFalse(logs.previous.enabled)
                self.assertTrue(logs.next.enabled)
                self.assertIn('1건', logs.message.text)
                await logs.move(1)
                self.assertEqual(logs.page_label.text, '2페이지/2페이지')
                self.assertTrue(logs.previous.enabled)
                self.assertFalse(logs.next.enabled)
                if kind is PsychologicalTestView:
                    self.assertEqual(view.journal_selection.rows[7].props['aria-pressed'], 'true')
                await view.load_logs()  # 저장 후 첫 페이지 갱신
                self.assertEqual(logs.offset, 0)
                await logs.move(1)
                repo.count.return_value = PAGE_SIZE
                await view.after_log_deleted()
                self.assertEqual(logs.page_label.text, '1페이지/1페이지')
                self.assertFalse(logs.next.enabled)
                self.assertFalse(logs.previous.enabled)

    async def test_failed_calendar_lookup_preserves_page(self):
        for kind in (CounselingView, SpecialEducationView):
            with self.subTest(kind=kind):
                view, repo = self.make_view(kind)
                await view.load_logs(PAGE_SIZE)
                cards = list(view.logs.cards)
                repo.get.side_effect = [None, DatabaseError('조회 실패')]
                with patch('nicegui.ui.notify') as notify:
                    for _ in range(2):
                        await view.open_record(99)
                        self.assertEqual(view.logs.offset, PAGE_SIZE)
                        self.assertEqual(view.logs.page_label.text, '2페이지/2페이지')
                        self.assertEqual(list(view.logs.cards), cards)
                        self.assertTrue(view.logs.previous.enabled)
                    self.assertEqual(notify.call_count, 2)

    async def test_delete_last_item_on_third_page(self):
        view, repo = self.make_view(CounselingView)
        repo.count.return_value = 2 * PAGE_SIZE + 1
        await view.load_logs(2 * PAGE_SIZE)
        repo.count.return_value -= 1
        await view.after_log_deleted()
        self.assertEqual(view.logs.offset, PAGE_SIZE)
        self.assertEqual(view.logs.page_label.text, '2페이지/2페이지')

    async def test_error_retry_empty(self):
        view, repo = self.make_view(PsychologicalTestView)
        repo.count.side_effect = [DatabaseError('조회 실패'), 0]
        repo.list.return_value = []
        await view.load_logs()
        logs = view.logs
        self.assertEqual(logs.message.text, '조회 실패')
        self.assertFalse(logs.next.enabled)
        self.enterContext(patch("nicegui.core.loop", asyncio.get_running_loop()))
        retry, = list(logs.cards)
        UserInteraction(SimpleNamespace(client=self.client), {retry}, "다시 시도").click()
        await asyncio.sleep(0)
        self.assertEqual(logs.message.text, '등록된 심리검사 일지가 없습니다.')
        self.assertEqual(logs.page_label.text, '1페이지/1페이지')
        self.assertFalse(logs.previous.enabled or logs.next.enabled)
        self.assertFalse(list(logs.cards))

    async def test_stale_response_and_failure_after_reset(self):
        view, _ = self.make_view(CounselingView)
        for reset in (False, True):
            pending = asyncio.get_running_loop().create_future()

            async def delayed(*args, **kwargs):
                return await pending

            with patch('nicegui.run.io_bound', delayed):
                task = asyncio.create_task(view.load_logs())
                await asyncio.sleep(0)
            self.assertEqual(view.logs.message.text, view.logs.loading)
            self.assertFalse(view.logs.previous.enabled or view.logs.next.enabled)
            if reset:
                await view.select_student(None)
                pending.set_exception(DatabaseError('이전 오류'))
                await task
                self.assertEqual(view.logs.message.text, '')
                self.assertFalse(view.journal_selection.rows)
            else:
                await view.select_case(SimpleNamespace(id=10, student_id=5))
                pending.set_result(([], 0, 1))
                await task
                self.assertIn(7, view.journal_selection.rows)
                self.assertTrue(view.logs.next.enabled)

    async def test_switch_while_loading(self):
        for kind, select in [
            (GroupCounselingView, 'select_group'),
            (ConsultationView, 'select_teacher'),
            (PsychologicalTestView, 'select_student'),
        ]:
            with self.subTest(kind=kind):
                view, repo = self.make_view(kind)
                repo.get.return_value = SimpleNamespace(
                    id=6, name='새 대상', enrollment_label='1반', facilitator='', period='',
                    counseling_area='', purpose='', participant_labels=[], notes='', student_ids=[],
                )
                pending = asyncio.get_running_loop().create_future()

                async def delayed(*args, **kwargs):
                    return await pending

                with patch('nicegui.run.io_bound', delayed):
                    task = asyncio.create_task(view.load_logs(PAGE_SIZE))
                    await asyncio.sleep(0)
                await getattr(view, select)(6)
                pending.set_result(([], PAGE_SIZE, 2))
                await task
                repo.list.assert_called_once_with(6, limit=PAGE_SIZE, offset=0)
                self.assertEqual(view.logs.page_label.text, '1페이지/2페이지')
                self.assertIn('1건', view.logs.message.text)
