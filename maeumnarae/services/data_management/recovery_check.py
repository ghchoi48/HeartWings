"""실제 DB를 변경하지 않는 복구 점검과 DB 외부의 마지막 점검 기록."""
from datetime import datetime

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.program_info import PROGRAM_VERSION
from maeumnarae.core.upload_limits import MAX_CONTAINER_BYTES
from maeumnarae.services.data_management.backup_catalog import database_id, _read_json, write_json, storage_error
from maeumnarae.services.data_management.backup_files import prepare_restore
from maeumnarae.services.data_management.backup_io import BackupOperation, digest
from maeumnarae.services.data_management.database_maintenance import _verify


def _record_path(database):
    return database.path.parent / 'backups' / f'recovery-check-{database_id(database)}.json'


def last_recovery_check(database):
    return _read_json(_record_path(database))


def check_recovery(database, source, password, *, file_label=None, operation=None, recovery=False):
    operation = operation or BackupOperation()
    result = {'checked_at': datetime.now().astimezone().isoformat(), 'app_version': PROGRAM_VERSION,
              'file_name': file_label or source.name, 'success': False}
    prepared = None
    try:
        if not 0 < source.stat().st_size <= MAX_CONTAINER_BYTES:
            raise DatabaseError('512MB 이하의 백업 파일을 선택해 주세요.')
        operation.step('점검 대상 파일 확인 중')
        original = digest(source, operation)
        prepared = prepare_restore(database, source, password, expected_kind=None, operation=operation, allow_missing=True, recovery=recovery)
        operation.step('임시 복원 DB 최종 검사 중')
        _verify(prepared.candidate, operation=operation)
        if digest(source, operation) != original:
            raise DatabaseError('점검 중 원본 백업 파일이 변경되었습니다. 다시 점검해 주세요.')
        result.update(success=True, sha256=original, size=source.stat().st_size, summary=prepared.summary, error='')
    except (DatabaseError, OSError) as error:
        result['error'] = str(storage_error(error)) if isinstance(error, OSError) else str(error)
        if operation.event.is_set():
            result['error'] = '복구 점검을 취소했습니다.'
    finally:
        if prepared:
            prepared.close()
    try:
        path = _record_path(database)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # 사례별 교체 범위와 건수는 점검 세션에서만 사용한다.
        write_json(path, {key: value for key, value in result.items() if key != 'summary'})
    except OSError:
        result['record_error'] = '점검 결과를 표시했지만 기록 파일을 저장하지 못했습니다.'
    return result
