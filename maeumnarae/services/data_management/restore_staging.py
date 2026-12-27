"""Build a normalized database with application DDL and bound values only."""

import os
from contextlib import closing

from maeumnarae.core import key_manager as km, live_database as live
from maeumnarae.core.case_schema import migrate_genograms
from maeumnarae.core.database import (Database, DatabaseError, SCHEMA, SCHEMA_VERSION,
                                      GOOGLE_CALENDAR_SCHEMA, SCHOOL_CALENDAR_SCHEMA)
from maeumnarae.core.google_api_schema import GOOGLE_API_SCHEMA, GOOGLE_API_TABLES
from maeumnarae.core.program_info import PROGRAM_VERSION
from maeumnarae.core.search_index import build_index, drop_index, index_exists
from maeumnarae.services.data_management.independent_backup import APP_VERSION_SQL
from maeumnarae.services.data_management.restore_source import full_columns
from maeumnarae.services.data_management import partial_backup as partial
from maeumnarae.services.data_management.partial_backup_files import read_rows, stream_data


def stage_partial(source, candidate, info, metadata, operation):
    kind = info['kind']
    candidate.initialize()
    with candidate.session(write=True) as target, source.session() as incoming:
        for con in (target, incoming):
            con.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
        if info['payload_version'] == 3:
            data, _ = read_rows(incoming, kind, operation, authenticated_metadata=metadata)
            audio = kind == 'counseling_school'
        else:
            data, _, audio = partial.read_legacy_partial(source, kind)
            partial._validate(data, kind)
            if data.get('transcript_audio'):
                raise DatabaseError('녹음 자료를 확인할 수 없습니다. 다른 백업 파일을 선택해 주세요.')
        partial._apply(target, data, kind)
        if audio:
            partial._copy_audio(incoming, target)
        if target.execute('PRAGMA foreign_key_check').fetchone():
            raise DatabaseError('연결된 자료가 누락되었습니다. 다른 백업 파일을 선택해 주세요.')


def stage_full(source, candidate, info, operation):
    """Only application DDL and explicit column names enter the new database."""
    version = info['schema_version']
    columns = full_columns(version)
    with source.session() as incoming, candidate.session(write=True) as target:
        for con in (incoming, target):
            con.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
        tables = {r[0] for r in incoming.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for sql in (*SCHEMA, GOOGLE_CALENDAR_SCHEMA, SCHOOL_CALENDAR_SCHEMA):
            target.execute(sql)
        for name, sql in partial.OPTIONAL_SCHEMAS.items():
            if name in tables:
                target.execute(sql)
        target.execute('PRAGMA defer_foreign_keys=ON')
        for table in partial.ORDER:
            if table not in tables:
                continue
            fields = tuple(c for c in columns[table] if c in partial.COLUMNS[table])
            names = ','.join(f'"{c}"' for c in fields)
            for row in incoming.execute(f'SELECT {names} FROM "{table}" NOT INDEXED ORDER BY rowid'):
                operation.check()
                values = dict(zip(fields, row))
                if table == 'transcripts' and version == 6:
                    values['title'] = values['filename']
                if version <= 4 and table in ('students', 'student_enrollments'):
                    if values.get('status') == '유예':
                        values['status'] = '재학'
                        if not values['classroom'].strip():
                            values['classroom'] = '미배정'
                    if values.get('status') in ('졸업', '조기졸업', '자퇴', '전학'):
                        values['grade'] = None
                partial._insert(target, table, values)
        migrate_genograms(target)
        if not target.execute('SELECT 1 FROM school_settings WHERE id=1').fetchone():
            raise DatabaseError('학교 정보가 없습니다. 다른 백업 파일을 선택해 주세요.')
        if 'sqlite_sequence' in tables:
            allowed = {r[0] for r in target.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND sql LIKE '%AUTOINCREMENT%'")}
            seen = set()
            for name, seq in incoming.execute('SELECT name,seq FROM sqlite_sequence'):
                if name not in allowed or name in seen or type(seq) is not int or seq < 0:
                    raise DatabaseError('백업의 데이터 번호를 확인할 수 없습니다. 다른 파일을 선택해 주세요.')
                seen.add(name)
                target.execute('DELETE FROM sqlite_sequence WHERE name=?', (name,))
                target.execute('INSERT INTO sqlite_sequence VALUES(?,?)', (name, seq))
        # 입력의 표·sequence 허용 검사가 끝난 뒤에만 빈 운영 표를 추가한다.
        for statement in GOOGLE_API_SCHEMA:
            target.execute(statement)
        target.execute(APP_VERSION_SQL)
        target.execute('INSERT INTO app_db_version VALUES(1,?)', (PROGRAM_VERSION,))
        target.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        if target.execute('PRAGMA foreign_key_check').fetchone():
            raise DatabaseError('연결된 자료가 누락되었습니다. 다른 백업 파일을 선택해 주세요.')


def _copy_database(source, replacement):
    with closing(replacement._connect()) as target:
        source.backup(target, pages=256)
        live._same_contents(source, target)


def _merge_partial(prepared, replacement):
    with prepared.candidate.session() as source, replacement.session(write=True) as target:
        partial._check_schema(target)
        target.execute('PRAGMA secure_delete=ON')
        target.execute('DELETE FROM google_api_accounts')
        target.executemany('DELETE FROM sqlite_sequence WHERE name=?', [(name,) for name in GOOGLE_API_TABLES])
        # 상담 영역 전체 교체 중 매 평가마다 같은 사례를 다시 색인하지 않는다.
        rebuild = prepared.kind == 'counseling_school' and index_exists(target)
        if rebuild:
            drop_index(target)
        partial._apply(target, stream_data(source, prepared.kind), prepared.kind)
        if prepared.kind == 'counseling_school':
            partial._copy_audio(source, target)
        if rebuild:
            build_index(target)


def publish(database, prepared, new_password):
    if prepared.target_missing:
        km.validate_new_password(new_password)
        live.open_live_database(new_password, database.path, create=True, _restore_seed=prepared.candidate).lock()
        return
    path = prepared.workspace.path / 'replacement.db'
    replacement = (Database._from_dek(database._dek, path, create=True) if database.uses_keyslots
                   else database.backup_database(path))
    try:
        if prepared.kind == 'full':
            with closing(prepared.candidate._connect()) as source:
                _copy_database(source, replacement)
            if database.uses_keyslots:
                with replacement.session(write=True) as con:
                    con.execute(live._BIND_SQL)
                    con.execute('INSERT INTO hw_key_binding VALUES(1,?,?,?,?,?)', database._binding)
                replacement._binding = database._binding
        with live._exclusive(database) as current:
            live._integrity(current)
            if prepared.kind != 'full':
                _copy_database(current, replacement)
                replacement._binding = database._binding
                _merge_partial(prepared, replacement)
            # SQLCipher는 디스크 페이지를 검사한다. 교체 사본의 쓰기 커밋 후 새 연결로 검증한다.
            with replacement.session() as con:
                live._integrity(con)
            os.chmod(path, 0o600)
            live._sync(path)
        # Windows에서는 이동 전에 원본과 사본의 연결을 모두 닫는다.
        live._move(path, database.path, replace=True)
    finally:
        replacement.lock()
