"""암호화 스냅샷 백업과 검증·자동 백업을 거치는 DB 복원."""

import os
from contextlib import closing
from datetime import datetime
from pathlib import Path

from maeumnarae.core import backup_keys, live_database as live
from maeumnarae.core.live_database import _move
from maeumnarae.services.data_management.backup_names import available_path, backup_metadata_path, backup_filename
from maeumnarae.services.data_management.backup_catalog import (
    REASONS, build_backup_metadata, write_json, record_status, storage_error, export_backup, database_id,
)
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES
from maeumnarae.services.data_management.backup_io import BackupOperation, require_space, clean_abandoned_workspaces, BackupWorkspace
from maeumnarae.core.program_info import PROGRAM_VERSION
from maeumnarae.core.google_api_schema import GOOGLE_API_TABLES
from maeumnarae.core.search_index import drop_index, index_exists
from maeumnarae.core.database import Database, DatabaseError, SCHEMA_VERSION, LEGACY_IMPORT_SCHEMAS


def reset_counseling_data(database: Database) -> None:
    """학교·개인 설정을 보존하고 명부와 상담 관련 데이터를 한 트랜잭션으로 삭제한다."""
    with database.session_guard():
        with database.session(write=True) as connection:
            connection.execute('DELETE FROM google_api_accounts')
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
        database._invalidate_sessions()


def soft_reset_database(database: Database, counselor_name: str) -> None:
    """상담 기록을 보존하고 인수인계 대상 설정만 초기화한다."""
    name = counselor_name.strip()
    if not name or len(name) > 100 or '\x00' in name:
        raise ValueError('새 상담교사 이름을 1~100자로 입력해 주세요.')
    from maeumnarae.repositories.home.home_repo import HomeRepository

    with database.session_guard():
        # 구 버전의 JSON 위젯 정보도 먼저 이전·정리하여 다시 유입되지 않게 한다.
        HomeRepository(database)._ensure_storage()
        with database.session(write=True) as connection:
            connection.execute('DELETE FROM home_preferences')
            connection.execute('DELETE FROM home_todos')
            connection.execute('DELETE FROM case_templates')
            connection.execute('''INSERT INTO home_widget_state (id, payload)
                VALUES (1, '{"layout": [], "todos": [], "next_todo_id": 1}')
                ON CONFLICT(id) DO UPDATE SET payload=excluded.payload''')
            connection.execute('DELETE FROM google_api_accounts')
            connection.execute('DELETE FROM google_calendar_subscriptions')
            for table in ('journal_pdf_templates', 'goal_templates'):
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    connection.execute(f'DELETE FROM {table}')
            connection.execute("DELETE FROM calendar_events WHERE calendar_id IN (SELECT id FROM calendars WHERE source='custom')")
            connection.execute("DELETE FROM calendars WHERE source='custom'")
            connection.execute("UPDATE school_settings SET neis_api_key='', counselor_role='전문상담교사', counselor_name=? WHERE id=1", (name,))
        # 열린 다른 화면의 메모 초안이나 설정이 초기화 결과를 덮어쓰지 못하게 한다.
        database._invalidate_sessions()


def _save_reset_archives(path: Path, backup: Path) -> None:
    """Keep migration and rotation originals outside the new live DB namespace."""
    prefix = os.path.normcase(path.name + '.before-rotation-')
    archives = [entry for entry in path.parent.iterdir()
                if entry == live._archive(path) or os.path.normcase(entry.name).startswith(prefix)]
    for entry in archives:
        live._safe(entry)
        # Do not relocate unrelated folders that happen to share the archive prefix.
        if not entry.is_dir() or not (entry / 'manifest').is_file():
            raise DatabaseError('이전 보안 업데이트 사본을 확인해 주세요.')
    if archives:
        folder = backup.with_suffix('.archives')
        folder.mkdir(mode=0o700)
        for entry in archives:
            _move(entry, folder / entry.name)


