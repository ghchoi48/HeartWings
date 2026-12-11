"""파일 기반 사전 검사와 단일 사용 복원 계획. 검증한 임시 파일만 적용한다."""

import os
from datetime import datetime
from uuid import uuid4
from dataclasses import dataclass
from pathlib import Path

from maeumnarae.core.program_info import PROGRAM_VERSION
from maeumnarae.core.database import Database, DatabaseError, SCHEMA_VERSION
from maeumnarae.core.live_database import process_lease, is_new_target
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES, LEGACY_PARTIAL_BYTES
from maeumnarae.services.data_management.backup_io import (
    BackupOperation, BackupWorkspace, copy_file, digest, require_space,
)
from maeumnarae.services.data_management.database_maintenance import _verify, _snapshot, create_managed_backup
from maeumnarae.services.data_management.backup_catalog import backup_path, list_backups, storage_error, write_json, database_id, record_status
from maeumnarae.services.data_management import partial_backup as partial
from maeumnarae.services.data_management.partial_backup_files import stream_data, read_rows, create_partial_file

DESCRIPTIONS = {
    'full': '사용자 개인 데이터·명부·상담 기록·첨부파일·녹음·학교 정보를 모두 교체합니다. 테마·글꼴은 유지됩니다.',
    'personal': '위젯·할 일·NEIS 인증키·Google 연결·사용자 캘린더·상담교사 이름을 교체합니다. 상담 데이터·학교 정보는 유지됩니다.',
    'counseling_school': '명부·상담 기록·첨부파일·녹음·학교 정보를 교체합니다. 현재 상담교사 이름·NEIS 인증키·위젯·Google 연결·사용자 캘린더는 유지됩니다.',
}


@dataclass
class PreparedRestore:
    workspace: BackupWorkspace
    candidate: Database
    kind: str
    summary: dict
    checksum: str
    target_id: str
    generation: int
    revision: int
    consumed: bool = False
    target_missing: bool = False

    def close(self):
        self.consumed = True
        self.candidate.lock()
        self.workspace.close()


def _summary(database, kind):
    with database.session() as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        selected = tables if kind == 'full' else partial._tables(kind)
        counts = {}
        labels = {'students': '학생', 'counseling': '개인 상담', 'group_counseling_logs': '집단 상담',
                  'special_education_logs': '특별교육', 'consultations': '자문',
                  'journal_attachments': '첨부파일', 'transcripts': '녹음 축어록',
                  'transcript_audio': '녹음 조각', 'home_todos': '할 일', 'calendar_events': '일정'}
        for table, label in labels.items():
            if table in selected and table in tables:
                where = '' if kind == 'full' else partial._where(table, kind)
                counts[label] = connection.execute(f'SELECT count(*) FROM "{table}"' + where).fetchone()[0]
        for table, label in (('journal_attachments', '첨부파일 용량'), ('transcript_audio', '녹음 용량')):
            if table in selected and table in tables:
                counts[label] = f"{connection.execute(f'SELECT COALESCE(sum(length(content)),0) FROM {table}').fetchone()[0] / 1024 / 1024:.1f} MB"
        return counts


