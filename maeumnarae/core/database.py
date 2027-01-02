"""SQLCipher 연결, 트랜잭션 및 스키마 관리. 평문 SQLite 대체는 금지한다."""

import os
import hashlib
import hmac
import sys
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
from threading import Lock, RLock
from weakref import WeakSet, WeakValueDictionary
from maeumnarae.core.dates import current_school_year
from maeumnarae.core import key_manager
from maeumnarae.core.models import SchoolSettings
from maeumnarae.core.case_schema import (
    CASE_SCHEMA, CASE_TABLES, GENOGRAM_SCHEMA, GOAL_CHANGE_SCHEMA, REPORT_CONTENT_TABLES, REVIEW_COLUMN, migrate_genograms,
)
from maeumnarae.core.google_api_schema import GOOGLE_API_SCHEMA, SPLIT_SCHEMA, valid_google_api_schema
from maeumnarae.core.search_index import drop_index, register_search_functions

SCHEMA_VERSION = 19
BACKUP_SCHEMA_VERSIONS = tuple(range(9, SCHEMA_VERSION + 1))
REFERRALS_COLUMN = "external_referrals TEXT NOT NULL DEFAULT '[]'"
RISK_GROUP_COLUMN = "risk_group TEXT CHECK(risk_group IN ('위험군','고위험군','관심군(일반)','관심군(우선)'))"
TRANSCRIPT_SCHEMA = (
    """CREATE TABLE transcripts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        counseling_id INTEGER REFERENCES counseling(id) ON DELETE SET NULL,
        filename TEXT NOT NULL, roles TEXT NOT NULL, segments TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1, title TEXT NOT NULL DEFAULT '',
        group_log_id INTEGER REFERENCES group_counseling_logs(id) ON DELETE SET NULL,
        special_log_id INTEGER REFERENCES special_education_logs(id) ON DELETE SET NULL,
        consultation_id INTEGER REFERENCES consultations(id) ON DELETE SET NULL,
        CHECK ((counseling_id IS NOT NULL) + (group_log_id IS NOT NULL)
             + (special_log_id IS NOT NULL) + (consultation_id IS NOT NULL) <= 1))""",
    """CREATE INDEX transcripts_by_counseling ON transcripts(counseling_id)""",
    """CREATE TABLE transcript_audio (
        transcript_id INTEGER NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
        part INTEGER NOT NULL, content BLOB NOT NULL,
        PRIMARY KEY (transcript_id, part))""",
)
LEGACY_IMPORT_SCHEMAS = {
    'legacy_imports': '''CREATE TABLE IF NOT EXISTS legacy_imports (
        fingerprint TEXT PRIMARY KEY, imported_at TEXT NOT NULL)''',
    'legacy_import_settings': '''CREATE TABLE IF NOT EXISTS legacy_import_settings (
        id INTEGER PRIMARY KEY, period_times TEXT NOT NULL)''',
}
GOOGLE_CALENDAR_SCHEMA = """CREATE TABLE IF NOT EXISTS google_calendar_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    color TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    visible INTEGER NOT NULL DEFAULT 1,
    revision INTEGER NOT NULL DEFAULT 1,
    ics BLOB,
    checked_at TEXT,
    fetched_at TEXT,
    error TEXT NOT NULL DEFAULT ''
)"""
SCHOOL_CALENDAR_SCHEMA = """CREATE TABLE IF NOT EXISTS school_calendar_cache (
    office_code TEXT NOT NULL,
    school_code TEXT NOT NULL,
    day TEXT NOT NULL,
    events TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (office_code, school_code, day)
)"""
WIDGET_SCHEMA = """CREATE TABLE IF NOT EXISTS home_widget_state (
    id INTEGER PRIMARY KEY CHECK(id = 1), payload TEXT NOT NULL
)"""


def validate_new_password(password: str) -> None:
    if len(password) < 4 or '\x00' in password:
        raise ValueError('새 비밀번호는 4글자 이상이며 NUL 문자를 포함할 수 없습니다.')


class DatabaseError(RuntimeError):
    """UI에서 민감 정보 없이 표시할 수 있는 저장소 오류."""


class DatabaseOpenError(DatabaseError):
    """키 오류, 파일 손상 또는 접근 실패."""


class ConflictError(DatabaseError):
    """학년도·학년·반 안의 중복 번호 또는 참조 무결성 위반."""


class NotFoundError(DatabaseError):
    """수정/삭제할 레코드가 존재하지 않음."""


def read_schema_version(connection) -> int:
    version = connection.execute('PRAGMA user_version').fetchone()[0]
    if 12 <= version <= SCHEMA_VERSION:
        # 통합 전 개발 DB도 같은 번호를 사용했다. 필수 표가 없으면 쓰기 전에 중단한다.
        tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = CASE_TABLES.keys() - ({'case_goal_changes'} if version < 19 else set())
        if not required <= tables or (version >= 15 and 'student_genograms' not in tables):
            raise DatabaseOpenError('사례 관리 DB 구조가 맞지 않습니다. 이 파일을 만든 프로그램 버전을 확인해 주세요.')
    if 13 <= version <= SCHEMA_VERSION and not valid_google_api_schema(connection, version):
        raise DatabaseOpenError('구글 캘린더 DB 구조가 맞지 않습니다. 이 파일을 만든 프로그램 버전을 확인해 주세요.')
    return version


def default_database_path() -> Path:
    """실행 파일/임시 압축 해제 위치 대신 사용자별 쓰기 가능한 경로를 쓴다."""
    if sys.platform == 'win32':
        base = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local'))
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local' / 'share'))
    filename = 'maeumnarae.db' if getattr(sys, 'frozen', False) else 'dev.db'
    return base / 'maeumnarae' / 'data' / filename


