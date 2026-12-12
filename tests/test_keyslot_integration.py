"""End-to-end checks with isolated synthetic DBs, including the gated migration."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from maeumnarae.core import key_manager as km, live_database as live, slot_management as slots, key_rotation, key_migration
from maeumnarae.core.database import DatabaseError
from maeumnarae.services.data_management import automatic_backup, backup_files, independent_backup


class IntegrationTests(TestCase):
    password = 'synthetic first password'
    changed = 'synthetic second password'
    restored = 'synthetic reset password'
    rotated = 'synthetic rotation password'

    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.path = self.root / 'source' / 'live.db'

    def open(self, secret, path=None, **kwargs):
        db = live.open_live_database(secret, path or self.path, **kwargs)
        self.addCleanup(db.lock)
        return db

    def restore(self, db, password, archive, secret, *, recovery=False, kind='full'):
        binding = db._binding
        peer = self.open(password, db.path)
        plan = backup_files.prepare_restore(db, archive, secret, recovery=recovery, expected_kind=kind)
        backup_files.apply_restore(db, plan, current_password=password)
        self.assertIsNone(peer._dek)
        self.assertIsNone(peer._process_lease)
        result = self.open(password, db.path)
        self.assertEqual(result._binding, binding)
        return result

    def test_new_user_and_handover(self):
        material = live.issue_recovery_material(self.password)
        self.open(self.password, create=True, recovery_material=material).lock()
        db = self.open(self.password)
        db.change_password(self.password, self.changed)
        slots.reset_password(self.path, material[1], self.restored)
        self.assertIsNone(db._dek)
        db = self.open(self.restored)
        with db.session(write=True) as con:
            con.execute("UPDATE school_settings SET counselor_name='previous',school_name='school',neis_api_key='private'")
            con.execute("INSERT INTO home_todos(title) VALUES('private')")
            con.execute("INSERT INTO transcripts(filename,roles,segments,title) VALUES('test.wav','{}','[]','transcript')")
            con.execute("INSERT INTO transcript_audio VALUES(1,0,?)", (b'audio',))
        automatic_backup.save_automatic_backup_settings(db, enabled=True, retain=3)
        before = Path(automatic_backup.run_automatic_backup(db)['path'])
        plan, code = key_rotation.prepare_rotation(db, self.restored, self.rotated)
        self.addCleanup(plan.close)
        key_rotation.confirm_rotation(db, self.restored, self.rotated, plan, code)
        db = self.open(self.rotated)
        db = self.restore(db, self.rotated, before, material[1], recovery=True)
        slots.verify_recovery(db, code)
        full = independent_backup.create(db, self.root / 'full.mnbak', self.changed)
        db = self.restore(db, self.rotated, full, self.changed)
        part = independent_backup.create(db, self.root / 'handover.mnbak', self.changed, kind='counseling_school')
        target_material = live.issue_recovery_material(self.password)
        target = self.open(self.password, self.root / 'other' / 'db.db', create=True, recovery_material=target_material)
        with target.session(write=True) as con:
            con.execute("UPDATE school_settings SET counselor_name='next',neis_api_key='own'")
            con.execute("INSERT INTO home_todos(title) VALUES('own task')")
        target = self.restore(target, self.password, part, self.changed, kind='counseling_school')
        slots.verify_recovery(target, target_material[1])
        with target.session() as con:
            self.assertEqual(tuple(con.execute('SELECT counselor_name,school_name,neis_api_key FROM school_settings').fetchone()),
                             ('next', 'school', 'own'))
            self.assertEqual([r[0] for r in con.execute('SELECT title FROM home_todos')], ['own task'])
            self.assertEqual(con.execute('SELECT content FROM transcript_audio').fetchone()[0], b'audio')

    def test_legacy_internal_conversion_and_restore(self):
        old = '1234'
        self.open(old, create=True, legacy=True).lock()
        db = self.open(old, legacy=True)
        with db.session(write=True) as con:
            con.execute("INSERT INTO home_todos(title) VALUES('preserved')")
        legacy = backup_files.create_local_backup(db)
        plan, code = key_migration.prepare(db, self.password)
        self.addCleanup(plan.close)
        db = key_migration.apply(db, plan, code)
        self.addCleanup(db.lock)
        slots.verify_recovery(db, code)
        with db.session() as con:
            self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'preserved')
        for path, credential in [(legacy, old), (self.root / 'new.mnbak', self.changed)]:
            if path != legacy:
                independent_backup.create(db, path, credential)
            with db.session(write=True) as con:
                con.execute('DELETE FROM home_todos')
            db = self.restore(db, self.password, path, credential)
            with db.session() as con:
                self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'preserved')

    def test_rotation_archive_prevents_blank_initialization(self):
        archive = self.path.with_name(self.path.name + '.before-rotation-example')
        archive.mkdir(parents=True)
        self.assertFalse(live.is_new_target(self.path))
        with self.assertRaises(DatabaseError):
            self.open(self.password, create=True)
        self.assertFalse(self.path.exists())

    def test_migration_requires_new_password_and_preserves_original_until_commit(self):
        db = self.open(self.password, create=True, legacy=True)
        for invalid in ('1234567', self.password):
            with self.assertRaises(ValueError):
                key_migration.prepare(db, invalid)
        plan, _ = key_migration.prepare(db, 'newpass8')
        self.assertNotIn('newpass8', repr(plan))
        plan.close()
        db.lock()
        self.assertFalse(live.has_key_files(self.path))
        self.open(self.password, legacy=True).lock()

    def test_restart_before_original_displacement(self):
        db = self.open('1234', create=True, legacy=True)
        plan, code = key_migration.prepare(db, self.password)
        self.addCleanup(plan.close)
        with patch.object(live, '_resume', side_effect=PermissionError), self.assertRaises(DatabaseError):
            key_migration.apply(db, plan, code)
        self.assertTrue(live.needs_previous_password(self.path))
        with self.assertRaises(DatabaseError):
            self.open(self.password, legacy=True, previous_password='wrong')
        reopened = self.open(self.password, legacy=True, previous_password='1234')
        slots.verify_recovery(reopened, code)
        self.assertFalse(live.migration_pending(self.path))
        with live.Database('1234', live._archive(self.path) / 'previous.db').session() as con:
            self.assertEqual(con.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_migration_rollback_and_restart(self):
        db = self.open('1234', create=True, legacy=True)
        with db.session(write=True) as con:
            con.execute("INSERT INTO home_todos(title) VALUES('original')")
        plan, code = key_migration.prepare(db, self.password)
        self.addCleanup(plan.close)
        with self.assertRaises(km.AuthenticationError):
            key_migration.apply(db, plan, km.generate_recovery_key())
        peer = self.open('1234', legacy=True)
        with self.assertRaisesRegex(DatabaseError, '다른 창'):
            key_migration.apply(db, plan, code)
        peer.lock()
        with db.session(write=True) as con:
            con.execute("INSERT INTO home_todos(title) VALUES('later')")
        with self.assertRaisesRegex(DatabaseError, '바뀌'):
            key_migration.apply(db, plan, code)
        self.assertFalse(live.has_key_files(self.path))
        plan.close()
        plan, code = key_migration.prepare(db, self.password)
        self.addCleanup(plan.close)
        move = live._move

        def interrupt(src, dst, **options):
            if dst == self.path:
                raise PermissionError()
            move(src, dst, **options)

        with patch.object(live, '_move', interrupt), self.assertRaises(DatabaseError):
            key_migration.apply(db, plan, code)
        self.assertTrue(db.is_locked)
        self.assertFalse(live.is_new_target(self.path))
        with self.assertRaises((DatabaseError, km.KeyManagerError)):
            self.open('wrong', legacy=True)
        reopened = self.open(self.password, legacy=True)
        slots.verify_recovery(reopened, code)
        with reopened.session() as con:
            self.assertEqual([r[0] for r in con.execute('SELECT title FROM home_todos ORDER BY id')],
                             ['original', 'later'])

    def test_damage_never_reinitializes(self):
        self.open(self.password, create=True).lock()
        for path in (live.slots_path(self.path), self.path):
            original = path.read_bytes()
            damaged = original[:-64] + bytes(64)
            path.write_bytes(damaged)
            with self.assertRaises((DatabaseError, km.KeyManagerError)):
                self.open(self.password)
            self.assertEqual(path.read_bytes(), damaged)
            self.assertFalse(live.is_new_target(self.path))
            path.write_bytes(original)
