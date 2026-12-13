import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from nicegui import core, ui
from nicegui.client import Client
from nicegui.testing.user_interaction import UserInteraction

from maeumnarae.core.database import Database
from maeumnarae.core.models import StudentInput
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.students.roster_import import ImportBatch, ImportRow
from maeumnarae.services.students.year_preparation import YearDraft
from maeumnarae.views.students.year_preparation_view import YearPreparationView


class YearPreparationReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        self.client = Client(ui.page('/test-year-review'), request=None)
        self.addCleanup(self.client.delete)
        directory = self.enterContext(TemporaryDirectory())
        database = Database('test-password', Path(directory) / 'test.db')
        database.initialize()
        self.students = StudentRepository(database)
        self.busy = False
        self.view = YearPreparationView(database, lambda: self.busy, self.set_busy, AsyncMock())
        with self.client:
            self.view.build()
            self.view.workspace.open()
        self.enterContext(patch('nicegui.run.io_bound', asyncio.to_thread))
        self.validate = self.enterContext(patch.object(
            YearDraft, 'validate', autospec=True, side_effect=YearDraft.validate))

    def set_busy(self, busy):
        self.busy = busy
        self.view.apply_busy(busy)

    async def upload(self, *rows):
        # 파일 파싱 이후의 검토 단계에 중복 번호도 직접 전달한다.
        batch = ImportBatch('students', tuple(
            ImportRow(i, StudentInput(name=name, grade=1, classroom='1', student_number=number))
            for i, (name, number) in enumerate(rows, 2)))
        file = SimpleNamespace(name='가상.xlsx', read=AsyncMock(return_value=b''))
        with patch('maeumnarae.repositories.students.year_preparation_repo.parse_import', return_value=batch):
            await self.view.receive(SimpleNamespace(file=file))
        self.assertTrue(self.view.workspace.review.visible)

    def click(self, text):
        button = next(e for e in self.view.review_card.descendants() if isinstance(e, ui.button) and e.text == text)
        UserInteraction(self, {button}, text).click()

    async def test_filters_and_duplicate_correction(self):
        view = self.view
        with self.client:
            await self.upload(('가학생', '1'), ('나학생', '1'), ('다학생', '3'))
            self.assertEqual(self.validate.call_count, 1)
            self.assertIn('오류·미해결 2명', view.summary.text)
            self.assertFalse(view.save_button.enabled)
            for _ in range(3):
                view.search.value = '다학생'
                self.assertEqual([r['name'] for r in view.table.rows], ['다학생'])
                view.unresolved.value = True
                self.assertEqual(view.table.rows, [])
                view.search.value = ''
                self.assertEqual(len(view.table.rows), 2)
                self.assertTrue(all('중복' in r['error'] for r in view.table.rows))
                view.action.value = '진급'
                self.assertEqual(view.table.rows, [])
                view.action.value = '전체'
                view.unresolved.value = False
            self.assertEqual(self.validate.call_count, 1)
            self.set_busy(True)
            self.assertFalse(view.fix_errors_button.enabled)
            self.set_busy(False)
            self.assertTrue(view.fix_errors_button.enabled)
            view.unresolved.value = True
            view.edit_first_error()
            self.assertEqual(self.validate.call_count, 1)
            number = next(e for e in view.review_card.descendants() if isinstance(e, ui.input) and e.label == '번호')
            number.value = '2'
            self.click('편집 반영')
            self.assertEqual(self.validate.call_count, 2)
            self.assertEqual(view.table.rows, [])
            self.assertIn('오류·미해결 0명', view.summary.text)
            self.assertTrue(view.save_button.enabled)
            self.assertFalse(view.fix_errors_button.enabled)
            view.unresolved.value = False
            self.assertIn(' / 2 / ', view.table.rows[0]['after'])
            self.assertTrue(all(not r['error'] for r in view.table.rows))

    async def test_link_then_retain(self):
        view = self.view
        for name in ('기존학생', '유예학생'):
            self.students.create(StudentInput(name=name, school_year=view.year.value, grade=1, classroom='1'))
        with self.client:
            await self.upload(('새이름', '1'), ('유예학생', '2'))
            self.assertIn('오류·미해결 2명', view.summary.text)
            view.edit_first_error()
            target = next(e for e in view.review_card.descendants() if isinstance(e, ui.select)
                          and e.label == '진급 학년도 명부 검색·연결')
            target.value = 'file:2'
            self.assertEqual(self.validate.call_count, 1)
            self.click('편집 반영')
            self.assertEqual(self.validate.call_count, 2)
            self.assertIn('오류·미해결 1명', view.summary.text)
            self.assertFalse(view.save_button.enabled)
            view.search.value = '기존학생'
            self.assertEqual([(r['name'], r['action']) for r in view.table.rows], [('새이름', '진급')])
            self.click('유예 처리')
            view.search.value = ''
            view.action.value = '유예'
            self.assertEqual([r['name'] for r in view.table.rows], ['유예학생'])
            self.assertIn('오류·미해결 0명', view.summary.text)
            self.assertTrue(view.save_button.enabled)
            self.assertEqual(self.validate.call_count, 3)

    async def test_reset_replacement_and_concurrent_save(self):
        view = self.view
        with self.client:
            await self.upload(('가학생', '1'), ('나학생', '1'))
            view.search.value = '가학생'
            view.action.value = '신규'
            view.unresolved.value = True
            view.clear()
            view.refresh()
            self.assertEqual(view.table.rows, [])
            self.assertEqual(view.summary.text, '')
            self.assertFalse(view.fix_errors_button.enabled)
            self.assertFalse(view.save_button.enabled)
            await self.upload(('다학생', '3'))
            self.assertEqual(self.validate.call_count, 2)
            self.assertEqual([r['name'] for r in view.table.rows], ['다학생'])
            self.assertTrue(view.save_button.enabled)
            self.students.create(StudentInput(name='다른창학생', school_year=view.year.value, grade=1, classroom='1'))
            await view.save()
            self.assertEqual(self.validate.call_count, 3)
            self.assertIn('변경되었습니다', view.error.text)
            view.on_imported.assert_not_awaited()
            self.assertTrue(view.workspace.review.visible)
