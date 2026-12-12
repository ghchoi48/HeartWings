import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from maeumnarae.core import key_manager as km, live_database as live, slot_management as service
from maeumnarae.core.database import DatabaseError


class SlotManagementTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'test.db'
        self.password = 'first synthetic password'
        self.new = 'second synthetic password'
        self.db = live.open_live_database(self.password, self.path, create=True)
        self.addCleanup(self.db.lock)
        self.slots = live.slots_path(self.path)

    def enroll(self):
        candidate, code = service.prepare_recovery(self.db, self.password)
        service.confirm_recovery(self.db, self.password, candidate, code)
        return code

    def test_change_keeps_key_and_rejects_old_password(self):
        peer = live.open_live_database(self.password, self.path)
        self.addCleanup(peer.lock)
        old = self.slots.read_bytes()
        identity = km.inspect_key_file(old)
        ctx = dict(db_id=identity.db_id, generation=identity.generation)
        key = km.unlock_password(old, self.password, **ctx)
        for current, new in [('incorrect', self.new), (self.password, 'short')]:
            with self.assertRaises(ValueError):
                self.db.change_password(current, new)
            self.assertEqual(self.slots.read_bytes(), old)
        generation = peer.session_generation
        self.db.change_password(self.password, self.new)
        self.assertTrue(peer.is_locked)
        self.assertEqual(peer.session_generation, generation + 1)
        self.assertEqual(peer.session_generation, self.db.session_generation)
        self.assertIsNone(peer._dek)
        self.assertIsNone(peer._process_lease)
        current = self.slots.read_bytes()
        self.assertNotEqual(old, current)
        self.assertEqual(key, km.unlock_password(current, self.new, **ctx))
        with self.assertRaises(km.AuthenticationError):
            live.open_live_database(self.password, self.path)
        live.open_live_database(self.new, self.path).lock()

    def test_failed_save_and_failed_publish_preserve_password(self):
        original = self.slots.read_bytes()
        move = live._move
        def fail_publish(source, dest, **kwargs):
            if dest == self.slots:
                raise OSError()
            return move(source, dest, **kwargs)
        for failure in (patch.object(km, 'save_key_file', side_effect=km.KeyManagerError()),
                        patch.object(live, '_move', side_effect=fail_publish)):
            with failure, self.assertRaises((km.KeyManagerError, DatabaseError)):
                self.db.change_password(self.password, self.new)
            self.assertEqual(self.slots.read_bytes(), original)
            live.open_live_database(self.password, self.path).lock()

    def test_interrupted_update_recovers_only_committed_binding(self):
        move = live._move
        def stop_at_publish(src, dest, **kwargs):
            if dest == self.slots:
                raise SystemExit()
            move(src, dest, **kwargs)
        with patch.object(service, '_write_binding', side_effect=SystemExit), self.assertRaises(SystemExit):
            self.db.change_password(self.password, self.new)
        with self.assertRaises(km.AuthenticationError):
            live.open_live_database(self.new, self.path)
        live.open_live_database(self.password, self.path).lock()
        with patch.object(live, '_move', side_effect=stop_at_publish), self.assertRaises(SystemExit):
            self.db.change_password(self.password, self.new)
        with self.assertRaises(km.AuthenticationError):
            live.open_live_database(self.password, self.path)
        live.open_live_database(self.new, self.path).lock()
        self.assertFalse(live.staged_slots_path(self.path).exists())

    def test_recovery_lifecycle_requires_password(self):
        for operation in (service.prepare_recovery, service.remove_recovery):
            with self.assertRaises(km.AuthenticationError):
                operation(self.db, 'incorrect')
        self.assertFalse(self.db.has_recovery_key)
        self.assertEqual(self.db.binding_id, km.inspect_key_file(self.slots.read_bytes()).db_id)
        generation = self.db.session_generation
        old_code = self.enroll()
        self.assertTrue(self.db.has_recovery_key)
        self.assertEqual(self.db.session_generation, generation + 1)
        candidate, code = service.prepare_recovery(self.db, self.password)
        with self.assertRaises(ValueError):
            service.confirm_recovery(self.db, self.password, candidate, old_code)
        service.verify_recovery(self.db, old_code)
        service.confirm_recovery(self.db, self.password, candidate, code)
        with self.assertRaises(ValueError):
            service.reset_password(self.path, old_code, self.new)
        with self.assertRaises(ValueError):
            service.verify_recovery(self.db, old_code)
        service.remove_recovery(self.db, self.password)
        self.assertFalse(self.db.has_recovery_key)
        with self.assertRaises(ValueError):
            service.reset_password(self.path, code, self.new)
        live.open_live_database(self.password, self.path).lock()

    def test_reset_requires_existing_slots(self):
        code = self.enroll()
        key = self.db._dek
        service.reset_password(self.path, code, self.new)
        self.assertTrue(self.db.is_locked)
        restored = live.open_live_database(self.new, self.path)
        self.assertEqual(key, restored._dek)
        service.verify_recovery(restored, code)
        restored.lock()
        self.slots.unlink()
        original = self.path.read_bytes()
        with self.assertRaises(DatabaseError):
            service.reset_password(self.path, code, self.password)
        self.assertFalse(self.slots.exists())
        self.assertEqual(original, self.path.read_bytes())

    def test_wrong_recovery_preserves_both_files(self):
        code = self.enroll()
        other = live.open_live_database(self.password, self.path.with_suffix('.other'), create=True)
        self.addCleanup(other.lock)
        candidate, foreign_code = service.prepare_recovery(other, self.password)
        service.confirm_recovery(other, self.password, candidate, foreign_code)
        original = self.path.read_bytes(), self.slots.read_bytes()
        for supplied in (foreign_code, '', b'%PDF-1.4'):
            with self.assertRaises((ValueError, DatabaseError)):
                service.reset_password(self.path, supplied, self.new)
            self.assertEqual((self.path.read_bytes(), self.slots.read_bytes()), original)

    def test_simultaneous_changes(self):
        second = live.open_live_database(self.password, self.path)
        self.addCleanup(second.lock)
        gate = Barrier(2)
        def change(handle, password):
            gate.wait(timeout=10)
            try:
                handle.change_password(self.password, password)
                return password
            except DatabaseError:
                return None
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(change, db, self.new + str(i)) for i, db in enumerate((self.db, second))]
            winners = [value for future in futures if (value := future.result(timeout=15))]
        self.assertEqual(len(winners), 1)
        live.open_live_database(winners[0], self.path).lock()


