"""v19 사례 자료. 신규 DB와 기존 DB 업그레이드가 같은 DDL을 사용한다."""

_CASE = 'case_id INTEGER NOT NULL REFERENCES counseling_cases(id) ON DELETE CASCADE'
_KIND = "kind TEXT NOT NULL CHECK(kind IN ('intake','formulation','closing'))"
_FORMAT = "format TEXT NOT NULL CHECK(format IN ('legacy_html','structured'))"
_REVISION = 'revision INTEGER NOT NULL CHECK(revision >= 1)'
_STAMP = f'{_REVISION}, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, author TEXT NOT NULL'
_JOURNAL = 'counseling_id INTEGER REFERENCES counseling(id) ON DELETE SET NULL'

# 현재 자유서식 본문은 counseling_cases에만 있다. 과거본과 임시본만 별도 HTML을 가진다.
_REPORT_FIELDS = f"""{_KIND}, {_FORMAT},
    status TEXT CHECK(status IN ('not_started','in_progress','completed')),
    template_id TEXT, template_version INTEGER, schema_version INTEGER, data_json TEXT"""
_REPORT = f'{_CASE}, {_REPORT_FIELDS}'
_CONTENT_CHECK = """CHECK(
    (format='legacy_html' AND template_id IS NULL AND template_version IS NULL
     AND schema_version IS NULL AND data_json IS NULL) OR
    (format='structured' AND template_id IS NOT NULL AND length(template_id)>0
     AND template_version IS NOT NULL AND template_version>=1 AND schema_version IS 1
     AND data_json IS NOT NULL AND json_valid(data_json) AND json_type(data_json)='object'))"""
_SNAPSHOT_FIELDS = f"""{_REPORT_FIELDS}, html TEXT, {_STAMP},
    CHECK((format='legacy_html')=(html IS NOT NULL)), {_CONTENT_CHECK}"""
_DRAFT_KEY = """session_id TEXT NOT NULL CHECK(length(session_id)>0),
        base_revision INTEGER NOT NULL CHECK(base_revision>=0)"""

# v12·13의 열 순서를 유지하고 부분 백업에도 같은 기본값을 붙인다.
GOAL_ADDITIONS = {
    'case_goals': {
        'desired_change': '', 'agreed_goal': '', 'indicator': '', 'intervention': '',
        'set_on': None, 'review_on': None, 'evaluation': 'legacy', 'evidence': '',
        'scale_min': None, 'scale_max': None, 'direction': None,
    },
    'case_goal_reviews': {'evaluator': 'unknown', 'change': '', 'intervention': '', 'next_plan': ''},
}


def _added_columns(table):
    for name, default in GOAL_ADDITIONS[table].items():
        kind = 'INTEGER' if name in ('scale_min', 'scale_max') else 'TEXT'
        suffix = '' if default is None else f" NOT NULL DEFAULT '{default}'"
        yield f'{name} {kind}{suffix}'


