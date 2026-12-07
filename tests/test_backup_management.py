import errno
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from maeumnarae.core.database import Database, DatabaseError, SCHEMA_VERSION
from maeumnarae.services.data_management import database_maintenance as maintenance
from maeumnarae.services.data_management import backup_catalog as catalog


class BackupManagementTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = Database('test-password', self.root / 'source.db')
        self.db.initialize()

    def test_manual_backup_metadata_export_and_restore_survive_database_replacement(self):
        with self.db.session(write=True) as connection:
            connection.execute("INSERT INTO teachers (name, created_at, updated_at) VALUES ('백업 교사', '2026-12-06', '2026-12-06')")
        content = maintenance.create_backup(self.db)
        self.assertFalse(content.startswith(b'SQLite format 3'))
        items = catalog.list_backups(self.db)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item['verification'], '생성 시 검증 완료')
        self.assertEqual(item['schema_version'], SCHEMA_VERSION)
        self.assertEqual(catalog.export_backup(self.db, item['name']), content)
        sidecar = (self.root / 'backups' / item['name']).with_suffix('.json').read_text()
        self.assertNotIn('test-password', sidecar)
        self.assertNotIn('백업 교사', sidecar)
        with self.db.session(write=True) as connection:
            connection.execute('DELETE FROM teachers')
        recovery = maintenance.restore_backup(self.db, content, 'test-password')
        reopened = Database('test-password', self.db.path)
        with reopened.session() as connection:
            self.assertEqual(connection.execute('SELECT name FROM teachers').fetchone()[0], '백업 교사')
        self.assertTrue(recovery.exists())
        self.assertEqual(len(catalog.list_backups(reopened)), 2)
        self.assertIn('last_success', catalog.backup_status(reopened))

    def test_oversize_manual_rejected_but_safety_backup_preserved_and_marked(self):
        with patch.object(maintenance, 'MAX_BACKUP_BYTES', 1):
            with self.assertRaisesRegex(DatabaseError, '512MB'):
                maintenance.create_backup(self.db)
            safety = maintenance.create_managed_backup(self.db, 'before-update')
        self.assertTrue(safety.exists())
        self.assertEqual(len(catalog.list_backups(self.db)), 1)
        with patch.object(catalog, 'MAX_BACKUP_BYTES', 1):
            self.assertFalse(catalog.list_backups(self.db)[0]['supported'])
            with self.assertRaisesRegex(DatabaseError, '512MB'):
                catalog.export_backup(self.db, safety.name)
        self.assertFalse(list((self.root / 'backups').glob('.backup-*')))

    def test_failed_snapshot_keeps_previous_success_and_records_error(self):
        maintenance.create_backup(self.db)
        last_success = catalog.backup_status(self.db)['last_success']
        for failure, message in ((OSError(errno.ENOSPC, 'private detail'), '공간이 부족'),
                                 (PermissionError(errno.EACCES, 'private detail'), '권한'),
                                 (DatabaseError('무결성 검사 실패'), '무결성')):
            with self.subTest(failure=failure), patch.object(maintenance, '_snapshot', side_effect=failure):
                with self.assertRaisesRegex(DatabaseError, message):
                    maintenance.create_backup(self.db)
            status = catalog.backup_status(self.db)
            self.assertEqual(status['last_success'], last_success)
            self.assertFalse(status['last_attempt']['success'])
            self.assertNotIn('private detail', json.dumps(status))
            self.assertEqual(len(catalog.list_backups(self.db)), 1)
        self.assertFalse(list((self.root / 'backups').glob('.backup-*')))

    def test_metadata_failure_does_not_claim_verified_or_delete_safety_copy(self):
        with patch.object(maintenance, 'write_json', side_effect=OSError(errno.ENOSPC, 'full')):
            with self.assertRaises(DatabaseError):
                maintenance.create_managed_backup(self.db, 'before-restore')
        items = catalog.list_backups(self.db)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['verification'], '검증 정보 없음')
        self.assertFalse(catalog.backup_status(self.db)['last_attempt']['success'])

    def test_legacy_and_modified_files_are_not_claimed_verified(self):
        content = maintenance.create_backup(self.db)
        folder = self.root / 'backups'
        legacy = folder / 'before-partial-restore-old.db'
        legacy.write_bytes(content)
        legacy.with_suffix('.json').write_text('{broken')
        items = catalog.list_backups(self.db)
        old = next(item for item in items if item['name'] == legacy.name)
        self.assertEqual(old['created_at'], '확인 불가')
        self.assertEqual(old['reason'], '부분 복원 전')
        self.assertEqual(old['verification'], '검증 정보 없음')
        managed = next(item for item in items if item['name'] != legacy.name)
        (folder / managed['name']).write_bytes(b'damaged')
        changed = next(item for item in catalog.list_backups(self.db) if item['name'] == managed['name'])
        self.assertEqual(changed['verification'], '검증 정보 없음')

    def test_delete_is_confined_to_backup_files(self):
        maintenance.create_backup(self.db)
        item = catalog.list_backups(self.db)[0]
        folder = self.root / 'backups'
        (folder / 'linked.db').symlink_to(self.db.path)
        for name in ('../source.db', str(self.db.path), 'linked.db', 'status.json'):
            with self.subTest(name=name), self.assertRaises(DatabaseError):
                catalog.delete_backup(self.db, name)
        catalog.delete_backup(self.db, item['name'])
        self.assertTrue(self.db.path.exists())
        self.assertFalse((folder / item['name']).exists())
        self.assertFalse((folder / item['name']).with_suffix('.json').exists())
        self.assertEqual(catalog.list_backups(self.db), [])

    def test_failed_restore_leaves_current_database_and_catalog_unchanged(self):
        content = maintenance.create_backup(self.db)
        before = self.db.path.read_bytes()
        with self.assertRaises(DatabaseError):
            maintenance.restore_backup(self.db, content, 'wrong-password')
        self.assertEqual(self.db.path.read_bytes(), before)
        self.assertEqual(len(catalog.list_backups(self.db)), 1)

    def test_unreadable_backup_folder_is_reported_not_shown_as_empty(self):
        with patch.object(Path, 'iterdir', side_effect=PermissionError(errno.EACCES, 'private path')):
            with self.assertRaisesRegex(DatabaseError, '권한'):
                catalog.list_backups(self.db)
