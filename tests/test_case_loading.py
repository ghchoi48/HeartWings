import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from nicegui import Client, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.views.journals.counseling_view import CounselingView
from maeumnarae.views.journals.special_education_view import SpecialEducationView


async def immediate(func, *args, **kwargs):
    return func(*args, **kwargs)


class CaseLoadingTest(IsolatedAsyncioTestCase):
    screens = ((CounselingView, '사례'), (SpecialEducationView, '특별 교육'))

    async def asyncSetUp(self):
        self.client = Client(ui.page('/test-case-loading'))
        self.addCleanup(self.client.delete)
        self.enterContext(patch('nicegui.ui.timer'))
        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        self.first = SimpleNamespace(id=11, student_id=1, title='첫 기록')
        self.second = SimpleNamespace(id=12, student_id=1, title='둘째 기록')

    def make_view(self, kind):
        students = Mock()
        students.get.side_effect = lambda key: SimpleNamespace(id=key, name=f'학생{key}', enrollment_label='1반')
        view = kind(students, Mock()) if kind is CounselingView else kind(students)
        view.cases = Mock()
        view.load_logs = AsyncMock()
        with self.client.content:
            view.build()
        view.selected = students.get(1)
        return view

    async def test_preferred_previous_missing_and_empty(self):
        for kind, label in self.screens:
            with self.subTest(kind=kind):
                view = self.make_view(kind)
                view.cases.list.return_value = [self.first, self.second]
                await view.load_cases()
                self.assertEqual(view.selected_case, self.first)
                await view.load_cases(preferred_id=12)
                self.assertEqual(view.selected_case, self.second)
                self.assertIn(f'2개 {label}', view.case_message.text)
                await view.load_cases()
                self.assertEqual(view.case_select.value, 12)
                view.cases.list.return_value = [self.first]
                await view.load_cases()
                self.assertEqual(view.selected_case, self.first)
                self.assertEqual(view.case_select.value, 11)
                view.cases.list.return_value = []
                await view.load_cases()
                self.assertIn(f'등록된 {label}', view.case_message.text)
                self.assertIsNone(view.selected_case)
                self.assertIsNone(view.case_select.value)
                self.assertEqual(view.case_options, {})
                self.assertFalse(view.case_select.enabled or view.add.enabled or view.edit_case.enabled)

    async def test_failure_then_retry(self):
        for kind, label in self.screens:
            with self.subTest(kind=kind):
                view = self.make_view(kind)
                view.cases.list.side_effect = [[self.first], DatabaseError('조회 실패'), [self.second]]
                await view.load_cases()
                await view.load_cases()
                self.assertEqual(view.case_message.text, '조회 실패')
                self.assertIsNone(view.selected_case)
                self.assertFalse(view.case_select.enabled or view.add.enabled or view.edit_case.enabled)
                await view.load_cases()
                self.assertEqual(view.selected_case, self.second)
                self.assertIn(f'1개 {label}', view.case_message.text)
                self.assertTrue(view.case_select.enabled and view.add.enabled and view.edit_case.enabled)

    async def test_late_success_and_failure_after_student_switch(self):
        for kind, label in self.screens:
            for fail in (False, True):
                with self.subTest(kind=kind, fail=fail):
                    view = self.make_view(kind)
                    current = SimpleNamespace(id=21, student_id=2, title='새 학생 기록')
                    view.cases.list.return_value = [current]
                    pending = asyncio.get_running_loop().create_future()

                    async def delayed(func, key):
                        if func == view.cases.list and key == 1:
                            return await pending
                        return func(key)

                    with patch('nicegui.run.io_bound', delayed):
                        previous = asyncio.create_task(view.select_student(1))
                        await asyncio.sleep(0)
                        self.assertIn(label, view.case_message.text)
                        self.assertIn('불러오는 중', view.case_message.text)
                        await view.select_student(2)
                        if fail:
                            pending.set_exception(DatabaseError('이전 오류'))
                        else:
                            pending.set_result([self.first])
                        await previous
                    self.assertEqual(view.case_options, {21: current})
                    self.assertEqual(view.selected_case, current)
                    self.assertEqual(view.case_select.value, 21)
                    self.assertIn(f'1개 {label}', view.case_message.text)
                    view.load_logs.assert_awaited_once()

    async def test_inline_discard_and_popup_lock(self):
        view = self.make_view(CounselingView)
        view.editor_fields = {'title': SimpleNamespace(value='수정 중')}
        with patch('maeumnarae.views.journals.counseling_view.confirm_discard', return_value=False) as confirm:
            await view.load_cases()
            confirm.assert_awaited_once()
        view.cases.list.assert_not_called()
        self.assertTrue(view.editor_dirty())
        special = self.make_view(SpecialEducationView)
        special.selected_case = self.first
        special.editor_open = True
        await special.select_student(2)
        await special.select_case(self.second)
        self.assertEqual(special.selected.id, 1)
        self.assertEqual(special.selected_case, self.first)
        special.cases.list.assert_not_called()
