import subprocess
import sys
import unittest
import asyncio
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import AsyncMock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

from maeumnarae.core import live_database as live, slot_management
from maeumnarae.core.database import DatabaseError, SCHEMA_VERSION
from maeumnarae.core.models import StudentInput
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.data_management.database_maintenance import initialize_app_database
from maeumnarae import cli


class LiveDatabaseTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / '상담 시험.db'
        self.password = 'synthetic password'

    def open(self, **kwargs):
        db = live.open_live_database(self.password, self.path, **kwargs)
        self.addCleanup(db.lock)
        return db

    def make_v9(self):
        db = self.open(create=True)
        student = StudentRepository(db).create(StudentInput(name='가람', grade=2, classroom='나', notes='기존 메모'))
        with db.session(write=True) as con:
            con.execute('ALTER TABLE student_enrollments DROP COLUMN external_referrals')
            con.execute('ALTER TABLE students DROP COLUMN risk_group')
            con.execute('PRAGMA user_version=9')
        with self.assertRaises(DatabaseError), db.session():
            pass
        db.lock()
        return student

    def test_upgrade_bound_v9_on_unlock(self):
        student = self.make_v9()
        slots = live.slots_path(self.path).read_bytes()
        db = self.open(legacy=True, initialize=initialize_app_database)
        self.assertEqual(StudentRepository(db).get(student.id), student)
        with db.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertIsNone(con.execute('SELECT risk_group FROM students').fetchone()[0])
            self.assertEqual(con.execute('SELECT count(*) FROM student_enrollments').fetchone()[0], 1)
        db.lock()
        self.assertEqual(StudentRepository(self.open()).get(student.id), student)
        self.assertEqual(live.slots_path(self.path).read_bytes(), slots)

    def test_v9_upgrade_rolls_back_and_retries_without_app_callback(self):
        student = self.make_v9()
        before = self.path.read_bytes()
        # 학생 테이블 변경 이후에 실패해도 버전과 열 변경은 함께 롤백되어야 한다.
        with patch('maeumnarae.core.database.SCHOOL_CALENDAR_SCHEMA', 'INVALID SQL'):
            with self.assertRaises(DatabaseError):
                self.open()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(StudentRepository(self.open()).get(student.id), student)

    def test_v9_upgrade_requires_matching_binding(self):
        db = self.open(create=True)
        with db.session(write=True) as con:
            con.execute('UPDATE hw_key_binding SET revision=revision+1')
            con.execute('PRAGMA user_version=9')
        db.lock()
        before = self.path.read_bytes()
        with self.assertRaisesRegex(DatabaseError, '보안 설정과 데이터'):
            self.open()
        self.assertEqual(self.path.read_bytes(), before)

    def test_binding_checked_on_every_connection(self):
        db = self.open(create=True)
        with db.session(write=True) as con:
            con.execute('UPDATE hw_key_binding SET revision=revision+1')
        with self.assertRaises(DatabaseError), db.session():
            pass
        with self.assertRaises(DatabaseError):
            self.open()

    def test_unsupported_schema_and_other_slots_are_preserved(self):
        db = self.open(create=True)
        original = live.slots_path(self.path).read_bytes()
        other, _ = live.km.create_key_file(self.password)
        live.slots_path(self.path).write_bytes(other)
        with self.assertRaises(DatabaseError), db.session(write=True):
            pass
        with self.assertRaises(DatabaseError):
            self.open()
        self.assertEqual(live.slots_path(self.path).read_bytes(), other)
        live.slots_path(self.path).write_bytes(original)
        with db.session(write=True) as con:
            con.execute('PRAGMA user_version=100')
        with self.assertRaises(DatabaseError):
            self.open()
        self.assertEqual(live.slots_path(self.path).read_bytes(), original)

    def test_recovery_confirmation_precedes_publication(self):
        data, code = live.issue_recovery_material(self.password)
        for invalid in ((b'{}', code), (data, 'incorrect')):
            with self.assertRaises(ValueError):
                self.open(create=True, recovery_material=invalid)
            self.assertTrue(live.is_new_target(self.path))
        self.open(create=True, recovery_material=(data, code)).lock()
        with self.assertRaises(live.km.AuthenticationError):
            live.open_live_database(code, self.path)
        replacement = 'synthetic new password'
        self.assertIsNone(slot_management.reset_password(self.path, code, replacement))
        recovered = live.open_live_database(replacement, self.path)
        with recovered.session() as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM students').fetchone()[0], 0)
        recovered.lock()

    def test_resume_interrupted_new_publication(self):
        move = live._move
        def interrupt(source, destination, **kwargs):
            if destination == self.path:
                raise OSError('interrupted')
            move(source, destination, **kwargs)
        with patch.object(live, '_move', interrupt), self.assertRaises(DatabaseError):
            self.open(create=True)
        self.assertFalse(self.path.exists())
        self.assertFalse(live.is_new_target(self.path))
        with self.assertRaises(ValueError):
            live.open_live_database('incorrect', self.path)
        journal_phase = live._pending(self.path) / 'phase'
        saved = journal_phase.read_bytes()
        journal_phase.write_bytes(b'unknown')
        with self.assertRaises(DatabaseError):
            self.open()
        self.assertFalse(self.path.exists())
        journal_phase.write_bytes(saved)
        self.open().lock()
        self.assertTrue(self.path.is_file())

    def run_cli(self, argv, inputs, *, terminal=False):
        output = StringIO()
        with patch.object(sys, 'argv', ['init_db.py', '--db', str(self.path), *argv]), \
                patch.object(cli, 'getpass', side_effect=inputs), redirect_stdout(output), \
                patch.object(output, 'isatty', return_value=terminal):
            result = cli.main()
        self.assertNotIn(self.password, output.getvalue())
        return result

    def test_cli_creation_unlock_and_empty_file(self):
        self.assertEqual(self.run_cli(['--keyslots'], [self.password] * 2), 0)
        self.assertEqual(self.run_cli([], ['incorrect']), 1)
        self.assertEqual(self.run_cli([], [self.password]), 0)
        slots = live.slots_path(self.path)
        slots.unlink()
        contents = self.path.read_bytes()
        self.assertEqual(self.run_cli([], [self.password]), 1)
        self.assertEqual(self.path.read_bytes(), contents)
        self.path = self.path.with_suffix('.empty')
        self.path.touch()
        self.assertEqual(self.run_cli([], [self.password]), 1)
        self.assertEqual(self.path.stat().st_size, 0)

    def test_cli_legacy_keeps_short_password_and_format(self):
        self.assertEqual(self.run_cli([], ['1234'] * 2), 0)
        self.assertEqual(self.run_cli([], ['1234']), 0)
        self.assertFalse(live.has_key_files(self.path))

    def test_cli_recovery_file_roundtrip(self):
        code = live.km.generate_recovery_key()
        recovery_file = self.path.with_suffix('.pdf')
        with patch.object(live.km, 'generate_recovery_key', return_value=code):
            status = self.run_cli(['--keyslots', '--recovery-file', str(recovery_file)],
                                  [self.password, self.password, code], terminal=True)
        self.assertEqual(status, 0)
        self.assertTrue(recovery_file.is_file())
        self.assertEqual(self.run_cli([], [code]), 1)
        with patch.object(sys, 'stderr', StringIO()), self.assertRaises(SystemExit) as error:
            self.run_cli(['--recovery'], [code])
        self.assertEqual(error.exception.code, 2)

    def test_idle_timeout_releases_live_handle(self):
        from maeumnarae.views.shell.auto_lock import AutoLock
        from maeumnarae.core.settings_store import SettingsStore
        db = self.open(create=True)
        async def lock():
            db.lock()
        timer = AutoLock(SettingsStore(None), lock, clock=lambda: 0)
        timer.clock = lambda: timer.minutes * 60
        asyncio.run(timer.tick())
        with self.assertRaises(DatabaseError), db.session():
            pass

    def test_missing_member_never_recreates_pair(self):
        self.open(create=True).lock()
        self.path.unlink()
        slots = live.slots_path(self.path)
        original = slots.read_bytes()
        for create in (True, False):
            with self.assertRaises(DatabaseError):
                self.open(create=create)
        self.assertEqual(slots.read_bytes(), original)
        self.assertFalse(self.path.exists())

    def test_process_lease_lasts_until_both_clients_lock(self):
        first = self.open(create=True)
        second = self.open()
        first.lock()
        with self.assertRaises(DatabaseError), first.session():
            pass
        script = """
import sys
from pathlib import Path
from maeumnarae.core.live_database import open_live_database
from maeumnarae.core.database import DatabaseError
try:
    open_live_database('synthetic password', Path(sys.argv[1])).lock()
except DatabaseError as error:
    if '다른 프로그램' in str(error):
        sys.exit(3)
    raise
"""
        def attempt():
            return subprocess.run([sys.executable, '-c', script, str(self.path)],
                                  capture_output=True, timeout=30).returncode
        self.assertEqual(attempt(), 3)
        second.lock()
        self.assertEqual(attempt(), 0)