# 신규 DB는 현재 스키마 버전의 구조를 직접 생성한다.
SCHEMA = (
    *TRANSCRIPT_SCHEMA,
    WIDGET_SCHEMA,
    """CREATE TABLE counseling (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE RESTRICT,
        starts_at TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL CHECK(duration_minutes BETWEEN 1 AND 1440),
        category TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('scheduled', 'completed', 'cancelled')),
        title TEXT NOT NULL,
        content_markdown TEXT NOT NULL,
        follow_up TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        content_format TEXT NOT NULL DEFAULT 'markdown',
        counseling_method TEXT NOT NULL DEFAULT '',
        counseling_target TEXT NOT NULL DEFAULT '',
        counseling_area TEXT NOT NULL DEFAULT '',
        case_id INTEGER REFERENCES counseling_cases(id) ON DELETE RESTRICT,
        author TEXT NOT NULL DEFAULT '',
        private_note_html TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE counseling_cases (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        report_html TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        intake_html TEXT NOT NULL DEFAULT '',
        closing_html TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE counseling_groups (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        facilitator TEXT NOT NULL,
        participants TEXT NOT NULL,
        purpose TEXT NOT NULL,
        notes TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        period TEXT NOT NULL DEFAULT '',
        counseling_area TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE group_counseling_logs (
        id INTEGER PRIMARY KEY,
        group_id INTEGER NOT NULL REFERENCES counseling_groups(id) ON DELETE RESTRICT,
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        starts_at TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL CHECK(duration_minutes BETWEEN 1 AND 1440),
        content_html TEXT NOT NULL,
        follow_up TEXT NOT NULL,
        attendance TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'completed' CHECK(status IN ('scheduled', 'completed', 'cancelled'))
    )""",
    """CREATE TABLE group_counseling_members (
        group_id INTEGER NOT NULL REFERENCES counseling_groups(id) ON DELETE CASCADE,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE RESTRICT,
        author TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (group_id, student_id)
    )""",
    """CREATE TABLE teachers (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        contact TEXT NOT NULL DEFAULT '',
        extension TEXT NOT NULL DEFAULT '',
        responsibilities TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE consultations (
        id INTEGER PRIMARY KEY,
        teacher_id INTEGER NOT NULL REFERENCES teachers(id) ON DELETE RESTRICT,
        starts_at TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL CHECK(duration_minutes BETWEEN 1 AND 1440),
        status TEXT NOT NULL CHECK(status IN ('scheduled', 'completed', 'cancelled')),
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        content_html TEXT NOT NULL DEFAULT '',
        follow_up TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        consultation_area TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE "special_educations" (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE RESTRICT,
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        law TEXT NOT NULL CHECK(law IN ('학교폭력예방법', '교원지위법')),
        case_number TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT '',
        UNIQUE(id, student_id)
    )""",
    """CREATE TABLE special_education_logs (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE RESTRICT,
        case_id INTEGER NOT NULL,
        starts_at TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL CHECK(duration_minutes BETWEEN 1 AND 1440),
        category TEXT NOT NULL,
        status TEXT NOT NULL,
        title TEXT NOT NULL,
        content_markdown TEXT NOT NULL,
        content_format TEXT NOT NULL,
        counseling_method TEXT NOT NULL,
        counseling_target TEXT NOT NULL,
        counseling_area TEXT NOT NULL,
        follow_up TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT '',
        FOREIGN KEY(case_id, student_id) REFERENCES special_educations(id, student_id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE psychological_tests (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE RESTRICT,
        title TEXT NOT NULL,
        test_date TEXT NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        target TEXT NOT NULL DEFAULT '학생' CHECK(target IN ('학생', '보호자(학부모)')),
        test_time TEXT NOT NULL DEFAULT '',
        duration_minutes INTEGER CHECK(duration_minutes BETWEEN 1 AND 1440),
        content_format TEXT NOT NULL DEFAULT 'text' CHECK(content_format IN ('text', 'html')),
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE "education_events" (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        category TEXT NOT NULL CHECK(category IN ('교육', '행사', '단체심리검사')),
        event_date TEXT NOT NULL,
        location TEXT NOT NULL DEFAULT '',
        audience TEXT NOT NULL DEFAULT '',
        facilitator TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        event_time TEXT NOT NULL DEFAULT '',
        duration_minutes INTEGER CHECK(duration_minutes BETWEEN 1 AND 1440),
        content_format TEXT NOT NULL DEFAULT 'text' CHECK(content_format IN ('text', 'html')),
        author TEXT NOT NULL DEFAULT '',
        participant_count INTEGER CHECK(participant_count >= 0 AND participant_count <= 2147483647)
    )""",
    """CREATE TABLE calendars (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        color TEXT NOT NULL,
        source TEXT NOT NULL CHECK(source IN ('counseling', 'custom')),
        visible INTEGER NOT NULL DEFAULT 1 CHECK(visible IN (0, 1)),
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE calendar_preferences (
        name TEXT PRIMARY KEY,
        visible INTEGER NOT NULL CHECK(visible IN (0, 1)),
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE school_settings (
        id INTEGER PRIMARY KEY CHECK(id = 1),
        school_name TEXT NOT NULL DEFAULT '',
        school_level TEXT NOT NULL DEFAULT '중학교' CHECK(school_level IN ('초등학교', '중학교', '고등학교', 'Wee센터')),
        counselor_name TEXT NOT NULL DEFAULT '',
        office_number TEXT NOT NULL DEFAULT '',
        neis_office_code TEXT NOT NULL DEFAULT '',
        neis_school_code TEXT NOT NULL DEFAULT '',
        neis_api_key TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT '',
        counselor_role TEXT NOT NULL DEFAULT '전문상담교사' CHECK(counselor_role IN ('전문상담교사', '전문상담사'))
    )""",
    """CREATE TABLE home_preferences (
        id INTEGER PRIMARY KEY CHECK(id = 1),
        layout TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE home_todos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 300),
        done INTEGER NOT NULL DEFAULT 0 CHECK(done IN (0, 1)),
        author TEXT NOT NULL DEFAULT ''
    )""",
    f"""CREATE TABLE "students" (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL CHECK(length(trim(name)) > 0),
        student_number TEXT,
        grade INTEGER CHECK((status IN ('졸업','조기졸업','자퇴','전학') AND grade IS NULL) OR
            (status NOT IN ('졸업','조기졸업','자퇴','전학') AND grade IS NOT NULL AND grade BETWEEN 1 AND 12)),
        status TEXT NOT NULL DEFAULT '재학' CHECK(status IN ('재학','전학','자퇴','조기졸업','졸업')),
        classroom TEXT NOT NULL,
        birth_date TEXT,
        guardian_contact TEXT NOT NULL,
        notes TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        family_type TEXT NOT NULL DEFAULT '',
        family_welfare_type TEXT NOT NULL DEFAULT '',
        family_members TEXT NOT NULL DEFAULT '[]',
        author TEXT NOT NULL DEFAULT '',
        nickname TEXT NOT NULL DEFAULT '',
        student_contact TEXT NOT NULL DEFAULT '',
        school_year INTEGER NOT NULL DEFAULT {current_school_year()},
        gender TEXT CHECK(gender IN ('남', '여', '기타')),
        {RISK_GROUP_COLUMN}
    )""",
    f"""CREATE TABLE student_enrollments (
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        school_year INTEGER NOT NULL CHECK(school_year BETWEEN 1900 AND 9999),
        grade INTEGER CHECK((status IN ('졸업','조기졸업','자퇴','전학') AND grade IS NULL) OR
            (status NOT IN ('졸업','조기졸업','자퇴','전학') AND grade IS NOT NULL AND grade BETWEEN 1 AND 12)),
        status TEXT NOT NULL DEFAULT '재학' CHECK(status IN ('재학','전학','자퇴','조기졸업','졸업')),
        classroom TEXT NOT NULL CHECK(status != '재학' OR length(trim(classroom)) > 0),
        student_number TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT '',
        {REFERRALS_COLUMN},
        PRIMARY KEY(student_id, school_year),
        UNIQUE(school_year, grade, classroom, student_number)
    )""",
    """CREATE TABLE "calendar_events" (
        id INTEGER PRIMARY KEY,
        calendar_id INTEGER NOT NULL REFERENCES calendars(id) ON DELETE RESTRICT,
        title TEXT NOT NULL CHECK(length(trim(title)) > 0),
        starts_at TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL CHECK(duration_minutes >= 1),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        author TEXT NOT NULL DEFAULT '',
        location TEXT NOT NULL DEFAULT '',
        content TEXT NOT NULL DEFAULT '',
        all_day INTEGER NOT NULL DEFAULT 0 CHECK(all_day IN (0, 1))
    )""",
    """CREATE TABLE journal_attachments (
        id INTEGER PRIMARY KEY,
        counseling_id INTEGER REFERENCES counseling(id) ON DELETE CASCADE,
        group_log_id INTEGER REFERENCES group_counseling_logs(id) ON DELETE CASCADE,
        special_log_id INTEGER REFERENCES special_education_logs(id) ON DELETE CASCADE,
        consultation_id INTEGER REFERENCES consultations(id) ON DELETE CASCADE,
        test_id INTEGER REFERENCES psychological_tests(id) ON DELETE CASCADE,
        education_id INTEGER REFERENCES education_events(id) ON DELETE CASCADE,
        filename TEXT NOT NULL CHECK(length(filename) BETWEEN 1 AND 255),
        content BLOB NOT NULL CHECK(length(content) <= 20971520),
        created_at TEXT NOT NULL,
        CHECK((counseling_id IS NOT NULL) + (group_log_id IS NOT NULL) + (special_log_id IS NOT NULL) + (consultation_id IS NOT NULL) + (test_id IS NOT NULL) + (education_id IS NOT NULL) = 1)
    )""",
    """CREATE INDEX counseling_student_time ON counseling(student_id, starts_at)""",
    """CREATE INDEX counseling_time ON counseling(starts_at)""",
    """CREATE INDEX cases_student ON counseling_cases(student_id, id)""",
    """CREATE INDEX counseling_case_time ON counseling(case_id, starts_at)""",
    """CREATE INDEX group_logs_time ON group_counseling_logs(group_id, starts_at)""",
    """CREATE INDEX group_members_student ON group_counseling_members(student_id, group_id)""",
    """CREATE INDEX teachers_name ON teachers(name)""",
    """CREATE INDEX consultations_teacher_time ON consultations(teacher_id, starts_at)""",
    """CREATE INDEX special_education_student ON special_educations(student_id)""",
    """CREATE INDEX special_education_logs_time ON special_education_logs(case_id, starts_at)""",
    """CREATE INDEX psychological_tests_student_date ON psychological_tests(student_id, test_date)""",
    """CREATE INDEX students_name ON students(name)""",
    """CREATE INDEX calendar_events_time ON calendar_events(calendar_id, starts_at)""",
    """CREATE INDEX attachments_counseling_id ON journal_attachments(counseling_id)""",
    """CREATE INDEX attachments_group_log_id ON journal_attachments(group_log_id)""",
    """CREATE INDEX attachments_special_log_id ON journal_attachments(special_log_id)""",
    """CREATE INDEX attachments_consultation_id ON journal_attachments(consultation_id)""",
    """CREATE INDEX attachments_test_id ON journal_attachments(test_id)""",
    """CREATE INDEX attachments_education_id ON journal_attachments(education_id)""",
    """CREATE TRIGGER counseling_case_insert
    BEFORE INSERT ON counseling
    WHEN NEW.case_id IS NULL OR NOT EXISTS (
        SELECT 1 FROM counseling_cases WHERE id=NEW.case_id AND student_id=NEW.student_id)
    BEGIN SELECT RAISE(ABORT, 'Invalid counseling case'); END""",
    """CREATE TRIGGER counseling_case_update
    BEFORE UPDATE ON counseling
    WHEN NEW.case_id IS NULL OR NOT EXISTS (
        SELECT 1 FROM counseling_cases WHERE id=NEW.case_id AND student_id=NEW.student_id)
    BEGIN SELECT RAISE(ABORT, 'Invalid counseling case'); END""",
    """CREATE TRIGGER case_student_update BEFORE UPDATE OF student_id ON counseling_cases
    WHEN NEW.student_id != OLD.student_id
    BEGIN SELECT RAISE(ABORT, 'Case student cannot change'); END""",
    """CREATE TRIGGER "counseling_snapshot_author"
    AFTER INSERT ON "counseling"
    BEGIN
        UPDATE "counseling" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "counseling_cases_snapshot_author"
    AFTER INSERT ON "counseling_cases"
    BEGIN
        UPDATE "counseling_cases" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "counseling_groups_snapshot_author"
    AFTER INSERT ON "counseling_groups"
    BEGIN
        UPDATE "counseling_groups" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "group_counseling_logs_snapshot_author"
    AFTER INSERT ON "group_counseling_logs"
    BEGIN
        UPDATE "group_counseling_logs" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "group_counseling_members_snapshot_author"
    AFTER INSERT ON "group_counseling_members"
    BEGIN
        UPDATE "group_counseling_members" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "teachers_snapshot_author"
    AFTER INSERT ON "teachers"
    BEGIN
        UPDATE "teachers" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "consultations_snapshot_author"
    AFTER INSERT ON "consultations"
    BEGIN
        UPDATE "consultations" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "special_educations_snapshot_author"
    AFTER INSERT ON "special_educations"
    BEGIN
        UPDATE "special_educations" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "special_education_logs_snapshot_author"
    AFTER INSERT ON "special_education_logs"
    BEGIN
        UPDATE "special_education_logs" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "psychological_tests_snapshot_author"
    AFTER INSERT ON "psychological_tests"
    BEGIN
        UPDATE "psychological_tests" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "education_events_snapshot_author"
    AFTER INSERT ON "education_events"
    BEGIN
        UPDATE "education_events" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "calendars_snapshot_author"
    AFTER INSERT ON "calendars"
    BEGIN
        UPDATE "calendars" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "calendar_preferences_snapshot_author"
    AFTER INSERT ON "calendar_preferences"
    BEGIN
        UPDATE "calendar_preferences" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "school_settings_snapshot_author"
    AFTER INSERT ON "school_settings"
    BEGIN
        UPDATE "school_settings" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "home_preferences_snapshot_author"
    AFTER INSERT ON "home_preferences"
    BEGIN
        UPDATE "home_preferences" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "home_todos_snapshot_author"
    AFTER INSERT ON "home_todos"
    BEGIN
        UPDATE "home_todos" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER "students_snapshot_author"
    AFTER INSERT ON "students"
    BEGIN
        UPDATE "students" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    """CREATE TRIGGER student_enrollments_snapshot_author
    AFTER INSERT ON student_enrollments BEGIN
        UPDATE student_enrollments SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE student_id=NEW.student_id AND school_year=NEW.school_year;
    END""",
    """CREATE TRIGGER "calendar_events_snapshot_author"
    AFTER INSERT ON "calendar_events"
    BEGIN
        UPDATE "calendar_events" SET author=COALESCE(
            (SELECT counselor_name FROM school_settings WHERE id=1), '')
        WHERE rowid=NEW.rowid;
    END""",
    *CASE_SCHEMA,
    GENOGRAM_SCHEMA,
)


class _DatabaseState:
    def __init__(self):
        self.lock = RLock()
        self.generation = 0
        self.topic_revisions = {}
        self.calendar_revision = 0
        self.write_revision = 0
        self.automatic_retry_after = None
        self.automatic_backup_error = ''
        self.external_backup_error = ''
        self.external_retry_after = None
        self.pending_restores = WeakSet()


_states: WeakValueDictionary[str, _DatabaseState] = WeakValueDictionary()
_states_lock = Lock()


class Database:
    """연결마다 키와 외래 키를 설정한다. 비밀번호를 파일이나 로그에 쓰지 않는다."""

    def __init__(self, password: str, path: Path | None = None):
        if not isinstance(password, str) or not password or '\x00' in password:
            raise ValueError('비밀번호는 비어 있거나 NUL 문자를 포함할 수 없습니다.')
        self._setup(path)
        self._legacy_secret = password

    def _setup(self, path):
        self.path = Path(path) if path is not None else default_database_path()
        self._legacy_secret = None
        self._dek = None
        self._process_lease = None
        self._binding = None
        self._slot_file = None
        self._existing_only = False
        self._read_only = False
        with _states_lock:
            key = os.path.normcase(str(self.path.resolve()))
            self._state = _states.setdefault(key, _DatabaseState())
        self._session_lock = self._state.lock
        self._generation = self._state.generation
        self._google_access_tokens = {}
        self._lock_callbacks = set()
        self.student_revision = 0
        self.write_revision = 0
        try:
            # OS/CPU/Python 버전에 맞는 SQLCipher 확장 모듈이 필요하다.
            self.driver = import_module('sqlcipher3.dbapi2')
        except (ImportError, OSError):
            raise DatabaseError('SQLCipher 드라이버를 불러올 수 없습니다. 설치 안내를 확인하세요.') from None

    @classmethod
    def _from_dek(cls, dek: bytes, path: Path, *, create=False):
        if type(dek) is not bytes or len(dek) != 32:
            raise DatabaseOpenError('보안 설정 파일에 문제가 있습니다.')
        result = cls.__new__(cls)
        result._setup(path)
        result._dek = dek
        result._existing_only = not create
        return result

    @staticmethod
    def _backup_passphrase(password):
        # Transitional SQLCipher passphrase. SQLCipher supplies a new salt per file.
        return hmac.digest(password.encode('utf-8'), b'HeartWings/legacy-backup/v1', 'sha256').hex()

    def backup_database(self, path):
        if self.is_locked:
            raise DatabaseOpenError('DB를 다시 열어 주세요.')
        if self.uses_keyslots:
            raise DatabaseError('이 데이터의 백업은 보안 백업 기능이 준비된 후 사용할 수 있습니다.')
        return Database(self._legacy_secret, path)

    @classmethod
    def open_backup(cls, password, path):
        for secret in (password, cls._backup_passphrase(password)):
            db = cls(secret, path)
            db._existing_only = db._read_only = True
            try:
                db._connect().close()
                return db
            except DatabaseOpenError:
                db.lock()
        raise DatabaseOpenError('백업 비밀번호와 파일을 확인해 주세요.')

    @property
    def uses_keyslots(self):
        return self._dek is not None

    @property
    def has_recovery_key(self) -> bool:
        return self._binding is not None and self._binding[3] is not None

    @property
    def binding_id(self) -> str | None:
        return self._binding[0] if self._binding is not None else None

    @property
    def session_generation(self) -> int:
        """같은 경로의 모든 세션이 공유하는 현재 무효화 세대."""
        return self._state.generation

    @contextmanager
    def session_guard(self, *, blocking: bool = True):
        """경로별 재진입 잠금을 사용한다. 비차단 호출자는 획득 여부를 확인해야 한다."""
        lock = self._session_lock
        acquired = lock.acquire(blocking=blocking)
        try:
            yield acquired
        finally:
            if acquired:
                lock.release()

    @property
    def is_locked(self):
        return (self._legacy_secret is None and self._dek is None) or self._generation != self._state.generation

    def _connect(self, *, allow_upgrade: bool = False):
        """키 적용 직후 실제 페이지 읽기로 암호와 암호화 지원을 확인한다."""
        if (self._legacy_secret is None and self._dek is None) or self._generation != self._state.generation:
            raise DatabaseOpenError('DB가 잠겨 있습니다. 비밀번호를 입력해 다시 열어 주세요.')
        connection = None
        try:
            if self._slot_file is not None:
                if not self._slot_file.is_file():
                    raise DatabaseOpenError('보안 설정 파일이 없습니다. 복구 자료를 확인해 주세요.')
                data = key_manager.read_key_file(self._slot_file)
                if hashlib.sha256(data).digest() != self._binding[-1]:
                    raise DatabaseOpenError('보안 설정 파일이 변경되었습니다. 다시 열어 주세요.')
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self._existing_only:
                mode = '?mode=ro&immutable=1' if self._read_only else '?mode=rw'
                connection = self.driver.connect(self.path.absolute().as_uri() + mode, uri=True,
                                                 timeout=10, isolation_level=None)
            else:
                connection = self.driver.connect(str(self.path), timeout=10, isolation_level=None)
            # PRAGMA는 바인딩을 지원하지 않는다. 작은따옴표를 SQL 리터럴로 escape한다.
            if self._dek is not None:
                connection.execute(f"""PRAGMA key = "x'{self._dek.hex()}'" """)
            else:
                escaped = self._legacy_secret.replace("'", "''")
                connection.execute("PRAGMA key = '" + escaped + "'")
            version = connection.execute('PRAGMA cipher_version').fetchone()
            if not version or not version[0]:
                raise DatabaseOpenError('SQLCipher 암호화 지원을 확인할 수 없습니다.')
            if self._read_only:
                connection.execute('PRAGMA trusted_schema=OFF')
                connection.execute('PRAGMA query_only=ON')
            else:
                register_search_functions(connection)
            connection.execute('SELECT count(*) FROM sqlite_master').fetchone()
            if self._binding is not None:
                rows = connection.execute(
                    'SELECT id,db_id,generation,revision,recovery_slot,digest FROM hw_key_binding'
                ).fetchmany(2)
                if rows != [(1, *self._binding)]:
                    raise DatabaseOpenError('보안 설정과 데이터가 일치하지 않습니다.')
                version = connection.execute('PRAGMA user_version').fetchone()[0]
                # 키 파일을 사용하는 DB는 v9부터 지원한다. 일반 세션은 항상 최신 버전만 연다.
                if version != SCHEMA_VERSION and not (allow_upgrade and 9 <= version < SCHEMA_VERSION):
                    raise DatabaseOpenError('지원하지 않는 DB 버전입니다. 프로그램 버전을 확인해 주세요.')
            connection.execute('PRAGMA foreign_keys = ON')
            connection.execute('PRAGMA temp_store = MEMORY')
            connection.row_factory = self.driver.Row
            return connection
        except (self.driver.DatabaseError, OSError, key_manager.KeyManagerError):
            if connection is not None:
                connection.close()
            raise DatabaseOpenError('DB를 열 수 없습니다. 비밀번호, 파일 상태와 접근 권한을 확인하세요.') from None
        except Exception:
            if connection is not None:
                connection.close()
            raise

    @contextmanager
    def session(self, *, write: bool = False, topic: str | None = None):
        """작업 단위별 커밋/롤백/종료. 연결을 UI나 스레드 사이에 공유하지 않는다."""
        with self._session_lock:
            with self._transaction(write=write, calendar_change=topic != 'google_sync_metadata') as connection:
                yield connection
                changed = write and connection.total_changes > 0
            if changed and topic:
                revisions = self._state.topic_revisions
                revisions[topic] = revisions.get(topic, 0) + 1

    def topic_versions(self, topics):
        # Read monotonic counters without waiting for SQLCipher I/O on the UI loop.
        return tuple(self._state.topic_revisions.get(topic, 0) for topic in topics)

    @property
    def shared_write_revision(self):
        """Committed changes across unlocked clients using this database."""
        return self._state.write_revision

    @property
    def calendar_revision(self):
        """동기화 시각과 인증값만 바뀌었을 때는 표시할 일정을 다시 만들지 않는다."""
        return self._state.calendar_revision

    def lock(self) -> None:
        """진행 중인 트랜잭션 완료 후 키 참조를 해제하고 이후 DB 접근을 차단한다."""
        with self._session_lock:
            self._google_access_tokens.clear()
            self._legacy_secret = self._dek = None
            self._process_lease = None
            for callback in self._lock_callbacks.copy():
                self._lock_callbacks.discard(callback)
                callback()

    def on_lock(self, callback):
        """잠금 스레드에서는 작업 중단 신호만 보낸다."""
        self._lock_callbacks.add(callback)
        if self.is_locked:
            self._lock_callbacks.discard(callback)
            callback()
        return lambda: self._lock_callbacks.discard(callback)

    def _invalidate_sessions(self, *, keep_current=False):
        """Caller holds the shared path lock. Drop secrets even for idle windows."""
        self._google_access_tokens.clear()
        self._state.generation += 1
        lease = self._process_lease
        if lease is not None:
            for client in list(lease.clients):
                if client is not self:
                    client.lock()
        if keep_current:
            self._generation = self._state.generation
        else:
            self.lock()

    def change_password(self, current_password: str, new_password: str) -> None:
        """운영 형식에 맞는 변경을 수행한 뒤 새 자격을 확인한다."""
        with self._session_lock:
            if self.uses_keyslots:
                from maeumnarae.core.slot_management import change_password
                change_password(self, current_password, new_password)
                return
            validate_new_password(new_password)
            if self._legacy_secret is None:
                raise DatabaseOpenError('DB가 잠겨 있습니다. 비밀번호를 입력해 다시 열어 주세요.')
            if not hmac.compare_digest(current_password.encode('utf-8'), self._legacy_secret.encode('utf-8')):
                raise DatabaseError('현재 비밀번호가 올바르지 않습니다.')
            if current_password == new_password:
                raise ValueError('새 비밀번호는 현재 비밀번호와 다르게 입력해 주세요.')
            connection = self._connect()
            try:
                # 다른 연결의 읽기/쓰기와 충돌하면 rekey 전에 중단한다.
                # EXCLUSIVE 모드는 COMMIT 이후에도 이 연결이 잠금을 유지한다.
                connection.execute('PRAGMA locking_mode = EXCLUSIVE')
                connection.execute('BEGIN EXCLUSIVE')
                connection.commit()
                # rekey는 자체 트랜잭션을 사용하므로 session() 안에서 실행하지 않는다.
                escaped = new_password.replace("'", "''")
                connection.execute("PRAGMA rekey = '" + escaped + "'")
            except self.driver.DatabaseError:
                raise DatabaseError('비밀번호를 변경하지 못했습니다. 잠시 후 다시 시도해 주세요.') from None
            finally:
                connection.close()
            # 일부 드라이버는 rekey 실패를 예외로 전달하지 않는다.
            # 열린 연결의 캐시가 아닌 새 연결로 실제 파일의 키를 확인한다.
            try:
                probe = Database(new_password, self.path)
                probe._existing_only = True
                verification = probe._connect()
                verification.close()
            except DatabaseError:
                try:
                    original = self._connect()
                    original.close()
                except DatabaseError:
                    self._legacy_secret = None
                    raise DatabaseError('DB 비밀번호 변경 결과를 확인할 수 없습니다. DB를 다시 열어 확인해 주세요.') from None
                raise DatabaseError('비밀번호를 변경하지 못했습니다. 기존 비밀번호가 유지됩니다.') from None
            self._legacy_secret = new_password
            self._invalidate_sessions(keep_current=True)

    @contextmanager
    def _transaction(self, *, write: bool = False, rebuild_schema: bool = False, calendar_change: bool = True):
        """잠금으로 보호된 세션 내부에서만 사용한다."""
        connection = self._connect(allow_upgrade=rebuild_schema)
        try:
            if rebuild_schema:
                # 부모 테이블 재구성 시 자식 이력을 삭제하지 않는다. 커밋 전 전체 FK를 검사한다.
                connection.execute('PRAGMA foreign_keys = OFF')
            connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield connection
            if rebuild_schema and connection.execute('PRAGMA foreign_key_check').fetchone():
                raise DatabaseError('DB 업그레이드 중 연결 관계의 무결성 검사에 실패했습니다.')
            connection.commit()
            if write and connection.total_changes:
                self.write_revision += 1
                self._state.write_revision += 1
                if calendar_change:
                    self._state.calendar_revision = self._state.write_revision
        except self.driver.IntegrityError:
            connection.rollback()
            raise ConflictError('같은 학년도·학년·반에 중복 번호가 있거나 연결된 학생/상담 기록 조건에 맞지 않습니다.') from None
        except self.driver.DatabaseError:
            connection.rollback()
            raise DatabaseError('DB 작업에 실패했습니다. 파일 상태 또는 잠금을 확인하세요.') from None
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _migrate_v1_to_v2(self, connection) -> None:
        """버전 1의 구조 보완과 Google 캘린더 구독 저장소를 적용한다."""
        connection.execute(GOOGLE_CALENDAR_SCHEMA)
        connection.execute(WIDGET_SCHEMA)
        columns = {row['name'] for row in connection.execute('PRAGMA table_info(group_counseling_logs)')}
        if columns and 'attendance' not in columns:
            connection.execute("ALTER TABLE group_counseling_logs ADD COLUMN attendance TEXT NOT NULL DEFAULT '[]'")
        school_schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='school_settings'"
        ).fetchone()
        if school_schema and 'Wee센터' not in school_schema[0]:
            # CHECK 제약을 확장하되 설정값과 최초 작성자 스냅샷은 그대로 보존한다.
            connection.execute('CREATE TEMP TABLE school_settings_copy AS SELECT * FROM school_settings')
            connection.execute('DROP TABLE school_settings')
            connection.execute(next(sql for sql in SCHEMA if sql.startswith('CREATE TABLE school_settings (')))
            connection.execute('''INSERT INTO school_settings
                (id, school_name, school_level, counselor_name, office_number, neis_office_code,
                 neis_school_code, neis_api_key, author) SELECT * FROM school_settings_copy''')
            connection.execute('DROP TABLE school_settings_copy')
            connection.execute(next(sql for sql in SCHEMA if sql.startswith('CREATE TRIGGER "school_settings_snapshot_author"')))

    def _migrate_v2_to_v3(self, connection) -> None:
        connection.execute("ALTER TABLE students ADD COLUMN status TEXT NOT NULL DEFAULT '재학' CHECK(status IN ('재학','전학','자퇴','조기졸업','유예','졸업'))")
        connection.execute('CREATE TEMP TABLE enrollment_copy AS SELECT * FROM student_enrollments')
        connection.execute('DROP TABLE student_enrollments')
        connection.execute(next(sql for sql in SCHEMA if sql.startswith('CREATE TABLE student_enrollments (')))
        columns = ', '.join(row['name'] for row in connection.execute('PRAGMA table_info(enrollment_copy)'))
        connection.execute(f'INSERT INTO student_enrollments ({columns}) SELECT {columns} FROM enrollment_copy')
        connection.execute('DROP TABLE enrollment_copy')
        connection.execute(next(sql for sql in SCHEMA if sql.startswith('CREATE TRIGGER student_enrollments_snapshot_author')))

    def _migrate_v3_to_v4(self, connection) -> None:
        """졸업·조기졸업·자퇴·전학 학년을 NULL로 바꾸며 과거 학적·학생 ID·연결 기록을 보존한다."""
        for table in ('students', 'student_enrollments'):
            objects = [row['sql'] for row in connection.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index', 'trigger') AND sql IS NOT NULL",
                (table,))]
            connection.execute(f'CREATE TEMP TABLE grade_migration_copy AS SELECT * FROM {table}')
            connection.execute("""UPDATE grade_migration_copy SET status='재학',
                classroom=CASE WHEN length(trim(classroom))=0 THEN '미배정' ELSE classroom END
                WHERE status='유예'""")
            connection.execute("UPDATE grade_migration_copy SET grade=NULL WHERE status IN ('졸업','조기졸업','자퇴','전학')")
            columns = ', '.join(row['name'] for row in connection.execute('PRAGMA table_info(grade_migration_copy)'))
            connection.execute(f'DROP TABLE {table}')
            connection.execute(next(sql for sql in SCHEMA if sql.startswith(
                f'CREATE TABLE "{table}" (' if table == 'students' else f'CREATE TABLE {table} (')))
            connection.execute(f'INSERT INTO {table} ({columns}) SELECT {columns} FROM grade_migration_copy')
            connection.execute('DROP TABLE grade_migration_copy')
            for sql in objects:
                connection.execute(sql)

    def _migrate_v4_to_v5(self, connection) -> None:
        self._migrate_v3_to_v4(connection)

    def initialize(self, school: SchoolSettings | None = None, *, onboarding: bool = False,
                   prepare_version=None) -> None:
        """최신 구조를 생성하거나 기존 DB를 한 트랜잭션에서 업그레이드한다."""
        if not self.path.exists() or self.path.stat().st_size == 0:
            if self._dek is None:
                validate_new_password(self._legacy_secret or '')
        with self._session_lock, self._transaction(write=True, rebuild_schema=True) as connection:
            version = read_schema_version(connection)
            if prepare_version and 1 <= version <= SCHEMA_VERSION:
                prepare_version(connection, version)
            if 1 <= version < 12:
                # 기존 검색 트리거는 사례의 자식 자료를 반영하지 않는다.
                drop_index(connection)
            if 1 <= version < 10:
                connection.execute(f'ALTER TABLE students ADD COLUMN {RISK_GROUP_COLUMN}')
            if 1 <= version < 11:
                connection.execute(f'ALTER TABLE student_enrollments ADD COLUMN {REFERRALS_COLUMN}')
            if version in (6, 7, 8):
                sequence = (connection.execute("SELECT seq FROM sqlite_sequence WHERE name='transcripts'").fetchone()
                            if version == 8 else None)
                if version == 6:
                    connection.execute("ALTER TABLE transcripts ADD COLUMN title TEXT NOT NULL DEFAULT ''")
                    connection.execute('UPDATE transcripts SET title=filename')
                connection.execute('CREATE TEMP TABLE transcript_copy AS SELECT * FROM transcripts')
                connection.execute('DROP TABLE transcripts')
                connection.execute(TRANSCRIPT_SCHEMA[0])
                connection.execute(TRANSCRIPT_SCHEMA[1])
                connection.execute('''INSERT INTO transcripts(id,counseling_id,filename,roles,segments,revision,title)
                                      SELECT id,counseling_id,filename,roles,segments,revision,title FROM transcript_copy''')
                connection.execute('DROP TABLE transcript_copy')
                if sequence:
                    connection.execute("UPDATE sqlite_sequence SET seq=max(seq,?) WHERE name='transcripts'", (sequence[0],))
            elif version in (1, 2, 3, 4, 5):
                if version == 1:
                    self._migrate_v1_to_v2(connection)
                if version <= 2:
                    self._migrate_v2_to_v3(connection)
                if version <= 3:
                    self._migrate_v3_to_v4(connection)
                elif version == 4:
                    self._migrate_v4_to_v5(connection)
                for statement in TRANSCRIPT_SCHEMA:
                    connection.execute(statement)
            if 1 <= version <= SCHEMA_VERSION:
                connection.execute(SCHOOL_CALENDAR_SCHEMA)
                if version < 12:
                    for statement in CASE_SCHEMA:
                        connection.execute(statement)
                if version < 13:
                    for statement in GOOGLE_API_SCHEMA:
                        connection.execute(statement)
                elif version == 13 and SCHEMA_VERSION >= 14:
                    connection.execute(SPLIT_SCHEMA)
                if version < 15 <= SCHEMA_VERSION:
                    connection.execute(GENOGRAM_SCHEMA)
                    migrate_genograms(connection)
                if 12 <= version < 16 <= SCHEMA_VERSION:
                    for table in REPORT_CONTENT_TABLES:
                        if any(col[1] == 'status' for col in connection.execute(f'PRAGMA table_info({table})')):
                            connection.execute(f'ALTER TABLE {table} DROP COLUMN status')
                if version < 17 <= SCHEMA_VERSION:
                    columns = {col[1] for col in connection.execute('PRAGMA table_info(school_settings)')}
                    if 'counselor_role' not in columns:
                        connection.execute('''ALTER TABLE school_settings ADD COLUMN counselor_role
                            TEXT NOT NULL DEFAULT '전문상담교사' CHECK(counselor_role IN ('전문상담교사', '전문상담사'))''')
                if 12 <= version < 18 <= SCHEMA_VERSION:
                    for table in REPORT_CONTENT_TABLES:
                        if not any(col[1] == 'review_json' for col in connection.execute(f'PRAGMA table_info({table})')):
                            connection.execute(f'ALTER TABLE {table} ADD COLUMN {REVIEW_COLUMN}')
                if 12 <= version < 19 <= SCHEMA_VERSION and not connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='case_goal_changes'").fetchone():
                    for statement in GOAL_CHANGE_SCHEMA:
                        connection.execute(statement)
                if version < SCHEMA_VERSION:
                    connection.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
                return
            if version != 0 or connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone():
                raise DatabaseError('지원하지 않는 DB 버전 또는 구조입니다. 새 DB 파일을 사용하세요.')
            if self._dek is None:
                validate_new_password(self._legacy_secret or '')
            school = SchoolSettings.model_validate(school.model_dump()) if school is not None else SchoolSettings()
            for statement in (*SCHEMA, *GOOGLE_API_SCHEMA):
                if SCHEMA_VERSION < 19 and statement in GOAL_CHANGE_SCHEMA:
                    continue
                if statement != GENOGRAM_SCHEMA or SCHEMA_VERSION >= 15:
                    connection.execute(statement)
            if prepare_version:
                prepare_version(connection, 0)
            connection.execute(GOOGLE_CALENDAR_SCHEMA)
            connection.execute(SCHOOL_CALENDAR_SCHEMA)
            if onboarding:
                connection.execute('CREATE TABLE onboarding_state (id INTEGER PRIMARY KEY CHECK(id=1), step TEXT NOT NULL)')
                connection.execute("INSERT INTO onboarding_state VALUES (1, 'school')")
            # 학교 설정을 먼저 저장하여 기본 레코드에도 작성자 이름을 반영한다.
            connection.execute('''INSERT INTO school_settings
                (id, school_name, school_level, counselor_name, office_number,
                 neis_office_code, neis_school_code, neis_api_key, counselor_role)
                VALUES (1, :school_name, :school_level, :counselor_name, :office_number,
                        :neis_office_code, :neis_school_code, :neis_api_key, :counselor_role)''', school.model_dump())
            connection.execute("INSERT INTO calendars (name, color, source) VALUES ('개인 상담', '#0d9488', 'counseling')")
            connection.execute("INSERT INTO calendar_preferences (name, visible) VALUES ('holidays', 1)")
            if connection.execute('PRAGMA foreign_key_check').fetchone():
                raise DatabaseError('DB 생성 중 연결 관계의 무결성 검사에 실패했습니다.')
            connection.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
