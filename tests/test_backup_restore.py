import json
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from maeumnarae.core import live_database as live, key_manager as km
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management import backup_files as files, independent_backup as backup
from maeumnarae.services.data_management.backup_io import BackupCancelled, BackupOperation
from maeumnarae.services.data_management.partial_backup import create_partial_backup
from maeumnarae.services.data_management.restore_source import open_source


class RestoreTests(TestCase):
    password = 'synthetic source password'
    secret = 'synthetic independent password'
    current = 'synthetic target password'

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = live.open_live_database(self.password, self.root / 'a' / 'source.db',
                                              legacy=True, create=True)
        self.addCleanup(self.source.lock)
        self.code = km.generate_recovery_key()
        with self.source.session(write=True) as con:
            con.execute("UPDATE school_settings SET school_name='source school', counselor_name='source name'")
            con.execute("INSERT INTO home_todos(title) VALUES('source task')")
            con.execute("INSERT INTO transcripts(filename,roles,segments,title) VALUES('test.wav','{}','[]','source audio')")
            con.execute("INSERT INTO transcript_audio VALUES(1,0,?)", (b'synthetic audio',))
            con.execute("UPDATE sqlite_sequence SET seq=81 WHERE name='transcripts'")

    def make(self, kind='full', version=None):
        path = self.root / f'{kind}-{version}.db'
        if version == 2:
            path.write_bytes(create_partial_backup(self.source, kind))
        elif version:
            files.create_local_backup(self.source, kind=kind).rename(path)
        else:
            backup.create(self.source, path.with_suffix('.mnbak'), self.secret,
                          kind=kind, recovery_key=self.code).rename(path)
        return path

    def test_detect_six_formats(self):
        for kind, version in [('full', 1), ('personal', 2), ('counseling_school', 3),
                              ('full', None), ('personal', None), ('counseling_school', None)]:
            path = self.make(kind, version)
            if version:
                path = path.rename(path.with_suffix('.mnbak'))
            with self.subTest(kind=kind, version=version), open_source(
                    path, self.password if version else self.secret, BackupOperation()) as (db, info, metadata):
                self.assertEqual(info['kind'], kind)
                self.assertEqual(info['payload_version'], version or (1 if kind == 'full' else 3))
                self.assertEqual(bool(metadata), not version)
                with db.session() as con:
                    self.assertEqual(con.execute('PRAGMA query_only').fetchone()[0], 1)

    def test_untrusted_schema(self):
        path = self.make('full', 1)
        db = Database(self.password, path)
        for statement in ('CREATE VIEW unsupported AS SELECT 1',
                          'CREATE TRIGGER unsupported AFTER INSERT ON students BEGIN SELECT 1; END'):
            with db.session(write=True) as con:
                con.execute(statement)
            with self.assertRaises(DatabaseError), open_source(path, self.password, BackupOperation()):
                self.fail()
            with db.session(write=True) as con:
                con.execute('DROP ' + statement.split()[1] + ' unsupported')
        db.lock()

    def test_credentials(self):
        path = self.make()
        with open_source(path, self.code, BackupOperation(), recovery=True) as (_, info, _):
            self.assertEqual(info['kind'], 'full')
        original = path.read_bytes()
        with patch.object(Database, 'open_backup', side_effect=AssertionError('legacy fallback')):
            for secret, recovery in [(self.password, False), (km.generate_recovery_key(), True)]:
                with self.assertRaises(DatabaseError), open_source(path, secret, BackupOperation(), recovery=recovery):
                    self.fail()
            path.write_bytes(original[:-1])
            with self.assertRaises(DatabaseError), open_source(path, self.secret, BackupOperation()):
                self.fail()
        legacy = self.make('personal', 2)
        with self.assertRaises(DatabaseError), open_source(legacy, self.password, BackupOperation(), recovery=True):
            self.fail()

    def target(self, name='b'):
        path = self.root / name / 'target.db'
        data, code = live.issue_recovery_material(self.current)
        db = live.open_live_database(self.current, path, create=True, recovery_material=(data, code))
        self.addCleanup(db.lock)
        with db.session(write=True) as con:
            con.execute("UPDATE school_settings SET school_name='target school', counselor_name='target name'")
            con.execute("INSERT INTO home_todos(title) VALUES('target task')")
        return db, code

    def assert_target(self, db, code, kind):
        from maeumnarae.core.slot_management import verify_recovery
        reopened = live.open_live_database(self.current, db.path)
        verify_recovery(reopened, code)
        self.addCleanup(reopened.lock)
        with reopened.session() as con:
            school, name = con.execute('SELECT school_name,counselor_name FROM school_settings').fetchone()
            self.assertEqual(school, 'target school' if kind == 'personal' else 'source school')
            self.assertEqual(name, 'target name' if kind == 'counseling_school' else 'source name')
            self.assertEqual([r[0] for r in con.execute('SELECT title FROM home_todos')],
                             ['target task'] if kind == 'counseling_school' else ['source task'])
            audio = [r[0] for r in con.execute('SELECT content FROM transcript_audio')]
            self.assertEqual(audio, [] if kind == 'personal' else [b'synthetic audio'])
        return reopened

    def restore(self, kind, version=None):
        db, code = self.target(f'b-{kind}-{version}')
        original = db._dek, db._binding, live.slots_path(db.path).read_bytes()
        path = self.make(kind, version)
        before = path.read_bytes()
        plan = files.prepare_restore(db, path, self.password if version else self.code,
                                     recovery=not version, expected_kind=None)
        self.assertEqual(plan.kind, kind)
        self.assertTrue(plan.summary['counts'])
        safety = files.apply_restore(db, plan, current_password=self.current)
        self.assertTrue(db.is_locked)
        self.assertEqual(before, path.read_bytes())
        reopened = self.assert_target(db, code, kind)
        self.assertEqual(original, (reopened._dek, reopened._binding, live.slots_path(db.path).read_bytes()))
        live.open_live_database(self.current, db.path).lock()
        with open_source(safety, code, BackupOperation(), recovery=True) as (old, _, _):
            with old.session() as con:
                self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'target task')
        with self.assertRaises(DatabaseError):
            files.apply_restore(reopened, plan, current_password=self.current)

    def test_partial_restore(self):
        for kind in ('personal', 'counseling_school'):
            for version in (2, 3, None):
                with self.subTest(kind=kind, version=version):
                    self.restore(kind, version)

    def test_partial_rollback(self):
        db, code = self.target()
        path = self.make('personal')
        before = db.path.read_bytes()
        plan = files.prepare_restore(db, path, self.secret, expected_kind=None)
        apply = files.partial._apply

        def fail_after_write(*args):
            apply(*args)
            raise DatabaseError('stop')

        with patch.object(files.partial, '_apply', side_effect=fail_after_write), self.assertRaises(DatabaseError):
            files.apply_restore(db, plan, current_password=self.current)
        self.assertEqual(db.path.read_bytes(), before)
        self.assertTrue(list((db.path.parent / 'backups').glob('부분복원전-자동-전체-*.mnbak')))

    def test_full_restore(self):
        for version in (1, None):
            with self.subTest(version=version):
                self.restore('full', version)

    def test_first_install(self):
        path = self.make()
        target = Database('context', self.root / 'new' / 'first.db')
        with open_source(path, self.secret, BackupOperation()) as (db, _, _):
            backup_key = db._dek
        plan = files.prepare_restore(target, path, self.secret, allow_missing=True)
        files.apply_restore(target, plan, new_password=self.current)
        db = live.open_live_database(self.current, target.path)
        self.addCleanup(db.lock)
        self.assertNotEqual(db._dek, backup_key)
        with db.session() as con:
            self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'source task')
            self.assertEqual(con.execute("SELECT seq FROM sqlite_sequence WHERE name='transcripts'").fetchone()[0], 81)
        with self.assertRaises(km.AuthenticationError):
            live.open_live_database(self.secret, target.path)

    def test_legacy_target_and_bytes_api(self):
        from maeumnarae.services.data_management.database_maintenance import restore_backup
        from maeumnarae.services.data_management.partial_backup import restore_partial_backup
        path = self.root / 'legacy' / 'target.db'
        target = live.open_live_database('1234', path, legacy=True, create=True)
        self.addCleanup(target.lock)
        safety = restore_backup(target, self.make().read_bytes(), self.secret)
        self.assertEqual(safety.suffix, '.mnbak')
        target = live.open_live_database('1234', path, legacy=True)
        self.addCleanup(target.lock)
        restore_partial_backup(target, self.make('personal', 2).read_bytes(), self.password, 'personal')
        with live.open_live_database('1234', path, legacy=True).session() as con:
            self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'source task')

    def test_failed_publish_and_stale_plan(self):
        db, _ = self.target()
        path = self.make()
        plan = files.prepare_restore(db, path, self.secret)
        with db.session(write=True) as con:
            con.execute("INSERT INTO home_todos(title) VALUES('concurrent edit')")
        before = db.path.read_bytes()
        with self.assertRaises(DatabaseError):
            files.apply_restore(db, plan, current_password=self.current)
        move = live._move
        def fail(src, dst, **options):
            if dst == db.path:
                raise OSError()
            return move(src, dst, **options)
        plan = files.prepare_restore(db, path, self.secret)
        with patch.object(live, '_move', side_effect=fail), self.assertRaises(DatabaseError):
            files.apply_restore(db, plan, current_password=self.current)
        self.assertEqual(db.path.read_bytes(), before)
        self.assertFalse(db.is_locked)
        with db.session() as con:
            self.assertEqual(con.execute('SELECT count(*) FROM home_todos').fetchone()[0], 2)


    def test_historical_full_projections(self):
        # Synthetic historical column sets, not archived installer binaries.
        from maeumnarae.services.data_management.partial_backup import COLUMNS
        for version in range(1, 9):
            with self.subTest(version=version):
                path = self.root / f'legacy-{version}.db'
                db = Database(self.password, path)
                with self.source.session() as source, db.session(write=True) as out:
                    for table, columns in COLUMNS.items():
                        if table in files.partial.OPTIONAL_SCHEMAS:
                            continue
                        if version < 6 and table in ('transcripts', 'transcript_audio'):
                            continue
                        if version == 1 and table in ('home_widget_state', 'google_calendar_subscriptions'):
                            continue
                        omit = set()
                        if version == 1 and table == 'group_counseling_logs':
                            omit.add('attendance')
                        if version < 3 and table == 'students':
                            omit.add('status')
                        if table == 'transcripts':
                            omit.update(('special_log_id', 'group_log_id', 'consultation_id'))
                            if version == 6:
                                omit.add('title')
                        names = ','.join(f'"{c}"' for c in columns if c not in omit)
                        out.execute(f'CREATE TABLE "{table}" ({names})')
                        query = f'SELECT {names} FROM "{table}"'
                        placeholders = ','.join('?' for c in columns if c not in omit)
                        out.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', source.execute(query))
                    out.execute(f'PRAGMA user_version={version}')
                db.lock()
                plan = files.prepare_restore(self.source, path, self.password)
                try:
                    with plan.candidate.session() as con:
                        self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], 9)
                        titles = [r[0] for r in con.execute('SELECT title FROM transcripts')]
                        self.assertEqual(titles, [] if version < 6 else ['test.wav' if version == 6 else 'source audio'])
                finally:
                    plan.close()

    def test_invalid_snapshot_and_safety_failure(self):
        db, _ = self.target()
        path = self.make('personal')
        original = db.path.read_bytes()
        for failure in ('tampered', 'cancelled', 'wrong current password'):
            with self.subTest(failure=failure):
                plan = files.prepare_restore(db, path, self.secret, expected_kind=None)
                operation = BackupOperation()
                if failure == 'tampered':
                    plan.candidate.path.write_bytes(b'invalid')
                if failure == 'cancelled':
                    operation.cancel()
                with self.assertRaises(DatabaseError):
                    files.apply_restore(db, plan, operation=operation, current_password=self.password)
                self.assertFalse(plan.workspace.path.exists())
                self.assertEqual(db.path.read_bytes(), original)

    def test_historical_partial(self):
        original = self.make('counseling_school', 2).read_bytes()
        for version in range(5, 9):
            with self.subTest(version=version):
                path = self.root / f'partial-{version}.db'
                path.write_bytes(original)
                db = Database(self.password, path)
                with db.session(write=True) as con:
                    data = json.loads(con.execute('SELECT payload FROM partial_backup').fetchone()[0])
                    if version == 5:
                        del data['transcripts'], data['transcript_audio']
                        con.execute('DROP TABLE transcript_audio')
                    else:
                        data['transcripts'][0] = data['transcripts'][0][:6 if version == 6 else 7]
                    con.execute('UPDATE partial_backup SET version=?,schema_version=?,payload=?',
                                (1 if version == 5 else 2, version, json.dumps(data)))
                db.lock()
                plan = files.prepare_restore(self.source, path, self.password, expected_kind=None)
                try:
                    with plan.candidate.session() as con:
                        titles = [r[0] for r in con.execute('SELECT title FROM transcripts')]
                        self.assertEqual(titles, [] if version == 5 else ['test.wav' if version == 6 else 'source audio'])
                finally:
                    plan.close()

    def test_invalid_partial_row_and_version(self):
        path = self.make('personal', 3)
        db = Database(self.password, path)
        for statement in ("UPDATE partial_rows SET position=9 WHERE table_name='home_todos'",
                          'UPDATE partial_backup SET version=99'):
            with db.session(write=True) as con:
                con.execute(statement)
            with self.assertRaises(DatabaseError):
                files.prepare_restore(self.source, path, self.password, expected_kind=None)
        db.lock()


