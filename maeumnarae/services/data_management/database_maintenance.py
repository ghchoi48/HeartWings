"""암호화 스냅샷 백업과 검증·자동 백업을 거치는 DB 복원."""

import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from maeumnarae.services.data_management.backup_catalog import (
    REASONS, write_json, record_status, storage_error, export_backup, database_id,
)
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES
from maeumnarae.services.data_management.backup_io import require_space, clean_abandoned_workspaces, BackupWorkspace
from maeumnarae.core.program_info import PROGRAM_VERSION
from maeumnarae.core.database import Database, DatabaseError, SCHEMA_VERSION, LEGACY_IMPORT_SCHEMAS


def reset_counseling_data(database: Database) -> None:
    """학교·개인 설정을 보존하고 명부와 상담 관련 데이터를 한 트랜잭션으로 삭제한다."""
    with database._session_lock:
        with database.session(write=True) as connection:
            # 참조하는 기록부터 삭제하여 외래 키 검사를 유지한다.
            for table in ('journal_attachments', 'counseling', 'group_counseling_logs',
                          'special_education_logs', 'consultations', 'psychological_tests',
                          'education_events', 'group_counseling_members', 'counseling_cases',
                          'special_educations', 'counseling_groups', 'student_enrollments',
                          'students', 'teachers'):
                connection.execute(f'DELETE FROM "{table}"')
            connection.execute("DELETE FROM calendar_events WHERE calendar_id IN (SELECT id FROM calendars WHERE source='counseling')")
            for table in LEGACY_IMPORT_SCHEMAS:
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    connection.execute(f'DELETE FROM "{table}"')
            if connection.execute('PRAGMA foreign_key_check').fetchone():
                raise DatabaseError('상담데이터 초기화 중 데이터 연결 관계를 확인하지 못했습니다.')
        database._state.generation += 1
        database._password = None


def soft_reset_database(database: Database, counselor_name: str) -> None:
    """상담 기록을 보존하고 인수인계 대상 설정만 초기화한다."""
    name = counselor_name.strip()
    if not name or len(name) > 100 or '\x00' in name:
        raise ValueError('새 상담교사 이름을 1~100자로 입력해 주세요.')
    from maeumnarae.repositories.home.home_repo import HomeRepository

    with database._session_lock:
        # 구 버전의 JSON 위젯 정보도 먼저 이전·정리하여 다시 유입되지 않게 한다.
        HomeRepository(database)._ensure_storage()
        with database.session(write=True) as connection:
            connection.execute('DELETE FROM home_preferences')
            connection.execute('DELETE FROM home_todos')
            connection.execute('''INSERT INTO home_widget_state (id, payload)
                VALUES (1, '{"layout": [], "todos": [], "next_todo_id": 1}')
                ON CONFLICT(id) DO UPDATE SET payload=excluded.payload''')
            connection.execute('DELETE FROM google_calendar_subscriptions')
            connection.execute("DELETE FROM calendar_events WHERE calendar_id IN (SELECT id FROM calendars WHERE source='custom')")
            connection.execute("DELETE FROM calendars WHERE source='custom'")
            connection.execute("UPDATE school_settings SET neis_api_key='', counselor_name=? WHERE id=1", (name,))
        # 열린 다른 화면의 메모 초안이나 설정이 초기화 결과를 덮어쓰지 못하게 한다.
        database._state.generation += 1
        database._password = None


def reset_database(database: Database) -> None:
    """사용 중인 작업을 마친 후 DB를 삭제하고 기존 인스턴스의 접근을 차단한다."""
    with database._session_lock:
        try:
            connection = database._connect()
            try:
                result = connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                if result and result[0] != 0:
                    raise DatabaseError('DB가 사용 중입니다. 다른 창의 작업을 마친 뒤 다시 시도하세요.')
                mode = connection.execute('PRAGMA journal_mode=DELETE').fetchone()[0]
                if mode.lower() != 'delete':
                    raise DatabaseError('DB가 사용 중이어서 초기화할 수 없습니다.')
            finally:
                connection.close()
            database.path.unlink()
            database._state.generation += 1
            database._password = None
        except (OSError, database.driver.DatabaseError):
            raise DatabaseError('DB를 초기화하지 못했습니다. 파일 사용 상태와 폴더 권한을 확인하세요.') from None


