"""파일 기반 사전 검사와 단일 사용 복원 계획. 검증한 임시 파일만 적용한다."""

import os
import secrets
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path
from weakref import WeakSet

from maeumnarae.core.program_info import PROGRAM_VERSION
from maeumnarae.core.database import Database, DatabaseError, SCHEMA_VERSION
from maeumnarae.core import live_database as live, key_manager as km
from maeumnarae.core.upload_limits import MAX_CONTAINER_BYTES
from maeumnarae.services.data_management.backup_io import (
    BackupOperation, BackupWorkspace, copy_file, digest, require_space,
)
from maeumnarae.services.data_management.database_maintenance import _verify, create_managed_backup
from maeumnarae.services.data_management.backup_names import available_path, backup_metadata_path
from maeumnarae.services.data_management.backup_catalog import (
    backup_path, build_backup_metadata, storage_error, write_json, database_id, record_status,
)
from maeumnarae.services.data_management import partial_backup as partial
from maeumnarae.services.data_management.partial_backup_files import create_partial_file
from maeumnarae.services.data_management import independent_backup, restore_staging
from maeumnarae.services.data_management.restore_source import open_source

CASE_LABELS = {
    'case_states': '사례 상태', 'case_reports': '보고서 정보', 'case_report_versions': '보고서 이력',
    'case_report_drafts': '보고서 임시본', 'case_goals': '상담 목표', 'case_goal_reviews': '목표 평가',
    'case_goal_changes': '목표 변경 이력',
    'case_followups': '추수 계획', 'case_evidence': '근거 연결', 'case_templates': '사례 서식',
    'case_consultations': '사례별 자문 연결', 'case_diagrams': '생태도', 'student_genograms': '가계도',
}

