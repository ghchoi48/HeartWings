"""크기와 SHA-256이 알려진 파일을 검증한 뒤에만 대상 경로에 공개한다."""

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event

import httpx

from maeumnarae.services.system.http import download_to


def file_matches(path: Path, size: int, sha256: str) -> bool:
    if not path.is_file():
        return False
    with path.open('rb') as stream:
        return (os.fstat(stream.fileno()).st_size == size
                and hashlib.file_digest(stream, 'sha256').hexdigest() == sha256)


def download_verified(client: httpx.Client, url: str, target: Path, size: int, sha256: str, *,
                      on_progress: Callable[[int], None] | None = None,
                      cancelled: Event | None = None, max_seconds: float | None = None) -> Path:
    """진행 콜백에 누적 바이트 수를 전달한다. 실패하면 기존 파일을 유지한다."""
    stream = NamedTemporaryFile(dir=target.parent, suffix='.part', delete=False)
    partial = Path(stream.name)
    try:
        with stream:
            download_to(client, url, stream, max_bytes=size, max_seconds=max_seconds,
                        cancelled=cancelled, on_progress=on_progress)
        if not file_matches(partial, size, sha256):
            raise ValueError('다운로드한 파일의 크기 또는 SHA-256이 일치하지 않습니다.')
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError('Download cancelled')
        return partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
