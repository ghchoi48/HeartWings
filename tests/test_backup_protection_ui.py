import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from nicegui import core, ui
from nicegui.client import Client
from nicegui.elements.upload_files import SmallFileUpload
from maeumnarae.core.database import Database
from maeumnarae.services.data_management.database_maintenance import create_backup
from maeumnarae.services.data_management.recovery_check import last_recovery_check
from maeumnarae.views.data_management.backup_protection_view import BackupProtectionView
from maeumnarae.views.shell.onboarding_view import OnboardingView


async def io(function, *args, **kwargs):
    return function(*args, **kwargs)


class ProtectionUITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        core.loop.set_debug(False)
        self.client = Client(ui.page('/test-protection'), request=None)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = Database('test-password', self.root / 'source.db')
        self.db.initialize()
        self.content = create_backup(self.db)
        self.busy = False
        patcher = patch('nicegui.run.io_bound', io)
        patcher.start()
        self.addCleanup(patcher.stop)
        with self.client:
            self.view = BackupProtectionView(self.db, lambda: self.busy, self.set_busy)
            self.view.build()

    async def asyncTearDown(self):
        self.client.delete()

    def set_busy(self, value):
        self.busy = value
        self.view.apply_busy(value)

    async def test_external_storage_controls_removed(self):
        self.assertFalse(hasattr(self.view, 'folder'))
        self.assertFalse(hasattr(self.view, 'enabled'))
        self.assertIsNotNone(self.view.check_view)

    async def test_check_only_has_no_restore_action_and_preserves_current_db(self):
        check = self.view.check_view
        self.assertFalse(check.restore_button.visible)
        before = self.db.path.read_bytes()
        with self.client:
            await check.receive(SimpleNamespace(file=SmallFileUpload('test.db', '', self.content)))
            check.password.value = 'test-password'
            await check.inspect()
        self.assertTrue(last_recovery_check(self.db)['success'])
        self.assertIsNone(check.prepared)
        self.assertEqual(check.password.value, '')
        self.assertEqual(before, self.db.path.read_bytes())

    async def test_first_run_entry_previews_then_creates_database(self):
        missing = self.root / 'first-run.db'
        with self.client:
            onboarding = OnboardingView(missing, lambda database: None)
            onboarding.build()
            view = onboarding.recovery_view
            self.assertIsNotNone(view)
            await view.receive(SimpleNamespace(file=SmallFileUpload('backup.db', '', self.content)))
            view.password.value = 'test-password'
            await view.inspect()
            self.assertFalse(missing.exists())
            view.confirm.value = True
            await view.restore()
        self.assertTrue(missing.exists())
        with Database('test-password', missing).session() as connection:
            self.assertEqual(connection.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
