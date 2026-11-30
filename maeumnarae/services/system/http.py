"""Bounded synchronous GET requests for external services."""
import logging
import ssl
from time import monotonic

import certifi
import httpx


# HTTPX info and httpcore debug traces can contain API keys or private ICS URLs.
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)


class ResponseLimitError(ValueError):
    """The response exceeded its byte or elapsed-time budget."""


class HttpStatusError(OSError):
    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f'HTTP {status_code}')


def get_bytes(url: str, *, timeout: float, max_bytes: int, params=None, headers=None,
              context: ssl.SSLContext | None = None, follow_redirects: bool = True,
              max_seconds: float | None = None) -> bytes:
    verify = context or ssl.create_default_context(cafile=certifi.where())
    try:
        with httpx.Client(verify=verify, timeout=timeout, headers={'Accept-Encoding': 'identity'}) as client:
            request = client.build_request('GET', url, params=params, headers=headers)
            deadline = monotonic() + max_seconds if max_seconds is not None else None
            # HTTPX's automatic redirects buffer intermediate bodies without a limit.
            for _ in range(client.max_redirects + 1):
                response = client.send(request, stream=True)
                try:
                    if follow_redirects and response.next_request is not None:
                        request = response.next_request
                        continue
                    if not response.is_success:
                        raise HttpStatusError(response.status_code)
                    if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                        raise ValueError('Unexpected content encoding')
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if (len(body) + len(chunk) > max_bytes
                                or (deadline is not None and monotonic() > deadline)):
                            raise ResponseLimitError()
                        body.extend(chunk)
                    if deadline is not None and monotonic() > deadline:
                        raise ResponseLimitError()
                    return bytes(body)
                finally:
                    response.close()
            raise OSError('Too many redirects')
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        # httpx/httpcore wrap TLS failures. Preserve only the SSL category.
        cause = error
        while cause is not None:
            if isinstance(cause, ssl.SSLError):
                raise type(cause)('TLS connection failed') from None
            cause = cause.__cause__ or cause.__context__
        raise OSError('HTTP request failed') from None
