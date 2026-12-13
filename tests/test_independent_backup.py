import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from maeumnarae.core import key_manager as km, backup_keys as keys, live_database as live
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.repositories.home.home_repo import HomeRepository
from maeumnarae.services.data_management import independent_backup as service, backup_container as container
from maeumnarae.services.data_management import partial_backup as partial
from maeumnarae.services.data_management import backup_catalog as catalog
from maeumnarae.services.data_management.partial_backup_files import read_rows, stream_data
from maeumnarae.services.data_management.backup_io import BackupOperation, BackupCancelled, clean_abandoned_workspaces


class IndependentBackupTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.password = 'synthetic operating password'
        self.backup_password = 'separate synthetic backup password'
        self.db = live.open_live_database(self.password, self.root / 'live.db', create=True)
        self.addCleanup(self.db.lock)
        HomeRepository(self.db)._ensure_storage()
        with self.db.session(write=True) as con:
            con.execute("UPDATE school_settings SET school_name='synthetic school', counselor_name='synthetic teacher', neis_api_key='synthetic token'")
            con.execute("INSERT INTO home_todos(title) VALUES('synthetic personal task')")
            con.execute("INSERT INTO students(id,name,grade,classroom,guardian_contact,notes,created_at,updated_at) VALUES(1,'synthetic student',1,'1','','','2026-01-01','2026-01-01')")
            con.execute("INSERT INTO counseling_cases(id,student_id,title,created_at,updated_at) VALUES(1,1,'synthetic case','2026-01-01','2026-01-01')")
            con.execute("INSERT INTO counseling(id,student_id,case_id,starts_at,duration_minutes,category,status,title,content_markdown,follow_up,created_at,updated_at) VALUES(1,1,1,'2026-01-01',30,'','completed','synthetic journal','synthetic content','','2026-01-01','2026-01-01')")
            con.execute("INSERT INTO journal_attachments(id,counseling_id,filename,content,created_at) VALUES(1,1,'synthetic.bin',?,'2026-01-01')", (b'attachment' * 1000,))
            con.execute("INSERT INTO transcripts(filename,roles,segments,title) VALUES('synthetic.wav','{}','[]','synthetic recording')")
            for part in range(3):
                con.execute('INSERT INTO transcript_audio VALUES(1,?,?)', (part, bytes([part]) * (1024 * 128)))
            con.execute("UPDATE sqlite_sequence SET seq=99 WHERE name='transcripts'")
        self.original = self.db.path.read_bytes(), live.slots_path(self.db.path).read_bytes()

    def create(self, kind='full', **kwargs):
        path = self.root / f'{kind}-{len(list(self.root.glob("*.mnbak")))}.mnbak'
        return service.create(self.db, path, self.backup_password, kind=kind, **kwargs)

    def inspect(self, path, credential=None, recovery=False):
        ctx, db = container.inspect(path, self.root / (path.stem + '-check.db'),
                                     credential or self.backup_password, BackupOperation(), recovery=recovery)
        self.addCleanup(db.lock)
        return ctx, db

    def test_catalog_travels_with_partial_backup(self):
        path = service.create(self.db, None, self.backup_password, kind='personal')
        self.assertFalse(path.with_suffix('.mnbak.json').exists())
        renamed = path.rename(path.with_name('renamed.mnbak'))
        item, = catalog.list_backups(self.db)
        self.assertEqual(item['name'], renamed.name)
        self.assertEqual(item['kind_code'], 'personal')
        self.assertEqual(item['reason_code'], 'manual')
        self.assertEqual(item['source_id'], catalog.database_id(self.db))
        self.assertEqual(item['created_at'], self.inspect(renamed)[0]['created_at'])
        renamed.write_bytes(b'invalid')
        self.assertFalse(catalog.list_backups(self.db)[0]['managed'])

    def test_full_independent_keys_data_and_sequences(self):
        paths = [self.create(), self.create()]
        handles = [self.inspect(path)[1] for path in paths]
        all_keys = [self.db._dek, *[db._dek for db in handles]]
        self.assertEqual(len(set(all_keys)), 3)
        for index, db in enumerate([self.db, *handles]):
            for key_index, key in enumerate(all_keys):
                if key_index != index:
                    probe = Database._from_dek(key, db.path)
                    try:
                        with self.assertRaises(DatabaseError):
                            probe._connect()
                    finally:
                        probe.lock()
        for db in handles:
            with db.session() as con, self.db.session() as source:
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertNotIn('hw_key_binding', tables)
                self.assertEqual(con.execute("SELECT seq FROM sqlite_sequence WHERE name='transcripts'").fetchone()[0], 99)
                for table in partial._check_schema(source):
                    names = ','.join(f'"{c}"' for c in partial.COLUMNS[table])
                    self.assertEqual([tuple(r) for r in con.execute(f'SELECT {names} FROM "{table}" ORDER BY rowid')],
                                     [tuple(r) for r in source.execute(f'SELECT {names} FROM "{table}" ORDER BY rowid')])
        self.assertEqual((self.db.path.read_bytes(), live.slots_path(self.db.path).read_bytes()), self.original)

    def test_partial_classification_and_audio(self):
        for kind in ('personal', 'counseling_school'):
            path = self.create(kind)
            ctx, db = self.inspect(path)
            with ZipFile(path) as z:
                metadata = keys.internal_metadata(ctx, z.read('keyslots.json'))
            with db.session() as con, self.db.session() as source:
                data, _ = read_rows(con, kind, BackupOperation(), authenticated_metadata=metadata)
                expected = stream_data(source, kind)
                self.assertEqual(set(data), partial._tables(kind))
                for table in data:
                    actual = None if data[table] is None else [list(r) for r in data[table]]
                    wanted = None if expected[table] is None else [list(r) for r in expected[table]]
                    self.assertEqual(actual, wanted, table)
                if kind == 'counseling_school':
                    self.assertEqual([tuple(r) for r in con.execute('SELECT * FROM transcript_audio ORDER BY part')],
                                     [tuple(r) for r in source.execute('SELECT * FROM transcript_audio ORDER BY part')])
        self.assertEqual((self.db.path.read_bytes(), live.slots_path(self.db.path).read_bytes()), self.original)

    def test_backup_only_recovery_and_reuse_reauthentication(self):
        code = km.generate_recovery_key()
        path = self.create(recovery_key=code)
        _, db = self.inspect(path, code, True)
        self.assertNotEqual(db._dek, self.db._dek)
        with self.assertRaises(DatabaseError):
            service.create(self.db, self.root / 'bad.mnbak', self.backup_password, reuse_current=True)
        reused = service.create(self.db, self.root / 'reuse.mnbak', self.password, reuse_current=True)
        _, db = self.inspect(reused, self.password)
        self.assertNotEqual(db._dek, self.db._dek)

    def test_cancel_space_limit_and_publish_failure_preserve_last_backup(self):
        good = self.create()
        original = good.read_bytes()
        operation = BackupOperation()
        operation.cancel()
        with self.assertRaises(BackupCancelled):
            self.create(operation=operation)
        for target, side_effect in ((service, 'require_space'), (live, '_move')):
            with patch.object(target, side_effect, side_effect=OSError()):
                with self.assertRaises(DatabaseError):
                    self.create()
        with patch.object(container, 'MAX_BACKUP_BYTES', 1):
            with self.assertRaises(DatabaseError):
                self.create()
        with patch('maeumnarae.services.data_management.backup_container.os.fsync', side_effect=OSError()):
            with self.assertRaises(DatabaseError):
                self.create()
        with patch('maeumnarae.services.data_management.partial_backup_files.MAX_ROW_BYTES', 64):
            with self.assertRaises(DatabaseError):
                self.create('counseling_school')
        self.assertEqual(list(self.root.glob('*.mnbak')), [good])
        self.assertEqual(good.read_bytes(), original)
        self.assertFalse(list((self.root / '.work').glob('backup-work-*')))
        with self.assertRaises(DatabaseError):
            service.create(self.db, good, self.backup_password)

    def test_cancel_during_copy_and_abandoned_cleanup(self):
        operation = BackupOperation()
        step = operation.step
        def cancel_on_copy(phase, **kwargs):
            if '복사' in phase:
                operation.cancel()
            step(phase, **kwargs)
        operation.step = cancel_on_copy
        with self.assertRaises(BackupCancelled):
            self.create(operation=operation)
        self.assertFalse(list(self.root.glob('*.mnbak')))
        abandoned = self.root / '.work' / 'backup-work-abandoned'
        abandoned.mkdir()
        (abandoned / '.lock').write_bytes(b'1')
        (abandoned / '.ready').touch()
        (abandoned / 'encrypted.db').write_bytes(b'synthetic incomplete')
        clean_abandoned_workspaces(abandoned.parent)
        self.assertFalse(abandoned.exists())

    def test_process_exit_workspace_is_cleaned_without_touching_active_workspace(self):
        from maeumnarae.services.data_management.backup_io import BackupWorkspace
        code = '''import os,sys
from pathlib import Path
from maeumnarae.services.data_management.backup_io import BackupWorkspace
w=BackupWorkspace(None,root=Path(sys.argv[1]))
(w.path/'candidate.mnbak').write_bytes(b'synthetic unfinished encrypted container')
os._exit(0)
'''
        root = self.root / 'crash-work'
        with BackupWorkspace(self.db, root=root) as active:
            result = subprocess.run([sys.executable, '-c', code, str(root)], timeout=20, capture_output=True)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(len(list(root.glob('backup-work-*'))), 2)
            clean_abandoned_workspaces(root)
            self.assertEqual(list(root.glob('backup-work-*')), [active])

    def test_release_gate_and_locked_source(self):
        self.assertFalse(service.RELEASED)
        self.db.lock()
        with self.assertRaises(DatabaseError):
            self.create()

    def test_cancel_at_publication_boundary_and_competing_destination(self):
        destination = self.root / 'final.mnbak'
        operation = BackupOperation()
        step = operation.step

        def cancel_before(phase, **kwargs):
            if kwargs.get('cancelable') is False:
                operation.cancel()
            step(phase, **kwargs)

        operation.step = cancel_before
        with self.assertRaises(BackupCancelled):
            service.create(self.db, destination, self.backup_password, operation=operation)
        self.assertFalse(destination.exists())

        move = live._move
        def compete(src, dst):
            operation.cancel()
            self.assertFalse(operation.event.is_set())
            dst.write_bytes(b'other file')
            move(src, dst)

        operation = BackupOperation()
        with patch.object(live, '_move', side_effect=compete), self.assertRaises(DatabaseError):
            service.create(self.db, destination, self.backup_password, operation=operation)
        self.assertEqual(destination.read_bytes(), b'other file')
        self.assertFalse(list((self.root / '.work').glob('backup-work-*')))
        self.assertEqual((self.db.path.read_bytes(), live.slots_path(self.db.path).read_bytes()), self.original)

    def test_wal_rows_are_included(self):
        connection = self.db._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.execute('PRAGMA wal_autocheckpoint=0')
            connection.execute("INSERT INTO home_todos(title) VALUES('WAL-only synthetic task')")
            self.assertTrue(Path(str(self.db.path) + '-wal').exists())
            _, probe = self.inspect(self.create())
            with probe.session() as con:
                self.assertEqual(con.execute("SELECT count(*) FROM home_todos WHERE title='WAL-only synthetic task'").fetchone()[0], 1)
        finally:
            connection.close()


