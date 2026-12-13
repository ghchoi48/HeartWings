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
        self.target = self.folder / 'sensevoice.onnx'
        self.target.write_bytes(b'old')
        cached = self.folder / 'tokens.txt'
        cached.write_bytes(b'abc')
        files = {
            cached.name: ('https://example.org/tokens', 3, hashlib.sha256(b'abc').hexdigest()),
            self.target.name: ('https://example.org/model', len(self.body), hashlib.sha256(self.body).hexdigest()),
        }
        self.enterContext(patch.object(transcription, 'MODELS', files))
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
