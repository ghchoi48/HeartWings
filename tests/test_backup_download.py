import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nicegui import app, core, ui
from nicegui.client import Client
from maeumnarae.core.database import Database
from maeumnarae.services.data_management.backup_io import BackupWorkspace
from maeumnarae.views.data_management.backup_download import deliver_backup


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        core.loop = asyncio.get_running_loop()
        self.client = Client(ui.page('/test-file-download'), request=None)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        database = Database('test-password', Path(temporary.name) / 'test.db')
        self.workspace = BackupWorkspace(database)
        self.addCleanup(self.workspace.close)
        path = self.workspace.path / 'test.db'
        path.write_bytes(b'cipher-data')
        with self.client, patch('nicegui.ui.download.from_url') as download:
            deliver_backup(self.workspace, path, 'backup.db')
        self.url = download.call_args.args[0]
        self.route = next(route for route in app.routes if route.path == self.url)

    async def asyncTearDown(self):
        if self.client.id in Client.instances:
            self.client.delete()

    async def send_response(self, *, interrupt=False):
        response = await self.route.endpoint()
        received = bytearray()
        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        async def send(message):
            if interrupt:
                raise OSError('disconnected')
            received.extend(message.get('body', b''))
        await response({'type': 'http', 'method': 'GET', 'headers': [], 'asgi': {'spec_version': '2.4'}}, receive, send)
        return bytes(received)

    async def test_response_streams_file_and_removes_temporary_copy(self):
        self.assertEqual(await self.send_response(), b'cipher-data')
        self.assertFalse(self.workspace.path.exists())
        self.assertFalse(any(route.path == self.url for route in app.routes))

    async def test_disconnected_download_also_cleans_up(self):
        with self.assertRaises(OSError):
            await self.send_response(interrupt=True)
        self.assertFalse(self.workspace.path.exists())

    async def test_unclaimed_download_is_removed_with_client(self):
        self.client.delete()
        self.assertFalse(self.workspace.path.exists())
