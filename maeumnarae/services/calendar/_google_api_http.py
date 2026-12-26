"""Calendar v3 전용 비동기 전송. 서버의 오류 본문이나 요청 주소를 예외에 담지 않는다."""

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import random
import ssl

import httpx

from maeumnarae.services.system.tls import ssl_context

_BASE = 'https://www.googleapis.com/calendar/v3/'
MAX_BYTES = 5_000_000
_MESSAGES = {
    'auth': '구글 계정을 다시 연결해 주세요.',
    'permission': '이 캘린더에서 요청한 작업을 할 권한이 없습니다.',
    'limit': '요청이 많습니다. 잠시 후 다시 시도해 주세요.',
    'quota': '구글 캘린더 사용 한도에 도달했습니다. 나중에 다시 시도해 주세요.',
    'missing': '일정이나 캘린더를 찾을 수 없습니다.',
    'duplicate': '이미 등록된 일정인지 새로고침해 확인해 주세요.',
    'expired': '캘린더를 처음부터 다시 불러와 주세요.',
    'gone': '더 이상 사용할 수 없는 일정이나 캘린더입니다.',
    'conflict': '다른 곳에서 일정이 바뀌었습니다. 최신 일정을 확인해 주세요.',
    'server': '구글 캘린더에 일시적인 문제가 있습니다. 잠시 후 다시 시도해 주세요.',
    'network': '인터넷 연결을 확인한 뒤 다시 시도해 주세요.',
    'timeout': '응답 시간이 지났습니다. 잠시 후 다시 시도해 주세요.',
    'tls': '구글 캘린더에 안전하게 연결하지 못했습니다.',
    'invalid': '구글 캘린더의 응답을 확인할 수 없습니다. 다시 불러와 주세요.',
    'input': '구글 일정의 입력 내용을 확인해 주세요.',
    'request': '구글 캘린더에서 요청을 처리하지 못했습니다.',
    'series': '이 범위는 마음나래에서 변경하기 어렵습니다. 구글 캘린더 웹에서 편집해 주세요.',
    'split': '나눈 일정의 저장 결과를 먼저 확인해 주세요. 구글 캘린더 웹에서도 확인할 수 있습니다.',
}


class GoogleApiError(ValueError):
    def __init__(self, code, status=None, *, retry_after=0, uncertain=False):
        message = '변경 결과를 확인하지 못했습니다. 새로고침해 주세요.' if uncertain else _MESSAGES[code]
        super().__init__(message)
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.uncertain = uncertain
        self.event_id = None  # 생성 결과를 재조회할 때만 사용한다.


def _retry_after(value):
    if not value:
        return 0
    try:
        if value.isascii() and value.isdigit():
            return int(value)
        return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, OverflowError, TypeError):
        return 0


def _status(status, body, incremental):
    if status == 403:
        try:
            reasons = {entry['reason'] for entry in json.loads(body)['error']['errors']}
        except (ValueError, TypeError, KeyError, RecursionError):
            reasons = set()
        if reasons & {'quotaExceeded', 'dailyLimitExceeded', 'calendarUsageLimitsExceeded'}:
            return 'quota'
        if reasons and reasons <= {'rateLimitExceeded', 'userRateLimitExceeded'}:
            return 'limit'
        return 'permission'
    if 500 <= status < 600:
        return 'server'
    return {401: 'auth', 404: 'missing', 409: 'duplicate', 410: 'expired' if incremental else 'gone',
            412: 'conflict', 429: 'limit'}.get(status, 'request')


async def _send(client, method, path, params, token, body, etag):
    headers = {'Authorization': 'Bearer ' + token.get_secret_value(), 'Accept-Encoding': 'identity'}
    if etag:
        headers['If-Match'] = etag
    async with client.stream(method, _BASE + path, params=params, headers=headers, json=body) as response:
        status = response.status_code
        raw = bytearray()
        if status == 403 or (response.is_success and method != 'DELETE'):
            if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                raise GoogleApiError('invalid', status, uncertain=method != 'GET' and response.is_success)
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > MAX_BYTES:
                    raise GoogleApiError('invalid', status, uncertain=method != 'GET' and response.is_success)
                raw.extend(chunk)
        if not response.is_success:
            code = await asyncio.to_thread(_status, status, raw, 'syncToken' in params)
            raise GoogleApiError(code, status, retry_after=_retry_after(response.headers.get('Retry-After')),
                                 uncertain=method != 'GET' and (status >= 500 or status in (408, 409)))
        if method == 'DELETE':
            return {}, 0
        try:
            data = await asyncio.to_thread(json.loads, raw)
            if isinstance(data, dict):
                return data, len(raw)
        except (ValueError, RecursionError):
            pass
        raise GoogleApiError('invalid', status, uncertain=method != 'GET')


async def request(auth, account, calendar, transport, method, path, params, *, body=None, etag=None):
    """인증 거절은 한 번 갱신한다. 결과가 불분명한 변경 요청은 반복하지 않는다."""
    rejected = None
    retries = 0
    context = await asyncio.to_thread(ssl_context)
    while True:
        if calendar is not None:
            await auth.check_access(account, calendar)
        token = await auth.access_token(account, rejected=rejected)
        await auth.check_access(account, calendar)
        try:
            async with asyncio.timeout(20):
                async with httpx.AsyncClient(verify=context, trust_env=False, follow_redirects=False,
                                             timeout=10, transport=transport) as client:
                    result = await _send(client, method, path, params, token, body, etag)
        except GoogleApiError as error:
            if error.status == 401 and rejected is None:
                rejected = token
                continue
            failure = error
        except (TimeoutError, httpx.TimeoutException):
            failure = GoogleApiError('timeout', uncertain=method != 'GET')
        except (httpx.TransportError, OSError) as error:
            cause = error
            while cause is not None:
                if isinstance(cause, ssl.SSLError):
                    raise GoogleApiError('tls') from None
                cause = cause.__cause__
            if not isinstance(error, (httpx.NetworkError, httpx.RemoteProtocolError, ConnectionError)):
                raise GoogleApiError('network', uncertain=method != 'GET') from None
            failure = GoogleApiError('network', uncertain=method != 'GET')
        else:
            await auth.check_access(account, calendar)
            return result

        transient = (failure.code in ('limit', 'timeout', 'network')
                     or failure.status in (500, 502, 503, 504))
        if method != 'GET' or not transient or retries >= 3 or failure.retry_after > 60:
            raise failure
        await asyncio.sleep(max(failure.retry_after, 2 ** retries + random.random()))
        retries += 1
