import asyncio
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from nicegui import core, ui
from nicegui.client import Client
from maeumnarae.services import transcription as service
from maeumnarae.views.settings.ai_settings_view import build_ai_settings


class ModelFilesTests(unittest.TestCase):
    def test_corrupt_shared_file_invalidates_both_models(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = b'model'
            files = {'shared': ('unused', len(data), hashlib.sha256(data).hexdigest())}
            with patch.object(service, 'MODELS', files), patch.object(service, 'WHISPER_MODELS', files):
                (root / 'shared').write_bytes(data)
                self.assertEqual(service.installed_models(root), {'sensevoice': True, 'whisper-turbo': True})
                (root / 'shared').write_bytes(b'wrong')
                self.assertEqual(service.installed_models(root), {'sensevoice': False, 'whisper-turbo': False})

    def test_transcription_never_downloads_missing_or_corrupt_models(self):
        for model in service.MODEL_CHOICES:
            with self.subTest(model=model), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with patch.object(service, 'install_models') as install:
                    with self.assertRaisesRegex(ValueError, '설정 > AI'):
                        service.transcribe(b'audio', 2, root, lambda *args: None, model)
                    files = service.WHISPER_MODELS if model == 'whisper-turbo' else service.MODELS
                    for name in files:
                        (root / name).write_bytes(b'corrupt')
                    with self.assertRaisesRegex(ValueError, '설정 > AI'):
                        service.transcribe(b'audio', 2, root, lambda *args: None, model)
                    install.assert_not_called()

    def test_delete_preserves_shared_other_model_and_user_files(self):
        for model, files, other in [('sensevoice', service.MODELS, service.WHISPER_MODELS),
                                    ('whisper-turbo', service.WHISPER_MODELS, service.MODELS)]:
            with self.subTest(model=model), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                names = files.keys() | other.keys() | {'selected-model.txt', 'recording.wav'}
                for name in names:
                    (root / name).write_bytes(b'content')
                service.delete_model(root, model)
                self.assertEqual({p.name for p in root.iterdir()}, names - (files.keys() - other.keys()))
                service.delete_model(root, model)  # Already removed files are harmless.

    def test_delete_rejects_unknown_model(self):
        with self.assertRaises(ValueError):
            service.delete_model(Path('/unused'), '../invalid')

    def test_download_progress_never_resets_between_files(self):
        with tempfile.TemporaryDirectory() as directory:
            data = b'model'
            files = {name: ('https://example.invalid/' + name, len(data), hashlib.sha256(data).hexdigest())
                     for name in ['one', 'two']}
            client = MagicMock()
            client.stream.return_value.__enter__.return_value.iter_bytes.return_value = [data]
            updates = []
            with patch.object(service, 'MODELS', files), patch('httpx.Client') as factory:
                factory.return_value.__enter__.return_value = client
                service.install_models(Path(directory), lambda _, fraction: updates.append(fraction))
            self.assertEqual(updates, sorted(updates))
            self.assertEqual(updates[-1], 1)
            self.assertEqual((Path(directory) / 'two').read_bytes(), data)


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        self.client = Client(ui.page('/test-ai'), request=None)
        self.module = 'maeumnarae.views.settings.ai_settings_view.'
        self.callbacks = []
        for name, kwargs in [
            ('selected_model', {'return_value': 'sensevoice'}),
            ('installed_models', {'return_value': {'sensevoice': True, 'whisper-turbo': False}}),
            ('select_model', {}), ('install_models', {}), ('delete_model', {}),
        ]:
            patcher = patch(self.module + name, **kwargs)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        with patch(self.module + 'ui.timer', side_effect=lambda _, callback, **kw: self.callbacks.append(callback)):
            with self.client:
                build_ai_settings()
        with self.client:
            await self.callbacks[0]()
        await asyncio.sleep(0)

    async def asyncTearDown(self):
        self.client.delete()

    async def click(self, text):
        button = next(e for e in self.client.elements.values() if isinstance(e, ui.button) and e.text == text)
        listener = next(e for e in button._event_listeners.values() if e.type == 'click')
        with self.client:
            listener.handler(None)
        await asyncio.sleep(.05)

    async def test_install_then_switch(self):
        await self.click('설치하고 사용')
        self.install_models.assert_called_once()
        self.assertEqual(self.install_models.call_args.args[-1], 'whisper-turbo')
        self.select_model.assert_called_once_with('whisper-turbo')
        self.assertTrue(any(isinstance(e, ui.button) and e.text == '사용 중' for e in self.client.elements.values()))

    async def test_failure_keeps_selection_and_allows_retry(self):
        self.install_models.side_effect = OSError('offline')
        await self.click('설치하고 사용')
        self.select_model.assert_not_called()
        self.assertTrue(any(isinstance(e, ui.button) and e.text == '다시 시도' for e in self.client.elements.values()))

    async def test_repair_does_not_switch(self):
        await self.click('설치 파일 검사·복구')
        self.install_models.assert_called_once()
        self.select_model.assert_not_called()

    async def test_delete_requires_confirmation_and_updates_state(self):
        await self.click('모델 삭제')
        self.delete_model.assert_not_called()
        await self.click('삭제')
        self.delete_model.assert_called_once()
        self.assertEqual(self.delete_model.call_args.args[-1], 'sensevoice')
        self.select_model.assert_not_called()
        self.assertFalse(any(isinstance(e, ui.button) and e.text == '사용 중' for e in self.client.elements.values()))

    async def test_cancel_delete_keeps_files(self):
        await self.click('모델 삭제')
        await self.click('취소')
        self.delete_model.assert_not_called()

    async def test_delete_failure_reports_error(self):
        self.delete_model.side_effect = PermissionError('in use')
        await self.click('모델 삭제')
        await self.click('삭제')
        self.assertTrue(any('일부 파일을 삭제하지 못했습니다' in str(getattr(e, 'text', ''))
                            for e in self.client.elements.values()))


class TranscriptionGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_model_notifies_without_launching_worker(self):
        from maeumnarae.views.journals.transcript_view import TranscriptView
        view = SimpleNamespace(busy=False, draft=None, consent=SimpleNamespace(value=True),
                               source=b'audio', title_input=SimpleNamespace(value='상담'),
                               ticket=1, status=SimpleNamespace(text=''), dialog=MagicMock())
        module = 'maeumnarae.views.journals.transcript_view.'
        with tempfile.TemporaryDirectory() as directory:
            with patch(module + 'model_directory', return_value=Path(directory)), \
                 patch(module + 'ui.notify') as notify, patch(module + 'subprocess.Popen') as process:
                await TranscriptView.convert(view)
                notify.assert_called_once_with(service.MODEL_INSTALL_NOTICE, type='warning', timeout=8000)
                process.assert_not_called()
                view.dialog.close.assert_not_called()
                self.assertFalse(view.busy)
                self.assertEqual(view.source, b'audio')
