from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from maeumnarae.core.database import Database, DatabaseError, SCHEMA_VERSION
from maeumnarae.services.data_management import database_maintenance as maintenance


class UpdateBackupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Database('demo-only', Path(temp.name) / 'school.db')

    def test_version_change_backs_up_once_with_original_password_and_data(self):
        self.assertIsNone(maintenance.initialize_app_database(self.db, onboarding=True))
        with patch.object(maintenance, 'PROGRAM_VERSION', '2.0.0'):
            backup = maintenance.initialize_app_database(self.db)
            self.assertIsNone(maintenance.initialize_app_database(self.db))
        self.assertNotEqual(backup.read_bytes()[:16], b'SQLite format 3\x00')
        with Database('demo-only', backup).session() as connection:
            self.assertEqual(connection.execute('SELECT step FROM onboarding_state').fetchone()[0], 'school')
            self.assertEqual(connection.execute('SELECT version FROM app_db_version').fetchone()[0],
                             maintenance.PROGRAM_VERSION)
        self.assertEqual(list(backup.parent.glob('*.db')), [backup])

    def test_legacy_backup_precedes_migration_and_failure_can_be_retried(self):
        self.db.initialize()
        with self.db.session(write=True) as connection:
            connection.execute('ALTER TABLE transcripts DROP COLUMN title')
            connection.execute('PRAGMA user_version=6')
        with patch.object(maintenance, '_snapshot', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(DatabaseError, '백업에 실패'):
                maintenance.initialize_app_database(self.db)
        with self.db.session() as connection:
            self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], 6)
        backup = maintenance.initialize_app_database(self.db)
        with Database('demo-only', backup).session() as connection:
            self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], 6)
        with self.db.session() as connection:
            self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
