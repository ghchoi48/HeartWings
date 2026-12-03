import asyncio
import unittest
from unittest.mock import patch

from nicegui import core, ui
from nicegui.client import Client
from maeumnarae.views.settings.export_settings_view import build_export_settings


async def io(function, *args, **kwargs):
    return function(*args, **kwargs)


class ExportRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        self.client = Client(ui.page('/test-export-refresh'), request=None)
        self.years = []
        for target, kwargs in [
            ('nicegui.run.io_bound', {'new': io}),
            ('nicegui.ui.timer', {}),
            ('maeumnarae.repositories.reports.journal_export_repo.JournalExportRepository.school_years',
             {'side_effect': lambda: list(self.years)}),
        ]:
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)
        with self.client:
            self.refresh = build_export_settings(object())
        self.selects = [e for e in self.client.elements.values()
                        if isinstance(e, ui.select) and e._props.get('label') == '학년도']
        self.assertEqual(len(self.selects), 3)

    async def asyncTearDown(self):
        self.client.delete()

    async def reload(self):
        with self.client:
            await self.refresh()

    async def test_new_records_enable_all_three_exports(self):
        await self.reload()
        self.assertTrue(all(not field.options for field in self.selects))
        self.years = [2026]
        await self.reload()
        self.assertTrue(all(field.value == 2026 and 2026 in field.options for field in self.selects))
        self.assertFalse(any(getattr(e, 'text', '') == '내보낼 일지 기록이 없습니다.'
                             for e in self.client.elements.values()))

    async def test_preserve_selection_and_replace_removed_year(self):
        self.years = [2026, 2025]
        await self.reload()
        for field in self.selects:
            field.set_value(2025)
        self.years = [2027, 2026, 2025]
        await self.reload()
        self.assertTrue(all(field.value == 2025 and 2027 in field.options for field in self.selects))
        self.years = [2027]
        await self.reload()
        self.assertTrue(all(field.value == 2027 for field in self.selects))
        self.years = []
        await self.reload()
        self.assertTrue(all(field.value is None and not field.options for field in self.selects))
