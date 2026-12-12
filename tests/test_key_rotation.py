from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch
from zipfile import ZipFile

from maeumnarae.core import backup_keys, key_manager as km, key_rotation as rotate, live_database as live
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management import automatic_backup as auto


class RotationTests(TestCase):
    current = 'synthetic old password'
    new = 'synthetic replacement password'

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'live' / 'test.db'
        self.old, self.code = material = live.issue_recovery_material(self.current)
        self.db = live.open_live_database(self.current, self.path, create=True, recovery_material=material)
        self.addCleanup(self.db.lock)

    def prepare(self):
        plan, code = rotate.prepare_rotation(self.db, self.current, self.new)
        self.addCleanup(plan.close)
        return plan, code

    def test_real_rekey(self):
        key = self.db._dek
        with self.db.session(write=True) as con:
            con.execute("INSERT INTO students(id,name,grade,classroom,guardian_contact,notes,created_at,updated_at) VALUES(1,'synthetic student',1,'1','','','2026-01-01','2026-01-01')")
            con.execute("INSERT INTO counseling_cases(id,student_id,title,created_at,updated_at) VALUES(1,1,'synthetic case','2026-01-01','2026-01-01')")
            con.execute("INSERT INTO counseling(id,student_id,case_id,starts_at,duration_minutes,category,status,title,content_markdown,follow_up,created_at,updated_at) VALUES(1,1,1,'2026-01-01',30,'','completed','synthetic journal','synthetic content','','2026-01-01','2026-01-01')")
            con.execute("INSERT INTO journal_attachments(id,counseling_id,filename,content,created_at) VALUES(1,1,'synthetic.bin',?,'2026-01-01')", (b'attachment' * 1000,))
        auto.save_automatic_backup_settings(self.db, enabled=True, retain=3)
        first = Path(auto.run_automatic_backup(self.db)['path'])
        args = self.prepare()
        rotate.confirm_rotation(self.db, self.current, self.new, *args)
        self.assertTrue(self.db.is_locked)
        self.assertIsNone(self.db._dek)
        with self.assertRaises(DatabaseError):
            Database._from_dek(key, self.path)._connect()
        with self.assertRaises(DatabaseError):
            live._open_pair(self.path, self.old, self.current)
        with self.assertRaises(DatabaseError):
            live._open_pair(self.path, self.old, self.code, recovery=True)
        from maeumnarae.core.slot_management import reset_password
        with self.assertRaises(km.AuthenticationError):
            reset_password(self.path, self.code, self.current)
        for secret in (self.current, self.code, args[-1]):
            with self.assertRaises(km.AuthenticationError):
                live.open_live_database(secret, self.path)
        db = live.open_live_database(self.new, self.path)
        self.addCleanup(db.lock)
        self.assertNotEqual(db._dek, key)
        self.assertEqual(db._binding[:3], (self.db._binding[0], 2, 1))
        with db.session() as con:
            self.assertEqual(tuple(con.execute('SELECT content_markdown,content FROM counseling JOIN journal_attachments ON counseling.id=counseling_id').fetchone()), ('synthetic content', b'attachment' * 1000))
        previous = next(self.path.parent.glob('*.before-rotation-*')) / 'previous.db'
        live.open_live_database(self.current, previous).lock()
        from datetime import datetime, timedelta, timezone
        second = Path(auto.run_automatic_backup(db, now=datetime.now(timezone.utc)+timedelta(days=2))['path'])
        for path, good, bad in ((first, self.code, args[-1]), (second, args[-1], self.code)):
            with ZipFile(path) as archive:
                slots = archive.read('keyslots.json')
            backup_keys.unlock(slots, good, recovery=True)
            with self.assertRaises(km.AuthenticationError):
                backup_keys.unlock(slots, bad, recovery=True)

    def test_preconditions(self):
        with self.assertRaises(km.AuthenticationError):
            rotate.prepare_rotation(self.db, 'incorrect', self.new)
        with patch.object(rotate.shutil, 'disk_usage') as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(DatabaseError, '공간'):
                self.prepare()
        with patch.object(rotate.shutil, 'copyfile', side_effect=PermissionError):
            with self.assertRaisesRegex(DatabaseError, '권한'):
                self.prepare()
        other = live.open_live_database(self.current, self.path)
        with self.assertRaisesRegex(DatabaseError, '다른 창'):
            self.prepare()
        other.lock()
        plan, code = self.prepare()
        with self.assertRaises(km.AuthenticationError):
            rotate.confirm_rotation(self.db, self.current, self.new, plan, self.code)
        with self.assertRaises(km.KeyManagerError):
            rotate.confirm_rotation(self.db, self.current, self.new, plan, km.generate_recovery_key())
        with self.db.session(write=True) as con:
            con.execute("INSERT INTO home_todos(title) VALUES('changed')")
        with self.assertRaisesRegex(DatabaseError, '변경'):
            rotate.confirm_rotation(self.db, self.current, self.new, plan, code)
        live.open_live_database(self.current, self.path).lock()

    def test_process_death_and_resume(self):
        import subprocess
        import sys
        self.db.lock()
        script = """
import os, sys
from pathlib import Path
from maeumnarae.core import key_rotation as rotate, live_database as live
path, phase, current, new = sys.argv[1:]
db = live.open_live_database(current, Path(path))
plan, code = rotate.prepare_rotation(db, current, new)
move = live._move
def crash(src, dst, **kwargs):
    move(src, dst, **kwargs)
    if dst == {'pending':live._pending(db.path), 'slots':live.slots_path(db.path), 'database':db.path}[phase]:
        os._exit(77)
live._move = crash
rotate.confirm_rotation(db, current, new, plan, code)
"""
        current = self.current
        for generation, phase in enumerate(('pending', 'slots', 'database'), 2):
            new = self.new + phase
            result = subprocess.run([sys.executable, '-c', script, str(self.path), phase, current, new], timeout=45)
            self.assertEqual(result.returncode, 77)
            with self.assertRaises(km.AuthenticationError):
                live.open_live_database(current, self.path)
            db = live.open_live_database(new, self.path)
            self.assertEqual(db._binding[1], generation)
            db.lock()
            current = new
        self.assertEqual(len(list(self.path.parent.glob('*.before-rotation-*'))), 3)

    def test_interrupted_publish_recovery_only(self):
        from maeumnarae.core.slot_management import remove_recovery
        remove_recovery(self.db, self.current)
        plan, code = self.prepare()
        original_move = live._move

        def blocked(src, dst, **options):
            if dst == self.path:
                raise PermissionError()
            original_move(src, dst, **options)

        with patch.object(live, '_move', blocked), self.assertRaises(DatabaseError):
            rotate.confirm_rotation(self.db, self.current, self.new, plan, code)
        self.assertIsNone(self.db._dek)
        self.assertTrue(live.offers_password_reset(self.path))
        from maeumnarae.core.slot_management import reset_password
        reset_password(self.path, code, 'synthetic reset password')
        live.open_live_database('synthetic reset password', self.path).lock()


