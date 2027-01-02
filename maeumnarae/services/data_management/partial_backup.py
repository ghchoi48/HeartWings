"""두 데이터 영역의 전용 SQLCipher 백업. 외부 SQL 정의는 실행하지 않는다."""

import base64
from contextlib import closing
from datetime import datetime
import json
import math
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from typing import Literal

from maeumnarae.core.case_models import GoalTemplate, case_record
from maeumnarae.core.case_schema import CASE_TABLES, GOAL_TEMPLATE_SCHEMA, REPORT_CONTENT_TABLES, migrate_genograms
from maeumnarae.core.database import (Database, DatabaseError, SCHEMA, SCHEMA_VERSION,
                                     GOOGLE_CALENDAR_SCHEMA, SCHOOL_CALENDAR_SCHEMA, LEGACY_IMPORT_SCHEMAS)
from maeumnarae.core.google_api_schema import GOOGLE_API_TABLES, valid_google_api_schema
from maeumnarae.core.upload_limits import LEGACY_PARTIAL_BYTES as MAX_BACKUP_BYTES
from maeumnarae.core.search_index import INDEX_TABLES
from maeumnarae.repositories.home.home_repo import HomeRepository
from maeumnarae.repositories.reports.journal_templates_repo import TEMPLATE_SCHEMA, validate_file
from maeumnarae.services.data_management.backup_names import backup_filename

KINDS = {'personal': '사용자 개인 데이터', 'counseling_school': '상담 데이터 및 학교 정보'}
PartialBackupKind = Literal['personal', 'counseling_school']
PERSONAL = {'home_preferences', 'home_todos', 'home_widget_state', 'google_calendar_subscriptions',
            'journal_pdf_templates', 'case_templates', 'goal_templates'}
PERSONAL_SETTINGS = {'counselor_name', 'neis_api_key', 'counselor_role'}
ONBOARDING = 'CREATE TABLE onboarding_state (id INTEGER PRIMARY KEY CHECK(id=1), step TEXT NOT NULL)'
OPTIONAL_SCHEMAS = {'onboarding_state': ONBOARDING,
                    'journal_pdf_templates': TEMPLATE_SCHEMA,
                    'goal_templates': GOAL_TEMPLATE_SCHEMA,
                    'school_calendar_cache': SCHOOL_CALENDAR_SCHEMA, **LEGACY_IMPORT_SCHEMAS}
FORMAT = 'maeumnarae-partial-backup'


def _schema():
    # 오직 앱 소유 DDL로 컬럼 목록과 외래 키 순서를 산출한다. 사용자 데이터는 넣지 않는다.
    with closing(sqlite3.connect(':memory:')) as connection:
        for statement in (*SCHEMA, GOOGLE_CALENDAR_SCHEMA, *OPTIONAL_SCHEMAS.values()):
            connection.execute(statement)
        names = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        columns = {name: tuple(row[1] for row in connection.execute(f'PRAGMA table_info("{name}")'))
                   for name in names}
        dependencies = {name: {row[2] for row in connection.execute(f'PRAGMA foreign_key_list("{name}")')}
                        for name in names}
        order = []
        while dependencies:
            ready = sorted(name for name, parents in dependencies.items() if not parents - set(order))
            if not ready:
                raise RuntimeError('백업 스키마의 순환 참조를 처리할 수 없습니다.')
            order.extend(ready)
            for name in ready:
                del dependencies[name]
        types = {name: {row[1]: row[2] for row in connection.execute(f'PRAGMA table_info("{name}")')}
                 for name in names}
        return columns, order, types


COLUMNS, ORDER, TYPES = _schema()


def partial_backup_filename(kind: PartialBackupKind, when: datetime | None = None) -> str:
    _check_kind(kind)
    return backup_filename('manual', kind, when or datetime.now(), '.db')


def _check_kind(kind):
    if kind not in KINDS:
        raise ValueError('지원하지 않는 부분 백업 종류입니다.')


def _tables(kind):
    return (PERSONAL if kind == 'personal' else set(COLUMNS) - PERSONAL) | {
        'school_settings', 'calendars', 'calendar_events'}


def _missing_case_tables(kind, version):
    """해당 버전에 없었던 표만 빈 상태로 복원한다."""
    missing = set(CASE_TABLES) if version < 12 else set()
    if version < 15:
        missing.add('student_genograms')
    if version < 19:
        missing.add('case_goal_changes')
    return missing if kind == 'full' else _tables(kind).intersection(missing)


def upgrade_personal_settings(row, version):
    if version < 17 <= SCHEMA_VERSION and isinstance(row, list) and len(row) == 3:
        row.append('전문상담교사')


