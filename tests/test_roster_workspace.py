import asyncio
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from nicegui import core, ui
from nicegui.client import Client
from openpyxl import Workbook

from maeumnarae.core.database import Database
from maeumnarae.services.students.roster_import import TITLES
from maeumnarae.views.students.roster_import_view import RosterImportView
from maeumnarae.views.students.year_preparation_view import YearPreparationView


def roster_file(kind):
    book = Workbook()
    sheet = book.active
    sheet.title = TITLES[kind]
    sheet.append(['이름', '학년', '반'] if kind == 'students' else ['이름'])
    sheet.append(['테스트학생', 1, '1'] if kind == 'students' else ['테스트교사'])
    output = BytesIO()
    book.save(output)
    book.close()
    return SimpleNamespace(file=SimpleNamespace(name='명단.xlsx', read=AsyncMock(return_value=output.getvalue())))


class RosterWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, view_type):
        core.loop = asyncio.get_running_loop()
        client = Client(ui.page('/test-roster'), request=None)
        self.addCleanup(client.delete)
        with TemporaryDirectory() as directory, client:
            database = Database('test-password', Path(directory) / 'test.db')
            database.initialize()
            busy = False

            def set_busy(value):
                nonlocal busy
                busy = value
                view.apply_busy(value)

            imported = AsyncMock()
            view = view_type(database, lambda: busy, set_busy, imported)
            view.build()
            work = view.workspace
            work.open()
            self.assertTrue(work.files.visible)
            for index, roster_kind in enumerate(('students', 'teachers')):
                first_stage = 1 + 3 * index
                self.assertEqual(work.stage, first_stage)
                event = roster_file(roster_kind)
                with patch('nicegui.run.io_bound', asyncio.to_thread):
                    await view.receive(event)
                    self.assertEqual(work.stage, first_stage + 1)
                    self.assertTrue(work.review.visible)
                    view.clear()
                    self.assertEqual(work.stage, first_stage)
                    self.assertTrue(work.files.visible)
                    self.assertEqual(imported.await_count, index)
                    await view.receive(event)
                    await view.save()
                self.assertEqual(work.stage, first_stage + 2)
                imported.assert_awaited_with(roster_kind)
                self.assertTrue(work.completion.visible)
                self.assertIn(f'{TITLES[roster_kind]} 1명', work.result.text)
                work.advance()
            work.dialog.close()
            work.open()
            self.assertTrue(work.files.visible)
            self.assertFalse(work.completion.visible)

    async def test_bulk_registration(self):
        await self.exercise(RosterImportView)

    async def test_skip_students_then_finish_without_registering_teachers(self):
        await self.exercise_skipping(RosterImportView, '일괄 등록을 완료')

    async def test_skip_new_school_year(self):
        await self.exercise_skipping(YearPreparationView, '새 학년도 준비를 완료')

    async def exercise_skipping(self, view_type, expected_message):
        core.loop = asyncio.get_running_loop()
        client = Client(ui.page('/test-roster-skip'), request=None)
        self.addCleanup(client.delete)
        imported = AsyncMock()
        with client:
            view = view_type(None, lambda: False, lambda _: None, imported)
            view.build()
            work = view.workspace
            for review in (False, True):
                work.open()
                if review:
                    work.show(2)
                view.skip('students')
                view.skip('students')
                self.assertEqual(work.stage, 4)
                if review:
                    work.show(5)
                view.skip('teachers')
                self.assertEqual(work.stage, 6)
                self.assertTrue(work.completion.visible)
                self.assertIn(expected_message, work.result.text)
                work.advance()
        imported.assert_not_awaited()

    async def test_new_school_year(self):
        await self.exercise(YearPreparationView)
