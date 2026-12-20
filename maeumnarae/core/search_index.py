"""암호화 DB 안에서 원본 레코드와 같은 트랜잭션으로 유지하는 검색 인덱스."""

from dataclasses import dataclass
from html import unescape
import re
from unicodedata import normalize

import nh3

from maeumnarae.core.case_models import REPORT_BODY, decode_json, report_search_text


SCOPES = {
    'students': '학생', 'individual': '개인 상담', 'groups': '집단 상담',
    'tests': '심리검사', 'special': '특별교육', 'teachers': '교사', 'consultation': '자문',
    'education': '교육/행사', 'calendar': '캘린더 일정', 'transcripts': '녹음 축어록',
}


@dataclass(frozen=True)
class Source:
    scope: str
    label: str
    title: str
    body: str
    detail: str = "''"
    parent: str = ''
    foreign_key: str = ''


# SQL expressions are application-owned. Only visible text enters the index.
DAY = "date(r.starts_at, '+9 hours')"
JOURNAL_BODY = 'search_rich_text(r.content_markdown, r.content_format), r.follow_up'
JOURNAL_DETAIL = f'{DAY}, r.category, r.counseling_area, r.counseling_method, r.counseling_target'
GROUP_MEMBERS = """(SELECT group_concat(s.name, ' ') FROM group_counseling_members m
                    JOIN students s ON s.id=m.student_id WHERE m.group_id=r.id)"""
SOURCES = {
    'students': Source('students', '학생', 'r.name', 'r.nickname, r.notes',
                       """r.school_year || '학년도', CASE WHEN r.grade IS NOT NULL THEN r.grade || '학년' END,
                          NULLIF(r.classroom, '') || '반', NULLIF(r.student_number, '') || '번', r.status"""),
    'counseling_cases': Source('individual', '상담 사례', 'r.title',
                               """search_rich_text(r.report_html, 'html'), search_rich_text(r.intake_html, 'html'),
                                  search_rich_text(r.closing_html, 'html'),
                                  (SELECT group_concat(search_report(data_json), ' ') FROM case_reports
                                   WHERE case_id=r.id AND format='structured' AND schema_version=1),
                                  (SELECT group_concat(search_text(goal,method,baseline,target,scale), ' ')
                                   FROM case_goals WHERE case_id=r.id),
                                  (SELECT group_concat(notes, ' ') FROM case_goal_reviews WHERE case_id=r.id)""",
                               parent='students', foreign_key='student_id'),
    'counseling': Source('individual', '개인 상담 일지', 'r.title', JOURNAL_BODY, JOURNAL_DETAIL, 'students', 'student_id'),
    'counseling_groups': Source('groups', '집단 상담', 'r.name', f'r.purpose, r.notes, r.participants, {GROUP_MEMBERS}',
                                'r.facilitator, r.period, r.counseling_area'),
    'group_counseling_logs': Source('groups', '집단 상담 일지', 'r.title',
                                    """search_rich_text(r.content_html, 'html'), r.follow_up,
                                       (SELECT group_concat(search_text(j.value ->> 'name', j.value ->> 'attitude'), ' ')
                                        FROM json_each(CASE WHEN json_valid(r.attendance) THEN r.attendance ELSE '[]' END) j
                                        WHERE j.type='object')""",
                                    DAY, 'counseling_groups', 'group_id'),
    'psychological_tests': Source('tests', '심리검사', 'r.title', 'search_rich_text(r.content, r.content_format)',
                                  'r.test_date, r.target', 'students', 'student_id'),
    'special_educations': Source('special', '특별교육', 'r.title', 'r.law, r.case_number',
                                 parent='students', foreign_key='student_id'),
    'special_education_logs': Source('special', '특별교육 일지', 'r.title', JOURNAL_BODY, JOURNAL_DETAIL, 'students', 'student_id'),
    'teachers': Source('teachers', '교사', 'r.name', 'r.responsibilities, r.extension'),
    'consultations': Source('consultation', '자문 일지', 'r.title',
                            "search_rich_text(r.content_html, 'html'), r.follow_up",
                            f'{DAY}, r.consultation_area', 'teachers', 'teacher_id'),
    'education_events': Source('education', '교육/행사', 'r.title', 'search_rich_text(r.content, r.content_format)',
                               'r.category, r.event_date, r.location, r.audience, r.facilitator'),
    'calendar_events': Source('calendar', '캘린더 일정', 'r.title', 'r.content, r.location', DAY, 'calendars', 'calendar_id'),
    'transcripts': Source('transcripts', '녹음 축어록', "coalesce(nullif(r.title, ''), r.filename)",
                          """(SELECT group_concat(json_extract(j.value, '$.text'), ' ')
                              FROM json_each(CASE WHEN json_valid(r.segments) THEN r.segments ELSE '[]' END) j
                              WHERE j.type='object')""", 'r.filename'),
}