def upgrade_report_row(table, row, version):
    # v12~15의 위치 기반 부분 백업에는 format 바로 다음에 status가 있다.
    if 12 <= version < 18 <= SCHEMA_VERSION and table in REPORT_CONTENT_TABLES:
        columns = COLUMNS[table]
        if not isinstance(row, list) or len(row) != len(columns) - 1 + int(version < 16):
            raise DatabaseError('보고서 백업의 행이 올바르지 않습니다.')
        if version < 16:
            row.pop(columns.index('format') + 1)
        row.append(None)


def _columns(table, kind):
    if table == 'school_settings':
        return tuple(c for c in COLUMNS[table] if c == 'id' or
                     (c in PERSONAL_SETTINGS) == (kind == 'personal'))
    return COLUMNS[table]


def _check_schema(connection):
    tables = {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    if SCHEMA_VERSION >= 13:
        if not valid_google_api_schema(connection):
            raise DatabaseError('구글 캘린더 저장 구조를 확인하지 못했습니다.')
        tables.difference_update(GOOGLE_API_TABLES)
    tables.discard('app_db_version')
    tables.discard('hw_key_binding')
    tables.difference_update(INDEX_TABLES)
    if tables - set(COLUMNS) or set(COLUMNS) - tables - set(OPTIONAL_SCHEMAS):
        raise DatabaseError('지원하지 않는 DB 구조입니다.')
    for table in tables:
        # ALTER TABLE로 추가한 열은 끝에 위치한다. 추출/복원은 명시한 열 이름을 사용한다.
        if {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')} != set(COLUMNS[table]):
            raise DatabaseError('지원하지 않는 DB 컬럼 구조입니다.')
    if connection.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
        raise DatabaseError('지원하지 않는 DB 스키마 버전입니다.')
    return tables


def _where(table, kind):
    operator = '=' if kind == 'personal' else '!='
    if table == 'calendars':
        return f" WHERE source{operator}'custom'"
    if table == 'calendar_events':
        return f" WHERE calendar_id IN (SELECT id FROM calendars WHERE source{operator}'custom')"
    return ''


def _extract(connection, kind):
    tables = _check_schema(connection)
    result = {}
    for table in sorted(_tables(kind)):
        columns = _columns(table, kind)
        names = ','.join(f'"{c}"' for c in columns)
        if table == 'transcript_audio':
            result[table] = []
            continue
        result[table] = ([list(row) for row in connection.execute(
            f'SELECT {names} FROM "{table}"' + _where(table, kind))] if table in tables else None)
    return result


def _encode(value):
    if isinstance(value, bytes):
        return {'blob': base64.b64encode(value).decode('ascii')}
    raise ValueError('지원하지 않는 백업 값입니다.')


def _decode(value):
    if 'blob' not in value:
        return value
    if set(value) != {'blob'} or not isinstance(value['blob'], str):
        raise ValueError('잘못된 바이너리 값입니다.')
    return base64.b64decode(value['blob'], validate=True)


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('중복된 백업 항목입니다.')
    return _decode(obj)


def _validate(data, kind):
    if isinstance(data, dict) and kind == 'personal':
        data.setdefault('journal_pdf_templates', None)
        data.setdefault('goal_templates', None)
    # 이관 테이블을 포함하지 않던 기존 부분 백업도 복원할 수 있다.
    if isinstance(data, dict) and kind == 'counseling_school':
        for table in LEGACY_IMPORT_SCHEMAS:
            data.setdefault(table, None)
        data.setdefault('school_calendar_cache', None)
    if not isinstance(data, dict) or set(data) != _tables(kind):
        raise ValueError('잘못된 백업 테이블입니다.')
    for table, rows in data.items():
        if table in OPTIONAL_SCHEMAS and rows is None:
            continue
        if not isinstance(rows, list) or any(not isinstance(row, list) or
                len(row) != len(_columns(table, kind)) or
                any(type(v) not in (str, int, float, bytes, type(None)) or
                    (type(v) is float and not math.isfinite(v)) for v in row) for row in rows):
            raise ValueError('잘못된 백업 행입니다.')
    for table in ('calendars', 'calendar_events'):
        ids = [row[0] for row in data[table]]
        if any(type(value) is not int for value in ids) or len(set(ids)) != len(ids):
            raise ValueError('캘린더 또는 일정 번호가 올바르지 않습니다.')
    school = data['school_settings']
    if len(school) != 1 or school[0][0] != 1:
        raise ValueError('학교 설정이 없습니다.')
    calendars = [dict(zip(COLUMNS['calendars'], row)) for row in data['calendars']]
    ids = {row['id'] for row in calendars}
    if len(ids) != len(calendars) or any((row['source'] == 'custom') != (kind == 'personal') for row in calendars):
        raise ValueError('캘린더 분류가 올바르지 않습니다.')
    if any(dict(zip(COLUMNS['calendar_events'], row))['calendar_id'] not in ids for row in data['calendar_events']):
        raise ValueError('일정의 캘린더가 없습니다.')
    if kind == 'personal':
        if len(data['home_widget_state']) != 1 or data['home_widget_state'][0][0] != 1:
            raise ValueError('위젯 데이터가 없습니다.')
        HomeRepository._validate(json.loads(data['home_widget_state'][0][1]))
        name = dict(zip(_columns('school_settings', kind), school[0]))['counselor_name']
        if not isinstance(name, str) or len(name) > 100 or '\x00' in name:
            raise ValueError('상담교사 이름이 올바르지 않습니다.')


def _insert(connection, table, values):
    expected = {'TEXT': str, 'INTEGER': int, 'BLOB': bytes}
    if any(value is not None and type(value) is not expected[TYPES[table][column]]
           for column, value in values.items()):
        raise DatabaseError('백업에 잘못된 형식의 자료가 있습니다. 다른 파일을 선택해 주세요.')
    if table in CASE_TABLES or table == 'student_genograms':
        try:
            case_record(table, values)
        except (ValueError, TypeError, RecursionError):
            raise DatabaseError('백업의 상담 사례 자료를 확인할 수 없습니다.') from None
    if table == 'goal_templates':
        try:
            GoalTemplate.model_validate(values)
        except ValueError:
            raise DatabaseError('백업의 상담목표 서식을 확인할 수 없습니다.') from None
    if table == 'journal_pdf_templates':
        try:
            validate_file(values['kind'], values['filename'], values['content'])
        except ValueError as error:
            raise DatabaseError('백업의 일지 PDF 서식을 확인할 수 없습니다.') from error
    columns = tuple(values)
    cursor = connection.execute(f'INSERT INTO "{table}" ({",".join(columns)}) '
                                f'VALUES ({",".join("?" for _ in columns)})', tuple(values.values()))
    if 'author' in values:
        connection.execute(f'UPDATE "{table}" SET author=? WHERE rowid=?',
                           (values['author'], cursor.lastrowid))
    return cursor.lastrowid


def _copy_audio(source, destination):
    destination.executemany('INSERT INTO transcript_audio VALUES (?,?,?)', source.execute(
        'SELECT transcript_id,part,content FROM transcript_audio'))


def _apply(connection, data, kind):
    selected = _tables(kind)
    next_calendar = connection.execute('SELECT COALESCE(MAX(id),0)+1 FROM calendars').fetchone()[0]
    next_event = connection.execute('SELECT COALESCE(MAX(id),0)+1 FROM calendar_events').fetchone()[0]
    for table, statement in OPTIONAL_SCHEMAS.items():
        if table in selected:
            connection.execute(f'DROP TABLE IF EXISTS "{table}"')
            if data[table] is not None or table == 'school_calendar_cache':
                connection.execute(statement)
    for table in reversed(ORDER):
        if table in selected and table not in {'school_settings', *OPTIONAL_SCHEMAS}:
            connection.execute(f'DELETE FROM "{table}"' + _where(table, kind))
    settings = dict(zip(_columns('school_settings', kind), data['school_settings'][0]))
    if any(type(value) is not str for key, value in settings.items() if key != 'id'):
        raise DatabaseError('학교 설정을 확인할 수 없습니다. 다른 파일을 선택해 주세요.')
    settings.pop('id')
    connection.execute('UPDATE school_settings SET ' + ','.join(f'{c}=?' for c in settings) + ' WHERE id=1',
                       tuple(settings.values()))
    calendar_ids = {}
    for table in ORDER:
        if table not in selected or table == 'school_settings' or data[table] is None:
            continue
        for row in data[table]:
            values = dict(zip(_columns(table, kind), row))
            if table == 'calendars':
                calendar_ids[values['id']] = next_calendar
                values['id'] = next_calendar
                next_calendar += 1
            elif table == 'calendar_events':
                values['calendar_id'] = calendar_ids[values['calendar_id']]
                values['id'] = next_event
                next_event += 1
            _insert(connection, table, values)
    if kind == 'counseling_school':
        migrate_genograms(connection)
    if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise DatabaseError('복원 데이터의 연결 관계가 올바르지 않습니다.')


def create_partial_backup(database: Database, kind: PartialBackupKind) -> bytes:
    _check_kind(kind)
    try:
        with database.session_guard():
            HomeRepository(database)._ensure_storage()
            with database.session() as connection:
                data = _extract(connection, kind)
            _validate(data, kind)
            with TemporaryDirectory(prefix='maeumnarae-partial-') as directory:
                path = Path(directory) / 'partial.db'
                backup = database.backup_database(path)
                with backup.session(write=True) as connection:
                    connection.execute('CREATE TABLE partial_backup (format TEXT, version INTEGER, '
                                       'schema_version INTEGER, kind TEXT, created_at TEXT, payload TEXT)')
                    connection.execute('INSERT INTO partial_backup VALUES (?,2,?,?,?,?)',
                                       (FORMAT, SCHEMA_VERSION, kind, datetime.now().astimezone().isoformat(),
                                        json.dumps(data, default=_encode, ensure_ascii=False)))
                    if kind == 'counseling_school':
                        connection.execute('CREATE TABLE transcript_audio (transcript_id INTEGER, part INTEGER, content BLOB)')
                        with database.session() as source:
                            _copy_audio(source, connection)
                os.chmod(path, 0o600)
                if path.stat().st_size > MAX_BACKUP_BYTES:
                    raise DatabaseError('부분 백업 파일이 지원 크기 256MB를 초과합니다.')
                return path.read_bytes()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, database.driver.DatabaseError):
        raise DatabaseError('부분 백업을 만들지 못했습니다. 데이터와 저장 공간을 확인하세요.') from None


def restore_partial_backup(database: Database, content: bytes, password: str, kind: PartialBackupKind,
                           *, current_password=None, recovery=False) -> Path:
    from maeumnarae.services.data_management.backup_files import restore_bytes
    _check_kind(kind)
    return restore_bytes(database, content, password, kind, current_password=current_password, recovery=recovery)


def read_legacy_partial(source, kind):
    with source.session() as connection:
        connection.execute('PRAGMA query_only=ON')
        objects = [tuple(row) for row in connection.execute(
            "SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")]
        allowed = {('table', 'partial_backup'), ('table', 'transcript_audio')}
        if ('table', 'partial_backup') not in objects or set(objects) - allowed:
            raise DatabaseError('전용 부분 백업 파일을 선택해 주세요.')
        if [row[0] for row in connection.execute('PRAGMA integrity_check')] != ['ok']:
            raise DatabaseError('부분 백업 파일이 손상되었습니다.')
        rows = connection.execute('SELECT format,version,schema_version,kind,created_at,payload FROM partial_backup').fetchall()
        if len(rows) != 1 or tuple(rows[0][:4]) not in {
                (FORMAT, 1, 5, kind), *((FORMAT, 2, v, kind) for v in range(6, SCHEMA_VERSION + 1))}:
            raise DatabaseError('백업 종류 또는 버전이 맞지 않습니다.')
        has_audio = rows[0][1] == 2 and kind == 'counseling_school'
        if has_audio != (('table', 'transcript_audio') in objects):
            raise DatabaseError('녹음 백업 구조가 올바르지 않습니다.')
        data = json.loads(rows[0][5], object_pairs_hook=_unique_object)
        missing = _missing_case_tables(kind, rows[0][2])
        if not isinstance(data, dict) or missing.intersection(data):
            raise DatabaseError('부분 백업 테이블 목록이 올바르지 않습니다.')
        data.update({table: [] for table in missing})
        if kind == 'personal' and isinstance(data.get('school_settings'), list):
            for row in data['school_settings']:
                upgrade_personal_settings(row, rows[0][2])
        if 12 <= rows[0][2] < 18 and kind == 'counseling_school':
            for table in REPORT_CONTENT_TABLES:
                for row in data.get(table, []):
                    upgrade_report_row(table, row, rows[0][2])
        if rows[0][2] < 11 and kind == 'counseling_school':
            for enrollment in data['student_enrollments']:
                enrollment.append('[]')
        if rows[0][2] < 10 and kind == 'counseling_school':
            for student in data['students']:
                student.append(None)
        if rows[0][2] == 6 and kind == 'counseling_school':
            for transcript in data.get('transcripts', []):
                transcript.append(transcript[2])
        if rows[0][1] == 1 and kind == 'counseling_school':
            data.update(transcripts=[], transcript_audio=[])
        if rows[0][2] < 9 and kind == 'counseling_school':
            for transcript in data['transcripts']:
                transcript.extend([None, None, None])
    return data, {key: rows[0][key] for key in rows[0].keys() if key != 'payload'}, has_audio