def database_info(database: Database) -> dict:
    with database.session() as connection:
        return {
            'path': str(database.path.resolve()),
            'size': database.path.stat().st_size,
            'schema_version': connection.execute('PRAGMA user_version').fetchone()[0],
            'cipher_version': connection.execute('PRAGMA cipher_version').fetchone()[0],
            'students': connection.execute('SELECT count(*) FROM students').fetchone()[0],
            'counseling': connection.execute('SELECT count(*) FROM counseling').fetchone()[0],
        }


def _verify(database: Database, *, allow_legacy: bool = False, operation=None) -> None:
    with database.session() as connection:
        if operation:
            connection.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        supported_versions = set(range(1, SCHEMA_VERSION + 1)) if allow_legacy else {SCHEMA_VERSION}
        if version not in supported_versions or not {'students', 'counseling'} <= tables:
            raise DatabaseError('지원하는 마음나래 DB 파일이 아닙니다.')
        if [row[0] for row in connection.execute('PRAGMA integrity_check')] != ['ok']:
            raise DatabaseError('DB 파일의 무결성 검사에 실패했습니다.')
        if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise DatabaseError('DB 파일의 데이터 연결 관계에 오류가 있습니다.')


def _snapshot(database: Database, destination: Path, *, allow_legacy: bool = False, operation=None) -> None:
    """원본의 WAL 데이터까지 포함한 암호화 스냅샷. destination은 새 파일이어야 한다."""
    source = target = None
    try:
        # 기존 백업이나 현재 DB를 덮어쓰지 않는다.
        with destination.open('xb'):
            pass
    except OSError as error:
        raise storage_error(error) from None
    try:
        os.chmod(destination, 0o600)
        source = database._connect()
        snapshot = Database(database._password, destination)
        target = snapshot._connect()
        source.backup(target, pages=256, progress=(lambda *_: operation.check()) if operation else None)
        target.close()
        target = None
        _verify(snapshot, allow_legacy=allow_legacy, operation=operation)
    except BaseException:
        if target is not None:
            target.close()
        destination.unlink(missing_ok=True)
        raise
    finally:
        if source is not None:
            source.close()


def initialize_app_database(database: Database, school=None, *, onboarding: bool = False) -> Path | None:
    """앱 버전 변경 시 스키마 변경 전 암호화 백업을 남긴다."""
    clean_abandoned_workspaces(database.path.parent / 'backups' / '.work')
    recovery = None

    def prepare_version(connection, schema_version):
        nonlocal recovery
        tracked = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_db_version'"
        ).fetchone()
        if tracked:
            previous = connection.execute('SELECT version FROM app_db_version WHERE id=1').fetchone()
            if previous and previous[0] == PROGRAM_VERSION and schema_version == SCHEMA_VERSION:
                return
        if schema_version:
            try:
                recovery = create_managed_backup(database, 'before-update', allow_legacy=True)
            except (DatabaseError, OSError, database.driver.DatabaseError) as error:
                raise DatabaseError(f'업데이트 전 DB 백업에 실패했습니다. {error}') from error
        connection.execute('CREATE TABLE IF NOT EXISTS app_db_version (id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL)')
        connection.execute('INSERT OR REPLACE INTO app_db_version VALUES (1, ?)', (PROGRAM_VERSION,))

    database.initialize(school, onboarding=onboarding, prepare_version=prepare_version)
    return recovery