# Full and partial backups carry the primary records. These derived tables
# can be reconstructed after restoring either an older or a current backup.
INDEX_TABLES = {'search_documents', 'search_fts', 'search_fts_data', 'search_fts_idx',
                'search_fts_docsize', 'search_fts_config'}
_BLOCKS = {'br', 'p', 'div', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'td', 'th', 'blockquote', 'pre'}
_BLOCK_TAG = re.compile(r'</?[a-z0-9]+>')


def search_text(*parts):
    return normalize('NFC', ' '.join(' '.join(str(p) for p in parts if p is not None).split()))


def _rich_text(value, content_format):
    if not value or content_format == 'text':
        return value
    if content_format == 'markdown':
        import markdown2
        value = markdown2.markdown(value, extras=['fenced-code-blocks', 'tables'])
    # Preserve paragraph boundaries and join adjacent inline formatting runs.
    cleaned = nh3.clean(value, tags=_BLOCKS, attributes={})
    return unescape(_BLOCK_TAG.sub(' ', cleaned))


def _report_text(encoded):
    try:
        data = REPORT_BODY.validate_python(decode_json(encoded))
        return report_search_text(data)
    except (ValueError, TypeError, RecursionError):
        return ''


def register_search_functions(connection):
    connection.create_function('search_report', 1, _report_text, deterministic=True)
    connection.create_function('search_text', -1, search_text, deterministic=True)
    connection.create_function('search_rich_text', 2, _rich_text, deterministic=True)


