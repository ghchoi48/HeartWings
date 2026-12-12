"""잠금 해제 중 하루 한 번 실행하는 백업. 키는 저장하지 않는다."""

import json
from datetime import datetime, timedelta
from pathlib import Path

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management.backup_names import is_automatic_name
from maeumnarae.services.data_management.backup_catalog import (
    database_id, delete_backup, list_backups, storage_error, write_json,
)
from maeumnarae.services.data_management.database_maintenance import create_managed_backup
from maeumnarae.services.data_management.external_backup import copy_external_backup, retry_external_backup
from maeumnarae.services.data_management import independent_backup

CHECK_SECONDS = 60
RETRY_MINUTES = 15
DEFAULT_RETAIN = 7
MAX_RETAIN = 30


def _state_path(database: Database) -> Path:
    return database.path.parent / 'backups' / f'automatic-{database_id(database, scoped=False)}.json'


def automatic_backup_state(database: Database) -> dict:
    """손상된 설정을 기본값으로 덮어쓰거나 자동 삭제에 사용하지 않는다."""
    path = _state_path(database)
    try:
        if path.is_symlink():
            raise ValueError()
        try:
            with path.open(encoding='utf-8') as stream:
                content = stream.read(65537)
        except FileNotFoundError:
            return {'enabled': True, 'retain': DEFAULT_RETAIN}
        if len(content) > 65536:
            raise ValueError()
        data = json.loads(content)
        if (not isinstance(data, dict) or type(data.get('enabled')) is not bool
                or type(data.get('retain')) is not int or not 1 <= data['retain'] <= MAX_RETAIN):
            raise ValueError()
        for key in ('last_success', 'last_attempt', 'retry_after'):
            if data.get(key) is not None and _timestamp(data[key]) is None:
                raise ValueError()
        if ('last_backup' in data and (not isinstance(data['last_backup'], str)
                or Path(data['last_backup']).name != data['last_backup']
                or not is_automatic_name(data['last_backup']))):
            raise ValueError()
        if 'cleanup_pending' in data and type(data['cleanup_pending']) is not bool:
            raise ValueError()
        return data
    except (ValueError, TypeError):
        raise DatabaseError('자동 백업 설정을 읽지 못했습니다. DB 관리에서 설정을 다시 저장해 주세요.') from None
    except OSError as error:
        raise storage_error(error) from None


def _save_state(database: Database, state: dict) -> None:
    path = _state_path(database)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    write_json(path, state)


def save_automatic_backup_settings(database: Database, *, enabled: bool, retain: int) -> None:
    if type(enabled) is not bool or type(retain) is not int or not 1 <= retain <= MAX_RETAIN:
        raise ValueError(f'자동 백업 보관 개수는 1~{MAX_RETAIN} 사이의 정수여야 합니다.')
    with database.session_guard():
        if database.is_locked:
            raise DatabaseError('DB를 다시 연 뒤 자동 백업 설정을 변경해 주세요.')
        try:
            try:
                state = automatic_backup_state(database)
            except DatabaseError:
                state = {}  # 사용자가 명시적으로 저장한 설정으로 복구한다.
            state.update(enabled=enabled, retain=retain)
            _save_state(database, state)
            database._state.automatic_backup_error = ''
            database._state.automatic_retry_after = None
        except OSError as error:
            raise storage_error(error) from None


def _signature(database: Database) -> list:
    """프로세스 재시작 뒤에도 DB/WAL 교체·쓰기 감지. 파일 유지보수도 변경으로 본다."""
    result = []
    for path in (database.path, Path(str(database.path) + '-wal')):
        try:
            stat = path.stat()
            result.append([stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns])
        except FileNotFoundError:
            result.append(None)
    return result