class LivePageTests(unittest.IsolatedAsyncioTestCase):
    def assert_header_lock(self, client):
        from nicegui import ui
        locks = [e for e in client.elements.values() if isinstance(e, ui.button)
                 and e.props.get('aria-label') == 'DB 잠금']
        self.assertEqual(len(locks), 1)
        self.assertIsInstance(locks[0].parent_slot.parent, ui.header)
        self.assertRegex(locks[0].text, r'^\d{2}:\d{2}$')

    async def test_onboarding_and_unlock(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.application import register_page

        with TemporaryDirectory() as folder, patch(
                'maeumnarae.views.shell.update_notification.fetch_update', return_value=None):
            path = Path(folder) / 'preview.db'
            async with user_simulation() as user:
                register_page(path)
                client = await user.open('/')
                secret = 'synthetic password'
                user.find(kind=ui.input, content='DB 비밀번호').type(secret)
                with patch.object(ui.download, 'content') as download:
                    user.find(kind=ui.button, content='다음').click()
                    await user.should_see('2 / 5 · 복구 키 보관', retries=100)
                    download.assert_not_called()
                create = next(e for e in client.elements.values() if isinstance(e, ui.button) and e.text == 'DB 만들기')
                self.assertFalse(create.enabled)
                user.find('복구 키 PDF 내려받기').click()
                document = (await user.download.next(timeout=10)).content
                code = next(e.text for e in client.elements.values()
                            if isinstance(e, ui.label) and len(e.text.split('-')) == 14)
                self.assertTrue(document.startswith(b'%PDF-'))
                await user.should_see('2 / 5 · 복구 키 보관')
                self.assertTrue(live.is_new_target(path))
                await user.should_not_see('기록한 복구 키')
                user.find('복구 키 PDF 다시 받기').click()
                self.assertEqual((await user.download.next(timeout=5)).content, document)
                self.assertFalse(create.enabled)
                self.assertTrue(live.is_new_target(path))
                user.find('복구 키 PDF를 안전한 곳에 저장했습니다.').click()
                self.assertTrue(create.enabled)
                user.find('DB 만들기').click()
                await user.should_see('3 / 5', retries=100)
                self.assert_header_lock(client)
                self.assertTrue(live.slots_path(path).is_file())
                client.delete()
                client = await user.open('/')
                await user.should_not_see('복구 키로 열기')
                user.find(kind=ui.input, content='DB 비밀번호').type(code)
                user.find('DB 열기').click()
                await user.should_see('비밀번호가 올바르지 않습니다.', retries=100)
                await user.should_not_see('3 / 5')
                user.find('비밀번호를 잊으셨나요?').click()
                replacement = 'reset123'
                user.find(kind=ui.input, content='보관한 복구 키').type(code)
                user.find(kind=ui.input, content='새 비밀번호 (8글자 이상)').type(replacement)
                user.find(kind=ui.input, content='새 비밀번호 확인').type(replacement)
                user.find(kind=ui.button, content='새 비밀번호 설정').click()
                await user.should_see('새 비밀번호를 설정했습니다.', retries=100)
                await user.should_not_see('3 / 5')
                user.find(kind=ui.input, content='DB 비밀번호').type(replacement)
                user.find('DB 열기').click()
                await user.should_see('3 / 5', retries=100)
                self.assert_header_lock(client)
                client.delete()

    async def test_native_recovery_save_cancel_failure_and_success(self):
        from nicegui import app, ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.shell.onboarding_view import OnboardingView

        with TemporaryDirectory() as folder:
            db = Path(folder) / 'new.db'
            old = Path(folder) / 'old.pdf'
            old.write_bytes(b'existing')
            pdf = Path(folder) / 'key.pdf'
            window = AsyncMock()
            window.create_file_dialog.side_effect = [None, str(old), (str(pdf),)]
            async with user_simulation() as user:
                views = []
                @ui.page('/')
                def page():
                    with patch.object(app.native, 'main_window', window):
                        view = OnboardingView(db, lambda opened: opened.lock(), header=ui.header())
                        view.build()
                    views.append(view)
                client = await user.open('/')
                view = views[0]
                with client:
                    view.password.value = view.confirmation.value = 'testpass'
                    await view.prepare()
                    window.create_file_dialog.assert_not_called()
                    self.assertFalse(view.create_button.enabled)
                    await view.guide.download()
                    self.assertFalse(view.create_button.enabled)
                    await view.guide.download()
                    self.assertEqual(old.read_bytes(), b'existing')
                    self.assertFalse(view.create_button.enabled)
                    await view.create_database()
                    self.assertTrue(live.is_new_target(db))
                    await view.guide.download()
                    self.assertEqual(pdf.read_bytes(), view.guide.document)
                    self.assertTrue(view.create_button.enabled)
                    await view.create_database()
                    self.assertTrue(live.slots_path(db).is_file())
                client.delete()

    async def test_pdf_failure_and_abandoned_setup_leave_no_db(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.application import register_page
        from maeumnarae.core import recovery_pdf

        with TemporaryDirectory() as folder, patch(
                'maeumnarae.views.shell.update_notification.fetch_update', return_value=None):
            path = Path(folder) / 'fresh.db'
            async with user_simulation() as user:
                register_page(path)
                client = await user.open('/')
                user.find(kind=ui.input, content='DB 비밀번호').type('testpass')
                with patch.object(recovery_pdf, 'create', side_effect=ValueError('PDF 생성 실패')):
                    user.find(kind=ui.button, content='다음').click()
                    await user.should_see('PDF 생성 실패', retries=100)
                self.assertTrue(live.is_new_target(path))
                user.find(kind=ui.button, content='다음').click()
                await user.should_see('2 / 5 · 복구 키 보관', retries=100)
                user.find('복구 키 PDF 내려받기').click()
                await user.download.next(timeout=10)
                client.delete()
                self.assertTrue(live.is_new_target(path))
                client = await user.open('/')
                await user.should_see('1 / 5 · DB 비밀번호 설정')
                client.delete()

    async def test_authenticated_legacy_update(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.application import register_page

        with TemporaryDirectory() as folder, patch(
                'maeumnarae.views.shell.update_notification.fetch_update', return_value=None):
            path = Path(folder) / 'old.db'
            live.open_live_database('1234', path, create=True, legacy=True, onboarding=True).lock()
            async with user_simulation() as user:
                register_page(path)
                client = await user.open('/')
                user.find(kind=ui.input, content='기존 비밀번호').type('wrong')
                user.find(kind=ui.button, content='DB 열기').click()
                await user.should_see('파일 상태', retries=100)
                await user.should_not_see('마음나래 보안 시스템 업데이트')
                user.find(kind=ui.input, content='기존 비밀번호').type('1234')
                user.find(kind=ui.button, content='DB 열기').click()
                await user.should_see('마음나래 보안 시스템 업데이트', retries=100)
                self.assert_header_lock(client)
                await user.should_not_see('나중에 진행')
                await user.should_not_see('3 / 5')
                submit = user.find(kind=ui.button, content='보안 시스템 업데이트')
                submit.click()
                await user.should_see('새 비밀번호를 8글자 이상 입력해 주세요.')
                user.find(kind=ui.input, content='새 비밀번호 (8글자 이상)').type('newpass8')
                user.find(kind=ui.input, content='새 비밀번호 확인').type('different')
                submit.click()
                await user.should_see('새 비밀번호가 일치하지 않습니다.')
                self.assertFalse(live.slots_path(path).exists())
                user.find(kind=ui.input, content='새 비밀번호 확인').type('newpass8')
                with patch.object(ui.download, 'content') as automatic:
                    submit.click()
                    await user.should_see('백업과 무결성 검사를 마쳤습니다.', retries=150)
                    automatic.assert_not_called()
                finish = next(e for e in client.elements.values() if isinstance(e, ui.button) and e.text == '업데이트 완료')
                self.assertFalse(finish.enabled)
                user.find('복구 키 PDF 내려받기').click()
                document = (await user.download.next(timeout=15)).content
                user.find(kind=ui.button, content='복구 키 PDF 다시 받기').click()
                self.assertEqual((await user.download.next(timeout=5)).content, document)
                code = next(e.text for e in client.elements.values()
                            if isinstance(e, ui.label) and len(e.text.split('-')) == 14)
                self.assertFalse(live.slots_path(path).exists())
                self.assertTrue(document.startswith(b'%PDF-'))
                await user.should_not_see('저장한 복구 파일 확인')
                await user.should_not_see('기록한 복구 키')
                self.assertFalse(finish.enabled)
                user.find('복구 키 PDF를 안전한 곳에 저장했습니다.').click()
                self.assertTrue(finish.enabled)
                user.find(kind=ui.button, content='업데이트 완료').click()
                await user.should_see('3 / 5', retries=150)
                self.assert_header_lock(client)
                client.delete()
                with self.assertRaises(live.km.AuthenticationError):
                    live.open_live_database(code, path)
                with self.assertRaises(live.km.AuthenticationError):
                    live.open_live_database('1234', path)
                opened = live.open_live_database('newpass8', path)
                try:
                    slot_management.verify_recovery(opened, code)
                finally:
                    opened.lock()
                self.assertTrue((live._archive(path) / 'previous.db').is_file())


class RecoveryDownloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_dialog_and_save_cannot_confirm_a_new_key(self):
        from nicegui import app, run, ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.shared.recovery_download import RecoveryDownload

        with TemporaryDirectory() as folder:
            root = Path(folder)
            window = AsyncMock()
            async with user_simulation() as user:
                @ui.page('/')
                def page():
                    nonlocal guide
                    with patch.object(app.native, 'main_window', window):
                        guide = RecoveryDownload(root / 'live.pdf', lambda: None)

                guide = None
                client = await user.open('/')
                with client:
                    guide.reset('first', b'first document')

                    async def replace_during_dialog(*args, **kwargs):
                        guide.reset('second', b'second document')
                        return str(root / 'stale.pdf')

                    window.create_file_dialog.side_effect = replace_during_dialog
                    await guide.download()
                    self.assertFalse((root / 'stale.pdf').exists())
                    self.assertFalse(guide.ready)
                    window.create_file_dialog.side_effect = None
                    window.create_file_dialog.return_value = str(root / 'live')
                    await guide.download()
                    self.assertFalse((root / 'live.pdf').exists())
                    self.assertFalse(guide.ready)
                    self.assertTrue(user.notify.contains('DB와 다른 파일 이름'))

                    async def replace_during_save(*args):
                        guide.reset('third', b'third document')
                        return root / 'second.pdf'

                    window.create_file_dialog.return_value = str(root / 'second.pdf')
                    with patch.object(run, 'io_bound', replace_during_save):
                        await guide.download()
                    self.assertFalse(guide.ready)
                    self.assertFalse(user.notify.contains('복구 키 PDF를 저장했습니다.'))
                    self.assertEqual(guide.button.text, '복구 키 PDF 내려받기')
                    window.create_file_dialog.return_value = str(root / 'third')
                    await guide.download()
                    self.assertTrue(guide.ready)
                    self.assertEqual((root / 'third.pdf').read_bytes(), b'third document')
                client.delete()