class SecurityPageTests(unittest.IsolatedAsyncioTestCase):
    async def test_settings_enrollment_cancel_and_password_reset(self):
        from nicegui import ui
        from nicegui.testing import user_simulation
        from maeumnarae.views.settings.password_settings_view import build_password_settings
        from maeumnarae.views.settings.recovery_settings_view import build_forgot_password

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'ui.db'
            pw = 'synthetic ui password'
            new = 'replacement ui password'
            db = live.open_live_database(pw, path, create=True)
            def page():
                build_password_settings(db)
                build_forgot_password(path)
            try:
                async with user_simulation() as user:
                    ui.page('/')(page)
                    client = await user.open('/')
                    def cleared():
                        return all(not e.value for e in client.elements.values() if isinstance(e, ui.input))
                    def field(kind, text):
                        dialog = next(e for e in client.elements.values() if isinstance(e, ui.dialog) and e.value)
                        element = next(e for e in dialog.descendants() if isinstance(e, kind)
                                       and text in str(e.props.get('label', '')))
                        marker = 'field-' + str(element.id)
                        element.mark(marker)
                        return user.find(marker=marker)
                    user.find(kind=ui.button, content='복구 키 만들기').click()
                    field(ui.input, '현재 비밀번호').type(pw)
                    field(ui.button, '취소').click()
                    self.assertTrue(cleared())
                    user.find(kind=ui.button, content='복구 키 만들기').click()
                    field(ui.input, '현재 비밀번호').type(pw)
                    user.find(kind=ui.button, content='복구 키 PDF 받기').click()
                    document = (await user.download.next(timeout=10)).content
                    code = next(e.text for e in client.elements.values()
                                if isinstance(e, ui.label) and len(e.text.split('-')) == 14)
                    self.assertTrue(document.startswith(b'%PDF-'))
                    user.find(kind=ui.input, content='기록한 복구 키').type(code)
                    user.find(kind=ui.button, content='보관 확인 및 등록').click()
                    await user.should_see('복구 키가 등록되어 있습니다.', retries=100)
                    self.assertTrue(cleared())
                    self.assertFalse(any(isinstance(e, ui.label) and e.text == code for e in client.elements.values()))
                    user.find('등록한 복구 키 관리').click()
                    user.find(kind=ui.button, content='복구 키 PDF 저장').click()
                    field(ui.input, '보관한 복구 키').type(code)
                    field(ui.button, '복구 키 PDF 저장').click()
                    copy = (await user.download.next(timeout=10)).content
                    self.assertTrue(copy.startswith(b'%PDF-'))
                    self.assertTrue(user.notify.contains('복구 키 PDF 다운로드를 요청했습니다.'))
                    self.assertFalse(user.notify.contains('복구 키 PDF를 저장했습니다.'))
                    self.assertTrue(cleared())
                    user.find(kind=ui.button, content='비밀번호를 잊으셨나요?').click()
                    field(ui.input, '보관한 복구 키').type(code)
                    user.find(kind=ui.input, content='8글자 이상').type(new)
                    field(ui.input, '새 비밀번호 확인').type(new)
                    user.find(kind=ui.button, content='새 비밀번호 설정').click()
                    for _ in range(100):
                        if user.notify.contains('새 비밀번호를 설정했습니다'):
                            break
                        await asyncio.sleep(.05)
                    self.assertTrue(user.notify.contains('새 비밀번호를 설정했습니다'))
                    self.assertTrue(cleared())
                    live.open_live_database(new, path).lock()
                    client.delete()
            finally:
                db.lock()

    async def test_native_issue_requires_pdf_and_reentry_then_allows_export(self):
        from unittest.mock import AsyncMock
        from nicegui import app, ui
        from nicegui.testing import user_simulation
        from maeumnarae.core import recovery_pdf
        from maeumnarae.views.settings.recovery_settings_view import build_recovery_settings

        with TemporaryDirectory() as folder:
            root = Path(folder)
            password = 'synthetic settings password'
            db = live.open_live_database(password, root / 'live.db', create=True)
            self.addCleanup(db.lock)
            window = AsyncMock()
            existing = root / 'old.pdf'
            existing.write_bytes(b'existing')
            window.create_file_dialog.side_effect = [
                None, str(existing), str(root / 'issued'), (str(root / 'copy.pdf'),)]
            async with user_simulation() as user:
                @ui.page('/')
                def page():
                    with patch.object(app.native, 'main_window', window):
                        build_recovery_settings(db)

                client = await user.open('/')
                dialog = next(e for e in client.elements.values() if isinstance(e, ui.dialog))
                submit = next(e for e in dialog.descendants() if isinstance(e, ui.button) and e.text == '확인')
                submit.mark('submit-recovery')

                async def submit_and_wait():
                    user.find(marker='submit-recovery').click()
                    await asyncio.sleep(0)
                    for _ in range(200):
                        if submit.enabled:
                            return
                        await asyncio.sleep(.025)
                    self.fail('복구 키 작업이 끝나지 않았습니다.')

                user.find(kind=ui.button, content='복구 키 만들기').click()
                user.find(kind=ui.input, content='현재 비밀번호').type(password)
                with patch.object(ui.download, 'content') as download:
                    with patch.object(recovery_pdf, 'create', return_value=None):
                        await submit_and_wait()
                    window.create_file_dialog.assert_not_called()
                    self.assertTrue(user.notify.contains('복구 키 PDF 생성을 다시 시도해 주세요.'))
                    for _ in range(2):
                        await submit_and_wait()
                        self.assertEqual(submit.text, '복구 키 PDF 받기')
                        self.assertFalse(db.has_recovery_key)
                        self.assertFalse(user.notify.contains('복구 키 PDF를 저장했습니다.'))
                    self.assertEqual(existing.read_bytes(), b'existing')
                    await submit_and_wait()
                    self.assertTrue((root / 'issued.pdf').read_bytes().startswith(b'%PDF-'))
                    self.assertEqual(submit.text, '보관 확인 및 등록')
                    await submit_and_wait()
                    self.assertFalse(db.has_recovery_key)
                    self.assertTrue(user.notify.contains('PDF에 표시된 복구 키를 입력해 주세요.'))
                    code = next(e.text for e in dialog.descendants()
                                if isinstance(e, ui.label) and len(e.text.split('-')) == 14)
                    user.find(kind=ui.input, content='기록한 복구 키').type(code)
                    await submit_and_wait()
                    self.assertTrue(db.has_recovery_key)
                    user.find('등록한 복구 키 관리').click()
                    user.find(kind=ui.button, content='복구 키 PDF 저장').click()
                    user.find(kind=ui.input, content='보관한 복구 키').type(code)
                    await submit_and_wait()
                    self.assertTrue((root / 'copy.pdf').read_bytes().startswith(b'%PDF-'))
                    self.assertFalse(user.notify.contains('복구 키 PDF 다운로드를 요청했습니다.'))
                    download.assert_not_called()
                client.delete()