def _timestamp(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _automatic_items(database: Database) -> list[dict]:
    source_id = database_id(database)
    return [item for item in list_backups(database)
            if item['managed'] and item['reason_code'] == 'automatic'
            and item['source_id'] == source_id and is_automatic_name(item['name'])]


def _prune(database: Database, state: dict) -> None:
    candidates = _automatic_items(database)
    latest = state['last_backup']
    # 최신 성공 파일의 존재·관리 정보를 확인할 수 없으면 삭제하지 않는다.
    if not any(item['name'] == latest for item in candidates):
        raise DatabaseError('최근 자동 백업 파일을 확인할 수 없어 이전 백업을 보존했습니다.')
    others = [item for item in candidates if item['name'] != latest]
    expired = others[state['retain'] - 1:]
    if expired and not independent_backup.verified_automatic(database, latest):
        raise DatabaseError('최근 자동 백업을 검증할 수 없어 이전 백업을 보존했습니다.')
    for item in expired:
        if independent_backup.verified_automatic(database, item['name']):
            delete_backup(database, item['name'])


def run_automatic_backup(database: Database, *, retry: bool = False,
                         now: datetime | None = None, operation=None) -> dict:
    """동일 DB 작업 중에는 대기열을 쌓지 않고 다음 검사로 미룬다.

    retry는 실패 대기 시간만 무시한다. 잠금·사용 설정·하루 한 번 조건은 유지한다.
    """
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        raise ValueError('시간대가 포함된 시간이 필요합니다.')
    if database.is_locked:
        return {'status': 'skipped'}
    with database.session_guard(blocking=False) as acquired:
        if not acquired:
            return {'status': 'skipped'}
        return _run_automatic_backup_locked(database, retry, now, operation)


def _run_automatic_backup_locked(database, retry, now, operation):
    state = None
    try:
        if database.is_locked or not database.path.is_file():
            return {'status': 'skipped'}
        memory_retry = getattr(database._state, 'automatic_retry_after', None)
        if not retry and memory_retry and now < memory_retry:
            return {'status': 'waiting'}
        state = automatic_backup_state(database)
        if not state['enabled']:
            return {'status': 'disabled'}
        retry_at = _timestamp(state.get('retry_after'))
        if not retry and retry_at and now < retry_at:
            return {'status': 'waiting'}
        if database.uses_keyslots:
            independent_backup.managed_credential(database)
        has_backup = any(item['name'] == state.get('last_backup') for item in _automatic_items(database))
        if state.get('cleanup_pending') and has_backup:
            _prune(database, state)
            state.update(cleanup_pending=False, last_error='', retry_after=None)
            _save_state(database, state)
            database._state.automatic_backup_error = ''
            database._state.automatic_retry_after = None
        last_success = _timestamp(state.get('last_success'))
        if has_backup and last_success and last_success.astimezone(now.tzinfo).date() == now.date():
            return {'status': 'not_due', 'external': retry_external_backup(database, retry=retry, now=now)}
        signature = _signature(database)
        if has_backup and state.get('signature') == signature:
            return {'status': 'unchanged', 'external': retry_external_backup(database, retry=retry, now=now)}
        path = create_managed_backup(database, 'automatic', operation=operation, when=now)
        # 모든 앱 쓰기·잠금·복원과 같은 잠금 안에서 스냅샷 직후의 상태를 기록한다.
        state.update(last_success=now.isoformat(), last_attempt=now.isoformat(), last_backup=path.name,
                     signature=_signature(database), last_error='', retry_after=None,
                     cleanup_pending=True)
        _save_state(database, state)  # 이 기록까지 성공하기 전에는 기존 파일을 지우지 않는다.
        _prune(database, state)
        state['cleanup_pending'] = False
        _save_state(database, state)
        database._state.automatic_retry_after = None
        database._state.automatic_backup_error = ''
        external = copy_external_backup(database, path, now=now, retry=retry)
        return {'status': 'created', 'path': str(path), 'external': external}
    except (DatabaseError, OSError) as error:
        message = str(storage_error(error)) if isinstance(error, OSError) else str(error)
        retry_at = now + timedelta(minutes=RETRY_MINUTES)
        # 폴더 자체가 쓰기 불가여도 같은 프로세스의 여러 화면이 계속 재시도하지 않는다.
        database._state.automatic_retry_after = retry_at
        database._state.automatic_backup_error = message
        if state is not None:
            state.update(last_attempt=now.isoformat(), last_error=message, retry_after=retry_at.isoformat())
            try:
                _save_state(database, state)
            except OSError:
                pass
        return {'status': 'failed', 'error': message}
