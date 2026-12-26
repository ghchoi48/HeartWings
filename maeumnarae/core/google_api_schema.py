"""운영 DB 전용 구조. 내보내기용 SCHEMA와 분리한다."""

SPLIT_SCHEMA = """CREATE TABLE google_api_splits (
    api_calendar_id INTEGER PRIMARY KEY REFERENCES google_api_calendars(id) ON DELETE CASCADE,
    parent_id TEXT NOT NULL, parent_etag TEXT NOT NULL, head_rule TEXT NOT NULL,
    tail_id TEXT NOT NULL, tail_digest TEXT NOT NULL, tail_etag TEXT,
    phase TEXT NOT NULL CHECK(phase IN ('creating','trimming','reverting'))
)"""

GOOGLE_API_TABLES = {
    'google_api_accounts': """CREATE TABLE google_api_accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subject TEXT NOT NULL UNIQUE CHECK(length(subject)>0),
        label TEXT NOT NULL, db_scope TEXT NOT NULL, client_id TEXT NOT NULL,
        granted_scopes TEXT NOT NULL,
        refresh_token BLOB CHECK(refresh_token IS NULL OR
            (typeof(refresh_token)='blob' AND length(refresh_token)>0)),
        auth_revision INTEGER NOT NULL DEFAULT 1,
        state TEXT NOT NULL CHECK(state IN ('connected','reconnect'))
    )""",
    'google_api_calendars': """CREATE TABLE google_api_calendars (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL REFERENCES google_api_accounts(id) ON DELETE CASCADE,
        remote_id TEXT NOT NULL CHECK(length(remote_id)>0 AND remote_id!='primary'),
        name TEXT NOT NULL, color TEXT NOT NULL, time_zone TEXT NOT NULL,
        access_role TEXT NOT NULL CHECK(access_role IN ('reader','writerWithoutPrivateAccess','writer','owner')),
        visible INTEGER NOT NULL DEFAULT 1 CHECK(visible IN (0,1)),
        sync_enabled INTEGER NOT NULL DEFAULT 1 CHECK(sync_enabled IN (0,1)),
        revision INTEGER NOT NULL DEFAULT 1,
        sync_token TEXT, query_version INTEGER NOT NULL DEFAULT 1 CHECK(query_version>0),
        last_success_at TEXT, error_code TEXT,
        UNIQUE(account_id, remote_id)
    )""",
    'google_api_events': """CREATE TABLE google_api_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        api_calendar_id INTEGER NOT NULL REFERENCES google_api_calendars(id) ON DELETE CASCADE,
        remote_event_id TEXT NOT NULL CHECK(length(remote_event_id)>0),
        etag TEXT, status TEXT NOT NULL CHECK(status IN ('confirmed','tentative','cancelled')),
        event_type TEXT NOT NULL, all_day INTEGER NOT NULL CHECK(all_day IN (0,1)),
        start_value TEXT, end_value TEXT, start_zone TEXT, end_zone TEXT,
        summary TEXT NOT NULL, location TEXT NOT NULL, description TEXT NOT NULL,
        recurrence_json TEXT, recurring_event_id TEXT, original_start TEXT,
        can_edit INTEGER NOT NULL CHECK(can_edit IN (0,1)),
        UNIQUE(api_calendar_id, remote_event_id),
        CHECK((recurring_event_id IS NULL)=(original_start IS NULL)),
        CHECK((status='cancelled' AND recurring_event_id IS NOT NULL AND start_value IS NULL AND end_value IS NULL)
           OR (status!='cancelled' AND start_value IS NOT NULL AND end_value IS NOT NULL AND start_value<end_value))
    )""",
    'google_api_splits': SPLIT_SCHEMA,
}

_INDEXES = {
    'google_api_events_time': 'CREATE INDEX google_api_events_time ON google_api_events'
                              '(api_calendar_id, all_day, start_value, end_value)',
    'google_api_events_series': 'CREATE INDEX google_api_events_series ON google_api_events'
                                '(api_calendar_id, recurring_event_id, original_start)',
}
GOOGLE_API_SCHEMA = (*GOOGLE_API_TABLES.values(), *_INDEXES.values())


def valid_google_api_schema(connection, version=14):
    # 같은 버전의 불완전한 표, 제약·색인 누락도 쓰기 전에 거부한다.
    expected = {**GOOGLE_API_TABLES, **_INDEXES}
    if version == 13:
        del expected['google_api_splits']
    rows = connection.execute("SELECT name,sql FROM sqlite_master WHERE tbl_name IN (?,?,?,?) AND sql IS NOT NULL",
                              tuple(GOOGLE_API_TABLES))
    return {name: ' '.join(sql.split()) for name, sql in rows} == {
        name: ' '.join(sql.split()) for name, sql in expected.items()}