CASE_TABLES = {
    'case_diagrams': f"""
        {_CASE}, kind TEXT NOT NULL CHECK(kind IN ('genogram','ecomap')),
        data_json TEXT NOT NULL CHECK(json_valid(data_json) AND json_type(data_json)='object'),
        {_STAMP}, PRIMARY KEY(case_id,kind)""",
    'case_states': f"""
        case_id INTEGER PRIMARY KEY REFERENCES counseling_cases(id) ON DELETE CASCADE,
        status TEXT CHECK(status IN ('intake','active','paused','closed','follow_up')),
        status_changed_on TEXT, started_on TEXT, closed_on TEXT, {_STAMP},
        CHECK((status IS NULL)=(status_changed_on IS NULL)), CHECK(started_on<=closed_on)""",
    'case_reports': f"""
        {_REPORT}, {_STAMP}, PRIMARY KEY(case_id,kind,format), {_CONTENT_CHECK}""",
    'case_report_versions': f"""
        {_CASE}, {_SNAPSHOT_FIELDS}, PRIMARY KEY(case_id,kind,format,revision)""",
    'case_report_drafts': f"""
        {_DRAFT_KEY}, {_CASE}, {_SNAPSHOT_FIELDS},
        PRIMARY KEY(case_id,kind,format,session_id)""",
    'case_templates': f"""
        template_id TEXT PRIMARY KEY NOT NULL CHECK(length(template_id)>0), {_KIND},
        name TEXT NOT NULL CHECK(length(trim(name))>0),
        template_version INTEGER NOT NULL CHECK(template_version>=1),
        schema_version INTEGER NOT NULL CHECK(schema_version=1),
        definition_json TEXT NOT NULL CHECK(json_valid(definition_json) AND json_type(definition_json)='array'),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, author TEXT NOT NULL""",
    'case_goals': f"""
        id INTEGER PRIMARY KEY AUTOINCREMENT, {_CASE}, position INTEGER NOT NULL CHECK(position>=0),
        goal TEXT NOT NULL CHECK(length(trim(goal))>0), method TEXT NOT NULL,
        baseline TEXT NOT NULL, target TEXT NOT NULL, scale TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('planned','active','achieved','paused','revised','ended')),
        {_STAMP}, {','.join(_added_columns('case_goals'))}, UNIQUE(case_id,id)""",
    'case_goal_reviews': f"""
        id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER NOT NULL, goal_id INTEGER NOT NULL,
        {_JOURNAL}, reviewed_on TEXT NOT NULL, score INTEGER, notes TEXT NOT NULL,
        criteria_json TEXT NOT NULL CHECK(json_valid(criteria_json) AND json_type(criteria_json)='object'),
        {_STAMP}, {','.join(_added_columns('case_goal_reviews'))}, FOREIGN KEY(case_id,goal_id) REFERENCES case_goals(case_id,id) ON DELETE CASCADE""",
    'case_followups': f"""
        id INTEGER PRIMARY KEY AUTOINCREMENT, {_CASE}, planned_on TEXT, plan TEXT NOT NULL,
        {_JOURNAL} UNIQUE, {_STAMP}, CHECK(length(trim(plan))>0 OR planned_on IS NOT NULL)""",
    'case_consultations': f"""
        {_CASE}, consultation_id INTEGER NOT NULL REFERENCES consultations(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL, author TEXT NOT NULL, PRIMARY KEY(case_id,consultation_id)""",
    'case_evidence': f"""
        id INTEGER PRIMARY KEY AUTOINCREMENT, {_CASE},
        kind TEXT, format TEXT, counseling_id INTEGER REFERENCES counseling(id) ON DELETE CASCADE,
        test_id INTEGER REFERENCES psychological_tests(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL, author TEXT NOT NULL,
        CHECK((kind IS NULL)=(format IS NULL)), CHECK((counseling_id IS NULL)!=(test_id IS NULL)),
        FOREIGN KEY(case_id,kind,format) REFERENCES case_reports(case_id,kind,format) ON DELETE CASCADE""",
}


def owner_guard(table):
    return f"""CREATE TRIGGER {table}_owner BEFORE UPDATE OF case_id ON {table}
                WHEN OLD.case_id IS NOT NEW.case_id
                BEGIN SELECT RAISE(ABORT, 'Case cannot change'); END"""


def migrate_case_states(connection):
    """v12의 상태 CHECK만 확장한다. 기존 행과 수정 번호를 그대로 유지한다."""
    connection.execute('ALTER TABLE case_states RENAME TO case_states_v12')
    connection.execute(f"CREATE TABLE case_states ({CASE_TABLES['case_states']})")
    connection.execute('INSERT INTO case_states SELECT * FROM case_states_v12')
    connection.execute('DROP TABLE case_states_v12')
    connection.execute(owner_guard('case_states'))


def _guards():
    # 복원과 직접 SQL도 동일한 소유 관계를 지켜야 한다.
    for table in CASE_TABLES:
        if table not in ('case_templates', 'case_consultations', 'case_diagrams'):
            yield owner_guard(table)
    for event in ('INSERT', 'UPDATE'):
        for table in ('case_goal_reviews', 'case_followups', 'case_evidence'):
            yield f"""CREATE TRIGGER {table}_journal_{event.lower()} BEFORE {event} ON {table}
                WHEN NEW.counseling_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM counseling j JOIN counseling_cases c ON c.id=j.case_id
                    WHERE j.id=NEW.counseling_id AND c.id=NEW.case_id AND j.student_id=c.student_id)
                BEGIN SELECT RAISE(ABORT, 'Invalid case journal'); END"""
        yield f"""CREATE TRIGGER case_evidence_test_{event.lower()} BEFORE {event} ON case_evidence
            WHEN NEW.test_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM psychological_tests t JOIN counseling_cases c ON c.student_id=t.student_id
                WHERE t.id=NEW.test_id AND c.id=NEW.case_id)
            BEGIN SELECT RAISE(ABORT, 'Invalid case test'); END"""


_PROTECT_REVIEWS = """CREATE TRIGGER case_goal_keep_reviews BEFORE DELETE ON case_goals
    WHEN EXISTS(SELECT 1 FROM counseling_cases WHERE id=OLD.case_id)
        AND EXISTS(SELECT 1 FROM case_goal_reviews WHERE case_id=OLD.case_id AND goal_id=OLD.id)
    BEGIN SELECT RAISE(ABORT, 'Goal has reviews'); END"""


