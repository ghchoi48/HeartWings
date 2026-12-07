import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nicegui import core, ui
from nicegui.client import Client
from maeumnarae.core.database import Database
from maeumnarae.services.data_management.database_maintenance import create_backup
from maeumnarae.services.data_management.backup_catalog import list_backups
from maeumnarae.views.data_management.backup_history_view import BackupHistoryView
from maeumnarae.views.settings.database_settings_view import build_database_settings


async def io(function, *args, **kwargs):
    return function(*args, **kwargs)


class BackupHistoryUITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        core.loop.set_debug(False)
        self.client = Client(ui.page('/test-backup-history'), request=None)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = Database('test-password', Path(temporary.name) / 'test.db')
        self.db.initialize()
        self.busy = False
        patcher = patch('nicegui.run.io_bound', io)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.client:
            self.view = BackupHistoryView(self.db, lambda: self.busy, self.set_busy)
            self.view.build()

    async def asyncTearDown(self):
        self.client.delete()

    def set_busy(self, value):
        self.busy = value
        self.view.apply_busy(value)

    def texts(self):
        return [element.text for element in self.client.elements.values() if isinstance(element, ui.label)]

    async def test_refresh_export_busy_and_explicit_delete(self):
        self.assertIn('보관 중인 백업이 없습니다.', self.texts())
        create_backup(self.db)
        name = list_backups(self.db)[0]['name']
        with self.client:
            await self.view.refresh()
        self.assertIn(name, self.texts())
        self.set_busy(True)
        self.assertTrue(all(not button.enabled for button in self.view.controls))
        with self.client, patch('nicegui.ui.download.from_url') as download:
            await self.view.export(name)
            download.assert_not_called()
            self.set_busy(False)
            await self.view.export(name)
            download.assert_called_once()
            self.view.confirm_delete(name)
        self.assertEqual(len(list_backups(self.db)), 1)
        dialog = next(element for element in self.client.elements.values() if isinstance(element, ui.dialog))
        with self.client:
            await self.view.remove(name, dialog)
        self.assertEqual(list_backups(self.db), [])
        self.assertFalse(self.busy)

    async def test_oversize_export_stays_disabled_after_busy_state(self):
        create_backup(self.db)
        with self.client, patch('maeumnarae.services.data_management.backup_catalog.MAX_BACKUP_BYTES', 1):
            self.view.render()
        self.set_busy(True)
        self.set_busy(False)
        export = next(element for element in self.client.elements.values()
                      if isinstance(element, ui.button) and element._props.get('aria-label') == '내보내기')
        self.assertFalse(export.enabled)

    async def test_each_column_backup_saves_without_download_and_refreshes_history(self):
        with self.client:
            build_database_settings(self.db)
            for title in ('개인 데이터', '상담 데이터', '전체 DB'):
                button = next(element for element in self.client.elements.values()
                              if isinstance(element, ui.button) and element.text == f'{title} 백업')
                listener = next(event for event in button._event_listeners.values() if event.type == 'click')
                with patch('nicegui.ui.download.from_url') as download:
                    listener.handler(None)
                    await asyncio.sleep(.1)
                    download.assert_not_called()
                self.assertIn(title, [item['kind'] for item in list_backups(self.db)])
        for item in list_backups(self.db):
            self.assertIn(item['name'], self.texts())

    async def test_automatic_settings_and_expansion_survive_history_refresh(self):
        with self.client:
            self.view.automatic_settings.value = True
            self.view.automatic_retain.value = 12
            await asyncio.sleep(.01)
            self.view.automatic_enabled.value = False
            await asyncio.sleep(.01)
            await self.view.refresh()
        self.assertTrue(self.view.automatic_settings.value)
        self.assertFalse(self.view.automatic_enabled.value)
        self.assertEqual(self.view.automatic_retain.value, 12)

    async def test_backup_is_in_history_column_and_destructive_tools_collapsed(self):
        with self.client:
            build_database_settings(self.db)
        buttons = [element for element in self.client.elements.values() if isinstance(element, ui.button)]
        backup = next(button for button in buttons if button.text == '전체 DB 백업')
        restore = next(button for button in buttons if button.text == '파일로 복원')
        self.assertIsNot(backup.parent_slot, restore.parent_slot)
        self.assertTrue(any(isinstance(element, ui.row) and
                            any(isinstance(child, ui.label) and child.text == '전체 DB'
                                for child in element.default_slot.children)
                            for element in backup.parent_slot.children))
        expansions = [element for element in self.client.elements.values() if isinstance(element, ui.expansion)]
        for title in ('데이터 초기화',):
            expansion = next(element for element in expansions if element.text == title)
            self.assertFalse(expansion.value)

    async def test_three_kinds_are_listed_and_restore_routes_to_selected_kind(self):
        from maeumnarae.services.data_management.backup_files import prepare_download
        for kind in ('personal', 'counseling_school', 'full'):
            workspace, _ = prepare_download(self.db, kind=kind)
            workspace.close()
        selected = []
        async def choose(name, kind):
            selected.append((name, kind))
        self.view.on_restore = choose
        with self.client:
            self.view.render()
            buttons = [element for element in self.client.elements.values()
                       if isinstance(element, ui.button) and element._props.get('aria-label') == '복원']
            for button in buttons:
                listener = next(event for event in button._event_listeners.values() if event.type == 'click')
                listener.handler(None)
            await asyncio.sleep(.1)
        self.assertEqual([kind for _, kind in selected], ['personal', 'counseling_school', 'full'])
        for title in ('개인 데이터', '상담 데이터', '전체 DB'):
            self.assertIn(title, self.texts())
