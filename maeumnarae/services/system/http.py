"""Bounded synchronous GET requests for external services."""
import logging
import ssl
from collections.abc import Callable
from io import BytesIO
from threading import Event
from time import monotonic
from typing import BinaryIO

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


def download_client(timeout: float, context: ssl.SSLContext | None = None) -> httpx.Client:
    verify = context or ssl.create_default_context(cafile=certifi.where())
    return httpx.Client(verify=verify, timeout=timeout, headers={'Accept-Encoding': 'identity'})


def get_bytes(url: str, *, timeout: float, max_bytes: int, params=None, headers=None,
              context: ssl.SSLContext | None = None, follow_redirects: bool = True,
              max_seconds: float | None = None) -> bytes:
    body = BytesIO()
    with download_client(timeout, context) as client:
        download_to(client, url, body, max_bytes=max_bytes, params=params, headers=headers,
                    follow_redirects=follow_redirects, max_seconds=max_seconds)
    return body.getvalue()


def download_to(client: httpx.Client, url: str, output: BinaryIO, *, max_bytes: int, params=None, headers=None,
                follow_redirects: bool = True,
                max_seconds: float | None = None, cancelled: Event | None = None,
                on_progress: Callable[[int], None] | None = None) -> None:
    try:
        request = client.build_request('GET', url, params=params, headers=headers)
        deadline = monotonic() + max_seconds if max_seconds is not None else None
        # HTTPX's automatic redirects buffer intermediate bodies without a limit.
        for _ in range(client.max_redirects + 1):
            response = client.send(request, stream=True)
            try:
                if follow_redirects and response.next_request is not None:
                    if request.url.scheme == 'https' and response.next_request.url.scheme != 'https':
                        raise ValueError('Insecure redirect')
                    request = response.next_request
                    continue
                if not response.is_success:
                    raise HttpStatusError(response.status_code)
                if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
                    raise ValueError('Unexpected content encoding')
                received = 0
                for chunk in response.iter_bytes():
                    if cancelled is not None and cancelled.is_set():
                        raise InterruptedError('Download cancelled')
                    received += len(chunk)
                    if (received > max_bytes
                            or (deadline is not None and monotonic() > deadline)):
                        raise ResponseLimitError()
                    output.write(chunk)
                    if on_progress is not None:
                        on_progress(received)
                if deadline is not None and monotonic() > deadline:
                    raise ResponseLimitError()
                return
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
