import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from nicegui import core, ui
from nicegui.client import Client
from maeumnarae.core.database import Database
from maeumnarae.views.data_management.legacy_import_view import LegacyImportView

CONTENT = (Path(__file__).parent / 'fixtures/legacy_import/synthetic.xlsb').read_bytes()


async def io(function, *args, **kwargs):
    return function(*args, **kwargs)


class ImportUITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        core.loop.set_debug(False)
        self.client = Client(ui.page('/test-import'), request=None)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Database('test-password', Path(self.temp.name) / 'test.db')
        self.db.initialize()
        self.busy = False
        self.imported = AsyncMock()
        self.finished = AsyncMock()
        patcher = patch('nicegui.run.io_bound', io)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.client:
            self.view = LegacyImportView(self.db, lambda: self.busy, self.set_busy, self.imported,
                                         on_finished=self.finished)
            self.view.build(as_dialog=True)
            self.view.year.set_value(2026)
        self.event = SimpleNamespace(file=SimpleNamespace(name='synthetic.xlsb', read=AsyncMock(return_value=CONTENT)))

    def set_busy(self, value):
        self.busy = value
        self.view.apply_busy(value)

    async def asyncTearDown(self):
        self.client.delete()

    async def upload(self):
        with self.client:
            await self.view.receive(self.event)

    async def prepare(self):
        await self.upload()
        with self.client:
            self.view.period_inputs['1'].set_value('오전 09:00')
            await self.view.check()
        self.assertFalse(self.view.batch.errors)

    async def test_period_inputs_follow_school_period_order(self):
        with self.client:
            self.view.add_periods(['기타', '쉬는시간', '7', '6', '방과후', '5', '4', '점심시간', '3', '2', '1'])
        self.assertEqual(list(self.view.period_inputs),
                         ['1', '2', '3', '4', '5', '6', '7', '점심시간', '방과후', '쉬는시간', '기타'])

    async def test_upload_detects_only_used_periods_and_blocks_save(self):
        self.assertEqual(self.view.stage, 1)
        self.assertFalse(self.view.review_section.visible)
        self.assertFalse(self.view.actions.visible)
        self.assertEqual(self.view.period_inputs, {})
        await self.upload()
        self.assertEqual(self.view.stage, 2)
        self.assertEqual(set(self.view.period_inputs), {'1'})
        self.assertTrue(self.view.batch.errors)
        self.assertFalse(self.view.save_button.enabled)
        self.assertTrue(self.view.recheck.visible)
        with self.db.session() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM students').fetchone()[0], 0)

    async def test_save_keeps_completion_and_does_not_advance_onboarding(self):
        await self.prepare()
        with self.client:
            await self.view.save()
        self.assertTrue(self.view.completed)
        self.assertEqual(self.view.stage, 3)
        self.assertTrue(self.view.completion.visible)
        self.assertFalse(self.view.review_section.visible)
        self.imported.assert_awaited_once_with('legacy')
        self.finished.assert_not_called()
        with self.db.session() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM counseling').fetchone()[0], 1)
        self.view.remove_file()  # Delayed uploader reset must not erase completion.
        self.assertEqual(self.view.stage, 3)
        with self.client:
            self.view.cancel_file()
        self.assertEqual(self.view.stage, 1)
        self.assertFalse(self.view.completed)

    async def test_duplicate_file_cannot_save_again(self):
        await self.prepare()
        with self.client:
            await self.view.save()
            self.view.cancel_file()
        await self.upload()
        self.assertIn('이미 가져온 원본 자료입니다.', self.view.batch.errors)
        self.assertFalse(self.view.save_button.enabled)

    async def test_direct_row_correction_and_exclusion(self):
        await self.upload()
        with self.client:
            self.view.open_corrections(('상담대장', 6))
        selector = next(e for e in self.client.elements.values() if e._props.get('label') == '수정할 행')
        self.assertEqual(selector.value, '상담대장:6')
        checkbox = next(e for e in self.client.elements.values() if isinstance(e, ui.checkbox) and e.text == '이 행 제외')
        save = next(e for e in self.client.elements.values() if isinstance(e, ui.button) and e.text == '수정 적용 후 다음 항목으로')
        close, apply_button = save.parent_slot.children
        self.assertIs(apply_button, save)
        self.assertEqual(close.text, '취소')
        with self.client:
            checkbox.set_value(True)
            next(e for e in save._event_listeners.values() if e.type == 'click').handler(None)
        await asyncio.sleep(.05)
        self.assertIn(('상담대장', 6), self.view.excluded)
        self.assertEqual(self.view.batch.logs, ())
        self.assertFalse(self.view.batch.errors)
        self.assertEqual(close.text, '닫기')
        self.assertFalse(save.enabled)

    async def test_new_period_setting_preserves_other_saved_periods(self):
        self.view.saved_periods = {'2': '10:00'}
        await self.prepare()
        self.assertEqual(self.view.repository.load_period_times(), {'1': '09:00', '2': '10:00'})

    async def test_bad_file_stays_on_file_selection(self):
        self.event.file.read.return_value = b'not an Excel file'
        await self.upload()
        self.assertEqual(self.view.stage, 1)
        self.assertTrue(self.view.work_status.text)
        self.assertFalse(self.view.actions.visible)

    async def test_onboarding_shows_choices_and_keeps_import_result(self):
        from maeumnarae.views.shell.onboarding_view import OnboardingView
        with self.client:
            onboarding = OnboardingView(self.db.path, lambda _: None, database=self.db, step='choice')
            onboarding.build()
            self.assertEqual(onboarding.panels.value, 'choice')
            self.assertEqual(onboarding.import_views, [])
            self.assertEqual(set(onboarding.import_hosts), {'legacy', 'roster'})
            onboarding.show('legacy')
        self.assertEqual(onboarding.step, 'legacy')
        self.assertEqual(len(onboarding.import_views), 1)
        self.assertIsNotNone(onboarding.import_views[0].on_finished)
        view = onboarding.import_views[0]
        self.assertEqual(onboarding.panels.value, 'legacy')
        self.assertTrue(view.file_section.visible)
        with self.client:
            await view.receive(self.event)
            view.period_inputs['1'].set_value('오전 09:00')
            await view.check()
            await view.save()
            self.assertTrue(view.completion.visible)
            onboarding.show('year')
            self.assertEqual(onboarding.panels.value, 'choice')
            onboarding.show('roster')
            work = onboarding.import_views[-1].workspace
            self.assertIsNone(work.dialog)
            self.assertTrue(work.files.visible)
            onboarding.show('welcome')
            self.assertEqual(onboarding.panels.value, 'welcome')
            onboarding.show('legacy')
            self.assertTrue(view.completion.visible)
        await onboarding.imported('legacy')
        self.assertEqual(onboarding.step, 'legacy')

    async def test_save_failure_stays_in_review_and_allows_recheck(self):
        await self.prepare()
        with self.client, patch.object(self.view.repository, 'save', side_effect=ValueError('자료가 변경되었습니다.')):
            await self.view.save()
        self.assertEqual(self.view.stage, 2)
        self.assertFalse(self.view.completed)
        self.assertTrue(self.view.recheck.enabled)
        self.assertFalse(self.view.save_button.enabled)
        self.imported.assert_not_called()