CONSULTATION_SCHEMA = (
    f"CREATE TABLE case_consultations ({CASE_TABLES['case_consultations']})",
    'CREATE INDEX case_consultations_source ON case_consultations(consultation_id)',
    owner_guard('case_consultations'),
)

# 열 순서는 v12~15 부분 백업에 덧붙이는 기본값 순서와 같다.
FOLLOWUP_DEFAULTS = dict(request_key=None, method='', reminder=0, postponed=0, notes='', result='')
FOLLOWUP_SCHEMA = (
    'ALTER TABLE case_followups ADD COLUMN request_key TEXT',
    "ALTER TABLE case_followups ADD COLUMN method TEXT NOT NULL DEFAULT ''",
    'ALTER TABLE case_followups ADD COLUMN reminder INTEGER NOT NULL DEFAULT 0 CHECK(reminder IN (0,1))',
    'ALTER TABLE case_followups ADD COLUMN postponed INTEGER NOT NULL DEFAULT 0 CHECK(postponed IN (0,1))',
    "ALTER TABLE case_followups ADD COLUMN notes TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE case_followups ADD COLUMN result TEXT NOT NULL DEFAULT ''",
    'CREATE UNIQUE INDEX case_followups_request ON case_followups(case_id,request_key)',
    # 캘린더 이동과 일지 편집도 참고자료의 날짜와 방법에 반영한다.
    """CREATE TRIGGER case_followups_timing AFTER UPDATE OF starts_at,counseling_method,status ON counseling
        WHEN OLD.starts_at<>NEW.starts_at OR OLD.counseling_method<>NEW.counseling_method OR OLD.status<>NEW.status
        BEGIN UPDATE case_followups SET planned_on=date(substr(NEW.starts_at,1,19),'+9 hours'),method=NEW.counseling_method,
            postponed=CASE WHEN NEW.status='scheduled' THEN postponed ELSE 0 END
            WHERE counseling_id=NEW.id; END""",
)


# v16까지의 열 순서를 유지한다. 첫 등록 전에는 사례를 만들지 않고 학생에게만 연결한다.
REPORT_ADDITIONS = {
    'case_reports': dict(change_reason='', counseling_id=None),
    'case_report_versions': dict(change_reason='', counseling_id=None),
    'case_report_drafts': dict(student_id=None, case_title=None),
}
_REPORT_TABLES = ('case_reports', 'case_report_versions')
REPORT_SCHEMA = (
    *(sql for table in _REPORT_TABLES for sql in (
        f"ALTER TABLE {table} ADD COLUMN change_reason TEXT NOT NULL DEFAULT '' CHECK(length(change_reason)<=500)",
        f'ALTER TABLE {table} ADD COLUMN {_JOURNAL}',
        f'CREATE INDEX {table}_journal ON {table}(counseling_id) WHERE counseling_id IS NOT NULL',
    )),
    *(f"""CREATE TRIGGER {table}_journal_{event.lower()} BEFORE {event} ON {table}
        WHEN NEW.counseling_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM counseling WHERE id=NEW.counseling_id AND case_id=NEW.case_id)
        BEGIN SELECT RAISE(ABORT, 'Invalid case journal'); END"""
      for table in _REPORT_TABLES for event in ('INSERT', 'UPDATE')),
    """CREATE TRIGGER report_linked_journal BEFORE UPDATE OF case_id,student_id ON counseling
        WHEN (OLD.case_id IS NOT NEW.case_id OR OLD.student_id IS NOT NEW.student_id) AND (
            EXISTS(SELECT 1 FROM case_reports WHERE counseling_id=OLD.id) OR
            EXISTS(SELECT 1 FROM case_report_versions WHERE counseling_id=OLD.id))
        BEGIN SELECT RAISE(ABORT, 'Linked journal cannot change case'); END""",
    'ALTER TABLE case_report_drafts RENAME TO drafts_v16',
    f"""CREATE TABLE case_report_drafts (
        student_id INTEGER REFERENCES students(id) ON DELETE CASCADE,
        case_title TEXT CHECK(length(case_title)<=200), {_DRAFT_KEY},
        case_id INTEGER REFERENCES counseling_cases(id) ON DELETE CASCADE, {_SNAPSHOT_FIELDS},
        CHECK((case_id IS NULL) != (student_id IS NULL)),
        UNIQUE(case_id,kind,format,session_id), UNIQUE(student_id,kind,format,session_id))""",
    'INSERT INTO case_report_drafts SELECT NULL,NULL,d.* FROM drafts_v16 d',
    'DROP TABLE drafts_v16',
    """CREATE TRIGGER report_draft_owner BEFORE UPDATE OF case_id,student_id ON case_report_drafts
        WHEN OLD.case_id IS NOT NEW.case_id OR OLD.student_id IS NOT NEW.student_id
        BEGIN SELECT RAISE(ABORT, 'Draft owner cannot change'); END""",
)