from unittest import IsolatedAsyncioTestCase


class BackupPageTests(IsolatedAsyncioTestCase):
    async def test_interrupted_save(self):
        from nicegui import run, ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.data_management import independent_backup_view as module
        with TemporaryDirectory() as folder:
            root = Path(folder)
            db = live.open_live_database('synthetic ui operating password', root / 'live.db', create=True)
            try:
                async with user_simulation() as user:
                    views = []
                    @ui.page('/')
                    def page():
                        views.append(module.IndependentBackupView(db, preview=True))
                    client = await user.open('/')
                    view = views[-1]
                    view.open()
                    view.password.value = view.repeat.value = 'synthetic backup password'
                    with patch.object(run, 'io_bound', return_value=None):
                        await view.save()
                    self.assertFalse(user.notify.contains('백업 파일을 이 컴퓨터에 저장했습니다.'))
                    self.assertFalse(list((root / 'backups').glob('*.mnbak')))
                    self.assertFalse(list(root.rglob('backup-work-*')))
                    self.assertFalse(view.working)
                    self.assertEqual(view.password.value, '')
                    client.delete()
            finally:
                db.lock()

    async def test_legacy_gate_and_local_slot_backup(self):
        import asyncio
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.data_management.independent_backup_view import IndependentBackupView
        with TemporaryDirectory() as folder:
            root = Path(folder)
            db = live.open_live_database('synthetic ui operating password', root / 'live.db', create=True)
            HomeRepository(db)._ensure_storage()
            try:
                with self.assertRaises(DatabaseError):
                    IndependentBackupView(Database('synthetic legacy', root / 'unused.db'))
                async with user_simulation() as user:
                    views = []
                    finished = asyncio.Event()
                    def page():
                        view = IndependentBackupView(db, on_change=finished.set)
                        views.append(view)
                        ui.button('내보내기', on_click=view.open)
                    ui.page('/')(page)
                    client = await user.open('/')
                    view = views[-1]
                    user.find(kind=ui.button, content='내보내기').click()
                    user.find(kind=ui.input, content='백업 비밀번호 (8글자 이상)').type('cancelled secret')
                    user.find(kind=ui.button, content='닫기').click()
                    self.assertEqual(view.password.value, '')
                    user.find(kind=ui.button, content='내보내기').click()
                    user.find(kind=ui.input, content='백업 비밀번호 (8글자 이상)').type('backup88')
                    user.find(kind=ui.input, content='백업 비밀번호 확인').type('backup88')
                    view.recovery.value = True
                    code = view.recovery_code
                    self.assertTrue(code)
                    self.assertFalse(view.save_button.enabled)
                    await view.save()
                    self.assertFalse(list((root / 'backups').glob('*.mnbak')))
                    user.find('복구 키 PDF 내려받기').click()
                    guide = (await user.download.next(timeout=10)).content
                    self.assertTrue(guide.startswith(b'%PDF-'))
                    self.assertFalse(view.save_button.enabled)
                    user.find('복구 키 PDF를 안전한 곳에 저장했습니다.').click()
                    self.assertTrue(view.save_button.enabled)
                    view.recovery.value = False
                    view.recovery.value = True
                    self.assertNotEqual(code, view.recovery_code)
                    self.assertFalse(view.save_button.enabled)
                    code = view.recovery_code
                    user.find('복구 키 PDF 내려받기').click()
                    self.assertNotEqual((await user.download.next(timeout=10)).content, guide)
                    user.find('복구 키 PDF를 안전한 곳에 저장했습니다.').click()
                    with patch.object(ui.download, 'from_url') as download:
                        user.find(kind=ui.button, content='전체 백업 생성').click()
                        await asyncio.wait_for(finished.wait(), timeout=20)
                        self.assertFalse(view.dialog.value)
                        download.assert_not_called()
                    self.assertTrue(user.notify.contains('백업 파일을 이 컴퓨터에 저장했습니다.'))
                    self.assertIsNone(view.recovery_code)
                    self.assertEqual(view.password.value, '')
                    paths = list((root / 'backups').glob('*.mnbak'))
                    self.assertEqual(len(paths), 1)
                    self.assertRegex(paths[0].name, r'^사용자요청-수동-전체-[0-9]{14}\.mnbak$')
                    ctx, probe = container.inspect(paths[0], root / 'recovered.db', code, BackupOperation(), recovery=True)
                    probe.lock()
                    client.delete()
            finally:
                db.lock()

    async def test_failure_never_reports_saved(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.data_management.independent_backup_view import IndependentBackupView
        with TemporaryDirectory() as folder:
            db = live.open_live_database('synthetic ui operating password', Path(folder) / 'live.db', create=True)
            try:
                async with user_simulation() as user:
                    views = []
                    def page():
                        views.append(IndependentBackupView(db, preview=True))
                    ui.page('/')(page)
                    client = await user.open('/')
                    view = views[-1]
                    view.open()
                    view.password.value = view.repeat.value = 'synthetic backup password'
                    with patch.object(service, 'create', side_effect=DatabaseError('synthetic failure')):
                        await view.save()
                    self.assertFalse(user.notify.contains('백업 파일을 이 컴퓨터에 저장했습니다.'))
                    self.assertEqual(view.password.value, '')
                    self.assertFalse(list(Path(folder).rglob('*.mnbak')))
                    client.delete()
            finally:
                db.lock()