DESCRIPTIONS = {
    'full': '사용자 개인 데이터·서식·명부·사례(초안·이력·도식 포함)·상담 기록·첨부파일·녹음·학교 정보를 모두 교체합니다. 테마·글꼴은 유지됩니다.',
    'personal': '사례 서식·상담목표 서식·일지 PDF 서식·위젯·할 일·NEIS 인증키·Google 연결·사용자 캘린더·상담교사 이름을 교체합니다. 상담 데이터·학교 정보는 유지됩니다.',
    'counseling_school': '명부·사례(초안·이력·도식 포함)·상담 기록·첨부파일·녹음·학교 정보를 교체합니다. 사례 서식·일지 PDF 서식·상담교사 이름·NEIS 인증키·위젯·Google 연결·사용자 캘린더는 유지됩니다.',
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
    binding: tuple | None
    target_signature: tuple
    pending_restores: WeakSet
    consumed: bool = False
    target_missing: bool = False

    def close(self):
        self.consumed = True
        self.pending_restores.discard(self.workspace)
        self.candidate.lock()
        self.workspace.close()


def _summary(database, kind):
    with database.session() as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        selected = tables if kind == 'full' else partial._tables(kind)
        counts = {}
        labels = {'students': '학생', 'counseling': '개인 상담', 'group_counseling_logs': '집단 상담',
                  'special_education_logs': '특별교육', 'consultations': '자문',
                  'counseling_cases': '상담 사례', **CASE_LABELS,
                  'goal_templates': '상담목표 서식', 'journal_pdf_templates': '일지 PDF 서식',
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


def _restore_description(database, kind, version):
    description = DESCRIPTIONS[kind]
    if selected := partial._missing_case_tables(kind, version):
        with database.session() as con:
            counts = {label: con.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                      for table, label in CASE_LABELS.items() if table in selected}
        removed = ', '.join(f'{label} {n}건' for label, n in counts.items() if n)
        if removed:
            description += f' 이 구버전 백업에는 다음 자료가 없어 복원하면 삭제됩니다. {removed}'
    return description


def _signature(database):
    from maeumnarae.services.data_management.automatic_backup import _signature as file_signature
    return tuple(tuple(entry) if entry else None for entry in file_signature(database))


def prepare_restore(database, source_path: Path, password: str, *, expected_kind='full', operation=None, allow_missing=False, recovery=False, initial=False):
    operation = operation or BackupOperation()
    try:
        workspace = BackupWorkspace(database)
    except OSError as error:
        raise storage_error(error) from None
    candidate = None
    try:
        with database.session_guard():
            if database.is_locked:
                raise DatabaseError('현재 DB를 다시 열어 주세요.')
            target_missing = not database.path.exists()
            if initial and not live.is_new_target(database.path):
                raise DatabaseError('이미 저장된 자료가 있습니다. 마음나래를 다시 열어 주세요.')
            if target_missing and not allow_missing:
                raise DatabaseError('현재 DB가 없습니다. 첫 실행 화면에서 백업으로 복원해 주세요.')
            binding = database._binding
            # 검사와 적용 사이에 자동 동기화가 파일 서명·revision을 바꾸지 않게 한다.
            database._state.pending_restores.add(workspace)
            signature = _signature(database)
            generation, revision = database.session_generation, database.shared_write_revision
        operation.step('백업 파일을 확인하고 있습니다.')
        source_path = Path(source_path)
        live._safe(source_path)
        if not source_path.is_file() or not 0 < source_path.stat().st_size <= MAX_CONTAINER_BYTES:
            raise DatabaseError('파일 크기를 확인하고 다른 백업 파일을 선택해 주세요.')
        require_space(workspace.path, source_path.stat().st_size * 4 + (0 if target_missing else database.path.stat().st_size))
        uploaded = workspace.path / 'uploaded.db'
        copy_file(source_path, uploaded, limit=MAX_CONTAINER_BYTES, operation=operation)
        normalized = workspace.path / 'validated.db'
        with open_source(uploaded, password, operation, recovery=recovery) as (source, metadata, internal):
            kind = metadata['kind']
            if target_missing and kind != 'full':
                raise DatabaseError('처음 시작할 때는 전체 DB 백업 파일을 선택해 주세요.')
            if expected_kind not in (None, kind):
                raise DatabaseError('선택한 데이터와 백업 종류가 다릅니다. 파일을 다시 선택해 주세요.')
            operation.step('복원할 데이터를 확인하고 있습니다.')
            candidate = Database._from_dek(secrets.token_bytes(32), normalized, create=True)
            if kind == 'full':
                restore_staging.stage_full(source, candidate, metadata, operation)
            else:
                restore_staging.stage_partial(source, candidate, metadata, internal, operation)
        candidate._existing_only = candidate._read_only = True
        _verify(candidate, operation=operation)
        os.chmod(normalized, 0o600)
        operation.step('복원 내용 요약 중')
        summary = dict(metadata, size=uploaded.stat().st_size,
                       counts=_summary(candidate, kind),
                       description=(DESCRIPTIONS[kind] if target_missing else
                                    _restore_description(database, kind, metadata['schema_version'])),
                       password=('새 마음나래 비밀번호를 설정해 주세요.' if target_missing else
                                 '현재 마음나래 비밀번호와 복구 키는 그대로 유지됩니다.'),
                       target_schema_version=SCHEMA_VERSION)
        checksum = digest(normalized, operation)
        uploaded.unlink()
        return PreparedRestore(workspace, candidate, kind, summary, checksum,
                               str(database.path.resolve()), generation, revision, binding, signature,
                               database._state.pending_restores, target_missing=target_missing)
    except Exception as error:
        database._state.pending_restores.discard(workspace)
        if candidate:
            candidate.lock()
        workspace.close()
        operation.check()
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, OSError):
            raise storage_error(error) from None
        raise DatabaseError('백업 파일을 확인할 수 없습니다. 비밀번호 또는 복구 키를 확인하고 다른 파일을 선택해 주세요.') from None


def _safety_backup(database, kind, operation, current_password):
    reason = 'before-restore' if kind == 'full' else 'before-partial-restore'
    if database.uses_keyslots:
        try:
            independent_backup.authenticate_current(database, current_password or '')
        except km.KeyManagerError:
            raise DatabaseError('현재 마음나래 비밀번호와 보안 설정을 확인해 주세요.') from None
    path = create_managed_backup(database, reason, enforce_limit=True, operation=operation)
    credential = independent_backup.managed_credential(database)
    # Exercise the real restore path before replacing any data.
    operation.step('복원 전 백업을 다시 열어 확인하고 있습니다.')
    probe = prepare_restore(database, path, credential, operation=operation)
    probe.close()
    return path


def apply_restore(database, prepared: PreparedRestore, *, operation=None, current_password=None, new_password=None):
    operation = operation or BackupOperation()
    try:
        with database.session_guard():
            if (prepared.consumed or database.is_locked or prepared.target_id != str(database.path.resolve())
                    or prepared.binding != database._binding
                    or prepared.target_signature != _signature(database)
                    or prepared.generation != database.session_generation
                    or prepared.revision != database.shared_write_revision
                    or prepared.target_missing == database.path.exists()):
                raise DatabaseError('검사 후 현재 DB가 변경되었거나 검사가 만료되었습니다. 다시 검사해 주세요.')
            lease = live.process_lease(database)
            if prepared.target_missing:
                if not live.is_new_target(database.path):
                    raise DatabaseError('기존 보안 설정을 확인해 주세요. 다른 경로에 복원할 수 있습니다.')
            elif (database.uses_keyslots != live.slots_path(database.path).is_file()
                  or (not database.uses_keyslots and live.has_key_files(database.path))):
                raise DatabaseError('보안 설정이 변경되었습니다. 마음나래를 다시 열어 주세요.')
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
                recovery = _safety_backup(database, prepared.kind, operation, current_password)
            if (digest(prepared.candidate.path, operation) != prepared.checksum
                    or prepared.revision != database.shared_write_revision):
                raise DatabaseError('검사한 파일이 변경되었습니다. 다시 확인해 주세요.')
            operation.step('데이터를 교체하는 동안에는 취소할 수 없습니다. 잠시 기다려 주세요.', cancelable=False)
            restore_staging.publish(database, prepared, new_password)
            database._invalidate_sessions()
            return recovery
    except Exception as error:
        operation.check()
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, OSError):
            raise storage_error(error) from None
        raise DatabaseError('복원을 완료하지 못했습니다. 데이터를 다시 열어 확인해 주세요.') from None
    finally:
        prepared.close()


