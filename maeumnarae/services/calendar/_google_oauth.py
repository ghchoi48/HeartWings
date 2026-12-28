"""데스크톱 승인과 Google 인증 전용 통신. DB와 캘린더 자료에는 접근하지 않는다."""

import asyncio
from base64 import b64encode, urlsafe_b64encode
from functools import lru_cache
from hashlib import sha256
from http.client import parse_headers
from io import BytesIO
import json
import logging
import secrets
from urllib.parse import parse_qs, urlencode
import webbrowser

import httpx
from PIL import Image
from pydantic import SecretBytes, SecretStr

from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.services.system.tls import ssl_context

# 인증 서비스만 단독으로 불러와도 services.system.http와 같은 로그 정책을 적용한다.
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)

SCOPES = ('openid', 'https://www.googleapis.com/auth/calendar.calendarlist.readonly',
          'https://www.googleapis.com/auth/calendar.events')
AUTHORIZE = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN = 'https://oauth2.googleapis.com/token'
USER_INFO = 'https://openidconnect.googleapis.com/v1/userinfo'
REVOKE = 'https://oauth2.googleapis.com/revoke'
_CANCELLED = '구글 계정 연결을 취소했습니다.'
_INVALID = '구글의 응답을 확인할 수 없습니다. 다시 시도해 주세요.'
_FAILED = '구글에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.'


class GoogleAuthError(ValueError):
    """사용자에게 표시할 수 있는 고정 안내만 전달한다."""


class ConnectionFailed(GoogleAuthError):
    """접근 값 갱신 중 인터넷 연결이 끊긴 경우에도 정상 캐시를 유지한다."""


class InvalidGrant(GoogleAuthError):
    def __init__(self):
        super().__init__('구글 계정을 다시 연결해 주세요.')


class MissingScope(GoogleAuthError):
    def __init__(self):
        super().__init__('캘린더 목록과 일정에 대한 권한을 모두 허용해 주세요.')


def _value(value):
    return isinstance(value, str) and value.isascii() and value.isprintable() and value.split() == [value]


def _callback(raw, host, state):
    line, headers = raw.split(b'\r\n', 1)
    method, path, version = line.decode('ascii').split(' ')
    if (method != 'GET' or not path.startswith('/?') or version != 'HTTP/1.1'
            or parse_headers(BytesIO(headers)).get_all('Host') != [host]):
        return None
    fields = parse_qs(path[2:], keep_blank_values=True, max_num_fields=32, errors='strict')
    if any(len(values) != 1 for values in fields.values()):
        return None
    received = fields.get('state', [''])[0]
    if not received.isascii() or not secrets.compare_digest(received, state):
        return None
    if 'iss' in fields and fields['iss'] != ['https://accounts.google.com']:
        return None
    if ('error' in fields) == ('code' in fields):
        return None
    if 'error' in fields:
        return GoogleAuthError(_CANCELLED if fields['error'] == ['access_denied'] else _INVALID)
    code = fields['code'][0]
    return SecretStr(code) if _value(code) else None


@lru_cache(maxsize=1)
def _logo_html():
    try:
        with Image.open(RESOURCE_ROOT / 'icons' / 'logo.png') as logo:
            logo.thumbnail((192, 192), Image.Resampling.LANCZOS)
            buffer = BytesIO()
            logo.save(buffer, format='PNG')
    except OSError:
        return ''
    data = b64encode(buffer.getvalue()).decode('ascii')
    return f'<img src="data:image/png;base64,{data}" width="96" height="96" alt="마음나래">'


def _callback_page(value, logo):
    if isinstance(value, SecretStr):
        title = 'Google 계정 인증이 완료되었습니다'
        guide = '이 탭을 닫고 마음나래 앱에서 연결 결과를 확인해 주세요.'
    else:
        title = str(value) if isinstance(value, GoogleAuthError) else '연결 요청을 확인할 수 없습니다.'
        guide = '이 탭을 닫고 마음나래 앱에서 다시 시도해 주세요.'
    return f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} | 마음나래</title>
<style>
body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:#f6fafc;
        font-family:Pretendard,"Apple SD Gothic Neo","Malgun Gothic",sans-serif; }}
