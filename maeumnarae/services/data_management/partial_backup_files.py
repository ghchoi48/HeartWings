"""행 단위 부분 백업 v3. 전체 JSON 대신 한 행씩 읽고 앱 스키마에 검증한다."""

import json
import math
import os
from datetime import datetime

from maeumnarae.core.database import BACKUP_SCHEMA_VERSIONS, Database, DatabaseError, SCHEMA_VERSION
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES
from maeumnarae.repositories.home.home_repo import HomeRepository
from maeumnarae.services.data_management import partial_backup as legacy
from maeumnarae.services.data_management.backup_io import require_space

MAX_ROW_BYTES = 32 * 1024 * 1024


def stream_data(connection, kind):
    tables = legacy._check_schema(connection)
    result = {}
    for table in legacy._tables(kind):
        columns = ','.join(f'"{column}"' for column in legacy._columns(table, kind))
        if table == 'transcript_audio':
            result[table] = []
        elif table not in tables:
            result[table] = None
        else:
            cursor = connection.execute(f'SELECT {columns} FROM "{table}"' + legacy._where(table, kind))
            result[table] = list(cursor) if table == 'school_settings' else cursor
    return result


def create_partial_file(database, kind, destination, operation, *, backup_dek=None, metadata=None):
    legacy._check_kind(kind)
    with database.session_guard():
        HomeRepository(database)._ensure_storage()
        require_space(destination.parent, database.path.stat().st_size * 2)
        operation.step('부분 백업 생성 중')
        backup = (Database._from_dek(backup_dek, destination, create=True) if backup_dek is not None
                  else database.backup_database(destination))
        try:
            with database.session() as source, backup.session(write=True) as target:
                os.chmod(destination, 0o600)
                if metadata is not None:
                    target.execute('CREATE TABLE hw_backup_metadata (id INTEGER PRIMARY KEY CHECK(id=1), metadata TEXT NOT NULL)')
                    target.execute('INSERT INTO hw_backup_metadata VALUES(1,?)', (metadata,))
                data = stream_data(source, kind)
                target.execute('CREATE TABLE partial_backup (format TEXT, version INTEGER, schema_version INTEGER, '
                               'kind TEXT, created_at TEXT, payload TEXT)')
                target.execute('INSERT INTO partial_backup VALUES (?,3,?,?,?,?)',
                               (legacy.FORMAT, SCHEMA_VERSION, kind, datetime.now().astimezone().isoformat(),
                                json.dumps({name: None if rows is None else True for name, rows in data.items()})))
                target.execute('CREATE TABLE partial_rows (table_name TEXT, position INTEGER, payload TEXT, '
                               'PRIMARY KEY(table_name, position))')
                for table, rows in data.items():
                    for index, row in enumerate(rows if rows is not None else []):
                        operation.check()
                        payload = json.dumps(list(row), default=legacy._encode, ensure_ascii=False)
                        if len(payload.encode()) > MAX_ROW_BYTES:
                            raise DatabaseError('부분 백업의 단일 행이 지원 크기 32MB를 초과합니다.')
                        target.execute('INSERT INTO partial_rows VALUES (?,?,?)', (table, index, payload))
                if kind == 'counseling_school':
                    target.execute('CREATE TABLE transcript_audio (transcript_id INTEGER, part INTEGER, content BLOB, PRIMARY KEY(transcript_id,part))')
                    for row in source.execute('SELECT transcript_id,part,content FROM transcript_audio ORDER BY transcript_id,part'):
                        operation.check()
                        if len(row[2]) > MAX_ROW_BYTES:
                            raise DatabaseError('녹음 조각이 지원 크기 32MB를 초과합니다.')
                        target.execute('INSERT INTO transcript_audio VALUES (?,?,?)', tuple(row))
            operation.step('부분 백업 무결성 검사 중')
            with backup.session() as connection:
                connection.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
                if [row[0] for row in connection.execute('PRAGMA integrity_check')] != ['ok']:
                    raise DatabaseError('부분 백업 무결성 검사에 실패했습니다.')
            if destination.stat().st_size > MAX_BACKUP_BYTES:
                raise DatabaseError('부분 백업이 지원 크기 512MB를 초과합니다.')
            return destination
        finally:
            backup.lock()