class RestorePageTests(IsolatedAsyncioTestCase):
    async def test_create_download_upload_preview_restore(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.data_management.backup_restore_view import BackupRestoreView
        from maeumnarae.services.data_management.backup_catalog import list_backups
        from maeumnarae.services.data_management.recovery_check import check_recovery
        with TemporaryDirectory() as folder:
            root = Path(folder)
            secret = 'synthetic export password'
            pw = 'synthetic destination password'
            db = live.open_live_database(pw, root / 'live.db', create=True,
                                         recovery_material=live.issue_recovery_material(pw))
            with db.session(write=True) as con:
                con.execute("INSERT INTO home_todos(title) VALUES('initial')")
            views = []
            def page():
                def busy(value):
                    view.apply_busy(value)
                view = BackupRestoreView(db, 'full', lambda: view.working, busy, auto_detect=True)
                view.build(show_backup=False, show_intro=False)
                views.append(view)
            try:
                async with user_simulation() as user:
                    ui.page('/')(page)
                    client = await user.open('/')
                    view = views[-1]
                    with client:
                        await view.save_backup('personal', None)
                        export = view.independent_export
                        self.assertEqual(export.heading.text, '개인 데이터 백업 생성')
                        await user.should_not_see('백업할 데이터')
                        export.password.value = export.repeat.value = secret
                        with patch.object(ui.download, 'from_url') as download:
                            await export.save()
                            download.assert_not_called()
                        item, = list_backups(db)
                        from maeumnarae.views.data_management.backup_history_view import BackupHistoryView
                        history = BackupHistoryView(db, lambda: view.working, view.apply_busy)
                        history.build()
                        await history.export(item)
                        document = (await user.download.next(timeout=10)).content
                        self.assertEqual(item['kind_code'], 'personal')
                        self.assertRegex(item['name'], r'^사용자요청-수동-개인-[0-9]{14}\.mnbak$')
                        path = root / 'backups' / item['name']
                        self.assertTrue(check_recovery(db, path, secret)['success'])
                        with db.session(write=True) as con:
                            con.execute("UPDATE home_todos SET title='changed'")
                        from maeumnarae.services.data_management import automatic_backup
                        automatic_backup.save_automatic_backup_settings(db, enabled=True, retain=3)
                        auto = Path(automatic_backup.run_automatic_backup(db)['path'])
                        await view.select_backup(auto.name)
                        self.assertTrue(view.use_code.value)
                        self.assertFalse(view.use_code.visible)
                        self.assertEqual(view.password.label, '마음나래 복구 키')
                        view.password.value = 'discard on file change'
                        view.open_file_restore()
                        self.assertEqual(view.password.value, '')
                        response = await user.http_client.post(view.upload.props['url'],
                                                               files={'file': ('test.mnbak', document)})
                        self.assertEqual(response.status_code, 200)
                        await user.should_see('test.mnbak', retries=100)
                        self.assertFalse(view.use_code.visible)
                        self.assertFalse(view.use_code.value)
                        view.password.value = secret
                        await view.inspect()
                        self.assertEqual(view.password.value, '')
                        self.assertEqual(view.prepared.kind, 'personal')
                        await user.should_see('현재 마음나래 비밀번호와 복구 키는 그대로 유지됩니다.')
                        await view.restore()
                        self.assertFalse(db.is_locked)
                        view.confirm.value = True
                        view.target_password.value = pw
                        await view.restore()
                        self.assertEqual(view.target_password.value, '')
                        self.assertTrue(db.is_locked)
                        await user.should_see('DB 복원이 완료되었습니다.')
                    client.delete()
                reopened = live.open_live_database(pw, db.path)
                with reopened.session() as con:
                    self.assertEqual(con.execute('SELECT title FROM home_todos').fetchone()[0], 'initial')
                reopened.lock()
            finally:
                db.lock()


class BackupProgressTests(IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def simulation(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.data_management.backup_presentation import BackupProgress

        self.busy = []

        def set_busy(value):
            self.busy.append(value)
            self.button.set_enabled(not value)

        def page():
            self.button = ui.button('전체 DB 백업', icon='save')
            self.progress = BackupProgress(lambda: False, set_busy, hide_idle=True)
            self.other = BackupProgress(lambda: bool(self.busy and self.busy[-1]), set_busy)

        async with user_simulation() as self.user:
            ui.page('/')(page)
            self.client = await self.user.open('/')
            yield

    async def test_cancel_and_restart(self):
        async with self.simulation():
            progress = self.progress
            self.assertIsNone(progress.timer)
            operation = progress.start()
            timer = progress.timer
            self.assertIsNone(progress.start())
            self.assertIsNone(self.other.start())
            self.assertIs(progress.timer, timer)
            self.assertFalse(self.button.enabled)
            operation.step('파일 복사 중')
            await self.user.should_see('파일 복사 중', retries=30)
            self.assertTrue(progress.cancel_button.enabled)
            self.user.find('작업 취소').click()
            with self.assertRaises(BackupCancelled):
                operation.check()
            self.assertFalse(progress.cancel_button.enabled)
            progress.finish()
            self.assertFalse(progress.label.visible)
            self.assertFalse(progress.cancel_button.visible)
            self.assertIsNone(progress.timer)
            self.assertTrue(self.button.enabled)
            self.assertEqual(self.busy, [True, False])
            operation = progress.start()
            self.assertFalse(operation.event.is_set())
            self.assertTrue(progress.cancel_button.enabled)
            progress.finish()

    async def test_final_save_rejects_cancel_even_before_refresh(self):
        async with self.simulation():
            progress = self.progress
            operation = progress.start()
            operation.step('최종 저장 중', cancelable=False)
            progress.cancel()
            self.assertFalse(progress.cancel_button.enabled)
            self.assertEqual(progress.label.text, '최종 저장 중')
            self.client.delete()
            self.assertFalse(operation.event.is_set())
            progress.finish()

    async def test_client_delete_stops_updates(self):
        async with self.simulation():
            progress = self.progress
            operation = progress.start()
            with patch.object(progress.timer, 'cancel') as cancel:
                self.client.delete()
                cancel.assert_called()
            self.assertTrue(operation.event.is_set())
            with patch.object(progress.label, 'set_text') as update:
                progress.update()
                progress.finish()
                update.assert_not_called()
            self.assertIsNone(progress.start())
            self.assertIsNone(progress.timer)

    async def test_button_restored_after_error(self):
        from nicegui import run, ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.data_management import backup_history_view as history

        async with user_simulation() as user:
            view = history.BackupHistoryView(Mock(uses_keyslots=False), lambda: False, lambda value: view.apply_busy(value))
            with patch.object(history, 'automatic_backup_state', return_value={'enabled': True, 'retain': 3}), \
                    patch.object(view, 'render'):
                ui.page('/')(view.build)
                client = await user.open('/')
                button = view.retry_automatic
                original = button.text, button.icon

                async def fail(*args, operation, **kwargs):
                    self.assertEqual(button.text, operation.phase)
                    self.assertIsNone(button.icon)
                    self.assertIn('aria-busy', button.props)
                    self.assertFalse(button.enabled)
                    self.assertFalse(view.progress.cancel_button.visible)
                    raise ValueError('실패')

                with client, patch.object(run, 'io_bound', fail), self.assertRaisesRegex(ValueError, '실패'):
                    await view.retry()
                self.assertEqual((button.text, button.icon), original)
                self.assertNotIn('aria-busy', button.props)
                self.assertTrue(button.enabled)
                self.assertIsNone(view.progress.timer)
                client.delete()
