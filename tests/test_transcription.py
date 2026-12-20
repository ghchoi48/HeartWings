import asyncio
import hashlib
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import MagicMock, Mock, patch

import numpy as np
from nicegui import Client, ui
from nicegui.testing.user_interaction import UserInteraction

from maeumnarae.core.program_info import third_party_notice_list, third_party_notice_text
from maeumnarae.services import transcription as stt
from maeumnarae.views.journals import transcript_view
from maeumnarae.views.settings import ai_settings_view


class PreferenceTests(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(stt, 'model_directory', return_value=self.directory))

    def test_default_and_invalid_acceleration_preferences(self):
        self.assertEqual(stt.ACCELERATION_CHOICES['auto'], '자동(권장)')
        self.assertEqual(stt.selected_acceleration(), 'auto')
        stt.select_model(stt.COHERE)
        for content in (b'', b'unknown', b'\xff'):
            (self.directory / 'acceleration.txt').write_bytes(content)
            self.assertEqual(stt.selected_acceleration(), 'auto')
        stt.select_acceleration('cpu')
        with self.assertRaises(ValueError):
            stt.select_acceleration('unknown')
        self.assertEqual(stt.selected_acceleration(), 'cpu')
        self.assertEqual(stt.selected_model(), stt.COHERE)
        stt.delete_model(self.directory, stt.COHERE)
        self.assertEqual(stt.selected_acceleration(), 'cpu')

    def test_settings_persist_and_roll_back_on_write_error(self):
        client = Client(ui.page('/test-acceleration'))
        self.addCleanup(client.delete)
        with client.content, patch.object(ui, 'notify'):
            ai_settings_view._acceleration_control()
            selector, = [e for e in client.elements.values() if isinstance(e, ui.select)]
            self.assertIsNone(selector.label)
            self.assertTrue(any(isinstance(e, ui.label) and e.text == '음성 인식 가속'
                                for e in selector.parent_slot.children))
            self.assertTrue(selector.props['outlined'])
            self.assertEqual(selector.value, 'auto')
            self.assertEqual(selector.props['aria-label'], '음성 인식 가속')
            self.assertEqual(selector.options, stt.ACCELERATION_CHOICES)
            selector.value = 'cpu'
            self.assertEqual(stt.selected_acceleration(), 'cpu')
            with patch.object(Path, 'replace', side_effect=PermissionError):
                selector.value = 'auto'
            self.assertEqual(selector.value, 'cpu')
            self.assertEqual(stt.selected_acceleration(), 'cpu')
            self.assertEqual([p.name for p in self.directory.iterdir()], ['acceleration.txt'])

    def test_gpu_order(self):
        for platform, backends in [('win32', ['vulkan', 'd3d12']), ('linux', ['vulkan']), ('other', [])]:
            with self.subTest(platform=platform), patch.object(sys, 'platform', platform):
                self.assertEqual(list(stt._gpu_backends()), backends)
        with patch.object(sys, 'platform', 'darwin'), patch.object(stt.platform, 'machine', return_value='arm64'):
            with patch.object(stt.platform, 'release', return_value='23.0.0'):
                self.assertEqual(list(stt._gpu_backends()), ['metal', 'coreml'])
            with patch.object(stt.platform, 'release', return_value='22.6.0'):
                self.assertEqual(list(stt._gpu_backends()), ['coreml'])


class LegacyModelTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(stt, 'model_directory', return_value=self.folder))
        self.enterContext(patch.object(ai_settings_view, 'model_directory', return_value=self.folder))
        self.enterContext(patch.object(stt, 'COHERE_UNAVAILABLE', ''))
        self.download = self.enterContext(patch.object(stt, 'download_client'))

        def tiny(files):
            return {name: (url, len(name), hashlib.sha256(name.encode()).hexdigest())
                    for name, (url, _, _) in files.items()}

        self.enterContext(patch.object(stt, 'SPEAKER_FILES', tiny(stt.SPEAKER_FILES)))
        self.enterContext(patch.object(stt, 'MODEL_FILES', {m: tiny(f) for m, f in stt.MODEL_FILES.items()}))

    def seed(self, model):
        for name in stt.MODEL_FILES[model] | stt.SPEAKER_FILES:
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())

    def test_only_existing_legacy_models_can_be_selected_and_used(self):
        self.assertEqual(stt.selected_model(), stt.COHERE_NANO)
        for model in ('sensevoice', 'whisper-turbo'):
            with self.subTest(model=model):
                with self.assertRaises(ValueError):
                    stt.install_models(self.folder, model=model)
                with self.assertRaises(ValueError):
                    stt.select_model(model)
                self.seed(model)
                self.assertEqual(stt.selected_model(), model)
                stt.select_model(model)
                self.assertEqual(stt.selected_model(stt.installed_models(self.folder)), model)
                self.assertEqual(stt.selected_model(require_installed=True), model)
                stt.delete_model(self.folder, model)
                self.assertEqual(stt.selected_model(), stt.COHERE_NANO)
                with self.assertRaisesRegex(ValueError, '설정 > AI'):
                    stt.selected_model(require_installed=True)
        self.download.assert_not_called()

    def test_invalid_saved_model_falls_back_to_verified_installation(self):
        self.seed('sensevoice')
        stt.select_model('sensevoice')
        self.seed(stt.COHERE)
        (self.folder / 'tokens.txt').write_bytes(b'x' * len('tokens.txt'))
        self.assertEqual(stt.selected_model(stt.installed_models(self.folder)), stt.COHERE)
        self.assertEqual(stt.selected_model(require_installed=True), stt.COHERE)
        self.download.assert_not_called()

    def test_delete_keeps_other_legacy_model_usable_without_cohere_support(self):
        self.seed('sensevoice')
        self.seed('whisper-turbo')
        self.seed(stt.COHERE)
        stt.select_model('whisper-turbo')
        stt.delete_model(self.folder, 'whisper-turbo')
        with patch.object(stt, 'COHERE_UNAVAILABLE', 'macOS 14 이상'):
            self.assertEqual(stt.selected_model(stt.installed_models(self.folder)), 'sensevoice')
            self.assertEqual(stt.selected_model(require_installed=True), 'sensevoice')

    async def test_stop_installation_from_voice_model_card(self):
        client = Client(ui.page('/test-stop-voice-install'))
        self.addCleanup(client.delete)
        self.enterContext(patch.object(ai_settings_view, 'COHERE_UNAVAILABLE', ''))
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        timer = self.enterContext(patch.object(ui, 'timer'))
        select = self.enterContext(patch.object(ai_settings_view, 'select_model'))

        def download(*args, cancelled, **kwargs):
            if cancelled.wait(3):
                raise InterruptedError
            raise TimeoutError

        self.enterContext(patch('maeumnarae.services.system.model_files.download_verified', side_effect=download))

        def buttons(text):
            return [e for e in client.elements.values() if isinstance(e, ui.button) and e.text == text]

        with client.content:
            ai_settings_view.build_ai_settings()
            await timer.call_args.args[1]()
            await asyncio.sleep(0)
            for text in ('설치하고 사용', '설치 중지'):
                async with asyncio.timeout(2):
                    while not buttons(text):
                        await asyncio.sleep(.01)
                button = buttons(text)[0]
                if text == '설치 중지':
                    self.assertEqual(len(buttons(text)), 1)
                    self.assertIn(button, list(buttons('설치중(00%)')[0].parent_slot.parent.descendants()))
                UserInteraction(SimpleNamespace(client=client), {button}, text).click()
            async with asyncio.timeout(2):
                while not any(isinstance(e, ui.label) and e.text == '설치를 중지했습니다.'
                              for e in client.elements.values()):
                    await asyncio.sleep(.01)
            self.assertFalse(buttons('설치 중지'))
            self.assertEqual(len(buttons('설치하고 사용')), 2)
            select.assert_not_called()

    async def test_settings_hide_missing_models_and_remove_selected_model_immediately(self):
        self.seed('whisper-turbo')
        stt.select_model(stt.COHERE_NANO)
        client = Client(ui.page('/test-legacy-models'))
        self.addCleanup(client.delete)
        self.enterContext(patch.object(ai_settings_view, 'COHERE_UNAVAILABLE', ''))
        self.enterContext(patch('nicegui.core.loop', asyncio.get_running_loop()))
        timer = self.enterContext(patch.object(ui, 'timer'))

        def texts():
            return [str(e.text) for e in client.elements.values() if isinstance(e, (ui.label, ui.link, ui.button))]

        async def wait_for_text(text):
            async with asyncio.timeout(2):
                while text not in texts():
                    await asyncio.sleep(0.01)

        def click(button):
            UserInteraction(SimpleNamespace(client=client), {button}, button.text).click()

        with client.content:
            ai_settings_view.build_ai_settings()
            self.assertNotIn('Whisper', ' '.join(texts()))
            await timer.call_args.args[1]()
            await asyncio.sleep(0)
            self.assertNotIn('SenseVoice', ' '.join(texts()))
            self.assertIn('Whisper 이용 조건', texts())
            choose, = (e for e in client.elements.values() if isinstance(e, ui.button) and e.text == '이 모델 사용')
            click(choose)
            await wait_for_text('사용 중')
            self.assertEqual(stt.selected_model(), 'whisper-turbo')
            self.assertNotIn('설치 파일 검사·복구', texts())
            card = next(e.parent_slot.parent for e in client.elements.values()
                        if isinstance(e, ui.button) and e.text == '사용 중')
            click(next(e for e in card.descendants() if isinstance(e, ui.button) and e.text == '모델 삭제'))
            await wait_for_text('삭제')
            dialog = next(e for e in client.elements.values() if isinstance(e, ui.dialog) and e.value)
            self.assertIn('다시 설치할 수 없습니다', ' '.join(texts()))
            dialog.submit(True)
            await wait_for_text('모델을 삭제했습니다.')
            await asyncio.sleep(0)
            self.assertNotIn('Whisper', ' '.join(texts()))
            self.assertEqual(texts().count('설치하고 사용'), 2)
            self.assertNotIn('모델 삭제', texts())
            self.assertNotIn('현재 선택한 모델', texts())
            self.assertFalse(any('app-primary-soft' in e.classes for e in client.elements.values()))
            self.assertEqual(stt.selected_model(), stt.COHERE_NANO)
            self.assertTrue(all((self.folder / name).exists() for name in stt.SPEAKER_FILES))
            self.download.assert_not_called()