def create_local_backup(database, *, kind='full', operation=None):
    """다운로드용 사본 없이 검증한 백업을 이 컴퓨터에 보관한다."""
    operation = operation or BackupOperation()
    try:
        with database.session_guard():
            if database.is_locked:
                raise DatabaseError('DB를 다시 연 뒤 백업해 주세요.')
            if kind == 'full':
                return create_managed_backup(database, 'manual', enforce_limit=True, operation=operation)
            with BackupWorkspace(database) as workspace:
                path = workspace / 'backup.db'
                create_partial_file(database, kind, path, operation)
                operation.check()
                folder = database.path.parent / 'backups'
                when = datetime.now().astimezone()
                destination = available_path(folder, partial.partial_backup_filename(kind, when))
                at = when.isoformat(timespec='seconds')
                # 게시 전에 파일과 관리 정보를 함께 준비한다. 실패한 등록은 목록에 남기지 않는다.
                stat = path.stat()
                metadata = backup_metadata_path(destination)
                try:
                    operation.step('백업 저장 중')
                    write_json(metadata, build_backup_metadata(
                        destination, created_at=at, kind=kind, reason='manual',
                        source_id=database_id(database), size=stat.st_size, mtime_ns=stat.st_mtime_ns,
                        app_version=PROGRAM_VERSION, schema_version=SCHEMA_VERSION,
                    ))
                    live._move(path, destination)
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
        with database.session_guard():
            if database.is_locked:
                raise DatabaseError('DB를 다시 연 뒤 백업해 주세요.')
            path = workspace.path / 'backup.db'
            source = backup_path(database, name) if name else create_local_backup(database, kind=kind, operation=operation)
            operation.step('다운로드 파일 준비 중')
            copy_file(source, path, limit=MAX_CONTAINER_BYTES, operation=operation)
            return workspace, path
    except Exception as error:
        workspace.close()
        operation.check()
        if isinstance(error, DatabaseError):
            raise
        if isinstance(error, OSError):
            raise storage_error(error) from None
        raise DatabaseError('백업 파일을 만들지 못했습니다.') from error


def restore_bytes(database, content, password, kind, **options):
    if not content or len(content) > MAX_CONTAINER_BYTES:
        raise DatabaseError('파일 크기를 확인하고 다른 백업 파일을 선택해 주세요.')
    with BackupWorkspace(database) as folder:
        path = folder / 'input.db'
        path.write_bytes(content)
        os.chmod(path, 0o600)
        plan = prepare_restore(database, path, password, expected_kind=kind,
                               recovery=options.pop('recovery', False))
        return apply_restore(database, plan, **options)