class RotationScreenTests(IsolatedAsyncioTestCase):
    async def test_settings_rotation(self):
        import asyncio
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.settings.recovery_settings_view import build_recovery_settings

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'ui.db'
            current, new = 'synthetic current', 'synthetic replacement'
            db = live.open_live_database(current, path, create=True)
            try:
                async with user_simulation() as user:
                    ui.page('/')(lambda: build_recovery_settings(db))
                    client = await user.open('/')
                    user.find(kind=ui.button, content='암호화 키 교체(보안 강화)').click()
                    fields = [e for e in client.elements.values() if isinstance(e, ui.input)]
                    for field, value in zip(fields, (current, new, new)):
                        field.value = value
                    user.find(kind=ui.button, content='새 복구 키 PDF 받기').click()
                    document = (await user.download.next(timeout=10)).content
                    code = next(e.text for e in client.elements.values()
                                if isinstance(e, ui.label) and len(e.text.split('-')) == 14)
                    self.assertTrue(document.startswith(b'%PDF-'))
                    user.find(kind=ui.input, content='기록한 복구 키').type(code)
                    user.find(kind=ui.checkbox).click()
                    user.find(kind=ui.button, content='확인 및 교체').click()
                    for _ in range(150):
                        if db.is_locked and all(not field.value for field in fields):
                            break
                        await asyncio.sleep(.05)
                    self.assertTrue(db.is_locked)
                    self.assertTrue(all(not field.value for field in fields))
                    live.open_live_database(new, path).lock()
                    client.delete()
            finally:
                db.lock()

    async def test_cancel_native_pdf_discards_pending_rotation(self):
        import asyncio
        from unittest.mock import AsyncMock
        from nicegui import app, ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.settings.recovery_settings_view import build_recovery_settings

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'ui.db'
            current, new = 'synthetic current', 'synthetic replacement'
            db = live.open_live_database(current, path, create=True)
            self.addCleanup(db.lock)
            original = live.slots_path(path).read_bytes()
            window = AsyncMock()
            window.create_file_dialog.return_value = None
            async with user_simulation() as user:
                @ui.page('/')
                def page():
                    with patch.object(app.native, 'main_window', window):
                        build_recovery_settings(db)

                client = await user.open('/')
                user.find(kind=ui.button, content='암호화 키 교체(보안 강화)').click()
                fields = [e for e in client.elements.values() if isinstance(e, ui.input)]
                for field, value in zip(fields, (current, new, new)):
                    field.value = value
                user.find(kind=ui.button, content='새 복구 키 PDF 받기').click()
                for _ in range(150):
                    if window.create_file_dialog.await_count and fields[0].enabled:
                        break
                    await asyncio.sleep(.05)
                window.create_file_dialog.assert_awaited_once()
                self.assertTrue(all(field.enabled for field in fields))
                self.assertFalse(list(path.parent.glob('.key-prepare-*')))
                self.assertEqual(live.slots_path(path).read_bytes(), original)
                await user.should_not_see('확인 및 교체')
                await user.should_see('새 복구 키 PDF 받기')
                client.delete()