def prepare_restore(database, source_path: Path, password: str, *, expected_kind='full', operation=None, allow_missing=False):
    operation = operation or BackupOperation()
    try:
        workspace = BackupWorkspace(database)
    except OSError as error:
        raise storage_error(error) from None
    candidate = None
    try:
        with database._session_lock:
            if database.is_locked:
                raise DatabaseError('현재 DB를 다시 열어 주세요.')
            target_missing = not database.path.exists()
            if target_missing and not allow_missing:
                raise DatabaseError('현재 DB가 없습니다. 첫 실행 화면에서 백업으로 복원해 주세요.')
            generation, revision = database._state.generation, database.shared_write_revision
        operation.step('복원 파일 복사 중')
        require_space(workspace.path, source_path.stat().st_size * 4 + (0 if target_missing else database.path.stat().st_size))
        uploaded = workspace.path / 'uploaded.db'
        copy_file(source_path, uploaded, limit=MAX_BACKUP_BYTES, operation=operation)
        source = Database.open_backup(password, uploaded)
        operation.step('비밀번호·백업 종류·무결성 검사 중')
        with source.session() as connection:
            connection.execute('PRAGMA query_only=ON')
            connection.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            is_partial = 'partial_backup' in tables
            if [row[0] for row in connection.execute('PRAGMA integrity_check')] != ['ok']:
                raise DatabaseError('백업 파일의 무결성 검사에 실패했습니다.')
            metadata = {'created_at': '확인 불가', 'app_version': '확인 불가'}
            if not is_partial:
                if expected_kind not in (None, 'full'):
                    raise DatabaseError('선택한 파일은 전체 DB 백업입니다. 전체 DB 복원에서 선택해 주세요.')
                metadata['schema_version'] = connection.execute('PRAGMA user_version').fetchone()[0]
                if 'app_db_version' in tables:
                    row = connection.execute('SELECT version FROM app_db_version WHERE id=1').fetchone()
                    if row:
                        metadata['app_version'] = row[0]
            else:
                rows = connection.execute('SELECT version,kind,created_at,schema_version FROM partial_backup').fetchmany(2)
                if len(rows) != 1 or rows[0]['kind'] not in partial.KINDS:
                    raise DatabaseError('부분 백업 종류가 올바르지 않습니다.')
                kind = rows[0]['kind']
                if expected_kind not in (None, kind):
                    raise DatabaseError(f'선택한 파일은 {partial.KINDS[kind]} 부분 백업입니다. 해당 복원 화면에서 선택해 주세요.')
                metadata.update(created_at=rows[0]['created_at'], schema_version=rows[0]['schema_version'])
                version = rows[0]['version']
        operation.step('복원 데이터·버전 호환성 검사 중')
        normalized = workspace.path / 'validated.db'
        if not is_partial:
            _verify(source, allow_legacy=True, operation=operation)
            source.initialize()
            _verify(source, operation=operation)
            _snapshot(source, normalized, operation=operation)
            kind = 'full'
            # 외부 파일은 파일 수정 시각을 생성 시각으로 추정하지 않는다.
            for item in list_backups(database):
                if item['name'] == source_path.name and source_path.parent.resolve() == (database.path.parent / 'backups').resolve() and item['managed']:
                    metadata['created_at'] = item['created_at']
                    break
        else:
            candidate = source.backup_database(normalized)
            candidate.initialize()
            with candidate.session(write=True) as target:
                target.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
                if version == 3:
                    with source.session() as incoming:
                        incoming.execute('PRAGMA query_only=ON')
                        data, _ = read_rows(incoming, kind, operation)
                        partial._apply(target, data, kind)
                        if kind == 'counseling_school':
                            partial._copy_audio(incoming, target)
                else:
                    if uploaded.stat().st_size > LEGACY_PARTIAL_BYTES:
                        raise DatabaseError('구형 부분 백업은 256MB 이하만 지원합니다.')
                    data, _, has_audio = partial.read_legacy_partial(source, kind)
                    partial._validate(data, kind)
                    partial._apply(target, data, kind)
                    del data
                    if has_audio:
                        with source.session() as incoming:
                            partial._copy_audio(incoming, target)
            _verify(candidate, operation=operation)
        candidate = source.backup_database(normalized)
        os.chmod(normalized, 0o600)
        operation.step('복원 내용 요약 중')
        summary = dict(metadata, kind=kind, size=uploaded.stat().st_size,
                       counts=_summary(candidate, kind), description=DESCRIPTIONS[kind],
                       password='백업 당시 비밀번호로 다시 열어야 합니다.' if kind == 'full' else '현재 DB 비밀번호를 유지합니다.',
                       target_schema_version=SCHEMA_VERSION)
        checksum = digest(normalized, operation)
        source.lock()
        uploaded.unlink()
        return PreparedRestore(workspace, candidate, kind, summary, checksum,
                               str(database.path.resolve()), generation, revision, target_missing=target_missing)
    except Exception as error:
        if candidate:
            candidate.lock()
        workspace.close()
        operation.check()
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, OSError):
            raise storage_error(error) from None
        raise DatabaseError('백업 사전 검사에 실패했습니다. 파일·비밀번호·버전을 확인해 주세요.') from error


