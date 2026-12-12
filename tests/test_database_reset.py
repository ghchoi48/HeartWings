from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import patch

from maeumnarae.core import live_database as live, slot_management, key_rotation
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management import backup_files, database_maintenance as maintenance
from maeumnarae.services.data_management.backup_catalog import list_backups


class ResetTests(TestCase):
    password = 'test password'

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'test.db'
        material = live.issue_recovery_material(self.password)
        self.code = material[1]
        self.db = self.open(create=True, recovery_material=material)
        with self.db.session(write=True) as con:
            con.execute("INSERT INTO home_todos(title) VALUES('personal')")
            con.execute("INSERT INTO students(id,name,grade,classroom,guardian_contact,notes,created_at,updated_at) "
                        "VALUES(1,'student',1,'1','','','2026-01-01','2026-01-01')")

    def open(self, **kwargs):
        db = live.open_live_database(self.password, self.path, **kwargs)
        self.addCleanup(db.lock)
        return db

    def test_full_reset_then_initial_restore(self):
        other = self.open()
        older = maintenance.create_managed_backup(self.db, 'automatic')
        backup = maintenance.reset_database(self.db)
        self.assertTrue(self.db.is_locked and other.is_locked)
        self.assertTrue(live.is_new_target(self.path))
        self.assertFalse(live.has_key_files(self.path))
        self.assertTrue(older.is_file())
        self.assertRegex(backup.name, r'^전체초기화전-자동-전체-\d{14}\.mnbak$')
        target = Database('context', self.path)
        self.assertEqual({i['reason_code'] for i in list_backups(target)}, {'before-reset', 'automatic'})
        prepared = backup_files.prepare_restore(target, backup, self.code, allow_missing=True,
                                                initial=True, recovery=True)
        self.password = 'replacement password'
        backup_files.apply_restore(target, prepared, new_password=self.password)
        with self.open().session() as con:
            self.assertEqual(con.execute('SELECT name FROM students').fetchone()[0], 'student')
            self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'personal')

    def test_rotation_original_is_preserved(self):
        new = 'replacement password'
        plan, code = key_rotation.prepare_rotation(self.db, self.password, new)
        self.addCleanup(plan.close)
        key_rotation.confirm_rotation(self.db, self.password, new, plan, code)
        self.password = new
        backup = maintenance.reset_database(self.open())
        self.assertTrue(live.is_new_target(self.path))
        previous, = backup.with_suffix('.archives').glob('*.before-rotation-*/previous.db')
        self.assertTrue(live.slots_path(previous).is_file())
        self.open(create=True)

    def test_failed_backup_or_verification_preserves_live_pair(self):
        for owner, method in ((maintenance, 'create_managed_backup'), (backup_files, 'prepare_restore')):
            with patch.object(owner, method, side_effect=DatabaseError('failed')), self.assertRaises(DatabaseError):
                maintenance.reset_database(self.db)
            self.assertFalse(self.db.is_locked)
            self.open().lock()

    def test_missing_recovery_key_stops_full_reset(self):
        slot_management.remove_recovery(self.db, self.password)
        with self.assertRaisesRegex(DatabaseError, '복구 키'):
            maintenance.reset_database(self.db)
        self.open().lock()

    def test_failed_db_removal_rolls_back_slots(self):
        unlink = Path.unlink
        def fail(path, *args, **kwargs):
            if path == self.path:
                raise PermissionError
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', fail), self.assertRaises(DatabaseError):
            maintenance.reset_database(self.db)
        self.assertTrue(live.slots_path(self.path).exists())
        self.open().lock()

    def test_interrupted_reset_before_db_removal(self):
        self.db.lock()
        live.slots_path(self.path).rename(live.reset_slots_path(self.path))
        slot_management.verify_recovery(self.open(), self.code)
        self.assertTrue(live.slots_path(self.path).exists())

    def test_interrupted_reset_after_db_removal(self):
        unlink = Path.unlink
        def interrupt(path, *args, **kwargs):
            if path == live.reset_slots_path(self.path):
                raise PermissionError
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', interrupt), self.assertRaises(DatabaseError):
            maintenance.reset_database(self.db)
        self.assertTrue(self.db.is_locked)
        self.assertTrue(live.is_new_target(self.path))
        self.open(create=True)
        self.assertFalse(live.reset_slots_path(self.path).exists())
        self.assertTrue(list((self.path.parent / 'backups').glob('전체초기화전-*.mnbak')))

    def test_partial_resets_preserve_credentials_and_other_scope(self):
        slots = live.slots_path(self.path).read_bytes()
        maintenance.soft_reset_database(self.db, 'new counselor')
        self.assertTrue(self.db.is_locked)
        db = self.open()
        slot_management.verify_recovery(db, self.code)
        with db.session(write=True) as con:
            self.assertEqual(con.execute('SELECT name FROM students').fetchone()[0], 'student')
            self.assertEqual(con.execute('SELECT count(*) FROM home_todos').fetchone()[0], 0)
            con.execute("INSERT INTO home_todos(title) VALUES('new task')")
        maintenance.reset_counseling_data(db)
        self.assertTrue(db.is_locked)
        db = self.open()
        slot_management.verify_recovery(db, self.code)
        self.assertEqual(live.slots_path(self.path).read_bytes(), slots)
        with db.session() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM students').fetchone()[0], 0)
            self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'new task')
            self.assertEqual(con.execute('SELECT counselor_name FROM school_settings').fetchone()[0], 'new counselor')


class ResetPageTests(IsolatedAsyncioTestCase):
    async def test_confirm_reset_and_return_to_onboarding(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.application import register_page
        from maeumnarae.views.settings.database_settings_view import build_database_settings

        with TemporaryDirectory() as folder, patch(
                'maeumnarae.views.shell.update_notification.fetch_update', return_value=None):
            path = Path(folder) / 'test.db'
            password = 'test password'
            db = live.open_live_database(password, path, create=True,
                                         recovery_material=live.issue_recovery_material(password))
            try:
                async with user_simulation() as user:
                    register_page(path, keyslots=True)
                    @ui.page('/settings')
                    def settings():
                        build_database_settings(db)

                    client = await user.open('/settings')
                    user.find(kind=ui.button, content='DB 전체 초기화').click()
                    await user.should_see('현재 마음나래 복구 키가 필요합니다')
                    user.find('백업 후 전체 초기화').click()
                    await user.should_see('DB 파일 삭제 확인에 체크해 주세요.')
                    self.assertTrue(path.is_file())
                    user.find('백업 검증이 끝나면 현재 DB를 삭제하고 처음부터 시작하겠습니다.').click()
                    user.find('백업 후 전체 초기화').click()
                    await user.should_see('1 / 5 · DB 비밀번호 설정', retries=150)
                    self.assertTrue(db.is_locked)
                    self.assertTrue(live.is_new_target(path))
                    client.delete()
            finally:
                db.lock()
