import asyncio
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import httpx
from nicegui import ui
from nicegui.native import native
from nicegui.testing import user_simulation

from maeumnarae.services.system import updates
from maeumnarae.views.shell import update_notification as notification


class UpdateTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(updates.tempfile, 'gettempdir', return_value=str(self.folder)))
        self.body = b'MZ-test'
        name = 'maeumnarae-2.0-windows-x64-setup.exe'
        self.asset = dict(name=name, size=len(self.body),
                          digest='sha256:' + hashlib.sha256(self.body).hexdigest(),
                          browser_download_url=f'{updates.GITHUB_URL}/releases/download/v2.0/{name}')
        with patch.object(updates, '_release_data', return_value=dict(tag_name='v2.0', assets=[self.asset])):
            self.release = updates.fetch_update('1.0')
        client = httpx.Client
        transport = httpx.MockTransport(lambda request: self.respond(request))
        self.enterContext(patch.object(httpx, 'Client', side_effect=lambda **kw: client(transport=transport, **kw)))

    def respond(self, request):
        if request.url.host == 'github.com':
            return httpx.Response(302, headers={'Location': 'https://example.org/setup'})
        return httpx.Response(200, content=self.body)

    def test_requires_matching_release_and_digest(self):
        self.assertIsNone(updates._windows_installer([self.asset], 'v3.0'))
        self.asset.pop('digest')
        self.assertIsNone(updates._windows_installer([self.asset], 'v2.0'))

    def test_invalid_or_cancelled_download_leaves_no_file(self):
        cancelled = Event()
        for self.body in (b'short', b'corrupt', b'oversized'):
            with self.assertRaises(ValueError):
                self.release.installer.download(cancelled)
        cancelled.set()
        with self.assertRaises(InterruptedError):
            self.release.installer.download(cancelled)
        self.assertFalse(any(p.is_file() for p in self.folder.rglob('*')))

    async def test_launch_and_shutdown(self):
        calls = []
        self.enterContext(patch.object(notification, 'sys', platform='win32'))
        startfile = self.enterContext(patch.object(updates.os, 'startfile', create=True, side_effect=calls.append))
        async with user_simulation() as user:
            @ui.page('/')
            def page():
                notification.show_update_dialog(self.release)

            client = await user.open('/')
            queue = self.enterContext(patch.object(native, 'method_queue'))
            queue.put.side_effect = calls.append
            user.find(kind=ui.button, content='다운로드').click()
            await user.should_see('다운로드 완료')
            path, = (self.folder / 'maeumnarae' / 'updates').glob('*.exe')
            self.assertEqual(path.read_bytes(), self.body)
            self.assertEqual(calls, [])
            path.write_bytes(b'changed')
            user.find(kind=ui.button, content='실행').click()
            await user.should_see('다시 다운로드해 주세요.')
            self.assertEqual(calls, [])
            self.assertFalse(path.exists())
            user.find(kind=ui.button, content='다운로드').click()
            await user.should_see('다운로드 완료')
            startfile.side_effect = PermissionError()
            user.find(kind=ui.button, content='실행').click()
            await user.should_see('다시 다운로드해 주세요.')
            queue.put.assert_not_called()
            startfile.side_effect = calls.append
            user.find(kind=ui.button, content='다운로드').click()
            await user.should_see('다운로드 완료')
            path, = self.folder.rglob('*.exe')
            user.find(kind=ui.button, content='실행').click()
            async with asyncio.timeout(3):
                while len(calls) < 2:
                    await asyncio.sleep(.01)
            self.assertEqual(calls, [str(path), ('close_after_confirmation', (), {})])
            client.delete()
            self.assertTrue(path.exists())

    async def test_progress_and_cancel_after_download(self):
        self.enterContext(patch.object(notification, 'sys', platform='win32'))
        resume = Event()

        def chunks():
            yield self.body[:3]
            resume.wait(5)
            yield self.body[3:]

        self.respond = lambda request: httpx.Response(200, content=chunks())
        async with user_simulation() as user:
            @ui.page('/')
            def page():
                notification.show_update_dialog(self.release)

            client = await user.open('/')
            progress, = (element for element in client.elements.values() if isinstance(element, ui.linear_progress))
            self.assertFalse(progress.visible)
            user.find(kind=ui.button, content='다운로드').click()
            try:
                await user.should_see('설치 파일 다운로드 중 · 42%')
                self.assertTrue(progress.visible)
                self.assertAlmostEqual(progress.value, 3 / len(self.body))
            finally:
                resume.set()
            await user.should_see('다운로드 완료')
            self.assertFalse(progress.visible)
            user.find(kind=ui.button, content='취소').click()
            self.assertFalse(list(self.folder.rglob('*.exe')))
            client.delete()
