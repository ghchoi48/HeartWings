import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx

from maeumnarae.services import transcription


class ModelDownloadTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.body = b'new model'
        self.target = self.folder / 'encoder.onnx'
        self.target.write_bytes(b'old')
        cached = self.folder / 'tokens.txt'
        cached.write_bytes(b'abc')
        files = {
            cached.name: ('https://example.org/tokens', 3, hashlib.sha256(b'abc').hexdigest()),
            self.target.name: ('https://example.org/model', len(self.body), hashlib.sha256(self.body).hexdigest()),
        }
        self.enterContext(patch.dict(transcription.MODEL_FILES, {transcription.COHERE_NANO: files}))
        self.enterContext(patch.object(transcription, 'COHERE_UNAVAILABLE', ''))
        self.enterContext(patch.object(transcription, 'SPEAKER_FILES', {}))
        self.requests = []

        def respond(request):
            self.requests.append(request.url.path)
            return httpx.Response(200, content=self.body)

        client = httpx.Client
        self.enterContext(patch.object(httpx, 'Client', side_effect=lambda **kw: client(
            transport=httpx.MockTransport(respond), **kw)))

    def test_cached_file_counts_towards_total_and_is_not_requested(self):
        events = []
        transcription.install_models(self.folder, lambda *event: events.append(event))
        self.assertIn(('음성 인식 모델 다운로드 중…', 0.25), events)
        self.assertEqual(events[-1], ('다운로드 파일 확인 중…', 1.0))
        self.assertEqual(self.target.read_bytes(), self.body)
        transcription.install_models(self.folder)
        self.assertEqual(self.requests, ['/model'])

    def test_bad_download_preserves_existing_model(self):
        for self.body in (b'short', b'bad model', b'longer than expected'):
            with self.assertRaises(ValueError):
                transcription.install_models(self.folder)
            self.assertEqual(self.target.read_bytes(), b'old')
            self.assertFalse(list(self.folder.glob('*.part')))


class CohereDownloadTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(transcription, 'model_directory', return_value=self.folder))
        self.enterContext(patch.object(transcription, 'COHERE_UNAVAILABLE', ''))

    def test_revisions_and_local_paths_are_independent(self):
        self.assertEqual(transcription.MODEL_FILES.keys(), transcription.MODEL_CHOICES.keys())
        names = set(transcription.SPEAKER_FILES)
        for model, files in transcription.MODEL_FILES.items():
            self.assertTrue(names.isdisjoint(files))
            names.update(files)
            if model not in transcription.COHERE_REVISIONS:
                continue
            revision = transcription.COHERE_REVISIONS[model]
            self.assertRegex(revision, '^[0-9a-f]{40}$')
            self.assertTrue({f'{model}/{side}.onnx{suffix}' for side in ('encoder', 'decoder')
                             for suffix in ('', '.data')}.issubset(files))
            for name, (url, size, digest) in files.items():
                self.assertEqual(Path(name).parent, Path(model))
                self.assertTrue(url.endswith(f'/resolve/{revision}/{Path(name).name}'))
                self.assertGreater(size, 0)
                self.assertRegex(digest, '^[0-9a-f]{64}$')

    def test_install_switch_repair_and_delete_keep_other_models_and_speakers(self):
        requests = []

        def respond(request):
            requests.append(request.url.path)
            return httpx.Response(200, content=request.url.path.encode())

        def tiny_files(files):
            result = {}
            for name, (url, _, _) in files.items():
                body = httpx.URL(url).path.encode()
                result[name] = (url, len(body), hashlib.sha256(body).hexdigest())
            return result

        client = httpx.Client
        self.enterContext(patch.object(httpx, 'Client', side_effect=lambda **kw: client(
            transport=httpx.MockTransport(respond), **kw)))
        self.enterContext(patch.object(transcription, 'SPEAKER_FILES', tiny_files(transcription.SPEAKER_FILES)))
        files = {model: tiny_files(transcription.MODEL_FILES[model]) for model in transcription.COHERE_REVISIONS}
        self.enterContext(patch.dict(transcription.MODEL_FILES, files))
        for model in files:
            transcription.install_models(self.folder, model=model)
            transcription.select_model(model)
            self.assertEqual(transcription.selected_model(), model)
            transcription.require_installed_model(self.folder, model)
        self.assertEqual(len(requests), len(transcription.SPEAKER_FILES) + sum(map(len, files.values())))
        expected = {model: model in files for model in transcription.MODEL_CHOICES}
        self.assertEqual(transcription.installed_models(self.folder), expected)
        requests.clear()
        full, nano = transcription.COHERE, transcription.COHERE_NANO
        weight = self.folder / full / 'encoder.onnx.data'
        weight.write_bytes(b'x' * weight.stat().st_size)
        self.assertFalse(transcription.installed_models(self.folder)[full])
        with self.assertRaisesRegex(ValueError, '설정 > AI'):
            transcription.require_installed_model(self.folder, full)
        self.assertEqual(requests, [])
        transcription.install_models(self.folder, model=full)
        self.assertEqual(requests, [httpx.URL(files[full][f'{full}/encoder.onnx.data'][0]).path])
        transcription.require_installed_model(self.folder, full)
        transcription.delete_model(self.folder, full)
        self.assertFalse((self.folder / full).exists())
        self.assertEqual(transcription.selected_model(), nano)
        expected[full] = False
        self.assertEqual(transcription.installed_models(self.folder), expected)

    def test_unknown_model_and_unsupported_platform_fail_before_downloading(self):
        with patch.object(transcription, 'COHERE_UNAVAILABLE', 'macOS 14 이상'), \
                patch.object(transcription, 'download_client') as download:
            for model in ('unknown', transcription.COHERE, transcription.COHERE_NANO):
                with self.subTest(model=model), self.assertRaises(ValueError):
                    transcription.install_models(self.folder, model=model)
            download.assert_not_called()
