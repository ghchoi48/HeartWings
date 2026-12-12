"""로컬 저장, 다운로드, 외부 사본에 공통으로 쓰는 백업 파일명."""

import os
import re
from datetime import datetime
from pathlib import Path

_PREFIXES = {
    'manual': '사용자요청-수동',
    'automatic': '정기백업-자동',
    'before-reset': '전체초기화전-자동',
    'before-update': '업데이트전-자동',
    'before-restore': '전체복원전-자동',
    'before-partial-restore': '부분복원전-자동',
    'external': '외부보관-자동',
}
_SCOPES = {'full': '전체', 'counseling_school': '상담', 'personal': '개인'}
_NAMES = {f'{prefix}-{scope}': reason for reason, prefix in _PREFIXES.items() for scope in _SCOPES.values()}
_PATTERN = re.compile(r'(.+)-([0-9]{14})(?:-([0-9]+))?\.(?:mnbak|db)')


def backup_filename(reason: str, kind: str, when: datetime, suffix: str = '.mnbak') -> str:
    return f'{_PREFIXES[reason]}-{_SCOPES[kind]}-{when:%Y%m%d%H%M%S}{suffix}'


def filename_reason(name: str) -> str | None:
    """파일명은 표시와 후보 선별에만 사용한다. 검증과 삭제 권한은 별도로 확인한다."""
    match = _PATTERN.fullmatch(name)
    return _NAMES.get(match[1]) if match else None


def export_filename(item: dict) -> str:
    """기존 백업은 관리 기록에 생성 정보가 있을 때만 내보내는 사본에 새 이름을 쓴다."""
    name = item['name']
    if not item['managed'] or filename_reason(name):
        return name
    try:
        when = datetime.fromisoformat(item['created_at']).astimezone()
        return backup_filename(item['reason_code'], item['kind_code'], when, Path(name).suffix)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return name


def is_automatic_name(name: str) -> bool:
    return name.startswith('automatic-') or filename_reason(name) == 'automatic'


def backup_metadata_path(path: Path) -> Path:
    return path.with_suffix('.mnbak.json' if path.suffix.lower() == '.mnbak' else '.json')


def available_path(folder: Path, name: str) -> Path:
    """같은 초의 다른 백업이나 남겨진 관리 파일을 덮어쓰지 않는다."""
    path = folder / name
    match = _PATTERN.fullmatch(name)
    stem = f'{match[1]}-{match[2]}' if match else path.stem
    candidate = path
    number = 2
    while os.path.lexists(candidate) or os.path.lexists(backup_metadata_path(candidate)):
        candidate = folder / f'{stem}-{number}{path.suffix}'
        number += 1
    return candidate