class TranscriptionTests(TestCase):
    def setUp(self):
        self.engine = MagicMock()
        self.enterContext(patch.dict(sys.modules, sherpa_onnx=self.engine))
        diarizer = self.engine.OfflineSpeakerDiarization.return_value
        diarizer.process.return_value.sort_by_start_time.return_value = [
            SimpleNamespace(start=i, end=i + 1, speaker=i % 2) for i in range(3)]
        self.enterContext(patch.object(stt, 'require_installed_model'))
        self.enterContext(patch.object(stt, 'decode', return_value=np.repeat(np.arange(3), stt.RATE)))
        self.enterContext(patch.object(stt, 'GPU_BACKENDS', {'vulkan': 'Vulkan', 'd3d12': 'Direct3D 12'}))
        self.enterContext(patch.dict(stt.ACCELERATION_CHOICES, vulkan='GPU (Vulkan)', d3d12='GPU (Direct3D 12)'))
        self.providers = []
        self.progress = Mock()

    def transcribe(self, model='sensevoice', acceleration='auto'):
        return stt.transcribe(b'audio', 2, Path('.'), self.progress, model, acceleration,
                              on_provider=self.providers.append)

    def test_automatic_prefers_gpu_for_all_models(self):
        for model in stt.MODEL_CHOICES:
            with self.subTest(model=model), patch.object(stt, '_recognizer', return_value=lambda _: '테스트') as load:
                self.providers.clear()
                rows = self.transcribe(model)
                self.assertEqual(self.providers, ['vulkan'])
                load.assert_called_once_with(self.engine, Path('.'), model, 'vulkan')
                self.assertEqual([r['text'] for r in rows], ['테스트'] * 3)

    def test_auto_recovers_from_unavailable_gpu_and_never_retries_cpu_errors(self):
        with patch.object(stt, '_recognizer', side_effect=[ImportError(), RuntimeError(), lambda _: 'CPU']):
            self.assertEqual(self.transcribe()[0]['text'], 'CPU')
            self.assertEqual(self.providers, ['vulkan', 'd3d12', 'cpu'])
        with patch.object(stt, '_recognizer', side_effect=[OSError(), RuntimeError(), MemoryError()]):
            with self.assertRaises(MemoryError):
                self.transcribe()

    def test_auto_can_use_second_gpu_backend(self):
        with patch.object(stt, '_recognizer', side_effect=[RuntimeError(), lambda _: 'GPU']):
            self.assertEqual(self.transcribe()[0]['text'], 'GPU')
            self.assertEqual(self.providers, ['vulkan', 'd3d12'])

    def test_mid_decode_fallback_keeps_prior_windows_and_retries_failed_window(self):
        gpu = Mock(side_effect=['<|ko|>하나', RuntimeError('GPU memory')])
        cpu = Mock(side_effect=['둘', '셋'])
        with patch.object(stt, '_recognizer', side_effect=[gpu, cpu]):
            rows = self.transcribe('whisper-turbo')
        self.assertEqual([r['text'] for r in rows], ['하나', '둘', '셋'])
        self.assertEqual([r['speaker'] for r in rows], ['1', '2', '1'])
        self.assertEqual([r['start'] for r in rows], [0, 1, 2])
        self.assertEqual([a.args[0][0] for a in cpu.call_args_list], [1, 2])
        self.assertEqual(self.providers, ['vulkan', 'cpu'])
        self.assertIn('CPU로 전환', self.progress.call_args.args[0])
        self.engine.OfflineSpeakerDiarization.assert_called_once()

    def test_manual_gpu_failure_is_reported_without_cpu_substitution(self):
        for failure in (RuntimeError(), Mock(side_effect=RuntimeError())):
            with patch.object(stt, '_recognizer', side_effect=[failure]) as load:
                with self.assertRaisesRegex(ValueError, '선택한 GPU'):
                    self.transcribe(acceleration='vulkan')
                self.assertEqual(load.call_count, 1)

    def test_cpu_skips_gpu_and_keeps_korean_recognizer_settings(self):
        for model, factory in [('sensevoice', self.engine.OfflineRecognizer.from_sense_voice),
                               ('whisper-turbo', self.engine.OfflineRecognizer.from_whisper)]:
            factory.return_value.create_stream.return_value.result.text = '안녕'
            self.assertEqual(self.transcribe(model, 'cpu')[0]['text'], '안녕')
            self.assertEqual(factory.call_args.kwargs['provider'], 'cpu')
            self.assertEqual(factory.call_args.kwargs['language'], 'ko')
        self.assertEqual(self.providers, ['cpu', 'cpu'])

    def test_sherpa_cohere_uses_selected_bundle_and_korean_verbatim_prompt(self):
        factory = self.engine.OfflineRecognizer.from_cohere_transcribe
        factory.return_value.create_stream.return_value.result.text = '<|ko|>어, 어, 네.'
        with patch.object(stt, 'ARM64', False):
            for model in (stt.COHERE, stt.COHERE_NANO):
                rows = self.transcribe(model, 'cpu')
                self.assertEqual([r['text'] for r in rows], ['어, 어, 네.'] * 3)
                self.assertEqual([r['speaker'] for r in rows], ['1', '2', '1'])
                factory.assert_called_with(encoder=str(Path(model) / 'encoder.onnx'),
                                           decoder=str(Path(model) / 'decoder.onnx'),
                                           tokens=str(Path(model) / 'tokens.txt'), language='ko',
                                           use_itn=False, num_threads=2, provider='cpu')
        self.engine.OfflineRecognizer.from_sense_voice.assert_not_called()

    def test_bad_input_never_starts_gpu_or_retries(self):
        stt.decode.side_effect = ValueError('녹음 형식')
        with self.assertRaisesRegex(ValueError, '녹음 형식'):
            self.transcribe()
        self.assertEqual(self.providers, [])