def read_rows(source, kind, operation, *, authenticated_metadata=None):
    """호출자가 연 읽기 트랜잭션에서 한 번씩 소비하는 행 반복자를 반환한다."""
    objects = {tuple(row) for row in source.execute(
        "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    allowed = {('table', 'partial_backup'), ('table', 'partial_rows')}
    if authenticated_metadata is not None:
        allowed.add(('table', 'hw_backup_metadata'))
        if [tuple(r) for r in source.execute('SELECT id,metadata FROM hw_backup_metadata').fetchmany(2)] != [(1, authenticated_metadata)]:
            raise DatabaseError('백업 정보와 데이터가 일치하지 않습니다.')
    if kind == 'counseling_school':
        allowed.add(('table', 'transcript_audio'))
    if objects != allowed:
        raise DatabaseError('부분 백업 구조가 올바르지 않습니다.')
    rows = source.execute('SELECT * FROM partial_backup').fetchmany(2)
    if len(rows) != 1 or tuple(rows[0][:4]) not in {
            (legacy.FORMAT, 3, version, kind) for version in BACKUP_SCHEMA_VERSIONS}:
        raise DatabaseError('백업 종류 또는 버전이 맞지 않습니다.')
    metadata = dict(rows[0])
    manifest = json.loads(metadata['payload'], object_pairs_hook=legacy._unique_object)
    if isinstance(manifest, dict) and kind == 'personal':
        # 서식 기능 이전에 만든 개인 백업은 등록된 서식이 없는 상태로 복원한다.
        manifest.setdefault('journal_pdf_templates', None)
    missing = legacy._missing_case_tables(kind, metadata['schema_version'])
    if (not isinstance(manifest, dict) or set(manifest) != legacy._tables(kind) - missing
            or any(value is not True and not (value is None and table in legacy.OPTIONAL_SCHEMAS)
                   for table, value in manifest.items())):
        raise DatabaseError('부분 백업 테이블 목록이 올바르지 않습니다.')
    actual_tables = {row[0] for row in source.execute('SELECT DISTINCT table_name FROM partial_rows')}
    if actual_tables - {table for table, present in manifest.items() if present}:
        raise DatabaseError('부분 백업에 지원하지 않는 데이터가 있습니다.')
    if source.execute('SELECT 1 FROM partial_rows WHERE length(CAST(payload AS BLOB))>? LIMIT 1', (MAX_ROW_BYTES,)).fetchone():
        raise DatabaseError('부분 백업의 단일 행이 지원 크기를 초과합니다.')
    if kind == 'counseling_school' and source.execute('SELECT 1 FROM transcript_audio WHERE length(content)>? LIMIT 1', (MAX_ROW_BYTES,)).fetchone():
        raise DatabaseError('녹음 조각이 지원 크기를 초과합니다.')

    def values(table):
        seen = set()
        records = source.execute('SELECT payload,position FROM partial_rows WHERE table_name=? ORDER BY position', (table,))
        for index, record in enumerate(records):
            if record[1] != index:
                raise DatabaseError('백업의 자료 순서가 올바르지 않습니다. 다른 파일을 선택해 주세요.')
            operation.check()
            row = json.loads(record[0], object_pairs_hook=legacy._unique_object)
            if metadata['schema_version'] < 18 and table == 'case_templates' and isinstance(row, list):
                row.extend(legacy.TEMPLATE_DEFAULTS.values())
            if metadata['schema_version'] < 17 and table in legacy.REPORT_ADDITIONS and isinstance(row, list):
                legacy.upgrade_report_row(table, row)
            if metadata['schema_version'] < 16 and table == 'case_followups' and isinstance(row, list):
                row.extend(legacy.FOLLOWUP_DEFAULTS.values())
            if metadata['schema_version'] < 14 and table in legacy.GOAL_ADDITIONS and isinstance(row, list):
                row.extend(legacy.GOAL_ADDITIONS[table].values())
            if table == 'students' and metadata['schema_version'] < 10 and isinstance(row, list):
                row.append(None)
            if table == 'student_enrollments' and metadata['schema_version'] < 11 and isinstance(row, list):
                row.append('[]')
            if (not isinstance(row, list) or len(row) != len(legacy._columns(table, kind))
                    or any(type(v) not in (str, int, float, bytes, type(None))
                           or (type(v) is float and not math.isfinite(v)) for v in row)):
                raise DatabaseError('부분 백업의 행이 올바르지 않습니다.')
            value = dict(zip(legacy._columns(table, kind), row))
            if table in ('calendars', 'calendar_events'):
                if type(value['id']) is not int or value['id'] in seen:
                    raise DatabaseError('캘린더 또는 일정 번호가 올바르지 않습니다.')
                seen.add(value['id'])
            if table == 'calendars' and (value['source'] == 'custom') != (kind == 'personal'):
                raise DatabaseError('캘린더 분류가 올바르지 않습니다.')
            if table == 'school_settings':
                if value['id'] != 1:
                    raise DatabaseError('학교 설정이 올바르지 않습니다.')
                if kind == 'personal' and (not isinstance(value['counselor_name'], str)
                        or len(value['counselor_name']) > 100 or '\x00' in value['counselor_name']):
                    raise DatabaseError('상담교사 이름이 올바르지 않습니다.')
            if table == 'home_widget_state':
                if value['id'] != 1:
                    raise DatabaseError('위젯 설정이 올바르지 않습니다.')
                HomeRepository._validate(json.loads(value['payload']))
            yield row
    data = {table: values(table) if present else None for table, present in manifest.items()}
    data.update({table: [] for table in missing})
    data['school_settings'] = list(values('school_settings'))
    if len(data['school_settings']) != 1:
        raise DatabaseError('학교 설정이 없습니다.')
    if kind == 'personal':
        data['home_widget_state'] = list(values('home_widget_state'))
        if len(data['home_widget_state']) != 1:
            raise DatabaseError('위젯 설정이 없습니다.')
    if 'transcript_audio' in data:
        if source.execute("SELECT 1 FROM partial_rows WHERE table_name='transcript_audio'").fetchone():
            raise DatabaseError('녹음 백업 구조가 올바르지 않습니다.')
        data['transcript_audio'] = []
    return data, metadata
