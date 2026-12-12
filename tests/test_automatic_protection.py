from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from maeumnarae.core import backup_keys, live_database as live, key_manager as km
from maeumnarae.core.database import DatabaseError
from maeumnarae.services.data_management import automatic_backup as auto, external_backup as external
from maeumnarae.services.data_management import backup_files as files
from maeumnarae.services.data_management.backup_catalog import list_backups
from maeumnarae.services.data_management.backup_io import BackupOperation


class AutomaticProtectionTests(TestCase):
    password = 'synthetic auto password'
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        material = live.issue_recovery_material(self.password)
        self.code = material[1]
        self.path = self.root / 'live' / 'db.db'
        self.db = live.open_live_database(self.password, self.path, create=True, recovery_material=material)
        self.addCleanup(self.db.lock)
        self.change('first')

    def change(self, title):
        with self.db.session(write=True) as con:
            con.execute('INSERT INTO home_todos(title) VALUES(?)', (title,))

    def create(self, day):
        result = auto.run_automatic_backup(self.db, now=self.now + timedelta(days=day))
        self.assertEqual(result['status'], 'created', result)
        return Path(result['path'])

    def test_busy_session_skips_backups_and_allows_reentry(self):
        with ThreadPoolExecutor(max_workers=1) as worker:
            with self.db.session_guard():
                with self.db.session_guard(blocking=False) as acquired:
                    self.assertTrue(acquired)
                for run in (auto.run_automatic_backup, external.retry_external_backup):
                    result = worker.submit(run, self.db).result(timeout=3)
                    self.assertEqual(result, {'status': 'skipped'})

    def test_schedule_external_prune_and_restore(self):
        auto.save_automatic_backup_settings(self.db, enabled=True, retain=1)
        external.save_external_backup_settings(self.db, enabled=True, root=self.root, retain=1)
        first = self.create(0)
        with ZipFile(first) as z:
            slots = z.read('keyslots.json')
        _, key = backup_keys.unlock(slots, self.code, recovery=True)
        self.assertNotEqual(key, self.db._dek)
        with self.assertRaises(km.AuthenticationError):
            backup_keys.unlock(slots, self.password)
        with self.assertRaises(km.AuthenticationError):
            backup_keys.unlock(slots, km.generate_recovery_key(), recovery=True)
        copy = Path(external.external_backup_state(self.db)['last_path'])
        self.assertEqual(first.name, '정기백업-자동-전체-20261201000000.mnbak')
        self.assertEqual(copy.name, first.name)
        self.assertEqual(copy.read_bytes(), first.read_bytes())
        self.assertEqual(copy.suffix, '.mnbak')
        self.assertEqual(auto.run_automatic_backup(self.db, now=self.now)['status'], 'not_due')
        self.assertEqual(auto.run_automatic_backup(self.db, now=self.now + timedelta(days=1))['status'], 'unchanged')
        self.db.lock()
        self.assertEqual(auto.run_automatic_backup(self.db)['status'], 'skipped')
        self.db = live.open_live_database(self.password, self.path)
        self.addCleanup(self.db.lock)
        self.assertEqual(auto.automatic_backup_state(self.db)['retain'], 1)
        self.change('second')
        second = self.create(1)
        with ZipFile(second) as z:
            _, key2 = backup_keys.unlock(z.read('keyslots.json'), self.code, recovery=True)
        self.assertEqual(len({key, key2, self.db._dek}), 3)
        self.assertFalse(first.exists())
        self.assertFalse(copy.exists())
        self.assertEqual(external.retry_external_backup(self.db, retry=True)['status'], 'unchanged')
        self.change('third')
        plan = files.prepare_restore(self.db, Path(external.external_backup_state(self.db)['last_path']),
                                     self.code, recovery=True)
        safety = files.apply_restore(self.db, plan, current_password=self.password)
        self.assertRegex(safety.name, r'^전체복원전-자동-전체-[0-9]{14}\.mnbak$')
        self.db = live.open_live_database(self.password, self.path)
        self.addCleanup(self.db.lock)
        with self.db.session() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM home_todos').fetchone()[0], 2)
        plan = files.prepare_restore(self.db, safety, self.code, recovery=True)
        files.apply_restore(self.db, plan, current_password=self.password)
        self.db = live.open_live_database(self.password, self.path)
        self.addCleanup(self.db.lock)
        with self.db.session() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM home_todos').fetchone()[0], 3)
        self.change('fourth')
        self.create(2)
        self.assertTrue(safety.exists())

    def test_removed_recovery_blocks_restore_and_new_backup(self):
        from maeumnarae.core import slot_management
        path = self.create(0)
        slot_management.remove_recovery(self.db, self.password)
        self.change('second')
        plan = files.prepare_restore(self.db, path, self.code, recovery=True)
        with self.assertRaises(DatabaseError):
            files.apply_restore(self.db, plan, current_password=self.password)
        with self.db.session() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM home_todos').fetchone()[0], 2)
        self.assertEqual(auto.run_automatic_backup(self.db, now=self.now + timedelta(days=1))['status'], 'failed')
        self.assertEqual([item['name'] for item in list_backups(self.db)], [path.name])

    def test_reissue_and_external_retry(self):
        from maeumnarae.core import slot_management
        auto.save_automatic_backup_settings(self.db, enabled=True, retain=1)
        disk = self.root / 'disk'
        disk.mkdir()
        external.save_external_backup_settings(self.db, enabled=True, root=disk, retain=1)
        offline = disk.rename(self.root / 'offline')
        first = self.create(0)
        self.assertTrue(external.external_backup_state(self.db)['last_error'])
        offline.rename(disk)
        result = auto.run_automatic_backup(self.db, now=self.now, retry=True)
        self.assertEqual(result['external']['status'], 'copied')
        material = slot_management.prepare_recovery(self.db, self.password)
        slot_management.confirm_recovery(self.db, self.password, *material)
        second = self.create(1)
        self.assertTrue(first.exists())
        files.prepare_restore(self.db, first, self.code, recovery=True).close()
        files.prepare_restore(self.db, second, material[1], recovery=True).close()
        with self.assertRaises(DatabaseError):
            files.prepare_restore(self.db, first, material[1], recovery=True)

    def test_legacy_scheduled(self):
        self.db.lock()
        self.db = live.open_live_database('1234', self.root / 'old.db', legacy=True, create=True)
        self.addCleanup(self.db.lock)
        self.assertIsNone(self.db.binding_id)
        self.assertFalse(self.db.has_recovery_key)
        path = self.create(0)
        with ZipFile(path) as z:
            slots = z.read('keyslots.json')
        self.assertEqual(backup_keys.parse(slots)['slots'][0]['type'], 'legacy-backup')
        files.prepare_restore(self.db, path, '1234').close()

    def test_process_restart(self):
        import subprocess
        import sys
        auto.save_automatic_backup_settings(self.db, enabled=True, retain=3)
        first = self.create(0)
        self.db.lock()
        script = """
import sys
from pathlib import Path
from datetime import datetime, timezone
from maeumnarae.core.live_database import open_live_database
from maeumnarae.services.data_management.automatic_backup import automatic_backup_state, run_automatic_backup
db = open_live_database(sys.stdin.read(), Path(sys.argv[1]))
try:
    state = automatic_backup_state(db)
    assert state['enabled'] and state['retain'] == 3 and state['last_backup'] == sys.argv[2]
    with db.session(write=True) as con:
        con.execute("INSERT INTO home_todos(title) VALUES('restart')")
    result = run_automatic_backup(db, now=datetime(2026, 12, 2, tzinfo=timezone.utc))
    assert result['status'] == 'created', result
finally:
    db.lock()
"""
        subprocess.run([sys.executable, '-c', script, str(self.path), first.name],
                       input=self.password, text=True, check=True, timeout=45)
        self.db = live.open_live_database(self.password, self.path)
        self.addCleanup(self.db.lock)
        latest = auto.automatic_backup_state(self.db)['last_backup']
        self.assertNotEqual(first.name, latest)
        files.prepare_restore(self.db, first.parent / latest, self.code, recovery=True).close()

    def test_broken_protection(self):
        slot = live.slots_path(self.path)
        for value in (b'{}', None):
            if value:
                slot.write_bytes(value)
            else:
                slot.unlink()
            self.assertEqual(auto.run_automatic_backup(self.db, retry=True)['status'], 'failed')
            self.assertFalse(list_backups(self.db))

    def test_cancel_during_creation(self):
        class Cancel(BackupOperation):
            def step(self, phase, **kwargs):
                if '백업 파일을 확인' in phase:
                    self.cancel()
                super().step(phase, **kwargs)
        op = Cancel()
        result = auto.run_automatic_backup(self.db, operation=op)
        self.assertTrue(op.event.is_set())
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(list_backups(self.db))
        self.assertNotIn('last_success', auto.automatic_backup_state(self.db))
