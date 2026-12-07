import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from starlette.requests import Request
from fastapi import HTTPException
from maeumnarae.core.secure_upload import receive_backup_uploads, MemoryMultipartParser


def request_for(content, *, length=True):
    boundary = 'test-backup-boundary'
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="backup.db"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n').encode() + content + f'\r\n--{boundary}--\r\n'.encode()
    position = 0
    async def receive():
        nonlocal position
        chunk = body[position:position + 65536]
        position += len(chunk)
        return {'type': 'http.request', 'body': chunk, 'more_body': position < len(body)}
    headers = [(b'content-type', f'multipart/form-data; boundary={boundary}'.encode())]
    if length:
        headers.append((b'content-length', str(len(body)).encode()))
    return Request({'type': 'http', 'method': 'POST', 'path': '/', 'headers': headers}, receive)


class BackupUploadTests(unittest.IsolatedAsyncioTestCase):
    async def test_spools_large_upload_and_closes_it_after_handler(self):
        data = b'encrypted-test' * 200000
        with TemporaryDirectory() as directory:
            destination = Path(directory) / 'uploaded.db'
            async with receive_backup_uploads(request_for(data), 4 * 1024 * 1024) as files:
                upload = files[0]
                self.assertTrue(upload._upload.file._rolled)
                self.assertEqual(upload.size(), len(data))
                with self.assertRaises(ValueError):
                    await upload.read()
                await upload.save(destination)
                self.assertEqual(destination.read_bytes(), data)
            self.assertTrue(upload._upload.file.closed)

    async def test_declared_and_chunked_limits_are_enforced(self):
        for length in (True, False):
            with self.subTest(length=length), self.assertRaises(HTTPException) as raised:
                async with receive_backup_uploads(request_for(b'x' * 200000, length=length), 100000):
                    self.fail('oversize upload accepted')
            self.assertEqual(raised.exception.status_code, 413)

    async def test_spool_closed_when_handler_is_cancelled(self):
        with self.assertRaises(asyncio.CancelledError):
            async with receive_backup_uploads(request_for(b'x' * 2000000), 4000000) as files:
                upload = files[0]
                raise asyncio.CancelledError()
        self.assertTrue(upload._upload.file.closed)