@skipUnless(set(stt.GPU_BACKENDS) & {'vulkan', 'metal'}, 'WebGPU unavailable on this platform')
class WebGpuTests(TestCase):
    def setUp(self):
        from maeumnarae.services import transcription_webgpu
        self.gpu = transcription_webgpu
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.ort = self.enterContext(patch.object(self.gpu, 'ort'))
        self.name = self.gpu.webgpu.get_ep_name()
        self.device = SimpleNamespace(ep_name=self.name)
        self.ort.get_ep_devices.return_value = [self.device]
        self.session = self.ort.InferenceSession.return_value
        self.session.get_provider_graph_assignment_info.return_value = [
            SimpleNamespace(ep_name=self.name, get_nodes=lambda: ['MatMul'])]

    def test_vulkan_is_explicit_and_an_all_cpu_graph_is_rejected(self):
        self.gpu._gpu_session(Path('model.onnx'), 'vulkan')
        options = self.ort.SessionOptions.return_value
        options.add_provider_for_devices.assert_called_once_with(
            [self.device], {'powerPreference': 'high-performance', 'dawnBackendType': 'Vulkan'})
        self.ort.InferenceSession.assert_called_once_with('model.onnx', sess_options=options, enable_fallback=False)
        self.session.get_provider_graph_assignment_info.return_value = [SimpleNamespace(ep_name='CPUExecutionProvider')]
        with self.assertRaises(RuntimeError):
            self.gpu._gpu_session(Path('model.onnx'), 'vulkan')
        self.ort.get_ep_devices.return_value = []
        with self.assertRaises(RuntimeError):
            self.gpu._gpu_session(Path('model.onnx'), 'vulkan')

    def test_sensevoice_ctc_removes_control_tokens_and_preserves_repeats_after_blank(self):
        (self.directory / 'tokens.txt').write_text('▁안녕 5\n', encoding='utf-8')
        self.session.get_modelmeta.return_value.custom_metadata_map = dict(
            lfr_window_size='7', lfr_window_shift='6', neg_mean=','.join(['0'] * 560),
            inv_stddev=','.join(['1'] * 560), lang_ko='12', with_itn='14')
        self.session.run.return_value = [np.eye(6)[[1, 2, 3, 4, 5, 5, 0, 5]][None]]
        recognize = self.gpu.create_recognizer(self.directory, 'sensevoice', 'vulkan')
        self.assertEqual(recognize(np.zeros(stt.RATE, dtype=np.float32)).strip(), '안녕 안녕')
        inputs = self.session.run.call_args.args[1]
        self.assertEqual(inputs['x'].shape[-1], 560)
        self.assertEqual(inputs['language'].item(), 12)
        self.assertEqual(inputs['text_norm'].item(), 14)

    def test_whisper_korean_prompt_decode_cache_and_split_utf8(self):
        (self.directory / 'turbo-tokens.txt').write_text('7JU= 0\niA== 1\n', encoding='utf-8')
        self.session.get_modelmeta.return_value.custom_metadata_map = dict(
            all_language_codes='en,ko', all_language_tokens='4,5', sot='3', transcribe='6', no_timestamps='7',
            eot='2', n_mels='128', n_text_layer='1', n_text_ctx='16', n_text_state='4')
        decoder = Mock()
        self.ort.InferenceSession.side_effect = [self.session, decoder]
        self.session.run.return_value = [None, None]
        steps = []

        def decode(_, inputs):
            steps.append((inputs['tokens'].tolist(), inputs['offset'].item()))
            return np.eye(3)[len(steps) - 1][None, None], None, None

        decoder.run.side_effect = decode
        recognize = self.gpu.create_recognizer(self.directory, 'whisper-turbo', 'vulkan')
        self.assertEqual(recognize(np.zeros(stt.RATE, dtype=np.float32)), '안')
        self.assertEqual(steps, [([[3, 5, 6, 7]], 0), ([[0]], 4), ([[1]], 5)])

    def test_invalid_gpu_results_raise_instead_of_decoding_garbage(self):
        with self.assertRaises(RuntimeError):
            self.gpu._best_tokens(np.array([[0.1, np.nan, 0.5]]))

    def test_cohere_korean_prompt_features_cache_and_byte_fallback(self):
        for model, layers in [(stt.COHERE, 8), (stt.COHERE_NANO, 4)]:
            folder = self.directory / model
            folder.mkdir()
            pieces = ['<|endoftext|>', '<|startofcontext|>', '<|startoftranscript|>', '<|emo:undefined|>',
                      '<|ko|>', '<|pnc|>', '<|noitn|>', '<|notimestamp|>', '<|nodiarize|>',
                      '▁어', '<0xEC>', '<0x95>', '<0x88>']
            (folder / 'tokens.txt').write_text(''.join(f'{s} {i}\n' for i, s in enumerate(pieces)), encoding='utf-8')
            self.session.run.return_value = ['cross_k', 'cross_v']
            decoder = Mock()
            shape = [layers, 1, 8, 32, 4]
            decoder.get_inputs.return_value = [None, SimpleNamespace(shape=shape)]
            self.ort.InferenceSession.side_effect = [self.session, decoder]
            steps = []

            def decode(_, inputs):
                steps.append((inputs['tokens'].tolist(), inputs['offset'].item()))
                if len(steps) == 1:
                    self.assertEqual(list(inputs['self_k'].shape), shape)
                else:
                    self.assertEqual(inputs['self_k'], 'key')
                    self.assertEqual(inputs['self_v'], 'value')
                self.assertEqual(inputs['cross_k'], 'cross_k')
                index = [9, 10, 11, 12, 0][len(steps) - 1]
                return np.eye(len(pieces))[index][None, None], 'key', 'value'

            decoder.run.side_effect = decode
            with self.subTest(model=model), patch.object(self.gpu, 'ARM64', True):
                recognize = self.gpu.create_recognizer(self.directory, model, 'vulkan')
                self.assertEqual(self.ort.InferenceSession.call_args_list[-2].args[0], str(folder / 'encoder.onnx'))
                self.assertEqual(self.ort.InferenceSession.call_args.args[0], str(folder / 'decoder.onnx'))
                self.ort.SessionOptions.return_value.add_session_config_entry.assert_any_call(
                    'session.disable_prepacking', '1')
                self.assertEqual(recognize(np.zeros(stt.RATE, dtype=np.float32)), '')
                decoder.run.assert_not_called()
                samples = np.random.default_rng(0).normal(size=stt.RATE).astype(np.float32)
                self.assertEqual(recognize(samples), ' 어안')
                mel = self.session.run.call_args.args[1]['mel']
                self.assertEqual(mel.shape, (1, 128, 100))
                np.testing.assert_allclose(mel.mean(axis=-1), 0, atol=1e-5)
                self.assertEqual(steps[0], ([[1, 2, 3, 4, 4, 5, 6, 7, 8]], 0))
                self.assertEqual(steps[1:], [([[i]], i) for i in range(9, 13)])

    def test_arm64_cohere_cpu_does_not_start_webgpu_or_sherpa_asr(self):
        engine = Mock()
        with patch.object(stt, 'ARM64', True), patch.object(self.gpu, '_cohere') as factory:
            stt._recognizer(engine, self.directory, stt.COHERE_NANO, 'cpu')
            factory.assert_called_once_with(self.directory / stt.COHERE_NANO, 'cpu')
            engine.OfflineRecognizer.from_cohere_transcribe.assert_not_called()
            self.ort.get_ep_devices.assert_not_called()