def reset_database(database: Database) -> Path:
    """Verify a restorable full backup before retiring the live pair under its lease."""
    from maeumnarae.services.data_management import backup_files, independent_backup

    with database.session_guard():
        path = database.path
        slots = live.slots_path(path)
        staged = live.reset_slots_path(path)
        if database.is_locked or not path.is_file():
            raise DatabaseError('DB를 다시 열어 주세요.')
        if database.uses_keyslots and not database.has_recovery_key:
            raise DatabaseError('초기화 전 백업에 복구 키가 필요합니다. 보안 설정에서 복구 키를 먼저 만들어 주세요.')
        try:
            # Retain the OS lease even after invalidating the last client.
            lease = live.process_lease(database)
            for part in (path, slots, staged, live.staged_slots_path(path), live._pending(path)):
                live._safe(part)
            if (database.uses_keyslots != slots.is_file() or staged.exists()
                    or live.staged_slots_path(path).exists() or live._pending(path).exists()):
                raise DatabaseError('보안 설정이 변경되었습니다. 마음나래를 다시 열어 주세요.')
            credential = independent_backup.managed_credential(database)
            backup = create_managed_backup(database, 'before-reset')
            probe = backup_files.prepare_restore(database, backup, credential)
            probe.close()
            with live._exclusive(database):
                _save_reset_archives(path, backup)
            if any(os.path.lexists(live._side(path, suffix)) for suffix in ('-wal', '-shm', '-journal')):
                raise DatabaseError('DB가 사용 중입니다. 다른 창을 닫고 다시 시도해 주세요.')
            try:
                if database.uses_keyslots:
                    _move(slots, staged, replace=True)
                path.unlink()
            except OSError:
                if staged.exists() and path.exists() and not slots.exists():
                    _move(staged, slots, replace=True)
                raise
            database._invalidate_sessions()
            live._sync_dir(path.parent)
            if staged.exists():
                staged.unlink()
                live._sync_dir(path.parent)
            return backup
        except (OSError, database.driver.DatabaseError):
            if database.is_locked:
                raise DatabaseError('DB 삭제 후 정리가 중단되었습니다. 마음나래를 다시 실행해 주세요.') from None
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
    from maeumnarae.services.data_management.independent_backup import copy_full_data

    operation = operation or BackupOperation()
    try:
        # 기존 백업이나 현재 DB를 덮어쓰지 않는다.
        with destination.open('xb'):
            pass
    except OSError as error:
        raise storage_error(error) from None
    try:
        os.chmod(destination, 0o600)
        snapshot = database.backup_database(destination)
        with database.session() as source:
            version = source.execute('PRAGMA user_version').fetchone()[0]
            if version == SCHEMA_VERSION:
                with snapshot.session(write=True) as target:
                    copy_full_data(source, target, destination, operation, size_limit=None)
            elif allow_legacy and 1 <= version < 13:
                # v12 이하 형식은 기존 구조 그대로 보존한다. 운영 전용 자료가 있으면 중단한다.
                tables = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if tables.intersection(GOOGLE_API_TABLES) or ('sqlite_sequence' in tables and any(
                        row[0] in GOOGLE_API_TABLES for row in source.execute('SELECT name FROM sqlite_sequence'))):
                    raise DatabaseError('지원하지 않는 DB 구조입니다.')
                with closing(snapshot._connect()) as target:
                    source.backup(target, pages=256, progress=lambda *_: operation.check())
                    if index_exists(target):
                        drop_index(target)
                        target.execute('VACUUM')
            else:
                raise DatabaseError('지원하는 마음나래 DB 파일이 아닙니다.')
        operation.step('백업 무결성 검사 중')
        _verify(snapshot, allow_legacy=allow_legacy, operation=operation)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def initialize_app_database(database: Database, school=None, *, onboarding: bool = False) -> None:
    """DB를 초기화하고 전체 백업에서 확인할 수 있도록 앱 버전을 기록한다."""
    clean_abandoned_workspaces(database.path.parent / 'backups' / '.work')

    def record_version(connection, schema_version):
        tracked = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_db_version'"
        ).fetchone()
        if tracked:
            previous = connection.execute('SELECT version FROM app_db_version WHERE id=1').fetchone()
            if previous and previous[0] == PROGRAM_VERSION and schema_version == SCHEMA_VERSION:
                return
        connection.execute('CREATE TABLE IF NOT EXISTS app_db_version (id INTEGER PRIMARY KEY CHECK(id=1), version TEXT NOT NULL)')
        connection.execute('INSERT OR REPLACE INTO app_db_version VALUES (1, ?)', (PROGRAM_VERSION,))

    database.initialize(school, onboarding=onboarding, prepare_version=record_version)


def create_managed_backup(database: Database, reason: str, *, allow_legacy: bool = False,
                          enforce_limit: bool = False, operation=None, when=None) -> Path:
    """검증한 암호화 스냅샷과 관리 정보를 같은 폴더에 보관한다."""
    if reason not in REASONS:
        raise ValueError('지원하지 않는 백업 사유입니다.')
    with database.session_guard():
        when = when or datetime.now().astimezone()
        at = when.isoformat(timespec='seconds')
        folder = database.path.parent / 'backups'
        published = False
        try:
            if reason in backup_keys.MANAGED:
                from maeumnarae.services.data_management import independent_backup
                destination = independent_backup.create(
                    database, destination=None, password=None, managed_reason=reason, operation=operation, when=when)
                record_status(database, success=True, at=at, reason=reason)
                return destination
            destination = available_path(folder, backup_filename(reason, 'full', when, '.db'))
            folder.mkdir(mode=0o700, exist_ok=True)
            require_space(folder, database.path.stat().st_size + (Path(str(database.path) + '-wal').stat().st_size if Path(str(database.path) + '-wal').exists() else 0))
            if operation:
                operation.step('암호화 백업 생성 중')
            with BackupWorkspace(database) as staging:
                candidate = Path(staging) / 'snapshot.db'
                _snapshot(database, candidate, allow_legacy=allow_legacy, operation=operation)
                size = candidate.stat().st_size
                if enforce_limit and size > MAX_BACKUP_BYTES:
                    raise DatabaseError('전체 백업이 현재 복원 지원 크기 512MB를 초과합니다. 다운로드를 만들지 않았습니다.')
                with database.backup_database(candidate).session() as connection:
                    schema_version = connection.execute('PRAGMA user_version').fetchone()[0]
                if operation:
                    operation.step('백업 저장 중')
                _move(candidate, destination)
                published = True
                stat = destination.stat()
                write_json(backup_metadata_path(destination), build_backup_metadata(
                    destination, created_at=at, kind='full', reason=reason,
                    source_id=database_id(database), size=size, mtime_ns=stat.st_mtime_ns,
                    app_version=PROGRAM_VERSION, schema_version=schema_version,
                ))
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
                    backup_metadata_path(destination).unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                record_status(database, success=False, at=at, reason=reason, error=message)
            except OSError:
                pass  # 폴더 접근 불가 시 UI에 오류를 전달한다.
            raise DatabaseError(message) from error


def create_backup(database: Database) -> bytes:
    """로컬에 검증된 수동 백업을 보관하고 다운로드 데이터를 반환한다."""
    with database.session_guard():
        path = create_managed_backup(database, 'manual', enforce_limit=True)
        return export_backup(database, path.name)


def restore_backup(database: Database, content: bytes, password: str, *, current_password=None, recovery=False) -> Path:
    from maeumnarae.services.data_management.backup_files import restore_bytes
    return restore_bytes(database, content, password, 'full', current_password=current_password, recovery=recovery)
