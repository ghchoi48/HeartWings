"""실제 브라우저·Google 계정 없이 로컬 콜백과 임시 SQLCipher DB를 검사한다."""

import asyncio
from base64 import urlsafe_b64encode
from hashlib import sha256
import logging
import os
from pathlib import Path
import sys
import traceback
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from pydantic import SecretBytes

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.google_client import bundle_data
from maeumnarae.services.calendar import _google_oauth as oauth
from maeumnarae.services.calendar.google_auth import GoogleAuthError, GoogleAuthService
from tests.test_case_management import DatabaseTest, snapshot
from tests.test_google_api_storage import CALENDAR, EVENT, LOCAL, local_data

CLIENT = 'test-only.apps.googleusercontent.com'
SCOPES = 'openid https://www.googleapis.com/auth/calendar.calendarlist.readonly https://www.googleapis.com/auth/calendar.events'


def response(**changes):
    data = dict(access_token='private-access', refresh_token='private-refresh', scope=SCOPES,
                expires_in=3600, token_type='Bearer')
    data.update(changes)
    return httpx.Response(200, json=data)


def fields(query):
    return {key: values[0] for key, values in parse_qs(query).items()}


async def callback(query, *, path='/', host=None, params=None):
    address = urlsplit(query['redirect_uri'])
    reader, writer = await asyncio.open_connection(address.hostname, address.port)
    try:
        if params is None:
            params = dict(code='private-code', state=query['state'])
        writer.write((f'GET {path}?{urlencode(params)} HTTP/1.1\r\nHost: {host or address.netloc}\r\n\r\n').encode())
        return (await reader.read()).decode()
    finally:
        writer.close()
        await writer.wait_closed()