def create_managed_backup(database: Database, reason: str, *, allow_legacy: bool = False,
                          enforce_limit: bool = False, operation=None) -> Path:
    """검증한 암호화 스냅샷과 관리 정보를 같은 폴더에 보관한다."""
    if reason not in REASONS:
        raise ValueError('지원하지 않는 백업 사유입니다.')
    with database._session_lock:
        at = datetime.now().astimezone().isoformat(timespec='seconds')
        folder = database.path.parent / 'backups'
        name = f'{reason}-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex}.db'
        destination = folder / name
        published = False
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
            require_space(folder, database.path.stat().st_size + (Path(str(database.path) + '-wal').stat().st_size if Path(str(database.path) + '-wal').exists() else 0))
            if operation:
                operation.step('암호화 백업 생성·검증 중')
            with BackupWorkspace(database) as staging:
                candidate = Path(staging) / 'snapshot.db'
                _snapshot(database, candidate, allow_legacy=allow_legacy, operation=operation)
                size = candidate.stat().st_size
                if enforce_limit and size > MAX_BACKUP_BYTES:
                    raise DatabaseError('전체 백업이 현재 복원 지원 크기 512MB를 초과합니다. 다운로드를 만들지 않았습니다.')
                with Database(database._password, candidate).session() as connection:
                    schema_version = connection.execute('PRAGMA user_version').fetchone()[0]
                os.replace(candidate, destination)
                published = True
                stat = destination.stat()
                write_json(destination.with_suffix('.json'), {
                    'id': destination.stem, 'created_at': at, 'kind': 'full', 'reason': reason,
                    'source_id': database_id(database),
                    'size': size, 'mtime_ns': stat.st_mtime_ns, 'app_version': PROGRAM_VERSION,
                    'schema_version': schema_version, 'verification': 'verified',
                })
                record_status(database, success=True, at=at, reason=reason)
            return destination
        except (DatabaseError, OSError, database.driver.DatabaseError) as error:
            if isinstance(error, OSError):
                message = str(storage_error(error))
            elif isinstance(error, DatabaseError):
                message = str(error)
            else:
                message = '백업 생성 또는 검증에 실패했습니다. DB 상태를 확인하세요.'
            # 관리 정보 기록 실패 시에도 이미 검증한 복구 파일은 보존한다.
            if published:
                try:
                    destination.with_suffix('.json').unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                record_status(database, success=False, at=at, reason=reason, error=message)
            except OSError:
                pass  # 폴더 접근 불가 시 UI에 오류를 전달한다.
            raise DatabaseError(message) from error


def create_backup(database: Database) -> bytes:
    """로컬에 검증된 수동 백업을 보관하고 다운로드 데이터를 반환한다."""
    with database._session_lock:
        path = create_managed_backup(database, 'manual', enforce_limit=True)
        return export_backup(database, path.name)


def restore_backup(database: Database, content: bytes, password: str) -> Path:
    """복원 후보를 검증하고 자동 백업 후 원자적으로 교체한다."""
    if not content or len(content) > MAX_BACKUP_BYTES:
        raise DatabaseError('복원 파일은 비어 있지 않은 512MB 이하의 DB 파일이어야 합니다.')
    with database._session_lock:
        try:
            # 같은 볼륨에서 os.replace하여 교체 중 부분 파일이 노출되지 않게 한다.
            with TemporaryDirectory(prefix='.restore-', dir=database.path.parent,
                                    ignore_cleanup_errors=True) as directory:
                candidate_path = Path(directory) / 'candidate.db'
                candidate_path.write_bytes(content)
                os.chmod(candidate_path, 0o600)
                candidate = Database(password, candidate_path)
                _verify(candidate, allow_legacy=True)
                candidate.initialize()
                _verify(candidate)
                # 업로드 DB의 journal 설정과 관계없이 단일 파일을 만든다.
                replacement = Path(directory) / 'replacement.db'
                _snapshot(candidate, replacement)
                recovery = create_managed_backup(database, 'before-restore')
                connection = database._connect()
                try:
                    result = connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                    if result and result[0] != 0:
                        raise DatabaseError('DB가 사용 중입니다. 다른 창의 작업을 마친 뒤 다시 시도하세요.')
                    mode = connection.execute('PRAGMA journal_mode=DELETE').fetchone()[0]
                    if mode.lower() != 'delete':
                        raise DatabaseError('DB가 사용 중이어서 복원할 수 없습니다.')
                finally:
                    connection.close()
                os.replace(replacement, database.path)
                database._state.generation += 1
                database._password = None
                return recovery
        except (OSError, database.driver.DatabaseError):
            raise DatabaseError('DB를 복원하지 못했습니다. 저장 공간과 파일 사용 상태를 확인하세요. 기존 DB는 유지됩니다.') from None
