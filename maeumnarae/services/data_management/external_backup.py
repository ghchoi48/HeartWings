"""로컬 성공과 독립적인 외부 복사. 등록한 파일만 해시 확인 후 정리한다."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from maeumnarae.core.database import DatabaseError
from maeumnarae.services.data_management.backup_names import available_path, backup_filename, filename_reason
from maeumnarae.services.data_management.backup_catalog import database_id, list_backups, write_json, storage_error
from maeumnarae.services.data_management.backup_io import BackupOperation, BackupWorkspace, copy_file, digest

RETRY_MINUTES = 15


def _state_path(database):
    return database.path.parent / 'backups' / f'external-{database_id(database)}.json'


def external_backup_state(database):
    try:
        path = _state_path(database)
        if path.is_symlink():
            raise ValueError()
        try:
            with path.open(encoding='utf-8') as stream:
                text = stream.read(1024 * 1024 + 1)
        except FileNotFoundError:
            return {'enabled': False, 'root': '', 'retain': 7, 'copies': []}
        if len(text) > 1024 * 1024:
            raise ValueError()
        state = json.loads(text)
        if (not isinstance(state, dict) or type(state.get('enabled')) is not bool
                or type(state.get('retain')) is not int or not 1 <= state['retain'] <= 30
                or not isinstance(state.get('root'), str) or not isinstance(state.get('copies'), list)
                or any(not isinstance(entry, dict) for entry in state['copies'])):
            raise ValueError()
        return state
    except (ValueError, TypeError):
        raise DatabaseError('외부 백업 설정을 읽지 못했습니다. 설정을 다시 저장해 주세요.') from None
    except OSError as error:
        raise storage_error(error) from None


def _save(database, state):
    path = _state_path(database)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    write_json(path, state)


def _folder(database, state):
    root = Path(state['root'])
    if not root.is_absolute() or not root.is_dir():
        raise DatabaseError('외부 저장 폴더가 연결되지 않았습니다. 장치를 연결하거나 저장 위치를 변경해 주세요.')
    folder = root / 'maeumnarae-backups' / database_id(database)
    if folder.is_symlink() or folder.parent.is_symlink():
        raise DatabaseError('외부 백업 전용 폴더는 심볼릭 링크를 사용할 수 없습니다.')
    return folder


def _check_owner(folder, state):
    marker = folder / '.owner.json'
    if marker.is_symlink():
        raise DatabaseError('외부 백업 폴더의 등록 정보를 확인할 수 없습니다.')
    try:
        with marker.open(encoding='utf-8') as stream:
            owner = json.loads(stream.read(4096))
        if owner != {'format': 'maeumnarae-external-v1', 'token': state.get('token')}:
            raise ValueError()
    except (OSError, ValueError):
        raise DatabaseError('외부 백업 폴더의 등록 정보를 확인할 수 없습니다. 저장 위치를 다시 설정해 주세요.') from None


def save_external_backup_settings(database, *, enabled, root, retain):
    if type(enabled) is not bool or type(retain) is not int or not 1 <= retain <= 30:
        raise ValueError('외부 백업 보관 개수는 1~30 사이의 정수여야 합니다.')
    with database.session_guard():
        if database.is_locked:
            raise DatabaseError('DB를 다시 연 뒤 설정해 주세요.')
        try:
            try:
                previous = external_backup_state(database)
            except DatabaseError:
                previous = {'copies': []}
            if not enabled:
                previous.update(enabled=False, retain=retain, root=previous.get('root', ''), last_error='', retry_after=None)
                _save(database, previous)
                database._state.external_backup_error = ''
                database._state.external_retry_after = None
                return
            selected = Path(root).expanduser()
            if not selected.is_absolute() or not selected.is_dir():
                raise DatabaseError('현재 연결되어 있는 폴더의 절대 경로를 입력해 주세요.')
            selected = selected.resolve()
            local = (database.path.parent / 'backups').resolve()
            if selected == local or selected.is_relative_to(local):
                raise DatabaseError('로컬 백업 폴더 밖의 다른 저장 위치를 선택해 주세요.')
            state = previous if previous.get('root') == str(selected) else {'copies': []}
            state.update(enabled=True, retain=retain, root=str(selected), retry_after=None)
            folder = _folder(database, state)
            if not folder.exists():
                folder.mkdir(parents=True, mode=0o700)
                token = uuid4().hex
                # 기존 등록 파일을 덮어쓰지 않는다.
                with (folder / '.owner.json').open('x', encoding='utf-8') as stream:
                    json.dump({'format': 'maeumnarae-external-v1', 'token': token}, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                state['token'] = token
            elif not state.get('token'):
                marker = folder / '.owner.json'
                if marker.is_symlink():
                    raise DatabaseError('기존 외부 폴더의 등록 정보를 확인할 수 없습니다.')
                with marker.open(encoding='utf-8') as stream:
                    owner = json.loads(stream.read(4096))
                if not isinstance(owner, dict) or owner.get('format') != 'maeumnarae-external-v1' or not isinstance(owner.get('token'), str):
                    raise DatabaseError('앱이 관리하지 않는 폴더입니다. 다른 위치를 선택해 주세요.')
                state['token'] = owner['token']
            _check_owner(folder, state)
            state['last_error'] = ''
            _save(database, state)
            database._state.external_backup_error = ''
            database._state.external_retry_after = None
        except OSError as error:
            raise storage_error(error) from None
        except (ValueError, TypeError):
            raise DatabaseError('외부 폴더의 설정을 읽지 못했습니다. 다른 위치를 선택해 주세요.') from None


def _entry_path(folder, entry):
    name = entry.get('name') if isinstance(entry, dict) else None
    if (not isinstance(name, str) or Path(name).name != name or ':' in name
            or not name.endswith(('.db', '.mnbak'))
            or not (name.startswith('copy-') or filename_reason(name))):
        return None
    path = folder / name
    if path.is_symlink() or not path.is_file():
        return None
    return path


def _prune(folder, state, operation):
    copies = state['copies']
    keep = copies[-state['retain']:]
    preserved = []
    for entry in copies[:-state['retain']]:
        operation.check()
        path = _entry_path(folder, entry)
        # 변경된 파일·등록되지 않은 파일은 삭제하지 않는다.
        if path is None or path.stat().st_size != entry.get('size') or digest(path, operation) != entry.get('sha256'):
            preserved.append(entry)
            continue
        path.unlink()
    state['copies'] = (preserved + keep)[-256:]
    state['preserved_unrecognized'] = len(preserved)


def copy_external_backup(database, source, *, retry=False, now=None, operation=None):
    """모든 정상적인 외부 실패를 상태로 반환하여 로컬 백업 성공을 유지한다."""
    now = now or datetime.now().astimezone()
    operation = operation or BackupOperation()
    state = None
    temporary = None
    destination = None
    published = False
    reserved = False
    transfer = None
    with database.session_guard():
        try:
            state = external_backup_state(database)
            if not state['enabled']:
                return {'status': 'disabled'}
            memory_retry = getattr(database._state, 'external_retry_after', None)
            if not retry and memory_retry and now < memory_retry:
                return {'status': 'waiting', 'error': getattr(database._state, 'external_backup_error', ''),
                        'attempt': (memory_retry - timedelta(minutes=RETRY_MINUTES)).isoformat()}
            retry_at = state.get('retry_after')
            if retry_at and not retry and now < datetime.fromisoformat(retry_at):
                return {'status': 'waiting', 'error': state.get('last_error', ''), 'attempt': state.get('last_attempt')}
            if database.is_locked:
                return {'status': 'skipped'}
            source = Path(source)
            # 운영 파일과 키 교체 사본을 직접 복사하지 않는다. 앱이 발행한 전체 백업만 허용한다.
            if (source.parent.resolve() != (database.path.parent / 'backups').resolve()
                    or source.is_symlink() or not source.is_file() or source.samefile(database.path)
                    or not any(item['name'] == source.name and item['managed'] and item['kind_code'] == 'full'
                               and item['source_id'] == database_id(database) for item in list_backups(database))):
                raise DatabaseError('외부에 복사할 백업 파일을 확인해 주세요.')
            folder = _folder(database, state)
            _check_owner(folder, state)
            operation.step('외부 저장 위치에 복사·검증 중')
            source_hash = digest(source, operation)
            matching = next((entry for entry in reversed(state['copies']) if entry.get('sha256') == source_hash), None)
            existing = _entry_path(folder, matching) if matching else None
            if existing and digest(existing, operation) == source_hash:
                if state.get('cleanup_pending'):
                    _prune(folder, state, operation)
                state.update(last_error='', retry_after=None, cleanup_pending=False)
                _save(database, state)
                database._state.external_backup_error = ''
                database._state.external_retry_after = None
                return {'status': 'unchanged'}
            transfer = BackupWorkspace(database, root=folder / '.work')
            temporary = transfer.path / 'copy.tmp'
            # 외부 보관에는 업로드 상한을 적용하지 않는다. 복원 한도는 별도로 안내한다.
            copy_file(source, temporary, limit=source.stat().st_size, operation=operation)
            if digest(temporary, operation) != source_hash or digest(source, operation) != source_hash:
                raise DatabaseError('外부 사본이 원본과 일치하지 않습니다. 로컬 백업은 유지됩니다.')
            name = source.name if filename_reason(source.name) else backup_filename('external', 'full', now, source.suffix)
            destination = available_path(folder, name)
            with destination.open('xb'):
                reserved = True
            os.replace(temporary, destination)
            published = True
            entry = {'name': destination.name, 'sha256': source_hash, 'size': destination.stat().st_size,
                     'copied_at': now.isoformat(), 'source_name': source.name}
            state['copies'].append(entry)
            state.update(last_success=now.isoformat(), last_source=source.name, last_path=str(destination), last_error='', retry_after=None,
                         last_attempt=now.isoformat(), cleanup_pending=True)
            _save(database, state)  # 등록 완료 전에는 기존 사본을 지우지 않는다.
            _prune(folder, state, operation)
            state['cleanup_pending'] = False
            _save(database, state)
            database._state.external_backup_error = ''
            database._state.external_retry_after = None
            return {'status': 'copied', 'path': str(destination)}
        except (DatabaseError, OSError, ValueError, TypeError, KeyError) as error:
            message = str(storage_error(error)) if isinstance(error, OSError) else (
                str(error) if isinstance(error, DatabaseError) else '외부 백업 등록 정보를 확인할 수 없습니다.')
            database._state.external_backup_error = message
            database._state.external_retry_after = now + timedelta(minutes=RETRY_MINUTES)
            if state is not None:
                state.update(last_error=message, last_attempt=now.isoformat(),
                             retry_after=(now + timedelta(minutes=RETRY_MINUTES)).isoformat())
                try:
                    _save(database, state)
                except OSError:
                    pass
            return {'status': 'failed', 'error': message, 'attempt': now.isoformat()}
        finally:
            if temporary:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
            if transfer:
                try:
                    transfer.close()
                except OSError:
                    pass
            if destination and reserved and not published:
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    pass


def retry_external_backup(database, *, retry=False, now=None):
    if database.is_locked:
        return {'status': 'skipped'}
    with database.session_guard(blocking=False) as acquired:
        if not acquired:
            return {'status': 'skipped'}
        return _retry_external_backup_locked(database, retry, now)


def _retry_external_backup_locked(database, retry, now):
    try:
        state = external_backup_state(database)
        if not state['enabled']:
            return {'status': 'disabled'}
        items = [item for item in list_backups(database)
                 if (item['name'].endswith('.db') or item['reason_code'] == 'automatic')
                 and item['managed'] and item['kind_code'] == 'full'
                 and item['source_id'] == database_id(database)]
        if not items:
            return {'status': 'empty'}
        if (not retry and state.get('last_source') == items[0]['name']
                and not state.get('last_error') and not state.get('cleanup_pending')):
            return {'status': 'current'}
        from maeumnarae.services.data_management.independent_backup import verified_automatic
        name = items[0]['name']
        if name.endswith('.mnbak') and not verified_automatic(database, name):
            raise DatabaseError('외부에 복사할 자동 백업을 검증하지 못했습니다.')
        return copy_external_backup(database, database.path.parent / 'backups' / name, retry=retry, now=now)
    except (DatabaseError, OSError) as error:
        return {'status': 'failed', 'error': str(error)}