TEMPLATE_DEFAULTS = dict(description='', is_default=0)
TEMPLATE_SCHEMA = (
    "ALTER TABLE case_templates ADD COLUMN description TEXT NOT NULL DEFAULT '' CHECK(length(description)<=1000)",
    "ALTER TABLE case_templates ADD COLUMN is_default INTEGER NOT NULL DEFAULT 0 CHECK(is_default IN (0,1))",
    'CREATE UNIQUE INDEX case_template_default ON case_templates(kind) WHERE is_default=1',
)

DIAGRAM_SCHEMA = (
    f"CREATE TABLE case_diagrams ({CASE_TABLES['case_diagrams']})",
    owner_guard('case_diagrams'),
)

CASE_SCHEMA = (
    *(f'CREATE TABLE {table} ({columns})' for table, columns in CASE_TABLES.items() if table not in ('case_consultations', 'case_diagrams')),
    *CONSULTATION_SCHEMA,
    *FOLLOWUP_SCHEMA,
    'CREATE INDEX case_goals_position ON case_goals(case_id,position)',
    'CREATE INDEX case_reviews_date ON case_goal_reviews(case_id,goal_id,reviewed_on,id)',
    'CREATE INDEX case_reviews_journal ON case_goal_reviews(counseling_id)',
    'CREATE INDEX case_followups_date ON case_followups(case_id,planned_on)',
    'CREATE INDEX case_evidence_report ON case_evidence(case_id,kind,format)',
    'CREATE INDEX case_evidence_journal ON case_evidence(counseling_id)',
    'CREATE INDEX case_evidence_test ON case_evidence(test_id)',
    *_guards(),
    *REPORT_SCHEMA,
    *TEMPLATE_SCHEMA,
    *DIAGRAM_SCHEMA,
    _PROTECT_REVIEWS,
    """CREATE TRIGGER case_linked_journal BEFORE UPDATE OF case_id,student_id ON counseling
        WHEN (OLD.case_id IS NOT NEW.case_id OR OLD.student_id IS NOT NEW.student_id) AND (
            EXISTS(SELECT 1 FROM case_goal_reviews WHERE counseling_id=OLD.id) OR
            EXISTS(SELECT 1 FROM case_followups WHERE counseling_id=OLD.id) OR
            EXISTS(SELECT 1 FROM case_evidence WHERE counseling_id=OLD.id))
        BEGIN SELECT RAISE(ABORT, 'Linked journal cannot change case'); END""",
    """CREATE TRIGGER case_linked_test BEFORE UPDATE OF student_id ON psychological_tests
        WHEN OLD.student_id IS NOT NEW.student_id AND EXISTS(SELECT 1 FROM case_evidence WHERE test_id=OLD.id)
        BEGIN SELECT RAISE(ABORT, 'Linked test cannot change student'); END""",
)


def migrate_goals(connection):
    """v12·13 목표의 상태 제약을 넓히고 기존 평가 사본과 외래 키를 보존한다."""
    sequence = connection.execute("SELECT seq FROM sqlite_sequence WHERE name='case_goals'").fetchone()
    columns = 'id,case_id,position,goal,method,baseline,target,scale,status,revision,created_at,updated_at,author'
    connection.execute(f"CREATE TABLE goals_v14 ({CASE_TABLES['case_goals']})")
    connection.execute(f'INSERT INTO goals_v14 ({columns}) SELECT {columns} FROM case_goals')
    connection.execute('DROP TABLE case_goals')
    connection.execute('ALTER TABLE goals_v14 RENAME TO case_goals')
    if sequence:
        connection.execute("UPDATE sqlite_sequence SET seq=max(seq,?) WHERE name='case_goals'", (sequence[0],))
    connection.execute(owner_guard('case_goals'))
    connection.execute(_PROTECT_REVIEWS)
    connection.execute('CREATE INDEX case_goals_position ON case_goals(case_id,position)')
    for column in _added_columns('case_goal_reviews'):
        connection.execute(f'ALTER TABLE case_goal_reviews ADD COLUMN {column}')