def index_exists(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='search_documents'").fetchone() is not None


def _upsert(table, source, condition):
    owner = f'r.{source.foreign_key}' if source.parent else 'NULL'
    parent_join = f'LEFT JOIN {source.parent} p ON p.id={owner}' if source.parent else ''
    detail = f'p.name, {source.detail}' if source.parent else source.detail
    return f"""INSERT INTO search_documents(source, record_id, owner_id, title, detail, body)
               SELECT '{table}', r.id, {owner}, search_text({source.title}),
                      search_text({detail}), search_text({source.body})
               FROM {table} r {parent_join} WHERE {condition}
               ON CONFLICT(source, record_id) DO UPDATE SET
                 owner_id=excluded.owner_id, title=excluded.title, detail=excluded.detail, body=excluded.body"""


def _source_triggers():
    parents = {}
    for table, source in SOURCES.items():
        remove = f"DELETE FROM search_documents WHERE source='{table}' AND record_id=OLD.id"
        upsert = _upsert(table, source, 'r.id=NEW.id')
        yield f'search_{table}_ai', f'AFTER INSERT ON {table} BEGIN {upsert}; END'
        # Ignore the separate author-snapshot UPDATE and unrelated field edits.
        fields = set(re.findall(r'\br\.(\w+)', ' '.join((source.title, source.body, source.detail))))
        fields.add('id')
        if source.parent:
            fields.add(source.foreign_key)
            parents.setdefault(source.parent, []).append(_upsert(table, source, f'r.{source.foreign_key}=NEW.id'))
        columns = ', '.join(sorted(fields))
        yield f'search_{table}_au', (f'AFTER UPDATE OF {columns} ON {table} BEGIN '
                                     f'{remove} AND OLD.id != NEW.id; {upsert}; END')
        yield f'search_{table}_ad', f'AFTER DELETE ON {table} BEGIN {remove}; END'
    # 소유 사례는 변경할 수 없다. 삭제 중 이미 사라진 부모는 다시 생성하지 않는다.
    for table, fields in (('case_reports', 'data_json'), ('case_goals', 'goal,method,baseline,target,scale'),
                          ('case_goal_reviews', 'notes')):
        for suffix, event, ref in (('ai', 'INSERT', 'NEW'), ('au', f'UPDATE OF {fields}', 'NEW'),
                                   ('ad', 'DELETE', 'OLD')):
            update = _upsert('counseling_cases', SOURCES['counseling_cases'], f'r.id={ref}.case_id')
            yield f'search_{table}_{suffix}', f'AFTER {event} ON {table} BEGIN {update}; END'
    group = SOURCES['counseling_groups']
    for suffix, event, condition in (
        ('ai', 'INSERT', 'r.id=NEW.group_id'),
        ('ad', 'DELETE', 'r.id=OLD.group_id'),
        ('au', 'UPDATE OF group_id, student_id', 'r.id IN (OLD.group_id, NEW.group_id)'),
    ):
        update = _upsert('counseling_groups', group, condition)
        yield f'search_group_members_{suffix}', f'AFTER {event} ON group_counseling_members BEGIN {update}; END'
    parents['students'].append(_upsert('counseling_groups', group,
        'r.id IN (SELECT group_id FROM group_counseling_members WHERE student_id=NEW.id)'))
    for parent, updates in parents.items():
        yield f'search_{parent}_rename', (f'AFTER UPDATE OF name ON {parent} WHEN OLD.name IS NOT NEW.name '
                                          f'BEGIN {"; ".join(updates)}; END')


def drop_index(connection):
    for name, _ in _source_triggers():
        connection.execute(f'DROP TRIGGER IF EXISTS {name}')
    connection.execute('DROP TABLE IF EXISTS search_documents')  # also drops its FTS maintenance triggers
    connection.execute('DROP TABLE IF EXISTS search_fts')


def build_index(connection):
    """Install the optional cache and backfill existing records in the caller's transaction."""
    connection.execute('''CREATE TABLE search_documents (
        id INTEGER PRIMARY KEY, source TEXT NOT NULL, record_id INTEGER NOT NULL, owner_id INTEGER,
        title TEXT NOT NULL, detail TEXT NOT NULL, body TEXT NOT NULL, UNIQUE(source, record_id))''')
    connection.execute("""CREATE VIRTUAL TABLE search_fts USING fts5(
        title, detail, body, content='search_documents', content_rowid='id', tokenize='trigram')""")
    for table, source in SOURCES.items():
        connection.execute(_upsert(table, source, '1'))
    connection.execute("INSERT INTO search_fts(search_fts) VALUES('rebuild')")
    insert = 'INSERT INTO search_fts(rowid,title,detail,body) VALUES(NEW.id,NEW.title,NEW.detail,NEW.body);'
    delete = """INSERT INTO search_fts(search_fts,rowid,title,detail,body)
                VALUES('delete',OLD.id,OLD.title,OLD.detail,OLD.body);"""
    for event, changes in [('INSERT', insert), ('UPDATE', delete + insert), ('DELETE', delete)]:
        connection.execute(f'CREATE TRIGGER search_docs_{event} AFTER {event} ON search_documents BEGIN {changes} END')
    for name, definition in _source_triggers():
        connection.execute(f'CREATE TRIGGER {name} {definition}')