main {{ padding:24px; text-align:center; word-break:keep-all; text-wrap:balance; }}
h1 {{ margin:24px 0 12px; font-size:clamp(22px,4vw,30px); letter-spacing:-.04em; color:#193951; }}
p {{ margin:0; line-height:1.7; color:#455f70; }}
</style>
<main>{logo}<h1>{title}</h1><p>{guide}</p></main>
</html>"""


async def authorize(client_id, check):
    """한 번만 응답하는 IPv4 루프백. 브라우저가 보낸 URL이나 오류를 기록하지 않는다."""
    logo = await asyncio.to_thread(_logo_html)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    result = asyncio.get_running_loop().create_future()
    clients = set()

    async def receive(reader, writer):
        clients.add(writer)
        try:
            if result.done():
                return
            async with asyncio.timeout(2):
                raw = await reader.readuntil(b'\r\n\r\n')
                value = _callback(raw, host, state)
                valid = value is not None and not result.done()
                if valid:
                    result.set_result(value)
                status = '200 OK' if valid else '400 Bad Request'
                body = _callback_page(value if valid else None, logo)
                writer.write((f'HTTP/1.1 {status}\r\nConnection: close\r\nCache-Control: no-store\r\n'
                              "Content-Security-Policy: default-src 'none'; img-src data:; style-src 'unsafe-inline'\r\n"
                              "Referrer-Policy: no-referrer\r\n"
                              f'Content-Type: text/html; charset=utf-8\r\n\r\n{body}').encode())
                await writer.drain()
        except Exception:
            # 불완전한 요청이나 브라우저의 사전 연결도 시도 자체를 끝내지 않는다.
            pass
        finally:
            clients.discard(writer)
            writer.close()

    try:
        server = await asyncio.start_server(receive, '127.0.0.1', 0, limit=16384, start_serving=False)
    except OSError:
        raise GoogleAuthError('이 컴퓨터에서 로그인 응답을 받을 수 없습니다. 보안 설정을 확인해 주세요.') from None
    try:
        host = f'127.0.0.1:{server.sockets[0].getsockname()[1]}'
        redirect = f'http://{host}/'
        query = urlencode(dict(client_id=client_id, redirect_uri=redirect, response_type='code',
                               scope=' '.join(SCOPES), state=state, code_challenge=challenge,
                               code_challenge_method='S256', access_type='offline', prompt='select_account consent'))
        await server.start_serving()
        check()
        if not await asyncio.to_thread(webbrowser.open, f'{AUTHORIZE}?{query}'):
            raise GoogleAuthError('기본 웹 브라우저를 열 수 없습니다. 브라우저 설정을 확인해 주세요.')
        while not result.done():
            check()
            await asyncio.wait([result], timeout=0.2)
        value = result.result()
        if isinstance(value, GoogleAuthError):
            raise value
        return dict(grant_type='authorization_code', code=value.get_secret_value(), redirect_uri=redirect,
                    code_verifier=verifier)
    finally:
        result.cancel()
        server.close()
        # uvloop 서버에는 close_clients()가 없다. 브라우저의 사전 연결도 직접 닫는다.
        for writer in clients:
            writer.close()
        await server.wait_closed()


async def request(url, *, check, data=None, access=None, transport=None):
    """고정된 HTTPS 대상에만 요청한다. 리디렉션과 오류 본문은 전달하지 않는다."""
    if url not in (TOKEN, USER_INFO, REVOKE) or (access is not None) != (url == USER_INFO):
        raise GoogleAuthError(_INVALID)
    headers = {'Accept-Encoding': 'identity'}
    if access is not None:
        headers['Authorization'] = 'Bearer ' + access.get_secret_value()
    try:
        async with asyncio.timeout(20):
            context = await asyncio.to_thread(ssl_context)
            async with httpx.AsyncClient(verify=context, trust_env=False, follow_redirects=False,
                                         timeout=10, transport=transport) as client:
                check()
                async with client.stream('POST' if data else 'GET', url, data=data, headers=headers) as response:
                    if response.status_code == 200 and url == REVOKE:
                        return
                    if response.status_code not in (200, 400, 401):
                        raise GoogleAuthError(_FAILED)
                    if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                        raise GoogleAuthError(_INVALID)
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        check()
                        if len(body) + len(chunk) > 65536:
                            raise GoogleAuthError(_INVALID)
                        body.extend(chunk)
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise GoogleAuthError(_INVALID)
        if response.status_code == 200:
            return payload
        if url == TOKEN:
            error = payload.get('error')
            if error == 'invalid_grant':
                raise InvalidGrant()
            if error == 'invalid_request' and 'client_secret' in str(payload.get('error_description', '')).lower():
                raise GoogleAuthError('구글에서 Client Secret을 요구합니다. 데스크톱 앱 인증 설정을 확인해 주세요.')
            if error in ('invalid_client', 'unauthorized_client'):
                raise GoogleAuthError('구글이 앱 인증을 거부했습니다. 데스크톱 앱의 Client ID와 인증 설정을 확인해 주세요.')
            if error == 'redirect_uri_mismatch':
                raise GoogleAuthError('로그인 응답 주소가 일치하지 않습니다. 데스크톱 앱용 Client ID를 사용해 주세요.')
        if url == USER_INFO:
            raise GoogleAuthError('구글 계정 식별 정보를 확인하지 못했습니다. 다시 로그인해 주세요.')
        raise GoogleAuthError('구글에서 연결을 허용하지 않았습니다. 계정과 앱 설정을 확인해 주세요.')
    except GoogleAuthError:
        raise
    except (TimeoutError, httpx.TransportError, ConnectionError):
        raise ConnectionFailed(_FAILED) from None
    except Exception:
        raise GoogleAuthError(_FAILED) from None


def tokens(payload, *, refreshing=False):
    scope = payload.get('scope', ' '.join(SCOPES) if refreshing else '')
    if not isinstance(scope, str) or not scope.strip():
        raise GoogleAuthError(_INVALID)
    if not set(SCOPES).issubset(scope.split()):
        raise MissingScope()
    access, lifetime = payload.get('access_token'), payload.get('expires_in')
    if (not _value(access) or payload.get('token_type') != 'Bearer'
            or type(lifetime) is not int or not 0 < lifetime <= 86400):
        raise GoogleAuthError(_INVALID)
    refresh = None
    if 'refresh_token' in payload:
        if not _value(payload['refresh_token']):
            raise GoogleAuthError(_INVALID)
        refresh = SecretBytes(payload['refresh_token'].encode())
    elif not refreshing:
        raise GoogleAuthError('계정을 계속 사용할 수 있도록 구글에서 연결을 다시 허용해 주세요.')
    return SecretStr(access), lifetime, refresh, ' '.join(sorted(set(scope.split())))


def subject(data):
    value = data.get('sub')
    if not _value(value) or len(value) > 255:
        raise GoogleAuthError(_INVALID)
    return value