class AuthTests(DatabaseTest, IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        self.urls = asyncio.Queue()
        self.requests = []
        self.responses = []
        self.transport = httpx.MockTransport(self.send)
        self.service = GoogleAuthService(self.db, CLIENT, transport=self.transport)
        self.browser = self.enterContext(patch.object(oauth.webbrowser, 'open', side_effect=self.launch))

    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()

    def launch(self, url):
        self.loop.call_soon_threadsafe(self.urls.put_nowait, url)
        return True

    async def send(self, request):
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            return await item()
        return item

    async def start(self, service=None, **kwargs):
        task = asyncio.create_task((service or self.service).connect('private-label', **kwargs))
        receive = asyncio.create_task(self.urls.get())
        done, _ = await asyncio.wait([task, receive], timeout=3, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            receive.cancel()
            await task
        self.assertIn(receive, done)
        url = urlsplit(receive.result())
        self.assertEqual(url._replace(query='').geturl(), 'https://accounts.google.com/o/oauth2/v2/auth')
        query = fields(url.query)
        self.assertRegex(query['redirect_uri'], r'^http://127\.0\.0\.1:[0-9]+/$')
        return task, query

    async def login(self, subject='private-sub', *, token=None, **kwargs):
        task, query = await self.start(**kwargs)
        self.responses.extend([token or response(), httpx.Response(200, json={'sub': subject})])
        self.assertIn('200 OK', await callback(query))
        return await task

    async def closed(self, query):
        with self.assertRaises(OSError):
            await callback(query)

    async def test_browser_pkce_permissions_and_secret_boundaries(self):
        before = local_data(self.db)
        task, query = await self.start()
        self.assertEqual(query['scope'], SCOPES)
        self.assertEqual(query['code_challenge_method'], 'S256')
        self.assertEqual(query['access_type'], 'offline')
        self.assertNotIn('code_verifier', query)
        self.responses.extend([response(), httpx.Response(200, json={'sub': 'private-sub', 'email': 'ignored'})])
        reply = await callback(query)
        self.assertIn('Content-Type: text/html; charset=utf-8', reply)
        self.assertIn('<html lang="ko">', reply)
        self.assertIn('src="data:image/png;base64,', reply)
        self.assertIn('Google 계정 인증이 완료되었습니다', reply)
        self.assertIn('마음나래 앱에서 연결 결과를 확인', reply)
        self.assertNotIn('private-', reply)
        self.assertNotIn(query['state'], reply)
        account = await task
        await self.closed(query)
        exchange, identity = self.requests
        data = fields(exchange.content.decode())
        self.assertEqual(str(exchange.url), 'https://oauth2.googleapis.com/token')
        self.assertEqual(exchange.method, 'POST')
        self.assertEqual(set(data), {'code', 'code_verifier', 'grant_type', 'client_id', 'redirect_uri'})
        self.assertEqual(data['code'], 'private-code')
        self.assertEqual(data['client_id'], CLIENT)
        self.assertEqual(data['redirect_uri'], query['redirect_uri'])
        digest = sha256(data['code_verifier'].encode()).digest()
        self.assertEqual(urlsafe_b64encode(digest).decode().rstrip('='), query['code_challenge'])
        self.assertEqual(str(identity.url), 'https://openidconnect.googleapis.com/v1/userinfo')
        self.assertEqual(identity.headers['Authorization'], 'Bearer private-access')
        self.assertEqual(account.subject, 'private-sub')
        self.assertEqual(self.service.repo.refresh_token(account), SecretBytes(b'private-refresh'))
        self.assertEqual(before, snapshot(self.db, LOCAL))
        with self.db.session() as con:
            row = con.execute('SELECT * FROM google_api_accounts').fetchone()
            self.assertNotIn('private-access', str(tuple(row)))
        self.assertNotIn('private-', repr((account, await self.service.access_token(account))))
        # Windows에서 열린 DB 파일의 읽기 잠금을 해제한 뒤 검사한다.
        self.db.lock()
        self.assertTrue(self.db.path.is_file())
        for path in self.root.rglob('*'):
            if path.is_file():
                with self.subTest(file=path.relative_to(self.root)):
                    self.assertFalse(b'private-' in path.read_bytes(), '인증 정보가 평문으로 남았습니다.')
        self.assertEqual(len(self.requests), 2)

    async def test_callback_server_without_close_clients(self):
        start_server = asyncio.start_server

        async def start(*args, **kwargs):
            server = await start_server(*args, **kwargs)
            return SimpleNamespace(sockets=server.sockets, start_serving=server.start_serving,
                                   close=server.close, wait_closed=server.wait_closed)

        with patch.object(asyncio, 'start_server', start):
            account = await self.login()
            self.assertEqual(account.subject, 'private-sub')

    async def test_parallel_attempts_reject_bad_host_path_state_and_duplicates(self):
        first, a = await self.start()
        second, b = await self.start()
        for field in ('state', 'code_challenge', 'redirect_uri'):
            self.assertNotEqual(a[field], b[field])
        for invalid in (dict(host='example.invalid'), dict(path='/other'),
                        dict(params={'code': 'x', 'state': b['state']}),
                        dict(params=[('code', 'x'), ('state', a['state']), ('state', a['state'])]),
                        dict(params={'code': 'x', 'state': a['state'], 'error': 'access_denied'})):
            reply = await callback(a, **invalid)
            self.assertIn('400 Bad Request', reply)
            self.assertIn('연결 요청을 확인할 수 없습니다', reply)
            self.assertNotIn('인증이 완료', reply)
        self.assertFalse(self.requests)
        reply = await callback(b, params=dict(error='access_denied', state=b['state']))
        self.assertIn('연결을 취소했습니다', reply)
        self.assertNotIn('인증이 완료', reply)
        with self.assertRaisesRegex(GoogleAuthError, '취소'):
            await second
        self.responses.extend([response(), httpx.Response(200, json={'sub': 'a'})])
        await callback(a)
        self.assertEqual((await first).subject, 'a')
        await self.closed(a)
        await self.closed(b)
        self.assertEqual(len(self.requests), 2)

    async def test_cancel_timeout_and_lock_release_listener(self):
        task, query = await self.start()
        address = urlsplit(query['redirect_uri'])
        reader, writer = await asyncio.open_connection(address.hostname, address.port)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(await asyncio.wait_for(reader.read(), 1))
        writer.close()
        await self.closed(query)
        task, query = await self.start(timeout=0.3)
        with self.assertRaisesRegex(GoogleAuthError, '시간'):
            await task
        await self.closed(query)
        task, query = await self.start()
        self.db.lock()
        with self.assertRaises(GoogleAuthError):
            await asyncio.wait_for(task, 2)
        await self.closed(query)
        self.assertFalse(self.requests)

    async def test_port_and_browser_failure(self):
        with patch.object(asyncio, 'start_server', side_effect=OSError('private-port')):
            with self.assertRaisesRegex(GoogleAuthError, '응답'):
                await self.service.connect('test')
        self.browser.side_effect = lambda url: self.launch(url) and False
        with self.assertRaisesRegex(GoogleAuthError, '브라우저'):
            await self.service.connect('test')
        await self.closed(fields(urlsplit(await self.urls.get()).query))
        self.assertFalse(self.requests)

    async def test_configuration_and_storage_fail_closed(self):
        with patch.dict(os.environ, {'MAEUMNARAE_GOOGLE_CLIENT_ID': ''}):
            with self.assertRaises(GoogleAuthError):
                GoogleAuthService(self.db)
        with patch.dict(os.environ, {'MAEUMNARAE_GOOGLE_CLIENT_ID': CLIENT}):
            self.assertFalse(await GoogleAuthService(self.db).accounts())
        with self.assertRaises(GoogleAuthError):
            GoogleAuthService(await asyncio.to_thread(self.open, 'legacy', legacy=True), CLIENT)
        self.browser.assert_not_called()
        self.assertFalse(self.requests)

    async def test_reconnect_checks_subject_and_resets_cached_events(self):
        account = await self.login()
        repo = self.service.repo
        calendar = repo.save_calendar(account, CALENDAR)
        calendar = repo.commit_sync(calendar, [EVENT], full=True, next_token='private-sync', query_version=1)
        with self.assertRaisesRegex(GoogleAuthError, '처음'):
            await self.login('other', previous=account)
        with self.assertRaisesRegex(GoogleAuthError, '이미'):
            await self.login()
        self.assertTrue(repo.events(calendar))
        renewed = await self.login(previous=account, token=response(refresh_token='replacement'))
        self.assertEqual(renewed.id, account.id)
        self.assertGreater(renewed.auth_revision, account.auth_revision)
        self.assertEqual(repo.refresh_token(renewed), SecretBytes(b'replacement'))
        selected, = repo.calendars(renewed)
        self.assertIsNone(selected.sync_token)
        self.assertFalse(repo.events(selected))
        with self.assertRaises(GoogleAuthError):
            await self.service.access_token(account)

    async def test_frozen_client_uses_only_build_id_for_exchange_and_refresh(self):
        self.enterContext(patch.object(sys, 'frozen', True, create=True))
        self.enterContext(patch.object(sys, '_MEIPASS', str(self.root), create=True))
        self.enterContext(patch.dict(os.environ, MAEUMNARAE_GOOGLE_CLIENT_ID=CLIENT,
                                    MAEUMNARAE_GOOGLE_CLIENT_SECRET='private-desktop',
                                    MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID='',
                                    MAEUMNARAE_BUILD_GOOGLE_CLIENT_SECRET=''))
        self.assertEqual(bundle_data(self.root), [])
        with self.assertRaises(GoogleAuthError):
            GoogleAuthService(self.db)
        for invalid in ('private-desktop', CLIENT + '\nsecret', '{"installed":{}}'):
            with patch.dict(os.environ, MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID=invalid):
                with self.assertRaises(ValueError):
                    bundle_data(self.root)
        with patch.dict(os.environ, MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID=CLIENT):
            (path, destination), = bundle_data(self.root)
        self.assertEqual(destination, '.')
        self.assertEqual(Path(path).read_bytes(), CLIENT.encode())
        service = GoogleAuthService(self.db, transport=self.transport)
        task, query = await self.start(service)
        self.assertEqual(query['client_id'], CLIENT)
        self.responses.extend([response(), httpx.Response(200, json={'sub': 'private-sub'}), response()])
        await callback(query)
        account = await task
        service.close()
        os.environ['MAEUMNARAE_GOOGLE_CLIENT_ID'] = 'other.apps.googleusercontent.com'
        reopened = GoogleAuthService(self.db, transport=self.transport)
        await reopened.access_token(account)
        tokens = [fields(r.content.decode()) for r in self.requests if str(r.url) == oauth.TOKEN]
        self.assertEqual([t['grant_type'] for t in tokens], ['authorization_code', 'refresh_token'])
        for token in tokens:
            self.assertEqual(token['client_id'], CLIENT)
            self.assertNotIn('client_secret', token)
        Path(path).write_bytes(b'bad-id')
        with self.assertRaises(GoogleAuthError):
            GoogleAuthService(self.db)

    async def test_desktop_secret_only_in_token_requests(self):
        with patch.dict(os.environ, MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID=CLIENT,
                        MAEUMNARAE_BUILD_GOOGLE_CLIENT_SECRET='{"installed":{}}'):
            with self.assertRaises(ValueError):
                bundle_data(self.root)
        with patch.dict(os.environ, MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID=CLIENT,
                        MAEUMNARAE_BUILD_GOOGLE_CLIENT_SECRET='GOCSPX-example'):
            bundle_data(self.root)
        self.enterContext(patch.object(sys, 'frozen', True, create=True))
        self.enterContext(patch.object(sys, '_MEIPASS', str(self.root), create=True))
        await self.check_secret_requests('GOCSPX-example')

    async def test_development_secret_only_in_token_requests(self):
        with patch.dict(os.environ, MAEUMNARAE_GOOGLE_CLIENT_ID=CLIENT,
                        MAEUMNARAE_GOOGLE_CLIENT_SECRET='private-desktop'):
            await self.check_secret_requests('private-desktop')

    async def check_secret_requests(self, secret):
        service = GoogleAuthService(self.db, transport=self.transport)
        task, query = await self.start(service)
        self.assertNotIn(secret, str(query))
        self.responses.extend([response(), httpx.Response(200, json={'sub': 'private-sub'}), response()])
        await callback(query)
        account = await task
        service.close()
        self.db.lock()
        reopened = GoogleAuthService(self.open(create=False), transport=self.transport)
        self.addCleanup(reopened.close)
        await reopened.access_token(account)
        self.assertEqual(len(self.requests), 3)
        refresh = fields(self.requests[-1].content.decode())
        self.assertEqual(refresh['grant_type'], 'refresh_token')
        self.assertEqual(refresh['refresh_token'], 'private-refresh')
        for request in self.requests:
            self.assertEqual(secret.encode() in request.content, str(request.url) == oauth.TOKEN)

    async def test_client_errors_are_sanitized(self):
        for error, message in [('invalid_request', 'Client Secret'), ('invalid_client', 'Client ID'),
                               ('redirect_uri_mismatch', '응답 주소')]:
            task, query = await self.start()
            self.responses.append(httpx.Response(400, json=dict(error=error,
                                  error_description='client_secret is missing private-detail')))
            await callback(query)
            with self.assertRaisesRegex(GoogleAuthError, message) as caught:
                await task
            self.assertNotIn('private-detail', str(caught.exception))

    async def test_failed_exchange_no_secrets_or_redirects(self):
        missing = httpx.Response(200, json={'access_token': 'private-access', 'token_type': 'Bearer',
                                           'expires_in': 3600, 'scope': SCOPES})
        errors = [response(scope='openid'), missing, response(expires_in=-4),
                  httpx.Response(400, json={'error': 'private-message'}),
                  httpx.Response(302, headers={'Location': 'https://example.invalid/private-location'}),
                  httpx.Response(200, content=b'private-' * 9000), httpx.Response(200, content=b'private-input'),
                  httpx.ConnectError('private-address')]
        with self.assertNoLogs(level=logging.WARNING):
            for item in errors:
                task, query = await self.start()
                self.responses.append(item)
                await callback(query)
                try:
                    await task
                except GoogleAuthError:
                    trace = traceback.format_exc()
                    self.assertNotIn('private-', trace)
                    self.assertNotIn(query['state'], trace)
                else:
                    self.fail('잘못된 인증 결과가 허용됨')
        self.assertEqual(len(self.requests), len(errors))
        self.assertFalse(await self.service.accounts())

    async def test_expiry_rotation_and_concurrent_401(self):
        with patch('maeumnarae.services.calendar.google_auth.monotonic', return_value=0):
            account = await self.login()
        self.responses.append(response(access_token='new', refresh_token='rotated'))
        with patch('maeumnarae.services.calendar.google_auth.monotonic', return_value=3601):
            first, second = await asyncio.gather(self.service.access_token(account), self.service.access_token(account))
            self.assertEqual(first, second)
            self.assertEqual(first.get_secret_value(), 'new')
            self.assertEqual(self.service.repo.refresh_token(account), SecretBytes(b'rotated'))
            self.assertEqual(fields(self.requests[-1].content.decode()), dict(client_id=CLIENT,
                             grant_type='refresh_token', refresh_token='private-refresh'))
            self.responses.append(httpx.Response(200, json=dict(access_token='reissued',
                                                               expires_in=3600, token_type='Bearer')))
            values = await asyncio.gather(*(self.service.access_token(account, rejected=first) for _ in range(3)))
            self.assertTrue(all(value.get_secret_value() == 'reissued' for value in values))
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(fields(self.requests[-1].content.decode())['refresh_token'], 'rotated')
        self.assertEqual(self.service.repo.refresh_token(account), SecretBytes(b'rotated'))
        with self.assertRaises(DatabaseError):
            self.service.repo.rotate_refresh_token(account, SecretBytes(b'old'), SecretBytes(b'late'))
        self.assertEqual(self.service.repo.refresh_token(account), SecretBytes(b'rotated'))
        self.db.lock()
        self.assertFalse(self.db._google_access_tokens)
        with self.assertRaises(GoogleAuthError):
            await self.service.access_token(account)

    async def test_transient_failure_preserves_grant_revocation_clears_only_target(self):
        account = await self.login()
        other = await self.login('other', token=response(access_token='other', refresh_token='second'))
        repo = self.service.repo
        calendar = repo.save_calendar(account, CALENDAR)
        repo.commit_sync(calendar, [EVENT], full=True, next_token='private-sync', query_version=1)
        rejected = await self.service.access_token(account)
        self.responses.extend([httpx.ReadTimeout('private-error'), httpx.Response(503, json={'error': 'invalid_grant'}),
                               httpx.Response(400, json={'error': 'invalid_grant'})])
        for _ in range(2):
            with self.assertRaises(GoogleAuthError):
                await self.service.access_token(account, rejected=rejected)
            self.assertEqual(repo.refresh_token(account), SecretBytes(b'private-refresh'))
            self.assertTrue(repo.calendars(account))
        with self.assertRaisesRegex(GoogleAuthError, '다시 연결'):
            await self.service.access_token(account)
        expired, unchanged = await self.service.accounts()
        self.assertEqual(unchanged, other)
        self.assertEqual(expired.state, 'reconnect')
        self.assertEqual((await self.service.access_token(other)).get_secret_value(), 'other')
        with self.db.session() as con:
            self.assertIsNone(con.execute('SELECT refresh_token FROM google_api_accounts WHERE id=?',
                                          (account.id,)).fetchone()[0])
            for table in ('google_api_events', 'google_api_calendars'):
                self.assertFalse(con.execute(f'SELECT * FROM {table}').fetchall())
        restored = await self.login(previous=expired)
        self.assertEqual(restored.state, 'connected')

    async def test_scope_reduction_during_refresh(self):
        account = await self.login()
        token = await self.service.access_token(account)
        self.responses.append(response(scope='openid'))
        with self.assertRaisesRegex(GoogleAuthError, '권한'):
            await self.service.access_token(account, rejected=token)
        self.assertEqual((await self.service.accounts())[0].state, 'reconnect')

    async def test_late_identity_and_refresh_cannot_write_after_lock_or_disconnect(self):
        account = await self.login()
        token = await self.service.access_token(account)

        async def removed():
            self.service.repo.disconnect_account(account)
            return response(refresh_token='late')

        self.responses.append(removed)
        with self.assertRaises(GoogleAuthError):
            await self.service.access_token(account, rejected=token)
        self.assertFalse(await self.service.accounts())

        async def locked():
            self.db.lock()
            return httpx.Response(200, json={'sub': 'late'})

        task, query = await self.start()
        self.responses.extend([response(), locked])
        await callback(query)
        with self.assertRaises(GoogleAuthError):
            await task
        reopened = GoogleAuthService(await asyncio.to_thread(self.open, create=False), CLIENT, transport=self.transport)
        self.assertFalse(await reopened.accounts())

    async def test_account_db_client_boundaries_and_local_disconnect(self):
        a = await self.login()
        b = await self.login('other', token=response(access_token='b', refresh_token='second'))
        separate = GoogleAuthService(await asyncio.to_thread(self.open, 'other'), CLIENT, transport=self.transport)
        c = await self.login(service=separate, token=response(access_token='c', refresh_token='third'))
        self.assertEqual(a.id, c.id)
        other_client = GoogleAuthService(self.db, 'other.apps.googleusercontent.com', transport=self.transport)
        for service in (separate, other_client):
            with self.assertRaises(GoogleAuthError):
                await service.access_token(a)
            with self.assertRaises(GoogleAuthError):
                await service.disconnect(a, revoke=True)
            with self.assertRaises(GoogleAuthError):
                await service.connect('wrong', previous=a)
        await self.service.disconnect(a)
        self.assertEqual(await self.service.accounts(), [b])
        self.assertEqual((await self.service.access_token(b)).get_secret_value(), 'b')
        self.assertEqual((await separate.access_token(c)).get_secret_value(), 'c')
        with self.assertRaises(GoogleAuthError):
            await self.service.access_token(a)
        self.assertEqual(len(self.requests), 6)

    async def test_explicit_revocation_and_offline_local_removal(self):
        for code in (200, 503):
            account = await self.login()
            self.responses.append(httpx.Response(code))
            if code == 200:
                await self.service.disconnect(account, revoke=True)
            else:
                with self.assertRaisesRegex(GoogleAuthError, '해제했습니다'):
                    await self.service.disconnect(account, revoke=True)
            request = self.requests[-1]
            self.assertEqual(str(request.url), 'https://oauth2.googleapis.com/revoke')
            self.assertEqual(request.method, 'POST')
            self.assertEqual(fields(request.content.decode()), {'token': 'private-refresh'})
            self.assertFalse(await self.service.accounts())
            self.assertFalse(self.db._google_access_tokens)

    async def test_unverified_identity_and_closed_window(self):
        task, query = await self.start()
        self.responses.extend([response(id_token='private-unverified'),
                               httpx.Response(200, json={'email': 'private-email'})])
        await callback(query)
        with self.assertRaises(GoogleAuthError):
            await task
        self.assertFalse(await self.service.accounts())
        task, query = await self.start()
        self.service.close()
        with self.assertRaises(GoogleAuthError):
            await asyncio.wait_for(task, 2)
        await self.closed(query)
        self.assertEqual(len(self.requests), 2)

    async def test_refresh_after_reopen_and_two_callers(self):
        await self.login()
        self.db.lock()
        reopened = await asyncio.to_thread(self.open, create=False)
        first = GoogleAuthService(reopened, CLIENT, transport=self.transport)
        second = GoogleAuthService(reopened, CLIENT, transport=self.transport)
        account, = await first.accounts()
        self.responses.append(response(access_token='after-open'))
        tokens = await asyncio.gather(first.access_token(account), second.access_token(account))
        self.assertEqual(tokens[0], tokens[1])
        self.assertEqual(tokens[0].get_secret_value(), 'after-open')
        self.assertEqual(len(self.requests), 3)
        with self.assertRaises(GoogleAuthError):
            await first.disconnect(account, revoke='false')
        self.assertEqual(await first.accounts(), [account])
