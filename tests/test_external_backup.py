import errno
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management import external_backup as external
from maeumnarae.services.data_management.database_maintenance import create_managed_backup
from maeumnarae.services.data_management.backup_catalog import backup_status


class ExternalBackupTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = Database('test-password', self.root / 'source.db')
        self.db.initialize()
        self.external = self.root / 'external'
        self.external.mkdir()
        external.save_external_backup_settings(self.db, enabled=True, root=str(self.external), retain=2)

    def copy_backup(self, database, reason):
        # 보존된 서비스 자체의 파일 보호 동작은 명시적인 복사로 검사한다.
        local = create_managed_backup(database, reason)
        external.copy_external_backup(database, local)
        return local

    def test_app_backup_does_not_copy_to_previously_configured_storage(self):
        local = create_managed_backup(self.db, 'manual')
        self.assertTrue(local.exists())
        state = external.external_backup_state(self.db)
        self.assertFalse(state.get('copies'))

    def change(self):
        with self.db.session(write=True) as connection:
            connection.execute("INSERT INTO teachers(name,created_at,updated_at) VALUES ('교사','','')")

    def test_explicit_copy_is_encrypted_and_verifies_hash(self):
        local = self.copy_backup(self.db, 'manual')
        state = external.external_backup_state(self.db)
        folder = external._folder(self.db, state)
        copied = folder / state['copies'][0]['name']
        self.assertEqual(copied.read_bytes(), local.read_bytes())
        self.assertFalse(copied.read_bytes().startswith(b'SQLite format 3'))
        self.assertEqual(external.retry_external_backup(self.db)['status'], 'current')
        self.assertEqual(external.retry_external_backup(self.db, retry=True)['status'], 'unchanged')
        self.assertEqual(len(list(folder.glob('*.db'))), 1)

    def test_unplugged_storage_preserves_local_success_and_retries(self):
        offline = self.root / 'offline'
        self.external.rename(offline)
        local = self.copy_backup(self.db, 'automatic')
        self.assertTrue(local.exists())
        self.assertTrue(backup_status(self.db)['last_attempt']['success'])
        self.assertIn('연결', external.external_backup_state(self.db)['last_error'])
        offline.rename(self.external)
        self.db._state.external_retry_after = None  # verify retry delay survives process memory loss
        self.assertEqual(external.retry_external_backup(self.db)['status'], 'waiting')
        self.assertEqual(external.retry_external_backup(self.db, retry=True)['status'], 'copied')

    def test_retention_only_deletes_registered_unchanged_copies(self):
        self.copy_backup(self.db, 'manual')
        state = external.external_backup_state(self.db)
        folder = external._folder(self.db, state)
        modified = folder / state['copies'][0]['name']
        modified.write_bytes(b'changed by user')
        unrelated = folder / 'copy-user.db'
        unrelated.write_bytes(b'keep me')
        for _ in range(3):
            self.change()
            self.copy_backup(self.db, 'automatic')
        self.assertEqual(modified.read_bytes(), b'changed by user')
        self.assertEqual(unrelated.read_bytes(), b'keep me')
        self.assertEqual(len(list(folder.glob('*.db'))), 4)  # modified, unrelated, two current copies

    def test_copy_failure_does_not_delete_previous_copy_or_leave_partial(self):
        self.copy_backup(self.db, 'manual')
        state = external.external_backup_state(self.db)
        folder = external._folder(self.db, state)
        before = set(folder.glob('*.db'))
        self.change()
        with patch.object(external, 'copy_file', side_effect=OSError(errno.ENOSPC, 'full')):
            local = self.copy_backup(self.db, 'manual')
        self.assertTrue(local.exists())
        self.assertEqual(set(folder.glob('*.db')), before)
        self.assertEqual(list(folder.glob('*.tmp')), [])
        self.assertTrue(backup_status(self.db)['last_attempt']['success'])

    def test_corrupt_copy_rejected_before_publish(self):
        def bad_copy(source, target, **kwargs):
            target.write_bytes(b'bad-copy')
        with patch.object(external, 'copy_file', side_effect=bad_copy):
            local = self.copy_backup(self.db, 'manual')
        self.assertTrue(local.exists())
        state = external.external_backup_state(self.db)
        self.assertIn('일치', state['last_error'])
        self.assertEqual(list(external._folder(self.db, state).glob('*.db')), [])

    def test_new_destination_keeps_old_files_and_unrelated_owner_marker(self):
        self.copy_backup(self.db, 'manual')
        old_state = external.external_backup_state(self.db)
        old_folder = external._folder(self.db, old_state)
        new = self.root / 'new'
        new.mkdir()
        external.save_external_backup_settings(self.db, enabled=True, root=str(new), retain=1)
        self.assertEqual(external.retry_external_backup(self.db, retry=True)['status'], 'copied')
        self.assertEqual(len(list(old_folder.glob('*.db'))), 1)
        state = external.external_backup_state(self.db)
        marker = external._folder(self.db, state) / '.owner.json'
        marker.write_text('{"user":"file"}')
        self.change()
        self.assertTrue(self.copy_backup(self.db, 'manual').exists())
        self.assertEqual(marker.read_text(), '{"user":"file"}')

    def test_settings_and_deletion_are_scoped_per_database(self):
        other = Database('other-password', self.root / 'other.db')
        other.initialize()
        external.save_external_backup_settings(other, enabled=True, root=str(self.external), retain=1)
        self.copy_backup(other, 'manual')
        other_folder = external._folder(other, external.external_backup_state(other))
        for _ in range(3):
            self.change()
            self.copy_backup(self.db, 'manual')
        self.assertEqual(len(list(other_folder.glob('*.db'))), 1)
        self.assertNotEqual(external._folder(self.db, external.external_backup_state(self.db)), other_folder)

    def test_missing_folder_is_not_created_and_local_folder_is_rejected(self):
        missing = self.root / 'missing-volume'
        for root in (missing, self.root / 'backups'):
            with self.assertRaises(DatabaseError):
                external.save_external_backup_settings(self.db, enabled=True, root=str(root), retain=7)
        self.assertFalse(missing.exists())

    def test_name_collision_never_removes_or_overwrites_existing_file(self):
        state = external.external_backup_state(self.db)
        folder = external._folder(self.db, state)
        unrelated = folder / 'copy-collision.db'
        unrelated.write_bytes(b'user-file')
        with patch.object(external, 'uuid4', return_value=SimpleNamespace(hex='collision')):
            local = self.copy_backup(self.db, 'manual')
        self.assertTrue(local.exists())
        self.assertEqual(unrelated.read_bytes(), b'user-file')
        self.assertTrue(backup_status(self.db)['last_attempt']['success'])

    def test_registration_failure_preserves_old_copies_and_throttles_retry(self):
        self.copy_backup(self.db, 'manual')
        state = external.external_backup_state(self.db)
        folder = external._folder(self.db, state)
        original = folder / state['copies'][0]['name']
        self.change()
        with patch.object(external, '_save', side_effect=OSError(errno.EACCES, 'denied')):
            local = self.copy_backup(self.db, 'manual')
            self.assertTrue(local.exists())
        self.assertTrue(original.exists())
        self.assertEqual(external.retry_external_backup(self.db)['status'], 'waiting')
        self.assertEqual(list((folder / '.work').glob('backup-work-*')), [])

    def test_symlink_copy_is_not_deleted_by_retention(self):
        self.copy_backup(self.db, 'manual')
        state = external.external_backup_state(self.db)
        folder = external._folder(self.db, state)
        managed = folder / state['copies'][0]['name']
        unrelated = self.root / 'important.db'
        unrelated.write_bytes(managed.read_bytes())
        managed.unlink()
        managed.symlink_to(unrelated)
        for _ in range(3):
            self.change()
            self.copy_backup(self.db, 'manual')
        self.assertTrue(managed.is_symlink())
        self.assertTrue(unrelated.exists())

    def test_symlink_workspace_is_not_followed(self):
        state = external.external_backup_state(self.db)
        folder = external._folder(self.db, state)
        outside = self.root / 'outside'
        outside.mkdir()
        untouched = outside / 'user.txt'
        untouched.write_text('keep')
        (folder / '.work').symlink_to(outside, target_is_directory=True)
        local = self.copy_backup(self.db, 'manual')
        self.assertTrue(local.exists())
        self.assertEqual(untouched.read_text(), 'keep')
        self.assertEqual(list(outside.iterdir()), [untouched])
