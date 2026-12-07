import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nicegui import core, ui
from nicegui.client import Client
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management.automatic_backup import automatic_backup_state
from maeumnarae.services.data_management.backup_catalog import list_backups
from maeumnarae.views.data_management.backup_history_view import BackupHistoryView
from maeumnarae.views.shell.automatic_backup import AutomaticBackupMonitor


async def io(function, *args, **kwargs):
    return function(*args, **kwargs)


class AutomaticBackupUITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        core.loop.set_debug(False)
        self.client = Client(ui.page('/test-automatic-backup'), request=None)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = Database('test-password', Path(temporary.name) / 'source.db')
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

    def set_busy(self, busy):
        self.busy = busy
        self.view.apply_busy(busy)

    async def test_settings_save_and_manual_retry_respect_disabled_state(self):
        with self.client:
            self.view.automatic_retain.value = 3
            await asyncio.sleep(.01)
            self.view.automatic_enabled.value = False
            await asyncio.sleep(.01)
            self.assertFalse(automatic_backup_state(self.db)['enabled'])
            self.assertEqual(automatic_backup_state(self.db)['retain'], 3)
            await self.view.retry()
            self.assertEqual(list_backups(self.db), [])
            self.view.automatic_enabled.value = True
            await asyncio.sleep(.01)
            await self.view.retry()
        self.assertEqual(len(list_backups(self.db)), 1)
        self.assertFalse(self.busy)
        self.assertTrue(self.view.retry_automatic.enabled)

    async def test_monitor_starts_immediately_and_stops_after_lock(self):
        monitor = AutomaticBackupMonitor(self.db)
        with self.client, patch('nicegui.ui.timer') as timer:
            monitor.install()
            timer.assert_called_once_with(60, monitor.check, immediate=True)
            await monitor.check()
            self.assertEqual(len(list_backups(self.db)), 1)
            self.db.lock()
            await monitor.check()
            self.assertTrue(monitor.stopped)
            timer.return_value.deactivate.assert_called_once()

    async def test_monitor_does_not_overlap_checks_or_notify_after_disposal(self):
        monitor = AutomaticBackupMonitor(self.db)
        started, finish = asyncio.Event(), asyncio.Event()
        calls = []
        async def blocked(*args, **kwargs):
            calls.append(args)
            started.set()
            await finish.wait()
            return {'status': 'failed', 'error': '테스트 실패'}
        with self.client, patch('nicegui.run.io_bound', blocked), patch('nicegui.ui.notify') as notify:
            task = asyncio.create_task(monitor.check())
            await started.wait()
            await monitor.check()
            self.assertEqual(len(calls), 1)
            monitor.stop()
            finish.set()
            await task
            notify.assert_not_called()
        self.assertFalse(monitor.running)

    async def test_failure_is_notified_and_displayed(self):
        monitor = AutomaticBackupMonitor(self.db)
        with self.client, patch('maeumnarae.services.data_management.automatic_backup.create_managed_backup',
                               side_effect=DatabaseError('저장 공간 부족')):
            with patch('nicegui.ui.notify') as notify:
                await monitor.check()
                self.assertIn('저장 공간 부족', notify.call_args.args[0])
            self.view.render()
        labels = [element.text for element in self.client.elements.values() if isinstance(element, ui.label)]
        self.assertTrue(any('자동 백업 확인 필요: 저장 공간 부족' in text for text in labels))

    async def test_controls_save_immediately_and_disable_automatic_actions(self):
        with self.client:
            self.view.automatic_enabled.value = False
            self.assertEqual(self.view.automatic_status.text, '꺼짐')
            self.assertFalse(self.view.automatic_retain.enabled)
            self.assertFalse(self.view.retry_automatic.enabled)
            await asyncio.sleep(.01)
            self.assertFalse(automatic_backup_state(self.db)['enabled'])
            await self.view.refresh()
            self.set_busy(True)
            self.set_busy(False)
            self.assertFalse(self.view.automatic_retain.enabled)
            self.assertFalse(self.view.retry_automatic.enabled)
            self.assertTrue(self.view.automatic_enabled.enabled)
            self.view.automatic_enabled.value = True
            await asyncio.sleep(.01)
            self.assertTrue(automatic_backup_state(self.db)['enabled'])
            self.assertTrue(self.view.automatic_retain.enabled)
            self.assertTrue(self.view.retry_automatic.enabled)
            self.view.automatic_retain.value = 12
            await asyncio.sleep(.01)
            self.assertEqual(automatic_backup_state(self.db)['retain'], 12)

    async def test_failed_immediate_save_rolls_back_switch_and_count(self):
        with self.client, patch('maeumnarae.views.data_management.backup_history_view.save_automatic_backup_settings',
                               side_effect=DatabaseError('저장 실패')):
            self.view.automatic_enabled.value = False
            await asyncio.sleep(.01)
            self.assertTrue(self.view.automatic_enabled.value)
            self.assertEqual(self.view.automatic_status.text, '사용 중')
            self.assertTrue(self.view.automatic_retain.enabled)
            self.view.automatic_retain.value = 12
            await asyncio.sleep(.01)
            self.assertEqual(self.view.automatic_retain.value, 7)
            self.assertFalse(self.busy)
