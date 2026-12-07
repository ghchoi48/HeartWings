from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management.backup_io import BackupOperation, BackupCancelled, BackupWorkspace, clean_abandoned_workspaces
from maeumnarae.services.data_management.backup_files import prepare_download, prepare_restore, apply_restore
from maeumnarae.services.data_management.database_maintenance import initialize_app_database
from maeumnarae.services.data_management.partial_backup import create_partial_backup


class BackupFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = Database('source-password', self.root / 'source.db')
        initialize_app_database(self.source)
        self.target = Database('target-password', self.root / 'target.db')
        self.target.initialize()
        with self.source.session(write=True) as connection:
            connection.execute("INSERT INTO teachers(name,created_at,updated_at) VALUES ('검증 교사','','')")

    def download(self, kind='full'):
        workspace, path = prepare_download(self.source, kind=kind)
        self.addCleanup(workspace.close)
        return path

    def test_full_preview_restore_changes_password_and_preserves_recovery(self):
        path = self.download()
        prepared = prepare_restore(self.target, path, 'source-password')
        self.addCleanup(prepared.close)
        self.assertEqual(prepared.summary['kind'], 'full')
        self.assertIn('첨부파일', prepared.summary['counts'])
        recovery = apply_restore(self.target, prepared)
        self.assertTrue(recovery.exists())
        with Database('source-password', self.target.path).session() as connection:
            self.assertEqual(connection.execute('SELECT name FROM teachers').fetchone()[0], '검증 교사')
        with Database('target-password', recovery).session() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM teachers').fetchone()[0], 0)
        self.assertFalse(prepared.workspace.path.exists())

    def test_partial_v3_both_kinds_and_original_password(self):
        for kind in ('personal', 'counseling_school'):
            with self.subTest(kind=kind):
                path = self.download(kind)
                prepared = prepare_restore(self.target, path, 'source-password', expected_kind=kind)
                self.addCleanup(prepared.close)
                apply_restore(self.target, prepared)
                self.target = Database('target-password', self.target.path)
                with self.target.session() as connection:
                    self.assertEqual(connection.execute('SELECT count(*) FROM teachers').fetchone()[0],
                                     0 if kind == 'personal' else 1)

    def test_legacy_partial_is_still_readable(self):
        for kind in ('personal', 'counseling_school'):
            path = self.root / f'legacy-{kind}.db'
            path.write_bytes(create_partial_backup(self.source, kind))
            prepared = prepare_restore(self.target, path, 'source-password', expected_kind=kind)
            self.addCleanup(prepared.close)
            apply_restore(self.target, prepared)
            self.target = Database('target-password', self.target.path)

    def test_wrong_password_and_wrong_kind_do_not_change_current_database(self):
        path = self.download()
        before = self.target.path.read_bytes()
        with self.assertRaises(DatabaseError):
            prepare_restore(self.target, path, 'wrong-password')
        with self.assertRaisesRegex(DatabaseError, '전체 DB'):
            prepare_restore(self.target, path, 'source-password', expected_kind='personal')
        self.assertEqual(before, self.target.path.read_bytes())

    def test_preview_is_a_private_snapshot_not_a_reread_of_original(self):
        path = self.download()
        prepared = prepare_restore(self.target, path, 'source-password')
        self.addCleanup(prepared.close)
        path.write_bytes(b'changed input')
        apply_restore(self.target, prepared)
        with Database('source-password', self.target.path).session() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM teachers').fetchone()[0], 1)

    def test_tampered_prepared_file_is_rejected(self):
        prepared = prepare_restore(self.target, self.download(), 'source-password')
        self.addCleanup(prepared.close)
        with prepared.candidate.path.open('ab') as stream:
            stream.write(b'changed')
        before = self.target.path.read_bytes()
        with self.assertRaisesRegex(DatabaseError, '임시 파일이 변경'):
            apply_restore(self.target, prepared)
        self.assertEqual(before, self.target.path.read_bytes())

    def test_current_database_changes_require_new_preview(self):
        prepared = prepare_restore(self.target, self.download(), 'source-password')
        self.addCleanup(prepared.close)
        with self.target.session(write=True) as connection:
            connection.execute("INSERT INTO teachers(name,created_at,updated_at) VALUES ('새 기록','','')")
        with self.assertRaisesRegex(DatabaseError, '현재 DB가 변경'):
            apply_restore(self.target, prepared)
        with self.target.session() as connection:
            self.assertEqual(connection.execute('SELECT name FROM teachers').fetchone()[0], '새 기록')

    def test_cancellation_and_disk_full_preserve_database(self):
        path = self.download()
        operation = BackupOperation()
        operation.cancel()
        with self.assertRaises(BackupCancelled):
            prepare_restore(self.target, path, 'source-password', operation=operation)
        prepared = prepare_restore(self.target, path, 'source-password')
        self.addCleanup(prepared.close)
        before = self.target.path.read_bytes()
        with patch('maeumnarae.services.data_management.backup_files.require_space', side_effect=DatabaseError('공간 부족')):
            with self.assertRaisesRegex(DatabaseError, '공간 부족'):
                apply_restore(self.target, prepared)
        self.assertEqual(before, self.target.path.read_bytes())

    def test_abandoned_workspace_cleanup_preserves_live_lease(self):
        workspace = BackupWorkspace(self.target)
        self.addCleanup(workspace.close)
        clean_abandoned_workspaces(workspace.path.parent)
        self.assertTrue(workspace.path.exists())
        workspace.stream.close()  # simulate process exit releasing the OS lease
        clean_abandoned_workspaces(workspace.path.parent)
        self.assertFalse(workspace.path.exists())

    def test_file_flows_never_read_whole_file(self):
        with patch.object(Path, 'read_bytes', side_effect=AssertionError('whole-file read')):
            prepared = prepare_restore(self.target, self.download(), 'source-password')
            self.addCleanup(prepared.close)
            apply_restore(self.target, prepared)

    def test_cancel_after_safety_backup_preserves_current_database(self):
        from maeumnarae.services.data_management import backup_files
        prepared = prepare_restore(self.target, self.download(), 'source-password')
        self.addCleanup(prepared.close)
        operation = BackupOperation()
        create = backup_files.create_managed_backup
        recovery = []
        def cancel_after_backup(*args, **kwargs):
            path = create(*args, **kwargs)
            recovery.append(path)
            operation.cancel()
            return path
        before = self.target.path.read_bytes()
        with patch.object(backup_files, 'create_managed_backup', side_effect=cancel_after_backup):
            with self.assertRaises(BackupCancelled):
                apply_restore(self.target, prepared, operation=operation)
        self.assertEqual(before, self.target.path.read_bytes())
        self.assertTrue(recovery[0].exists())

    def test_partial_apply_failure_rolls_back_deletes(self):
        from maeumnarae.services.data_management import partial_backup
        prepared = prepare_restore(self.target, self.download('counseling_school'), 'source-password',
                                   expected_kind='counseling_school')
        self.addCleanup(prepared.close)
        with patch.object(partial_backup, '_insert', side_effect=DatabaseError('쓰기 실패')):
            with self.assertRaisesRegex(DatabaseError, '쓰기 실패'):
                apply_restore(self.target, prepared)
        self.assertFalse(self.target.is_locked)
        with self.target.session() as connection:
            self.assertEqual(connection.execute('SELECT count(*) FROM teachers').fetchone()[0], 0)
            self.assertIsNone(connection.execute('PRAGMA foreign_key_check').fetchone())

    def test_partial_backups_are_retained_exportable_and_restore_their_kind(self):
        from maeumnarae.services.data_management.backup_catalog import list_backups
        for kind in ('personal', 'counseling_school'):
            with self.subTest(kind=kind):
                workspace, path = prepare_download(self.source, kind=kind)
                original = path.read_bytes()
                workspace.close()
                item = next(item for item in list_backups(self.source) if item['kind_code'] == kind)
                self.assertTrue(item['managed'])
                workspace, path = prepare_download(self.source, name=item['name'])
                try:
                    self.assertEqual(path.read_bytes(), original)
                    prepared = prepare_restore(self.target, path, 'source-password', expected_kind=kind)
                    self.assertEqual(prepared.kind, kind)
                    prepared.close()
                finally:
                    workspace.close()

    def test_failed_partial_registration_does_not_publish_unclassified_backup(self):
        from maeumnarae.services.data_management.backup_catalog import list_backups
        before = list_backups(self.source)
        with patch('maeumnarae.services.data_management.backup_files.write_json', side_effect=OSError('disk full')):
            with self.assertRaises(DatabaseError):
                prepare_download(self.source, kind='personal')
        self.assertEqual(list_backups(self.source), before)
