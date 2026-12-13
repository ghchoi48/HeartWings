"""DB 복원에 영향받지 않는 로컬 백업 목록. 비밀번호·상담 내용은 기록하지 않는다."""

import errno
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from maeumnarae.services.data_management.backup_container import catalog_hint
from maeumnarae.services.data_management.backup_names import backup_metadata_path, filename_reason
from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES, MAX_CONTAINER_BYTES

BACKUP_KINDS = {'personal': '개인 데이터', 'counseling_school': '상담 데이터', 'full': '전체 DB'}

REASONS = {
    'manual': '수동 백업',
    'automatic': '자동 백업',
    'before-reset': '전체 초기화 전',
    'before-update': '업데이트 전',
    'before-restore': '전체 복원 전',
    'before-partial-restore': '부분 복원 전',
}


def database_id(database: Database, *, scoped=True) -> str:
    """경로 자체를 관리 파일에 남기지 않고 DB별 설정·정리 범위를 구분한다."""
    identity = os.path.normcase(str(database.path.resolve()))
    if scoped and (binding_id := database.binding_id) is not None:
        identity += '\0' + binding_id
    return hashlib.sha256(identity.encode()).hexdigest()


def build_backup_metadata(path: Path, *, created_at: str, kind: str, reason: str,
                          source_id: str, size: int, mtime_ns: int,
                          app_version: str, schema_version: int) -> dict:
    """검증을 마친 백업의 목록 표시용 정보만 구성한다."""
    return {
        'id': path.stem, 'created_at': created_at, 'kind': kind, 'reason': reason,
        'source_id': source_id, 'size': size, 'mtime_ns': mtime_ns,
        'app_version': app_version, 'schema_version': schema_version, 'verification': 'verified',
    }


def storage_error(error: OSError) -> DatabaseError:
    if error.errno == errno.ENOSPC:
        return DatabaseError('백업 저장 공간이 부족합니다. 여유 공간을 확보해 주세요.')
    if error.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return DatabaseError('백업 폴더에 접근할 수 없습니다. 폴더 권한을 확인하세요.')
    return DatabaseError('백업 파일을 처리하지 못했습니다. 저장 공간과 파일 상태를 확인하세요.')


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_name(f'.{path.name}-{uuid4().hex}.tmp')
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            os.chmod(temporary, 0o600)
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_json(path: Path) -> dict:
    try:
        if path.is_symlink() or path.stat().st_size > 65536:
            return {}
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def backup_status(database: Database) -> dict:
    return _read_json(database.path.parent / 'backups' / 'status.json')


def record_status(database: Database, *, success: bool, at: str, reason: str, error: str = '') -> None:
    folder = database.path.parent / 'backups'
    folder.mkdir(mode=0o700, exist_ok=True)
    status = backup_status(database)
    status['last_attempt'] = {'at': at, 'reason': reason, 'success': success, 'error': error}
    if success:
        status['last_success'] = at
    write_json(folder / 'status.json', status)


def backup_path(database: Database, name: str) -> Path:
    if not name or ':' in name or Path(name).name != name or not name.endswith(('.db', '.mnbak')):
        raise DatabaseError('백업 목록에서 파일을 다시 선택해 주세요.')
    path = database.path.parent / 'backups' / name
    if path.is_symlink() or not path.is_file() or path.resolve() == database.path.resolve():
        raise DatabaseError('백업 파일이 없거나 접근할 수 없습니다. 목록을 새로고침해 주세요.')
    return path


def _catalog_entry(path: Path, stat) -> dict:
    if path.suffix == '.mnbak':
        manifest = catalog_hint(path)
        if not manifest:
            return {}
        if 'catalog_source_id' in manifest:
            ctx = manifest['context']
            # Listing does not unlock the backup or authenticate its manifest.
            return dict(ctx, reason=ctx.get('reason', 'manual'), source_id=manifest['catalog_source_id'],
                        verification='pending')
    # Legacy .db and earlier containers used a separate catalog file.
    info = _read_json(backup_metadata_path(path))
    if (info.get('id') == path.stem and info.get('verification') == 'verified'
            and isinstance(info.get('kind'), str) and info['kind'] in BACKUP_KINDS
            and isinstance(info.get('reason'), str) and info.get('size') == stat.st_size
            and info.get('mtime_ns') == stat.st_mtime_ns):
        return info
    return {}


def list_backups(database: Database) -> list[dict]:
    """기존 파일은 생성 시각·검증 결과를 추정하지 않는다."""
    with database.session_guard():
        try:
            items = []
            folder = database.path.parent / 'backups'
            try:
                paths = list(folder.iterdir())
            except FileNotFoundError:
                return []
            for path in paths:
                if path.suffix not in ('.db', '.mnbak') or path.is_symlink() or not path.is_file() or path.resolve() == database.path.resolve():
                    continue
                stat = path.stat()
                info = _catalog_entry(path, stat)
                known = bool(info)
                reason = info.get('reason') if known else filename_reason(path.name) or next(
                    (key for key in reversed(REASONS) if path.name.startswith(key + '-')), None)
                items.append({
                    'name': path.name, 'size': stat.st_size,
                    'managed': known, 'reason_code': reason,
                    'source_id': info.get('source_id') if known else None,
                    'created_at': info.get('created_at', '확인 불가') if known else '확인 불가',
                    'reason': REASONS.get(reason, '기존 파일'),
                    'kind': BACKUP_KINDS[info['kind']] if known else '확인 불가',
                    'kind_code': info['kind'] if known else None,
                    'app_version': info.get('app_version', '확인 불가') if known else '확인 불가',
                    'schema_version': info.get('schema_version', '확인 불가') if known else '확인 불가',
                    'verification': {'verified': '생성 시 검증 완료', 'pending': '복원 시 무결성 검증'}.get(
                        info.get('verification'), '검증 정보 없음'),
                    'supported': 0 < stat.st_size <= (MAX_CONTAINER_BYTES if path.suffix == '.mnbak' else MAX_BACKUP_BYTES),
                    '_mtime': stat.st_mtime_ns,
                })
            return sorted(items, key=lambda item: item['_mtime'], reverse=True)
        except OSError as error:
            raise storage_error(error) from None


def export_backup(database: Database, name: str) -> bytes:
    with database.session_guard():
        try:
            path = backup_path(database, name)
            if not 0 < path.stat().st_size <= (MAX_CONTAINER_BYTES if path.suffix == '.mnbak' else MAX_BACKUP_BYTES):
                raise DatabaseError('현재 앱에서 내보내기·복원 가능한 백업은 512MB 이하입니다. 원본 백업 파일은 보존됩니다.')
            return path.read_bytes()
        except OSError as error:
            raise storage_error(error) from None


def delete_backup(database: Database, name: str) -> None:
    with database.session_guard():
        try:
            path = backup_path(database, name)
            path.unlink()
            backup_metadata_path(path).unlink(missing_ok=True)
        except OSError as error:
            raise storage_error(error) from None