class WorkerRetryTests(IsolatedAsyncioTestCase):
    async def test_cancel_lock_and_completed_transcript_prevent_restart(self):
        for outcome in ('cancel', 'lock', 'complete'):
            with self.subTest(outcome=outcome):
                database = SimpleNamespace(is_locked=False)
                view = transcript_view.TranscriptView(database, None, None)
                view.source = b'audio'
                view.worker_error = False
                process = MagicMock(stdin=io.BytesIO(), stdout=[b'{"provider":"vulkan"}', b'driver log'])

                async def consume(events):
                    if outcome == 'cancel':
                        view.close()
                    elif outcome == 'lock':
                        database.is_locked = True
                    else:
                        view.draft = object()

                view.consume = consume
                with patch.object(transcript_view, 'GPU_BACKENDS', {'vulkan': 'Vulkan'}), \
                        patch.object(transcript_view.subprocess, 'Popen', return_value=process) as popen:
                    await view._run_transcription(view.ticket, 1, 'sensevoice', 'auto')
                popen.assert_called_once()

    async def test_restarts_only_after_interrupted_auto_gpu_job(self):
        backend = next(iter(stt.GPU_BACKENDS), 'vulkan')
        for mode, interrupted, error, retries in [('auto', backend, False, 1), ('cpu', 'cpu', False, 0),
                                                  ('auto', 'cpu', False, 0), (backend, backend, False, 0),
                                                  ('auto', backend, True, 0)]:
            with self.subTest(mode=mode, interrupted=interrupted, error=error):
                view = transcript_view.TranscriptView(SimpleNamespace(is_locked=False), None, None)
                view.worker_error = False
                view.status = SimpleNamespace(text='')
                view.source = b'audio'

                def start(args, **kwargs):
                    process = MagicMock(stdin=io.BytesIO())
                    messages = [{'provider': interrupted if args[-1] != 'cpu' else 'cpu'}]
                    if error:
                        messages.append({'error': '입력 오류'})
                    process.stdout = [json.dumps(m).encode() for m in messages]
                    return process

                async def consume(events):
                    while not events.empty():
                        view.worker_error = 'error' in events.get()

                view.consume = consume
                with patch.object(transcript_view.subprocess, 'Popen', side_effect=start) as popen:
                    await view._run_transcription(view.ticket, 2, 'sensevoice', mode)
                self.assertEqual(popen.call_count, 1 + retries)
                if retries:
                    self.assertEqual(popen.call_args.args[0][-4:], ['--transcribe', '2', 'sensevoice', 'cpu'])


class LicenseTests(TestCase):
    def test_acceleration_notices_are_available_from_about(self):
        notices = {item['name']: item for item in third_party_notice_list()['libraries']}
        for name in ('onnxruntime', 'onnxruntime-ep-webgpu', 'kaldi-native-fbank', 'flatbuffers', 'protobuf'):
            notice = notices[name]
            body = third_party_notice_text(notice)
            self.assertEqual(hashlib.sha256(body.encode()).hexdigest(), notice['license_sha256'])
        self.assertIn('Dawn & Tint Authors', third_party_notice_text(notices['onnxruntime-ep-webgpu']))
        self.assertIn('Mark Borgerding', third_party_notice_text(notices['kaldi-native-fbank']))
