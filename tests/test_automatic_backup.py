import errno
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management import automatic_backup as automatic
from maeumnarae.services.data_management import database_maintenance as maintenance
from maeumnarae.services.data_management.backup_catalog import list_backups, delete_backup


class AutomaticBackupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = Database('test-password', self.root / 'source.db')
        maintenance.initialize_app_database(self.db)
        self.now = datetime(2026, 12, 6, 9, tzinfo=timezone(timedelta(hours=9)))

    def change(self, db=None):
        with (db or self.db).session(write=True) as connection:
            connection.execute("INSERT INTO teachers (name, created_at, updated_at) VALUES ('교사', '', '')")

    def run_backup(self, day=0, **kwargs):
        return automatic.run_automatic_backup(self.db, now=self.now + timedelta(days=day), **kwargs)

    def test_daily_change_detection_and_persistent_settings(self):
        self.assertEqual(self.run_backup()['status'], 'created')
        self.change()
        self.assertEqual(self.run_backup()['status'], 'not_due')
        self.assertEqual(self.run_backup(1)['status'], 'created')
        reopened = Database('test-password', self.db.path)
        maintenance.initialize_app_database(reopened)
        self.assertEqual(automatic.run_automatic_backup(reopened, now=self.now + timedelta(days=2))['status'], 'unchanged')
        automatic.save_automatic_backup_settings(reopened, enabled=False, retain=3)
        self.change()
        self.assertEqual(self.run_backup(3)['status'], 'disabled')
        state = automatic.automatic_backup_state(Database('test-password', self.db.path))
        self.assertEqual(state['retain'], 3)
        serialized = automatic._state_path(self.db).read_text()
        self.assertNotIn('test-password', serialized)
        self.assertNotIn('교사', serialized)

    def test_pruning_preserves_manual_safety_legacy_and_other_database(self):
        automatic.save_automatic_backup_settings(self.db, enabled=True, retain=2)
        maintenance.create_backup(self.db)
        maintenance.create_managed_backup(self.db, 'before-update')
        other = Database('other-password', self.root / 'other.db')
        other.initialize()
        automatic.run_automatic_backup(other, now=self.now)
        legacy = self.root / 'backups' / 'automatic-old.db'
        legacy.write_bytes(b'unknown')
        for day in range(4):
            self.change()
            self.assertEqual(self.run_backup(day)['status'], 'created')
        items = list_backups(self.db)
        managed_automatic = [item for item in items if item['managed'] and item['reason_code'] == 'automatic']
        self.assertEqual(len(managed_automatic), 3)  # this DB: 2, other DB: 1
        self.assertEqual(len(items), 6)  # plus manual, safety, unknown
        self.assertTrue(legacy.exists())

    def test_backup_failure_preserves_files_and_persists_retry_interval(self):
        self.run_backup()
        before = list_backups(self.db)
        self.change()
        with patch.object(automatic, 'create_managed_backup', side_effect=DatabaseError('공간 부족')) as create:
            self.assertEqual(self.run_backup(1)['status'], 'failed')
            self.db._state.automatic_retry_after = None  # process restart: persisted retry must still apply
            self.assertEqual(self.run_backup(1)['status'], 'waiting')
            create.assert_called_once()
        self.assertEqual(list_backups(self.db), before)
        self.assertEqual(automatic.automatic_backup_state(self.db)['last_success'], self.now.isoformat())
        self.assertEqual(self.run_backup(1, retry=True)['status'], 'created')
        self.assertEqual(automatic.automatic_backup_state(self.db)['last_error'], '')

    def test_retry_runs_after_fifteen_minutes(self):
        with patch.object(automatic, 'create_managed_backup', side_effect=DatabaseError('실패')):
            self.assertEqual(self.run_backup()['status'], 'failed')
        self.assertEqual(automatic.run_automatic_backup(self.db, now=self.now + timedelta(minutes=14))['status'], 'waiting')
        self.assertEqual(automatic.run_automatic_backup(self.db, now=self.now + timedelta(minutes=15))['status'], 'created')

    def test_metadata_failure_does_not_prune_old_files(self):
        automatic.save_automatic_backup_settings(self.db, enabled=True, retain=1)
        self.run_backup()
        before = {item['name'] for item in list_backups(self.db)}
        self.change()
        with patch.object(automatic, '_save_state', side_effect=OSError(errno.ENOSPC, 'private')):
            self.assertEqual(self.run_backup(1)['status'], 'failed')
        self.assertTrue(before <= {item['name'] for item in list_backups(self.db)})

    def test_cleanup_failure_retries_without_creating_duplicate(self):
        automatic.save_automatic_backup_settings(self.db, enabled=True, retain=1)
        self.run_backup()
        self.change()
        with patch.object(automatic, 'delete_backup', side_effect=DatabaseError('삭제 권한 오류')):
            self.assertEqual(self.run_backup(1)['status'], 'failed')
        self.assertEqual(len(list_backups(self.db)), 2)
        with patch.object(automatic, 'create_managed_backup') as create:
            self.assertEqual(self.run_backup(1, retry=True)['status'], 'not_due')
            create.assert_not_called()
        self.assertEqual(len(list_backups(self.db)), 1)
        self.assertFalse(automatic.automatic_backup_state(self.db)['cleanup_pending'])

    def test_two_clients_do_not_duplicate_backup_and_busy_database_is_skipped(self):
        entered, finish = Event(), Event()
        snapshot = maintenance._snapshot
        def blocking_snapshot(*args, **kwargs):
            entered.set()
            if not finish.wait(5):
                raise AssertionError('snapshot timeout')
            return snapshot(*args, **kwargs)
        other = Database('test-password', self.db.path)
        with ThreadPoolExecutor(max_workers=1) as executor:
            with patch.object(maintenance, '_snapshot', blocking_snapshot):
                future = executor.submit(self.run_backup)
                try:
                    self.assertTrue(entered.wait(3))
                    self.assertEqual(automatic.run_automatic_backup(other, now=self.now)['status'], 'skipped')
                finally:
                    finish.set()
                self.assertEqual(future.result()['status'], 'created')
        self.assertEqual(automatic.run_automatic_backup(other, now=self.now)['status'], 'not_due')
        self.assertEqual(len(list_backups(self.db)), 1)

    def test_locked_reset_and_stale_instances_do_not_run(self):
        other = Database('test-password', self.db.path)
        self.db.lock()
        self.assertEqual(self.run_backup()['status'], 'skipped')
        maintenance.reset_database(other)
        self.assertEqual(automatic.run_automatic_backup(other, now=self.now)['status'], 'skipped')
        self.assertFalse(self.db.path.exists())

    def test_missing_latest_backup_is_recreated(self):
        self.run_backup()
        delete_backup(self.db, list_backups(self.db)[0]['name'])
        self.assertEqual(self.run_backup()['status'], 'created')

    def test_corrupt_settings_require_explicit_save_and_never_prune(self):
        self.run_backup()
        path = automatic._state_path(self.db)
        path.write_text('{broken')
        self.assertEqual(self.run_backup(1)['status'], 'failed')
        self.assertEqual(len(list_backups(self.db)), 1)
        automatic.save_automatic_backup_settings(self.db, enabled=True, retain=7)
        self.assertEqual(self.run_backup(1)['status'], 'created')

    def test_settings_validation(self):
        for retain in (0, 31, 2.5, True):
            with self.subTest(retain=retain), self.assertRaises(ValueError):
                automatic.save_automatic_backup_settings(self.db, enabled=True, retain=retain)

    def test_wal_changes_are_backed_up(self):
        connection = self.db._connect()
        self.addCleanup(connection.close)
        connection.execute('PRAGMA journal_mode=WAL')
        connection.execute('PRAGMA wal_autocheckpoint=0')
        self.assertEqual(self.run_backup()['status'], 'created')
        connection.execute("INSERT INTO teachers (name, created_at, updated_at) VALUES ('WAL 교사', '', '')")
        result = self.run_backup(1)
        self.assertEqual(result['status'], 'created')
        with Database('test-password', Path(result['path'])).session() as restored:
            self.assertEqual(restored.execute('SELECT name FROM teachers').fetchone()[0], 'WAL 교사')

    def test_missing_backup_after_cleanup_failure_can_recover(self):
        automatic.save_automatic_backup_settings(self.db, enabled=True, retain=1)
        self.run_backup()
        self.change()
        with patch.object(automatic, 'delete_backup', side_effect=DatabaseError('삭제 실패')):
            self.run_backup(1)
        latest = automatic.automatic_backup_state(self.db)['last_backup']
        delete_backup(self.db, latest)
        self.assertEqual(self.run_backup(1, retry=True)['status'], 'created')
        self.assertEqual(len(list_backups(self.db)), 1)
