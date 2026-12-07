import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch, AsyncMock

from nicegui import core, ui
from nicegui.client import Client
from nicegui.elements.upload_files import SmallFileUpload
from maeumnarae.core.database import Database
from maeumnarae.services.data_management.database_maintenance import create_backup
from maeumnarae.views.data_management.backup_restore_view import BackupRestoreView


async def io(function, *args, **kwargs):
    return function(*args, **kwargs)


class RestoreUITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        core.loop.set_debug(False)
        self.client = Client(ui.page('/test-restore'), request=None)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source = Database('source-password', root / 'source.db')
        self.source.initialize()
        self.target = Database('target-password', root / 'target.db')
        self.target.initialize()
        self.content = create_backup(self.source)
        self.busy = False
        patcher = patch('nicegui.run.io_bound', io)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.client:
            self.view = BackupRestoreView(self.target, 'full', lambda: self.busy, self.set_busy)
            self.view.build()

    async def asyncTearDown(self):
        self.client.delete()

    def set_busy(self, value):
        self.busy = value
        self.view.apply_busy(value)

    async def upload(self):
        file = SmallFileUpload('backup.db', '', self.content)
        file.read = AsyncMock(side_effect=AssertionError('read whole file'))
        with self.client:
            await self.view.receive(SimpleNamespace(file=file))
        file.read.assert_not_called()

    async def test_preview_required_and_password_cleared_before_confirmation(self):
        self.assertFalse(self.view.restore_button.enabled)
        await self.upload()
        with self.client:
            self.view.password.value = 'source-password'
            await self.view.inspect()
        self.assertIsNotNone(self.view.prepared)
        self.assertEqual(self.view.password.value, '')
        self.assertTrue(self.view.restore_button.enabled)
        with self.client:
            await self.view.restore()  # final checkbox is still unchecked
        self.assertFalse(self.target.is_locked)
        with self.client:
            self.view.confirm.value = True
            await self.view.restore()
        self.assertTrue(self.target.is_locked)
        self.assertIsNone(self.view.prepared)

    async def test_selecting_new_file_invalidates_preview(self):
        await self.upload()
        with self.client:
            self.view.password.value = 'source-password'
            await self.view.inspect()
        workspace = self.view.prepared.workspace.path
        await self.upload()
        self.assertIsNone(self.view.prepared)
        self.assertFalse(workspace.exists())
        self.assertFalse(self.view.restore_button.enabled)

    async def test_disconnect_removes_uploaded_and_prepared_files(self):
        await self.upload()
        with self.client:
            self.view.password.value = 'source-password'
            await self.view.inspect()
        uploaded = self.view.upload_workspace.path
        prepared = self.view.prepared.workspace.path
        self.view.dispose()
        self.assertFalse(uploaded.exists())
        self.assertFalse(prepared.exists())

    async def test_catalog_selection_copies_file_and_keeps_original(self):
        from maeumnarae.services.data_management.backup_catalog import list_backups
        name = list_backups(self.target)[0]['name']
        original = self.target.path.parent / 'backups' / name
        with self.client:
            await self.view.select_backup(name)
            self.assertFalse(self.view.upload.visible)
            self.assertEqual(self.view.selected.text, name)
            self.view.password.value = 'source-password'
            await self.view.inspect()
        self.assertIsNotNone(self.view.prepared)
        self.assertTrue(original.exists())
        with self.client:
            self.view.close()
            self.view.open_file_restore()
        self.assertTrue(self.view.upload.visible)
        self.assertIsNone(self.view.uploaded)
        self.assertIsNone(self.view.prepared)
        self.assertFalse(self.view.restore_button.enabled)

    async def test_unified_restore_detects_all_kinds_and_invalidates_previous_preview(self):
        from maeumnarae.services.data_management.backup_files import create_local_backup
        self.view.auto_detect = True
        for kind in ('personal', 'counseling_school', 'full'):
            path = create_local_backup(self.source, kind=kind)
            with self.client:
                await self.view.receive(SimpleNamespace(file=SmallFileUpload(path.name, '', path.read_bytes())))
                self.assertIsNone(self.view.prepared)
                self.assertFalse(self.view.restore_button.enabled)
                self.view.password.value = 'source-password'
                await self.view.inspect()
                self.assertEqual(self.view.prepared.kind, kind)
                self.assertFalse(self.view.confirm.value)