def apply_restore(database, prepared: PreparedRestore, *, operation=None):
    operation = operation or BackupOperation()
    try:
        with database._session_lock:
            if (prepared.consumed or database.is_locked or prepared.target_id != str(database.path.resolve())
                    or prepared.generation != database._state.generation
                    or prepared.revision != database.shared_write_revision
                    or prepared.target_missing == database.path.exists()):
                raise DatabaseError('검사 후 현재 DB가 변경되었거나 검사가 만료되었습니다. 다시 검사해 주세요.')
            if prepared.target_missing:
                lease = process_lease(database)
                if not is_new_target(database.path):
                    raise DatabaseError('기존 보안 설정을 확인해 주세요. 다른 경로에 복원할 수 있습니다.')
            operation.step('검사한 파일 일치 여부 확인 중')
            if digest(prepared.candidate.path, operation) != prepared.checksum:
                raise DatabaseError('검사한 임시 파일이 변경되었습니다. 다시 검사해 주세요.')
            current_size = 0 if prepared.target_missing else database.path.stat().st_size
            require_space(database.path.parent, current_size * 2 + prepared.candidate.path.stat().st_size)
            if prepared.target_missing and prepared.kind != 'full':
                raise DatabaseError('첫 실행 복원에는 전체 DB 백업이 필요합니다.')
            recovery = None
            if not prepared.target_missing:
                operation.step('복원 전 안전 백업 중')
                recovery = create_managed_backup(database, 'before-restore' if prepared.kind == 'full' else 'before-partial-restore', operation=operation)
            operation.step('DB 복원 적용 중 — 중단할 수 없습니다', cancelable=False)
            if prepared.target_missing:
                # 같은 볼륨에서 원자적으로 생성하며, 검사 후 생긴 DB는 절대 덮어쓰지 않는다.
                os.link(prepared.candidate.path, database.path)
            elif prepared.kind == 'full':
                connection = database._connect()
                try:
                    result = connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                    if result and result[0] != 0:
                        raise DatabaseError('DB가 사용 중입니다. 다른 작업을 마치고 다시 시도해 주세요.')
                    if connection.execute('PRAGMA journal_mode=DELETE').fetchone()[0].lower() != 'delete':
                        raise DatabaseError('DB가 사용 중이어서 복원할 수 없습니다.')
                finally:
                    connection.close()
                os.replace(prepared.candidate.path, database.path)
            else:
                with prepared.candidate.session() as source, database.session(write=True) as target:
                    partial._check_schema(target)
                    partial._apply(target, stream_data(source, prepared.kind), prepared.kind)
                    if prepared.kind == 'counseling_school':
                        partial._copy_audio(source, target)
            database._state.generation += 1
            database.lock()
            return recovery
    except Exception as error:
        operation.check()
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, OSError):
            raise storage_error(error) from None
        raise DatabaseError('복원에 실패했습니다. 기존 DB는 유지됩니다.') from error
    finally:
        prepared.close()


def create_local_backup(database, *, kind='full', operation=None):
    """다운로드용 사본 없이 검증한 백업을 이 컴퓨터에 보관한다."""
    operation = operation or BackupOperation()
    try:
        with database._session_lock:
            if database.is_locked:
                raise DatabaseError('DB를 다시 연 뒤 백업해 주세요.')
            if kind == 'full':
                return create_managed_backup(database, 'manual', enforce_limit=True, operation=operation)
            with BackupWorkspace(database) as workspace:
                path = workspace / 'backup.db'
                create_partial_file(database, kind, path, operation)
                operation.check()
                folder = database.path.parent / 'backups'
                destination = folder / f'manual-{kind}-{uuid4().hex}.db'
                at = datetime.now().astimezone().isoformat(timespec='seconds')
                # 게시 전에 파일과 관리 정보를 함께 준비한다. 실패한 등록은 목록에 남기지 않는다.
                stat = path.stat()
                metadata = destination.with_suffix('.json')
                try:
                    operation.step('백업 저장 중')
                    write_json(metadata, {
                        'id': destination.stem, 'created_at': at, 'kind': kind, 'reason': 'manual',
                        'source_id': database_id(database), 'size': stat.st_size,
                        'mtime_ns': stat.st_mtime_ns, 'app_version': PROGRAM_VERSION,
                        'schema_version': SCHEMA_VERSION, 'verification': 'verified',
                    })
                    os.replace(path, destination)
                except BaseException:
                    metadata.unlink(missing_ok=True)
                    raise
                record_status(database, success=True, at=at, reason='manual')
                return destination
    except Exception as error:
        operation.check()
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, OSError):
            raise storage_error(error) from None
        raise DatabaseError('백업 파일을 만들지 못했습니다.') from error


def prepare_download(database, *, name=None, kind='full', operation=None):
    operation = operation or BackupOperation()
    try:
        workspace = BackupWorkspace(database)
    except OSError as error:
        raise storage_error(error) from None
    try:
        with database._session_lock:
            if database.is_locked:
                raise DatabaseError('DB를 다시 연 뒤 백업해 주세요.')
            path = workspace.path / 'backup.db'
            source = backup_path(database, name) if name else create_local_backup(database, kind=kind, operation=operation)
            operation.step('다운로드 파일 준비 중')
            copy_file(source, path, limit=MAX_BACKUP_BYTES, operation=operation)
            return workspace, path
    except Exception as error:
        workspace.close()
        operation.check()
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, OSError):
            raise storage_error(error) from None
        raise DatabaseError('백업 파일을 만들지 못했습니다.') from error
