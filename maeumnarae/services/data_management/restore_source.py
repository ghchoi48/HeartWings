"""Classify a private, encrypted copy. Never migrate or execute DDL from an upload."""

from contextlib import contextmanager

from maeumnarae.core.live_database import _integrity
from maeumnarae.core.database import BACKUP_SCHEMA_VERSIONS, Database, DatabaseError, SCHEMA_VERSION, SCHEMA
from maeumnarae.core.upload_limits import MAX_BACKUP_BYTES, LEGACY_PARTIAL_BYTES
from maeumnarae.services.data_management import backup_container as container, partial_backup as partial


def _identify(con, context, size):
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='view' OR "
                   "(type='table' AND sql NOT LIKE 'CREATE TABLE %') LIMIT 1").fetchone():
        raise DatabaseError(container.INVALID)
    if ('hw_backup_metadata' in tables) != bool(context) or 'hw_key_binding' in tables:
        raise DatabaseError(container.INVALID)
    version = con.execute('PRAGMA user_version').fetchone()[0]
    if 'partial_backup' in tables:
        rows = con.execute('SELECT format,version,schema_version,kind FROM partial_backup').fetchmany(2)
        if version or len(rows) != 1:
            raise DatabaseError(container.INVALID)
        fmt, payload, schema, kind = rows[0]
        if (fmt != partial.FORMAT or kind not in partial.KINDS or
                type(payload) is not int or type(schema) is not int or
                (payload, schema) not in {(1, 5), *((3, i) for i in BACKUP_SCHEMA_VERSIONS),
                                          *((2, i) for i in range(6, SCHEMA_VERSION + 1))} or
                (payload < 3 and size > LEGACY_PARTIAL_BYTES)):
            raise DatabaseError(container.INVALID)
    else:
        if not 1 <= version <= SCHEMA_VERSION or not {'school_settings', 'students', 'counseling'} <= tables:
            raise DatabaseError(container.INVALID)
        kind, schema, payload = 'full', version, 1
    if context and (kind, schema, payload) != tuple(context[k] for k in ('kind', 'schema_version', 'payload_version')):
        raise DatabaseError(container.INVALID)
    return dict(kind=kind, schema_version=schema, payload_version=payload,
                created_at=context['created_at'] if context else '확인 불가',
                app_version=context['app_version'] if context else '확인 불가')


@contextmanager
def open_source(uploaded, credential, operation, *, recovery=False):
    with uploaded.open('rb') as stream:
        signature = stream.read(4)
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 22))
        trailer = stream.read(4)
    if not 0 < size <= container.MAX_CONTAINER_BYTES:
        raise DatabaseError(container.INVALID)
    context = None
    if signature == b'PK\x03\x04' or trailer == b'PK\x05\x06':
        context, source = container.inspect(uploaded, uploaded.parent / 'payload.db',
                                            credential, operation, recovery=recovery)
    else:
        if recovery:
            raise DatabaseError('이 파일은 백업 당시 비밀번호로 열어 주세요.')
        if size > MAX_BACKUP_BYTES or size % 512:
            raise DatabaseError(container.INVALID)
        source = Database.open_backup(credential, uploaded)
    try:
        with source.session() as con:
            con.set_progress_handler(lambda: int(operation.event.is_set()), 10000)
            info = _identify(con, context, size)
            _validate_schema(con, info, bool(context))
            if not context:
                _integrity(con)
            # inspect has already authenticated and compared this exact row.
            metadata = con.execute('SELECT metadata FROM hw_backup_metadata').fetchone()[0] if context else None
        yield source, info, metadata
    finally:
        source.lock()
        if context:
            source.path.unlink(missing_ok=True)


def full_columns(version):
    columns = dict(partial.COLUMNS)
    for table in partial._missing_case_tables('full', version):
        del columns[table]
    if 12 <= version < 18:
        columns['case_templates'] = tuple(c for c in columns['case_templates'] if c not in partial.TEMPLATE_DEFAULTS)
    if 12 <= version < 17:
        for table, additions in partial.REPORT_ADDITIONS.items():
            columns[table] = tuple(c for c in columns[table] if c not in additions)
    if 12 <= version < 16:
        columns['case_followups'] = tuple(c for c in columns['case_followups'] if c not in partial.FOLLOWUP_DEFAULTS)
    if 12 <= version < 14:
        for table, additions in partial.GOAL_ADDITIONS.items():
            columns[table] = tuple(c for c in columns[table] if c not in additions)
    if version < 6:
        del columns['transcripts'], columns['transcript_audio']
    elif version < 9:
        columns['transcripts'] = columns['transcripts'][:6 if version == 6 else 7]
    if version < 11:
        columns['student_enrollments'] = tuple(c for c in columns['student_enrollments'] if c != 'external_referrals')
    if version < 10:
        columns['students'] = tuple(c for c in columns['students'] if c != 'risk_group')
    if version <= 2:
        columns['students'] = tuple(c for c in columns['students'] if c != 'status')
    if version == 1:
        del columns['google_calendar_subscriptions'], columns['home_widget_state']
        columns['group_counseling_logs'] = tuple(c for c in columns['group_counseling_logs'] if c != 'attendance')
    return columns


def _validate_schema(con, info, modern):
    kind, version = info['kind'], info['payload_version']
    if kind == 'full':
        columns = full_columns(info['schema_version'])
        optional = set(partial.OPTIONAL_SCHEMAS) | {'app_db_version'}
        columns['app_db_version'] = ('id', 'version')
    else:
        optional = set()
        columns = {'partial_backup': ('format', 'version', 'schema_version', 'kind', 'created_at', 'payload')}
        if version == 3:
            columns['partial_rows'] = ('table_name', 'position', 'payload')
        if version >= 2 and kind == 'counseling_school':
            columns['transcript_audio'] = partial.COLUMNS['transcript_audio']
    if modern:
        columns['hw_backup_metadata'] = ('id', 'metadata')
    tables = set()
    for typ, name, ddl in con.execute('SELECT type,name,sql FROM sqlite_master'):
        if typ == 'index' and ddl is None and name.startswith('sqlite_autoindex_'):
            continue
        if kind == 'full':
            if typ == 'table' and name == 'sqlite_sequence':
                continue
            if typ in ('trigger', 'index') and ddl in SCHEMA:
                continue
        if typ != 'table' or name not in columns or not ddl.startswith('CREATE TABLE '):
            raise DatabaseError(container.INVALID)
        fields = list(con.execute(f'PRAGMA table_xinfo("{name}")'))
        if (any(row[6] for row in fields) or {row[1] for row in fields} != set(columns[name])):
            raise DatabaseError(container.INVALID)
        tables.add(name)
    if set(columns) - tables - optional:
        raise DatabaseError(container.INVALID)
    if kind != 'full' and version == 3 and con.execute(
            'SELECT 1 FROM partial_backup WHERE length(CAST(payload AS BLOB))>65536').fetchone():
        raise DatabaseError(container.INVALID)
    if 'transcript_audio' in tables and kind != 'full':
        if con.execute("SELECT 1 FROM transcript_audio WHERE typeof(content)!='blob' OR typeof(part)!='integer' "
                       "OR typeof(transcript_id)!='integer' OR length(content)>? LIMIT 1",
                       (32 * 1024 * 1024,)).fetchone():
            raise DatabaseError(container.INVALID)
