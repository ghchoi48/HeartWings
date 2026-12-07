from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management.backup_files import prepare_restore, apply_restore, prepare_download
from maeumnarae.services.data_management.recovery_check import check_recovery, last_recovery_check


class RecoveryCheckTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = Database('source-password', self.root / 'source.db')
        self.source.initialize()
        self.target = Database('target-password', self.root / 'target.db')
        self.target.initialize()

    def backup(self, kind='full'):
        workspace, path = prepare_download(self.source, kind=kind)
        self.addCleanup(workspace.close)
        return path

    def test_check_does_not_change_database_or_backup_and_records_result(self):
        path = self.backup()
        before = self.target.path.read_bytes()
        backup = path.read_bytes()
        result = check_recovery(self.target, path, 'source-password', file_label='my-backup.db')
        self.assertTrue(result['success'])
        self.assertEqual(before, self.target.path.read_bytes())
        self.assertEqual(backup, path.read_bytes())
        saved = last_recovery_check(self.target)
        self.assertEqual(saved['sha256'], result['sha256'])
        self.assertEqual(saved['file_name'], 'my-backup.db')
        self.assertNotIn('source-password', str(saved))

    def test_failure_record_and_partial_auto_detection(self):
        path = self.backup('personal')
        result = check_recovery(self.target, path, 'wrong-password')
        self.assertFalse(result['success'])
        self.assertFalse(last_recovery_check(self.target)['success'])
        result = check_recovery(self.target, path, 'source-password')
        self.assertTrue(result['success'])
        self.assertEqual(result['summary']['kind'], 'personal')

    def test_first_run_restores_without_initializing_empty_database(self):
        missing = self.root / 'new-computer' / 'data.db'
        context = Database('restore-context', missing)
        prepared = prepare_restore(context, self.backup(), 'source-password', allow_missing=True)
        self.addCleanup(prepared.close)
        self.assertFalse(missing.exists())
        self.assertTrue(prepared.target_missing)
        self.assertIsNone(apply_restore(context, prepared))
        with Database('source-password', missing).session() as connection:
            self.assertEqual(connection.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_first_run_never_overwrites_database_created_after_preview(self):
        missing = self.root / 'new.db'
        context = Database('restore-context', missing)
        prepared = prepare_restore(context, self.backup(), 'source-password', allow_missing=True)
        self.addCleanup(prepared.close)
        missing.write_bytes(b'user-created-file')
        with self.assertRaises(DatabaseError):
            apply_restore(context, prepared)
        self.assertEqual(missing.read_bytes(), b'user-created-file')

    def test_check_missing_target_never_creates_real_database(self):
        missing = self.root / 'not-created.db'
        context = Database('restore-context', missing)
        result = check_recovery(context, self.backup(), 'source-password')
        self.assertTrue(result['success'])
        self.assertFalse(missing.exists())
