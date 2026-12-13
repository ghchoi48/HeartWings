"""공개 GitHub Releases의 최신 정식 버전 조회."""

import json
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from urllib.parse import quote
from uuid import uuid4

from packaging.version import InvalidVersion, Version

from maeumnarae.core.program_info import GITHUB_URL, PROGRAM_VERSION
from maeumnarae.services.system.downloads import download_verified, file_matches
from maeumnarae.services.system.http import ResponseLimitError, download_client, get_bytes


@dataclass(frozen=True)
class Installer:
    url: str
    size: int
    sha256: str

    def download(self, cancelled: Event, on_progress: Callable[[int], None] | None = None) -> Path:
        folder = Path(tempfile.gettempdir()) / 'maeumnarae' / 'updates'
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = folder / f'setup-{uuid4().hex}.exe'
        with download_client(timeout=30) as client:
            return download_verified(client, self.url, target, self.size, self.sha256,
                                     max_seconds=1800, cancelled=cancelled, on_progress=on_progress)

    def launch(self, path: Path) -> bool:
        if not file_matches(path, self.size, self.sha256):
            raise ValueError('설치 파일 검증에 실패했습니다.')
        os.startfile(str(path))
        return True


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    url: str
    installer: Installer | None = None


def _windows_installer(assets: object, tag: str) -> Installer | None:
    """해당 태그의 Windows 설치 파일과 GitHub가 제공한 검증 정보를 선택한다."""
    if not isinstance(assets, list):
        return None
    prefix = f'{GITHUB_URL}/releases/download/{quote(tag, safe="")}/'
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = asset.get('name')
        url = asset.get('browser_download_url')
        size = asset.get('size')
        digest = asset.get('digest')
        if (isinstance(name, str) and name.lower().endswith('windows-x64-setup.exe')
                and url == prefix + quote(name, safe='')
                and isinstance(size, int) and 0 < size <= 2**31
                and isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest)):
            return Installer(url, size, digest.removeprefix('sha256:'))
    return None


def parse_version(value: object) -> Version | None:
    """빌드 메타데이터를 제외한 공개 버전을 반환한다."""
    if not isinstance(value, str):
        return None
    try:
        version = Version(value)
    except InvalidVersion:
        return None
    return Version(version.public) if version.local else version


def _release_data(path, version, max_bytes, params=None):
    repository = GITHUB_URL.removeprefix('https://github.com/')
    headers = {
        'Accept': 'application/vnd.github+json',
        'User-Agent': f'HeartWings/{version}',
        'X-GitHub-Api-Version': '2022-11-28',
    }
    raw = get_bytes(f'https://api.github.com/repos/{repository}/{path}', params=params,
                    headers=headers, timeout=8, max_bytes=max_bytes)
    return json.loads(raw)


def fetch_update(current_version: str = PROGRAM_VERSION) -> Release | None:
    current = parse_version(current_version)
    if current is None:
        return None
    try:
        data = _release_data('releases/latest', current_version, 1_000_000)
        if not isinstance(data, dict) or data.get('draft') or data.get('prerelease'):
            return None
        tag = data.get('tag_name')
        latest = parse_version(tag)
        if latest is None or latest.is_prerelease or latest <= current:
            return None
        notes = data.get('body')
        if not isinstance(notes, str) or not notes.strip():
            notes = '등록된 변경사항이 없습니다.'
        return Release(tag, notes, f'{GITHUB_URL}/releases/tag/{quote(tag, safe="")}',
                       _windows_installer(data.get('assets'), tag))
    except (OSError, ValueError):
        # 오프라인, 시간 초과, API 제한, 릴리스 없음은 앱 시작을 방해하지 않는다.
        return None


def fetch_release_history(page: int = 1) -> tuple[list[Release], bool]:
    """공개 릴리스 내역 한 페이지와 다음 페이지 가능 여부를 반환한다."""
    if page < 1:
        raise ValueError('페이지는 1 이상이어야 합니다.')
    try:
        data = _release_data('releases', PROGRAM_VERSION, 4_000_000, {'per_page': 20, 'page': page})
    except ResponseLimitError:
        raise ValueError('업데이트 내역이 너무 큽니다.') from None
    if not isinstance(data, list):
        raise ValueError('업데이트 내역 형식이 올바르지 않습니다.')
    releases = []
    for item in data:
        if not isinstance(item, dict) or item.get('draft') or item.get('prerelease'):
            continue
        tag = item.get('tag_name')
        version = parse_version(tag)
        if version is None or version.is_prerelease:
            continue
        notes = item.get('body')
        if not isinstance(notes, str) or not notes.strip():
            notes = '등록된 변경사항이 없습니다.'
        releases.append(Release(tag, notes, f'{GITHUB_URL}/releases/tag/{quote(tag, safe="")}'))
    return releases, len(data) == 20
