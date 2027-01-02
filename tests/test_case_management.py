"""사례 저장·마이그레이션 회귀 검사. 임시 SQLCipher DB와 합성 자료만 사용한다."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from maeumnarae.core import database as schema, live_database as live
from maeumnarae.core.case_models import (
    CaseEvidenceInput, CaseGoalInput, CaseReportInput, CaseStateInput, CaseTemplateInput,
    FollowupInput, GoalReviewInput, ReportData, ReportField,
)
from maeumnarae.core.case_schema import CASE_SCHEMA, CASE_TABLES
from maeumnarae.core.database import ConflictError, Database, DatabaseError, NotFoundError
from maeumnarae.core.dates import current_school_year
from maeumnarae.core.models import CounselingCaseInput, CounselingInput, StudentInput, ConsultationInput, TeacherInput
from maeumnarae.core.search_index import index_exists
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository, CaseTemplateRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.journals.closing_repo import ClosingRepository
from maeumnarae.repositories.journals.consultation_repo import ConsultationRepository
from maeumnarae.repositories.students.teacher_repo import TeacherRepository
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.data_management import backup_files as files, independent_backup, partial_backup
from maeumnarae.services.data_management.database_maintenance import reset_counseling_data, reset_database, soft_reset_database
from maeumnarae.services.data_management.recovery_check import check_recovery, last_recovery_check
from maeumnarae.services.data_management.restore_source import full_columns

PASSWORD = 'synthetic test password'
LEGACY_TABLES = ('students', 'student_enrollments', 'counseling_cases', 'counseling',
                 'psychological_tests', 'journal_attachments', 'transcripts', 'transcript_audio')


def seed(db):
    with db.session(write=True) as con:
        con.execute("UPDATE school_settings SET counselor_name='최초작성자'")
    for name in ('가상학생가', '가상학생나'):
        StudentRepository(db).create(StudentInput(name=name, grade=1, classroom='가'))
    cases = CaseRepository(db)
    cases.save(CounselingCaseInput(student_id=1, title='동명', intake_html='  <b>접수원문</b> ',
                                   report_html='<p>개념원문 &amp; 그대로</p>\n', closing_html=' 종결원문  '))
    for student in (1, 2):
        cases.save(CounselingCaseInput(student_id=student, title='동명'))
    for case, student in enumerate((1, 1, 2), 1):
        CounselingRepository(db).create(CounselingInput(
            student_id=student, case_id=case, title='회기', starts_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            private_note_html='비밀표식', status='completed'))
    with db.session(write=True) as con:
        con.execute("""INSERT INTO psychological_tests(student_id,title,test_date,created_at,updated_at)
                       SELECT id,'검사','2026-01-01',created_at,updated_at FROM students ORDER BY id""")
        con.execute("""INSERT INTO journal_attachments(counseling_id,filename,content,created_at)
                       SELECT id,'a.txt',?,created_at FROM counseling WHERE id=1""", (b'attachment',))
        con.execute("INSERT INTO transcripts(counseling_id,filename,roles,segments) VALUES(1,'a.wav','{}','[]')")
        con.execute('INSERT INTO transcript_audio VALUES(1,0,?)', (b'audio',))
        con.execute("UPDATE school_settings SET counselor_name='다음작성자'")


def snapshot(db, tables=LEGACY_TABLES):
    with db.session() as con:
        return {table: [tuple(row) for row in con.execute(f'SELECT * FROM "{table}" ORDER BY rowid')]
                for table in tables}


class DatabaseTest(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def open(self, name='source', *, create=True, legacy=False):
        db = live.open_live_database(PASSWORD, self.root / name / 'test.db', create=create, legacy=legacy)
        self.addCleanup(db.lock)
        return db

    def v11(self, *, legacy=True):
        # dc6e27a의 65개 DDL은 그대로 유지한다. 학년도 기본값만 검사 시점에 맞춰 정규화한다.
        ddl = schema.SCHEMA[:65]
        # 현재 초기화 코드가 필요로 하는 v17 열은 초기화 직후 제거해 v11 구조를 재현한다.
        old = tuple(sql.split(',\n        counselor_role TEXT')[0] + '\n    )'
                    if sql.startswith('CREATE TABLE school_settings (') else sql for sql in ddl)
        normalized = repr(old).replace(f'school_year INTEGER NOT NULL DEFAULT {current_school_year()}',
                                       'school_year INTEGER NOT NULL DEFAULT 2026')
        self.assertEqual(hashlib.sha256(normalized.encode()).hexdigest(),
                         'e8fff89f2747ebab497aa80eb4c50bad1cb7251f3e7c58c1b055d8af7b162e7e')
        with patch.multiple(schema, SCHEMA=ddl, SCHEMA_VERSION=11, GOOGLE_API_SCHEMA=()), patch.object(live, 'SCHEMA_VERSION', 11):
            db = self.open('v11', legacy=legacy)
            with db.session(write=True) as con:
                con.execute('ALTER TABLE school_settings DROP COLUMN counselor_role')
            seed(db)
            return db, snapshot(db)

    def integrity(self, db):
        with db.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], schema.SCHEMA_VERSION)
            self.assertFalse(con.execute('PRAGMA foreign_key_check').fetchall())
            self.assertTrue(set(CASE_TABLES) <= partial_backup._check_schema(con))

    def upgraded_v11(self):
        db, before = self.v11()
        db.initialize()
        self.integrity(db)
        self.assertEqual(snapshot(db), before)
        return db

    def check_local_backups(self, source, target, kind, tables):
        """이관 후 기록한 자료를 전체와 부분 형식 2·3에서 같은 열 순서로 복원한다."""
        before = snapshot(source, tables)
        packed = self.root / 'partial.db'
        packed.write_bytes(partial_backup.create_partial_backup(source, kind))
        paths = (files.create_local_backup(source), packed, files.create_local_backup(source, kind=kind))
        for scope, path in zip(('full', kind, kind), paths):
            with self.subTest(path=path.name):
                plan = files.prepare_restore(target, path, PASSWORD, expected_kind=scope)
                try:
                    self.assertEqual(plan.summary['schema_version'], schema.SCHEMA_VERSION)
                    self.integrity(plan.candidate)
                    self.assertEqual(snapshot(plan.candidate, tables), before)
                finally:
                    plan.close()


class MigrationTests(DatabaseTest):
    def test_v11_and_fresh_database_share_one_case_schema(self):
        self.assertEqual(schema.SCHEMA_VERSION, 19)
        self.assertEqual(schema.BACKUP_SCHEMA_VERSIONS, tuple(range(9, 20)))
        self.assertEqual(set(full_columns(19)) - set(full_columns(11)), set(files.CASE_LABELS))
        self.assertEqual(set(full_columns(19)) - set(full_columns(18)), {'case_goal_changes'})
        self.assertEqual(len(CASE_TABLES), 12)
        self.assertEqual(sum(sql.startswith('CREATE TABLE ') for sql in CASE_SCHEMA), len(CASE_TABLES))
        self.assertTrue(all(sql.startswith('CREATE ') for sql in CASE_SCHEMA))
        fresh = self.open(legacy=True)
        upgraded = self.upgraded_v11()
        query = 'SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name'
        with fresh.session() as left, upgraded.session() as right:
            def objects(con):
                return [(kind, name, table, ' '.join((sql or '').split()).replace(' )', ')'))
                        for kind, name, table, sql in con.execute(query)]
            self.assertEqual(objects(left), objects(right))

    def test_goal_change_v18_upgrade_and_older_backups(self):
        from maeumnarae.services.data_management import database_maintenance, partial_backup_files

        tables = ('case_goals', 'case_goal_reviews')
        old_schema = tuple(sql for sql in schema.SCHEMA if sql not in schema.GOAL_CHANGE_SCHEMA)
        for legacy in (True, False):
            name = f'goals18-{legacy}'
            with patch.object(schema, 'SCHEMA_VERSION', 18), patch.object(live, 'SCHEMA_VERSION', 18):
                old = self.open(name, legacy=legacy)
                seed(old)
                repo = CaseDataRepository(old, CaseRepository(old).summaries(1)[-1])
                goal = repo.save_goal(CaseGoalInput(goal='기존목표', evaluation='ten', direction='lower', target='0'))
                review = repo.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                           counseling_id=1, evaluator='client', score=0))
                with old.session(write=True) as con:
                    con.execute("UPDATE case_goals SET goal='예전수정',revision=2")
                    self.assertFalse(con.execute("SELECT 1 FROM sqlite_master WHERE name='case_goal_changes'").fetchone())
                before = snapshot(old, tables)
                if legacy:
                    with patch.multiple(partial_backup, COLUMNS=full_columns(18), SCHEMA_VERSION=18), \
                            patch.multiple(independent_backup, SCHEMA=old_schema, SCHEMA_VERSION=18), \
                            patch.object(database_maintenance, 'SCHEMA_VERSION', 18), \
                            patch.object(partial_backup_files, 'SCHEMA_VERSION', 18):
                        paths = [files.create_local_backup(old),
                                 files.create_local_backup(old, kind='counseling_school'), self.root / 'goals18.db']
                        paths[-1].write_bytes(partial_backup.create_partial_backup(old, 'counseling_school'))
                old.lock()
            upgraded = self.open(name, legacy=legacy, create=False)
            self.integrity(upgraded)
            self.assertEqual(snapshot(upgraded, tables), before)
            repo = CaseDataRepository(upgraded, CaseRepository(upgraded).summaries(1)[-1])
            self.assertFalse(repo.goal_detail(goal.id)[0].changes)
            repo.save_goal(CaseGoalInput(goal='업그레이드 후'), goal.id, revision=2, reason='기록 시작')
            self.assertEqual(repo.reviews(goal.id), [review])
            change, = repo.goal_detail(goal.id)[0].changes
            self.assertEqual(change.before.goal, '예전수정')
            if legacy:
                for path, kind in zip(paths, ('full', 'counseling_school', 'counseling_school')):
                    plan = files.prepare_restore(upgraded, path, PASSWORD, expected_kind=kind)
                    try:
                        self.integrity(plan.candidate)
                        self.assertEqual(snapshot(plan.candidate, tables), before)
                        self.assertIn('목표 변경 이력 1건', plan.summary['description'])
                        self.assertFalse(snapshot(plan.candidate, ['case_goal_changes'])['case_goal_changes'])
                    finally:
                        plan.close()

    def test_incomplete_v12_cannot_be_opened_as_current(self):
        for legacy in (True, False):
            name = f'incomplete-{legacy}'
            with self.subTest(legacy=legacy):
                with patch.multiple(schema, SCHEMA_VERSION=12, GOOGLE_API_SCHEMA=()), patch.object(live, 'SCHEMA_VERSION', 12):
                    db = self.open(name, legacy=legacy)
                    seed(db)
                    before = snapshot(db)
                    with db.session(write=True) as con:
                        con.execute('DROP TABLE case_consultations')
                        con.execute('DROP TABLE case_diagrams')
                    with self.assertRaises(DatabaseError):
                        db.initialize()
                    self.assertEqual(snapshot(db), before)
                db.lock()
                with self.assertRaises(DatabaseError):
                    self.open(name, legacy=legacy, create=False)

    def test_v11_keyslot_rollback_and_retry(self):
        db, before = self.v11(legacy=False)
        binding = db._binding
        with patch.object(schema, 'CASE_SCHEMA', (*CASE_SCHEMA, CASE_SCHEMA[-1])):
            with self.assertRaises(DatabaseError):
                db.initialize()
        with patch.object(schema, 'SCHEMA_VERSION', 11), db.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], 11)
            self.assertFalse(set(CASE_TABLES).intersection(r[0] for r in con.execute('SELECT name FROM sqlite_master')))
        db.lock()
        upgraded = self.open('v11', create=False)
        self.assertEqual(upgraded._binding, binding)
        self.assertEqual(snapshot(upgraded), before)
        self.integrity(upgraded)

    def test_preserve_cases_and_links(self):
        db = self.open()
        seed(db)
        before = snapshot(db)
        search = SearchRepository(db)
        self.assertEqual([hit.record_id for hit in search.search('종결원문')], [1])
        self.assertFalse(search.search('비밀표식'))
        db.initialize()
        db.initialize()
        self.assertEqual(snapshot(db), before)
        self.assertEqual(CaseRepository(db).list(1)[1].author, '최초작성자')
        self.integrity(db)
        self.assertFalse(any(snapshot(db, CASE_TABLES).values()))

    def test_reject_future_version(self):
        db = self.open(legacy=True)
        with db.session(write=True) as con:
            con.execute(f'PRAGMA user_version={schema.SCHEMA_VERSION + 1}')
        with self.assertRaises(DatabaseError):
            db.initialize()
        with db.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], schema.SCHEMA_VERSION + 1)

    def test_v11_legacy_and_keyslots(self):
        for legacy in (True, False):
            with self.subTest(legacy=legacy), TemporaryDirectory(dir=self.root) as folder:
                self.root = Path(folder)
                db, before = self.v11(legacy=legacy)
                binding = db._binding
                db.lock()
                db = self.open('v11', legacy=legacy, create=False)
                self.assertEqual(binding, db._binding)
                self.integrity(db)
                self.assertEqual(snapshot(db), before)
                self.assertFalse(any(snapshot(db, CASE_TABLES).values()))
                with db.session() as con:
                    self.assertFalse(index_exists(con))
                self.assertEqual(len(SearchRepository(db).search('개념원문')), 1)
                db.initialize()
                self.assertEqual(snapshot(db), before)
                with db.session() as con:
                    self.assertTrue(index_exists(con))
                db.lock()
                self.root = self.root.parent

    def test_rollback_reopens_original_and_retries(self):
        db, before = self.v11()
        with db.session(write=True) as con:
            con.execute('CREATE TABLE search_documents(id INTEGER PRIMARY KEY)')
            con.execute("INSERT INTO search_documents VALUES(42)")
        with patch.object(schema, 'CASE_SCHEMA', (*CASE_SCHEMA, 'CREATE TABLE case_states (bad TEXT)')):
            with self.assertRaises(DatabaseError):
                db.initialize()
        db.lock()
        db = Database(PASSWORD, db.path)
        self.addCleanup(db.lock)
        self.assertEqual(snapshot(db), before)
        with db.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], 11)
            self.assertEqual(con.execute('SELECT id FROM search_documents').fetchone()[0], 42)
            self.assertFalse(set(CASE_TABLES).intersection(r[0] for r in con.execute('SELECT name FROM sqlite_master')))
        db.initialize()
        self.integrity(db)
        self.assertEqual(snapshot(db), before)

    def test_historical_versions_and_full_restore(self):
        # 초기 버전은 지원했던 열과 순서로 모사한다. 마지막 출시본은 위의 DDL 검사로 분리한다.
        source = self.open()
        seed(source)
        before = snapshot(source)
        with source.session() as incoming:
            for version in range(1, 11):
                with self.subTest(version=version):
                    db = Database(PASSWORD, self.root / f'old-{version}.db')
                    self.addCleanup(db.lock)
                    with db.session(write=True) as con:
                        for table, columns in full_columns(version).items():
                            if table in partial_backup.OPTIONAL_SCHEMAS:
                                continue
                            fields = ','.join(f'"{c}"' for c in columns)
                            ddl = fields
                            if table == 'transcripts' and version >= 8:
                                ddl = ddl.replace('"id"', '"id" INTEGER PRIMARY KEY AUTOINCREMENT')
                            if table in ('students', 'counseling_cases', 'counseling', 'consultations',
                                         'special_education_logs', 'group_counseling_logs', 'psychological_tests'):
                                ddl = ddl.replace('"id"', '"id" INTEGER PRIMARY KEY')
                            con.execute(f'CREATE TABLE "{table}" ({ddl})')
                            con.executemany(f'INSERT INTO "{table}" VALUES ({",".join("?" for _ in columns)})',
                                            incoming.execute(f'SELECT {fields} FROM "{table}"'))
                        con.execute(f'PRAGMA user_version={version}')
                    plan = files.prepare_restore(source, db.path, PASSWORD)
                    try:
                        self.integrity(plan.candidate)
                        self.assertEqual(snapshot(plan.candidate, ['counseling_cases'])['counseling_cases'],
                                         before['counseling_cases'])
                    finally:
                        plan.close()
                    db.initialize()
                    self.integrity(db)
                    self.assertEqual(snapshot(db, ['counseling_cases'])['counseling_cases'], before['counseling_cases'])
                    db.lock()


DEFINITION = (ReportField(id='memo', label='상담 기록', searchable=True),
              ReportField(id='hidden', label='정의표식'))


def report(text='현재표식', kind='closing'):
    return CaseReportInput(kind=kind, format='structured',
                           template_id='sample', template_version=1, schema_version=1,
                           data=ReportData(definition=DEFINITION, values={'memo': [text, '  공백\n'],
                                                                         'hidden': '제외표식'}))


def populate(db, marker):
    case = CaseRepository(db).list(1)[1]
    repo = CaseDataRepository(db, case)
    reports = CaseReportRepository(db, case)
    CaseTemplateRepository(db).save(CaseTemplateInput(template_id='sample', name=marker, kind='closing',
                                                      definition=DEFINITION))
    repo.save_state(CaseStateInput(status='active', status_changed_on='2026-01-01'))
    goal = repo.save_goal(CaseGoalInput(goal=marker + '목표', method='관찰', baseline='한 번', target='두 번'))
    repo.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-02', score=0,
                                     counseling_id=1, notes=marker + '평가'))
    repo.save_followup(FollowupInput(plan=marker + '계획', counseling_id=1))
    first = reports.save(report('과거표식'))
    reports.save(report(marker), revision=first.revision)
    reports.save_draft(report('임시표식'), 'session', base_revision=2)
    repo.link(CaseEvidenceInput(kind='closing', format='structured', counseling_id=1))
    repo.link(CaseEvidenceInput(test_id=1))
    return repo, reports


def seed_consultation(db):
    teacher = TeacherRepository(db).save(TeacherInput(name='가상교사'))
    return ConsultationRepository(db).save(ConsultationInput(
        teacher_id=teacher.id, title='자문표식', starts_at=datetime(2026, 1, 4, tzinfo=timezone.utc)))


class ClosingTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.other, self.case = CaseRepository(self.db).summaries(1)
        self.repo = ClosingRepository(self.db, self.case)
        self.data = CaseDataRepository(self.db, self.case)

    def session(self, status, target, method, category='개인상담'):
        return CounselingRepository(self.db).create(CounselingInput(
            student_id=1, case_id=1, status=status, counseling_target=target, category=category,
            counseling_method=method, duration_minutes=25, title='합성',
            starts_at=datetime(2099 if status == 'scheduled' else 2026, 1, 2, 16, tzinfo=timezone.utc)))

    def test_completed_dates_targets_methods_and_distinct_tests(self):
        self.session('scheduled', '학생본인', '예약표식')
        self.session('cancelled', '보호자(가족)', '취소표식')
        self.session('completed', '보호자(가족)', '전화상담')
        self.session('completed', '학부모', '전화상담')
        self.session('completed', '', '면담', '학부모상담')
        self.session('completed', '학생', '이전매체')
        self.session('completed', '학생본인', '사이버상담')
        other = CaseDataRepository(self.db, self.other)
        other.link(CaseEvidenceInput(test_id=1))
        self.assertEqual(self.repo.summary()['tests'], '')
        self.data.link(CaseEvidenceInput(test_id=1))
        self.data.link(CaseEvidenceInput(kind='intake', format='legacy_html', test_id=1))
        queries = []
        from contextlib import nullcontext
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            result = self.repo.summary()
            con.set_trace_callback(None)
        self.assertNotIn('private_note', ' '.join(queries))
        self.assertEqual((result['sessions'], result['minutes'], result['students'], result['guardians']),
                         (6, 175, 3, 3))
        self.assertEqual(result['period'], '2026-01-01 ~ 2026-01-03 (3일)')
        self.assertEqual(result['closed_on'], '2026-01-03')
        self.assertEqual(result['tests'].count('검사'), 1)
        self.assertCountEqual(result['methods'].splitlines(), ['전화상담 · 2회', '미입력 · 1회', '면담 · 1회',
                                                              '이전매체 · 1회', '사이버상담 · 1회'])
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET status='cancelled' WHERE case_id=1 AND status='completed'")
        empty = self.repo.summary()
        self.assertEqual((empty['sessions'], empty['minutes'], empty['period'], empty['closed_on']), (0, 0, '', ''))

    def test_consultation_explicit_link_conflict_and_cascade(self):
        seed_consultation(self.db)
        item, = self.repo.consultations()
        self.assertEqual(self.repo.summary()['consultations'], 0)
        self.repo.change_consultation(item)
        self.assertEqual(self.repo.summary()['consultations'], 1)
        self.assertEqual(ClosingRepository(self.db, self.other).summary()['consultations'], 0)
        with self.assertRaises(ConflictError):
            self.repo.change_consultation(item)
        self.repo.change_consultation(self.repo.consultations()[0])
        self.assertEqual(self.repo.summary()['consultations'], 0)
        self.repo.change_consultation(item)
        with self.db.session(write=True) as con:
            con.execute("UPDATE consultations SET status='cancelled'")
        self.assertEqual(self.repo.summary()['consultations'], 0)
        with self.db.session(write=True) as con:
            con.execute('DELETE FROM consultations')
        self.assertFalse(snapshot(self.db, ['case_consultations'])['case_consultations'])
        with self.assertRaises(ConflictError):
            self.repo.change_consultation(item)

    def test_goal_rows_separate_criteria_evaluators_and_unrated(self):
        from maeumnarae.services.case_management.closing import goal_rows
        goal = self.data.save_goal(CaseGoalInput(goal='발표', evaluation='ten', intervention='연습'))
        _, empty = goal_rows(self.repo.goal_history(goal.id))
        self.assertIn('평가 없음', empty[0]['criteria'])
        future = self.session('scheduled', '학생본인', '면담')
        for day, score, evaluator, session in [(1, 0, 'client', 1), (2, 9, 'client', future.id),
                                               (3, None, 'client', None), (4, 4, 'client', None),
                                               (5, 3, 'counselor', None)]:
            self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on=f'2026-01-0{day}', score=score,
                evaluator=evaluator, counseling_id=session, notes=f'근거{day}', intervention=f'개입{day}', change=f'변화{day}'))
        self.data.save_goal(CaseGoalInput(goal='발표', evaluation='narrative'), goal.id, revision=1)
        for day in (6, 7):
            self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on=f'2026-01-0{day}',
                                                   evaluator='client', notes=f'서술{day}'))
        plan, rows = goal_rows(self.repo.goal_history(goal.id))
        self.assertNotIn('개입2', plan['intervention'])
        self.assertIn('개입1', plan['intervention'])
        client, counselor, narrative = rows
        self.assertTrue(client['initial'].endswith(' · 0'))
        self.assertTrue(client['final'].endswith(' · 4'))
        self.assertIn('+4', client['change'])
        self.assertIn('미평가', client['points'])
        self.assertNotIn('근거2', client['evidence'])
        self.assertEqual(counselor['final'], '')
        self.assertIn('서술6', narrative['initial'])
        self.assertIn('서술7', narrative['final'])
        self.assertFalse(narrative['points'])


class RepositoryTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.case = CaseRepository(self.db).list(1)[1]
        self.repo = CaseDataRepository(self.db, self.case)
        self.reports = CaseReportRepository(self.db, self.case)
        self.delete = DeletionRepository(self.db).delete

    def test_summary_query_and_completed_only(self):
        from contextlib import nullcontext
        from maeumnarae.views.journals.case_progress import case_label

        cases = CaseRepository(self.db)
        for status, year in [('scheduled', 2099), ('cancelled', 2098), ('completed', 2026)]:
            CounselingRepository(self.db).create(CounselingInput(
                student_id=1, case_id=1, title='검사', status=status,
                starts_at=datetime(year, 2, 1, 16, tzinfo=timezone.utc)))
        for i in range(8):
            cases.save(CounselingCaseInput(student_id=1, title=f'신규{i}'))
        self.reports.save(report())
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            rows = cases.summaries(1)
            con.set_trace_callback(None)
        self.assertEqual(len(queries), 1)
        # 구 자유서식은 본문을 가져오지 않고 존재 여부만 판정한다.
        for field in ('intake_html', 'report_html', 'closing_html'):
            self.assertIn(f"trim(c.{field})<>''", queries[0])
        for field in ('data_json', 'content_markdown'):
            self.assertNotIn(field, queries[0])
        self.assertEqual(len(rows), 10)
        self.assertEqual((rows[0].completed_count, rows[0].last_completed), (0, None))
        self.assertEqual((rows[-1].completed_count, rows[-1].scheduled_count), (2, 1))
        self.assertIn('2026.02.02', case_label(rows[-1]))
        self.assertIn('r.review_json', queries[0])
        self.assertEqual(rows[-1].report_label('closing'), '작성 중')
        self.assertIsNone(rows[-1].status)
        self.assertIsNone(self.repo.state())

    def test_report_edits_preserve_case_state_and_check_revision(self):
        cases = CaseRepository(self.db)
        cases.save(CounselingCaseInput(student_id=1, title='신규'), report_field='intake_html',
                   register=True)
        new = cases.summaries(1)[0]
        self.assertEqual(new.status, 'intake')
        for field in ('intake_html', 'report_html', 'closing_html'):
            current = cases.summaries(1)[0]
            value = CounselingCaseInput(student_id=1, title='수정', **{field: '본문'})
            cases.save(value, new.id, field, expected=current, revision=1)
            with self.assertRaises(ConflictError):
                cases.save(value, new.id, field, expected=current, revision=1)
        row = cases.summaries(1)[0]
        self.assertEqual(row.status, 'intake')
        self.assertEqual(CaseReportRepository(self.db, row).history('closing', 'legacy_html')[0].html, '')
        with self.assertRaises(ConflictError):
            cases.save(value, new.id, 'closing_html', expected=row, revision=1)
        self.assertEqual(cases.summaries(1)[0], row)

    def test_case_filter_selection_and_dirty_journal(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from nicegui import Client, ui
        from maeumnarae.views.journals.counseling_view import CounselingView

        async def immediate(callback, *args, **kwargs):
            return callback(*args, **kwargs)

        async def exercise():
            client = Client(ui.page('/test-case-progress'))
            try:
                with client.content, patch('nicegui.ui.timer'), patch('nicegui.run.io_bound', immediate), \
                        patch('nicegui.core.loop', asyncio.get_running_loop()):
                    view = CounselingView(StudentRepository(self.db), CounselingRepository(self.db))
                    view.load_logs = AsyncMock()
                    view.build()
                    view.selected = SimpleNamespace(id=1)
                    await view.load_cases()
                    self.assertEqual(view.selected_case.id, 2)
                    self.assertTrue(all('미작성' in b.text for b in view.report_buttons))
                    self.assertIn('개념화 미작성', view.case_select.options[2])
                    view.case_filter.set_value('active')
                    await asyncio.sleep(0)
                    self.assertEqual(list(view.case_options), [1])
                    self.assertEqual(view.case_select.value, 1)
                    self.assertTrue(all('작성 중' in b.text for b in view.report_buttons))
                    view.editor_fields = {'title': SimpleNamespace(value='미저장')}
                    with patch('maeumnarae.views.journals.counseling_view.confirm_discard', return_value=False):
                        view.case_filter.set_value('closed')
                        await asyncio.sleep(0)
                    self.assertEqual(view.case_filter.value, 'active')
                    self.assertTrue(view.editor_dirty())
                    view.clear_editor()
                    view.case_filter.set_value('closed')
                    await asyncio.sleep(0)
                    self.assertEqual(list(view.case_options), [2])
                    await view.change_state(view.selected_case, 'active')
                    self.assertEqual(view.case_filter.value, 'all')
                    self.assertEqual(view.selected_case.id, 2)
                    self.assertIn('진행 중', view.case_select.options[2])
                    self.assertTrue(view.add.enabled)
            finally:
                client.delete()

        for case in CaseRepository(self.db).summaries(1):
            state = CaseStateInput(status='closed' if case.id == 2 else 'active', status_changed_on='2026-01-01')
            CaseDataRepository(self.db, case).save_state(state)
        asyncio.run(exercise())

    def test_step2_transition_and_reopen(self):
        from maeumnarae.views.journals.case_progress import transition

        cases = CaseRepository(self.db)
        tables = (*LEGACY_TABLES, 'case_reports', 'case_report_versions')
        before = snapshot(self.db, tables)
        for status in ('intake', 'active', 'paused', 'closed', 'follow_up', 'closed', 'active'):
            current = cases.summaries(1)[-1]
            value = transition(current, status)
            self.repo.save_state(value, revision=current.revision)
            with self.assertRaises(ConflictError):
                self.repo.save_state(value, revision=current.revision)
            row = cases.summaries(1)[-1]
            self.assertEqual(row.status, status)
            self.assertEqual(row.closed_on is not None, status in ('closed', 'follow_up'))
        self.assertEqual(snapshot(self.db, tables), before)

    def test_state_crud_conflict_and_no_inference(self):
        before = snapshot(self.db)
        self.assertIsNone(self.repo.state())
        with self.assertRaises(ValueError):
            CaseStateInput(started_on='2026-01-02', closed_on='2026-01-01')
        with self.assertRaises(ValueError):
            CaseStateInput(status='closed')
        state = self.repo.save_state(CaseStateInput(started_on='2026-01-01'))
        self.assertIsNone(state.status)
        self.assertEqual(state, self.repo.state())
        closed = CaseStateInput(status='closed', status_changed_on='2026-01-03',
                                started_on='2026-01-01', closed_on='2026-01-02')
        self.repo.save_state(closed, revision=state.revision)
        with self.assertRaises(ConflictError):
            self.repo.save_state(state, revision=state.revision)
        self.assertEqual(self.repo.state().status, 'closed')
        self.assertEqual(snapshot(self.db), before)
        self.repo.delete_state(2)
        self.assertIsNone(self.repo.state())

    def test_report_sources_history_and_legacy_edit(self):
        before = snapshot(self.db)
        for kind, field in (('intake', 'intake_html'), ('formulation', 'report_html'), ('closing', 'closing_html')):
            original = self.reports.get(kind, 'legacy_html')
            self.assertEqual(original.html, getattr(self.case, field))
            self.assertNotIn('status', original.model_dump())
            self.assertIsNone(self.reports.get(kind, 'structured'))
            self.assertEqual(self.reports.save(original, revision=1), original)
            first = self.reports.save(report(kind=kind))
            self.assertEqual(first.data.values['memo'][1], '  공백\n')
            second = self.reports.save(report('수정본', kind), revision=1)
            with self.assertRaises(ConflictError):
                self.reports.save(first, revision=1)
            self.assertEqual(self.reports.get(kind, 'structured'), second)
            self.assertEqual(self.reports.history(kind, 'structured'), [first])
        self.assertEqual(snapshot(self.db), before)
        self.assertIsNone(self.repo.state())
        cases = CaseRepository(self.db)
        updated = cases.save(self.case.model_copy(update={'title': '제목'}), 1)
        self.assertEqual(len(self.reports.history('formulation', 'legacy_html')), 0)
        cases.save(updated.model_copy(update={'report_html': ' 새 본문 '}), 1)
        history = self.reports.history('formulation', 'legacy_html')
        self.assertEqual([row.html for row in history], [self.case.report_html])
        self.assertEqual(self.reports.get('formulation', 'legacy_html').html, ' 새 본문 ')
        self.assertEqual(self.reports.get('closing', 'legacy_html').html, self.case.closing_html)
        self.assertEqual(self.reports.get('formulation', 'structured').revision, 2)
        self.reports.delete_structured('formulation', 2)
        self.assertIsNone(self.reports.get('formulation', 'structured'))
        self.assertEqual(self.reports.save(report(kind='formulation')).revision, 3)
        self.assertEqual(len(self.reports.history('formulation', 'structured')), 2)

    def test_draft_sessions_and_transactional_save(self):
        repo = self.reports
        first = repo.save_draft(report(), 'a', base_revision=0)
        other = repo.save_draft(report('다른초안'), 'b', base_revision=0)
        second = repo.save_draft(report('수정초안'), 'a', base_revision=0, revision=first.revision)
        with self.assertRaises(ConflictError):
            repo.save(report(), draft=first)
        self.assertIsNone(repo.get('closing', 'structured'))
        repo.save(report(), draft=second)
        self.assertEqual(repo.drafts('closing', 'structured'), [other])
        with self.assertRaises(ConflictError):
            repo.save(report(), draft=other, revision=1)
        repo.discard('closing', 'structured', 'b', 1)
        self.assertFalse(repo.drafts('closing', 'structured'))
        original = repo.get('intake', 'legacy_html')
        draft = repo.save_draft(original.model_copy(update={'html': '임시'}), 'a', base_revision=1)
        self.assertEqual(draft.html, '임시')
        self.assertEqual(repo.get('intake', 'legacy_html'), original)

    def test_template_and_json_validation(self):
        repo = CaseTemplateRepository(self.db)
        t = repo.save(CaseTemplateInput(template_id='sample', name='기본', kind='closing', definition=DEFINITION))
        stored = self.reports.save(report())
        repo.save(t.model_copy(update={'name': '수정', 'definition': ()}), version=t.template_version)
        self.assertEqual(repo.list()[0].template_version, 2)
        with self.assertRaises(ConflictError):
            repo.delete('sample', 1)
        repo.delete('sample', 2)
        self.assertEqual(repo.list(), [])
        self.assertEqual(self.reports.get('closing', 'structured'), stored)
        for changes in ({'schema_version': 2}, {'html': '중복 원본'}, {'template_version': 0},
                        {'format': 'legacy_html'}, {'data': {'definition': [], 'values': {'a': 'x'}}}):
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                CaseReportInput.model_validate({**report().model_dump(), **changes})
        with self.assertRaises(ValueError):
            ReportData(definition=DEFINITION * 2, values={})
        with self.assertRaises(ValueError):
            ReportData(definition=DEFINITION, values={'memo': ['가' * 100001, '나' * 100000]})

    def test_goals_reviews_and_plans(self):
        repo = self.repo
        g = repo.save_goal(CaseGoalInput(goal='첫 목표', scale='회'))
        review = GoalReviewInput(goal_id=g.id, reviewed_on='2026-01-02')
        unmeasured = repo.save_review(review)
        zero = repo.save_review(review.model_copy(update={'score': 0}))
        self.assertEqual([r.score for r in repo.reviews(g.id)], [0, None])
        repo.save_goal(CaseGoalInput(goal='새 목표', scale='일'), g.id, revision=1)
        self.assertEqual(repo.goals()[0].scale, '일')
        edited = repo.save_review(review.model_copy(update={'notes': '진행'}), zero.id, revision=1)
        self.assertEqual(edited.criteria.scale, '회')
        with self.assertRaises(ConflictError):
            repo.delete_goal(g.id, 2)
        repo.delete_review(zero.id, 2)
        repo.delete_review(unmeasured.id, 1)
        repo.delete_goal(g.id, 2)
        self.assertFalse(repo.goals())
        plan = repo.save_followup(FollowupInput(plan='확인'))
        repo.save_followup(FollowupInput(planned_on='2026-05-01'), plan.id, revision=1)
        self.assertEqual(repo.followups()[0].revision, 2)
        repo.delete_followup(plan.id, 2)
        self.assertFalse(repo.followups())
        evidence = repo.link(CaseEvidenceInput(counseling_id=1))
        repo.unlink(evidence.id)
        self.assertFalse(repo.evidence())
        self.assertEqual(len(snapshot(self.db)['counseling']), 3)

    def test_wrong_student_case_and_reused_id(self):
        wrong = self.case.model_copy(update={'student_id': 2})
        with self.assertRaises(NotFoundError):
            CaseReportRepository(self.db, wrong).get('intake', 'legacy_html')
        with self.assertRaises(NotFoundError):
            CaseDataRepository(self.db, wrong).save_state(CaseStateInput())
        other = CaseDataRepository(self.db, CaseRepository(self.db).list(1)[0])
        goal = other.save_goal(CaseGoalInput(goal='다른 사례'))
        with self.assertRaises(ConflictError):
            self.repo.save_goal(CaseGoalInput(goal='변경'), goal.id, revision=1)
        with self.assertRaises(NotFoundError):
            self.repo.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01'))
        with self.assertRaises(NotFoundError):
            self.repo.link(CaseEvidenceInput(test_id=2))
        for journal in (2, 3):
            with self.assertRaises(NotFoundError):
                self.repo.link(CaseEvidenceInput(counseling_id=journal))
            with self.assertRaises(NotFoundError):
                self.repo.save_followup(FollowupInput(plan='확인', counseling_id=journal))
        last = CaseRepository(self.db).list(2)[0]
        stale = CaseDataRepository(self.db, last)
        self.delete('case', last.id)
        new = CaseRepository(self.db).save(CounselingCaseInput(student_id=2, title='동명'))
        self.assertEqual(new.id, last.id)
        with self.assertRaises(NotFoundError):
            stale.save_goal(CaseGoalInput(goal='늦은 응답'))

    def test_evidence_on_unmodified_legacy_report(self):
        before = snapshot(self.db)
        self.repo.link(CaseEvidenceInput(kind='intake', format='legacy_html', test_id=1))
        self.assertEqual(self.reports.get('intake', 'legacy_html').html, self.case.intake_html)
        self.assertFalse(self.reports.history('intake', 'legacy_html'))
        self.assertEqual(snapshot(self.db), before)
        with self.assertRaises(NotFoundError):
            self.repo.link(CaseEvidenceInput(kind='closing', format='structured', test_id=1))
        other = CaseReportRepository(self.db, CaseRepository(self.db).list(1)[0])
        with self.assertRaises(NotFoundError):
            self.reports.save(other.save(report()))
        with self.assertRaises(NotFoundError):
            self.reports.save_draft(other.get('closing', 'structured'), 'a', base_revision=0)

    def test_constraints_and_source_deletion(self):
        repo, reports = populate(self.db, '원본')
        for sql in ('UPDATE case_goal_reviews SET counseling_id=2', 'UPDATE case_goal_reviews SET case_id=2',
                    'UPDATE case_followups SET counseling_id=3', 'UPDATE case_evidence SET test_id=2 WHERE test_id=1',
                    'UPDATE counseling SET case_id=2 WHERE id=1', 'UPDATE psychological_tests SET student_id=2 WHERE id=1',
                    'UPDATE case_reports SET case_id=2', "UPDATE case_reports SET data_json='bad'",
                    "UPDATE case_states SET status='unknown'"):
            with self.subTest(sql=sql), self.assertRaises(ConflictError), self.db.session(write=True) as con:
                con.execute(sql)
        self.delete('counseling', 1)
        self.assertIsNone(repo.reviews(1)[0].counseling_id)
        self.assertIsNone(repo.followups()[0].counseling_id)
        self.assertEqual(len(repo.evidence()), 1)
        self.delete('test', 1)
        self.assertFalse(repo.evidence())
        self.assertEqual(reports.get('closing', 'structured').revision, 2)
        self.integrity(self.db)

    def test_search_triggers_privacy_and_rollback(self):
        search = SearchRepository(self.db)
        search.rebuild()
        repo, reports = populate(self.db, '현재표식')
        for phrase in ('현재표식', '현재', '목표', '평가'):
            self.assertEqual([(h.record_id, h.owner_id) for h in search.search(phrase)], [(1, 1)])
        for phrase in ('임시표식', '과거표식', '제외표식', '정의표식', '비밀표식', 'sample', 'schema_version'):
            self.assertFalse(search.search(phrase))
        with self.assertRaises(RuntimeError), self.db.session(write=True) as con:
            con.execute("UPDATE case_goals SET goal='롤백표식'")
            raise RuntimeError
        self.assertFalse(search.search('롤백표식'))
        with self.db.session(write=True) as con:
            con.execute("UPDATE students SET name='새이름' WHERE id=1")
        self.assertEqual(search.search('새이름 평가')[0].record_id, 1)
        repo.delete_review(1, 1)
        self.assertFalse(search.search('평가'))
        repo.delete_goal(1, 1)
        self.assertFalse(search.search('목표'))
        reports.save(report('최종표식'), revision=2)
        self.assertFalse(search.search('현재표식'))
        self.assertTrue(search.search('최종표식'))
        search.rebuild()
        self.assertTrue(search.search('최종표식'))
        reports.delete_structured('closing', 3)
        self.assertFalse(search.search('최종표식'))
        self.db.lock()
        with self.assertRaises(DatabaseError):
            reports.get('closing', 'structured')

    def test_deletion_cascades_and_reset(self):
        populate(self.db, '현재표식')
        search = SearchRepository(self.db)
        search.rebuild()
        other = CaseDataRepository(self.db, CaseRepository(self.db).list(1)[0])
        other.save_goal(CaseGoalInput(goal='다른목표'))
        self.delete('case', 1)
        self.assertFalse(search.search('현재표식'))
        self.assertEqual(len(other.goals()), 1)
        self.assertEqual(len(snapshot(self.db)['psychological_tests']), 2)
        self.assertEqual(len(snapshot(self.db)['transcript_audio']), 1)
        self.delete('student', 1)
        self.assertEqual(len(CaseRepository(self.db).list(2)), 1)
        self.assertFalse(any(snapshot(self.db, CASE_TABLES.keys() - {'case_templates'}).values()))
        self.integrity(self.db)
        CaseDataRepository(self.db, CaseRepository(self.db).list(2)[0]).save_goal(CaseGoalInput(goal='잔여목표'))
        reset_counseling_data(self.db)
        db = self.open(create=False)
        self.assertFalse(any(snapshot(db, CASE_TABLES.keys() - {'case_templates'}).values()))
        self.assertEqual(len(CaseTemplateRepository(db).list()), 1)
        self.integrity(db)

    def test_handover_keeps_completed_data(self):
        populate(self.db, '인수인계')
        before = snapshot(self.db, CASE_TABLES.keys() - {'case_templates'})
        soft_reset_database(self.db, '후임자')
        db = self.open(create=False)
        self.assertFalse(CaseTemplateRepository(db).list())
        self.assertEqual(snapshot(db, before), before)
        self.integrity(db)


class BackupTests(DatabaseTest):
    def target(self, kind):
        db = live.open_live_database(PASSWORD, self.root / kind / 'test.db', create=True,
                                     recovery_material=live.issue_recovery_material(PASSWORD))
        self.addCleanup(db.lock)
        seed(db)
        populate(db, '대상표식')
        SearchRepository(db).rebuild()
        return db

    def test_independent_round_trip_and_safety_copy(self):
        from maeumnarae.core.report_forms import FormData
        from maeumnarae.services.case_management.closing import CLOSING

        source = self.open()
        seed(source)
        repo, reports = populate(source, '원본표식')
        seed_consultation(source)
        closing = ClosingRepository(source, CaseRepository(source).summaries(1)[-1])
        closing.change_consultation(closing.consultations()[0])
        other = ClosingRepository(source, CaseRepository(source).summaries(1)[0])
        data = FormData.new(CLOSING).updated(dict(other.summary(), outcomes=[{'points': '1회기 = 0'}]))
        other.save(CaseReportInput.from_form(data))
        goal = repo.save_goal(CaseGoalInput(goal='빈도', evaluation='frequency', target='0', scale='주간',
                                            status='revised', direction='lower', indicator='늦은 횟수'))
        repo.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01', evaluator='client',
                                         score=0, intervention='개입', change='변화', next_plan='다음 계획'))
        repo.save_goal(goal.model_copy(update={'target': '1'}), goal.id, revision=1, reason='기준 조정')
        repo.save_goal(CaseGoalInput(goal='세부과제'), goal.id, revision=2, action='subgoal')
        original = reports.get('intake', 'legacy_html')
        reports.save_draft(original.model_copy(update={'html': '자유서식 임시표식'}), 'a', base_revision=1)
        cases = CaseRepository(source)
        cases.save(cases.list(1)[1].model_copy(update={'intake_html': '변경원문'}), 1, 'intake_html')
        SearchRepository(source).rebuild()
        tables = (*LEGACY_TABLES, *CASE_TABLES)
        incoming = snapshot(source, tables)
        for kind in ('full', 'counseling_school', 'personal'):
            with self.subTest(kind=kind):
                target = self.target(kind)
                current = CaseDataRepository(target, CaseRepository(target).list(1)[1])
                current.save_goal(CaseGoalInput(goal='대상표식 수정'), 1, revision=1, reason='대상 변경 사유')
                before = snapshot(target, tables)
                path = independent_backup.create(source, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
                plan = files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
                self.assertEqual(plan.summary['schema_version'], schema.SCHEMA_VERSION)
                self.assertEqual('보고서 이력' in plan.summary['counts'], kind != 'personal')
                with plan.candidate.session() as con:
                    self.assertFalse(index_exists(con))
                backup = files.apply_restore(target, plan, current_password=PASSWORD)
                self.assertTrue(target.is_locked)
                db = self.open(kind, create=False)
                self.integrity(db)
                actual = snapshot(db, tables)
                for table in tables:
                    replaced = kind == 'full' or (kind == 'personal') == (table == 'case_templates')
                    self.assertEqual(actual[table], (incoming if replaced else before)[table], table)
                safety = files.prepare_restore(db, backup, independent_backup.managed_credential(db))
                try:
                    self.assertEqual(snapshot(safety.candidate, tables), before)
                finally:
                    safety.close()
                search = SearchRepository(db)
                self.assertEqual(bool(search.search('원본표식')), kind != 'personal')
                self.assertEqual(bool(search.search('대상표식')), kind == 'personal')
                self.assertFalse(search.search('임시표식'))
                DeletionRepository(db).delete('case', 1)
                self.assertFalse(search.search('표식', scopes=['individual']))
                self.integrity(db)
                db.lock()
        # Windows에서는 열려 있는 세션의 잠금 파일을 읽을 수 없다.
        source.lock()
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotIn('원본표식'.encode(), path.read_bytes())

    def test_full_reset_then_initial_restore_and_check_privacy(self):
        material = live.issue_recovery_material(PASSWORD)
        db = live.open_live_database(PASSWORD, self.root / 'source' / 'test.db', create=True, recovery_material=material)
        self.addCleanup(db.lock)
        seed(db)
        populate(db, '원본표식')
        before = snapshot(db, (*LEGACY_TABLES, *CASE_TABLES))
        backup = reset_database(db)
        self.assertTrue(db.is_locked)
        target = Database('context', db.path)
        plan = files.prepare_restore(target, backup, material[1], recovery=True, allow_missing=True, initial=True)
        files.apply_restore(target, plan, new_password=PASSWORD)
        restored = self.open(create=False)
        self.assertEqual(snapshot(restored, before), before)
        checked = check_recovery(restored, backup, material[1], recovery=True)
        self.assertTrue(checked['success'])
        self.assertEqual(checked['summary']['counts']['상담 목표'], 1)
        self.assertNotIn('summary', last_recovery_check(restored))

    def test_v12_full_and_partial_preserve_status_and_consultations(self):
        source = self.upgraded_v11()
        repo, _ = populate(source, '원본표식')
        repo.save_state(CaseStateInput(status='paused', status_changed_on='2026-01-02'), revision=1)
        seed_consultation(source)
        closing = ClosingRepository(source, CaseRepository(source).summaries(1)[-1])
        closing.change_consultation(closing.consultations()[0])
        self.check_local_backups(source, self.open(), 'counseling_school',
                                 (*LEGACY_TABLES, 'consultations', *sorted(CASE_TABLES.keys() - {'case_templates'})))

    def test_v11_replaces_selected_scope_even_when_ids_match(self):
        from maeumnarae.services.data_management import partial_backup_files

        old, before = self.v11()
        # 변경 전의 두 부분 백업 형식을 재현한다. 구버전에는 사례 확장 표 자체가 없다.
        with patch.multiple(partial_backup, COLUMNS=full_columns(11), SCHEMA_VERSION=11,
                            PERSONAL=partial_backup.PERSONAL - {'case_templates'}), \
                patch.object(partial_backup_files, 'SCHEMA_VERSION', 11):
            paths = {'full': files.create_managed_backup(old, 'manual', allow_legacy=True)}
            for kind in ('personal', 'counseling_school'):
                paths[kind] = files.create_local_backup(old, kind=kind)
                path = self.root / f'v2-{kind}.db'
                path.write_bytes(partial_backup.create_partial_backup(old, kind))
                paths['v2-' + kind] = path
        for name, path in paths.items():
            with self.subTest(name=name):
                kind = name.removeprefix('v2-')
                target = self.target(name)
                seed_consultation(target)
                closing = ClosingRepository(target, CaseRepository(target).summaries(1)[-1])
                closing.change_consultation(closing.consultations()[0])
                existing = snapshot(target, CASE_TABLES)
                plan = files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
                self.assertEqual(plan.summary['schema_version'], 11)
                self.assertEqual('상담 목표 1건' in plan.summary['description'], kind != 'personal')
                self.assertEqual('사례별 자문 연결 1건' in plan.summary['description'], kind != 'personal')
                self.assertEqual('사례 서식 1건' in plan.summary['description'], kind != 'counseling_school')
                files.apply_restore(target, plan, current_password=PASSWORD)
                db = self.open(name, create=False)
                self.integrity(db)
                if kind != 'personal':
                    self.assertEqual(snapshot(db), before)
                for table, rows in snapshot(db, CASE_TABLES).items():
                    keep = (kind == 'personal' and table != 'case_templates' or
                            kind == 'counseling_school' and table == 'case_templates')
                    self.assertEqual(rows, existing[table] if keep else [], table)
                self.assertEqual(bool(SearchRepository(db).search('대상표식')), kind == 'personal')

    def test_legacy_v1_v2_and_v3_versions(self):
        source = self.open(legacy=True)
        seed(source)
        payload = partial_backup.create_partial_backup(source, 'counseling_school')
        for version in range(5, 12):
            with self.subTest(version=version):
                path = self.root / f'partial-{version}.db'
                path.write_bytes(payload)
                db = Database(PASSWORD, path)
                with db.session(write=True) as con:
                    data = json.loads(con.execute('SELECT payload FROM partial_backup').fetchone()[0])
                    for table in (*CASE_TABLES, 'student_genograms'):
                        data.pop(table, None)
                    if version < 11:
                        for row in data['student_enrollments']:
                            row.pop()
                    if version < 10:
                        for row in data['students']:
                            row.pop()
                    if version == 5:
                        del data['transcripts'], data['transcript_audio']
                        con.execute('DROP TABLE transcript_audio')
                    elif version < 9:
                        data['transcripts'][0] = data['transcripts'][0][:6 if version == 6 else 7]
                    con.execute('UPDATE partial_backup SET version=?,schema_version=?,payload=?',
                                (1 if version == 5 else 2, version, json.dumps(data)))
                db.lock()
                plan = files.prepare_restore(source, path, PASSWORD, expected_kind='counseling_school')
                try:
                    self.integrity(plan.candidate)
                    self.assertEqual(CaseRepository(plan.candidate).list(1), CaseRepository(source).list(1))
                finally:
                    plan.close()
        for version in (9, 10):
            with self.subTest(rows=version):
                path = files.create_local_backup(source, kind='counseling_school')
                db = Database(PASSWORD, path)
                with db.session(write=True) as con:
                    manifest = json.loads(con.execute('SELECT payload FROM partial_backup').fetchone()[0])
                    for table in (*CASE_TABLES, 'student_genograms'):
                        manifest.pop(table, None)
                    con.execute('UPDATE partial_backup SET schema_version=?,payload=?', (version, json.dumps(manifest)))
                    for table in ('student_enrollments', 'students') if version == 9 else ('student_enrollments',):
                        con.execute("UPDATE partial_rows SET payload=json_remove(payload,'$[#-1]') WHERE table_name=?",
                                    (table,))
                db.lock()
                plan = files.prepare_restore(source, path, PASSWORD, expected_kind='counseling_school')
                self.integrity(plan.candidate)
                plan.close()

    def test_reject_missing_tables_and_out_of_version_records(self):
        source = self.open(legacy=True)
        seed(source)
        before = snapshot(source)
        path = files.create_local_backup(source)
        db = Database(PASSWORD, path)
        with db.session(write=True) as con:
            con.execute('DROP TABLE case_states')
        db.lock()
        with self.assertRaises(DatabaseError):
            files.prepare_restore(source, path, PASSWORD)
        for kind, table in (('personal', 'case_templates'), ('counseling_school', 'case_states')):
            for version in (2, 3):
                with self.subTest(kind=kind, version=version):
                    if version == 2:
                        path = self.root / f'partial-{kind}.db'
                        path.write_bytes(partial_backup.create_partial_backup(source, kind))
                    else:
                        path = files.create_local_backup(source, kind=kind)
                    db = Database(PASSWORD, path)
                    with db.session(write=True) as con:
                        payload = json.loads(con.execute('SELECT payload FROM partial_backup').fetchone()[0])
                        missing = dict(payload)
                        del missing[table]
                        con.execute('UPDATE partial_backup SET payload=?', (json.dumps(missing),))
                    with self.assertRaises(DatabaseError):
                        files.prepare_restore(source, path, PASSWORD, expected_kind=kind)
                    with db.session(write=True) as con:
                        con.execute('UPDATE partial_backup SET schema_version=11,payload=?', (json.dumps(payload),))
                    with self.assertRaises(DatabaseError):
                        files.prepare_restore(source, path, PASSWORD, expected_kind=kind)
                    if version == 3:
                        with db.session(write=True) as con:
                            for key in CASE_TABLES:
                                payload.pop(key, None)
                            con.execute('UPDATE partial_backup SET payload=?', (json.dumps(payload),))
                            con.execute("INSERT INTO partial_rows VALUES(?,0,'[]')", (table,))
                        with self.assertRaises(DatabaseError):
                            files.prepare_restore(source, path, PASSWORD, expected_kind=kind)
                    db.lock()
        self.assertEqual(snapshot(source), before)

    def test_reject_invalid_report_or_link_and_rollback(self):
        source = self.open(legacy=True)
        seed(source)
        repo, _ = populate(source, '원본표식')
        repo.save_goal(CaseGoalInput(goal='후속 목표'), 1, revision=1, action='successor')
        target = self.target('target')
        before = snapshot(target, CASE_TABLES)
        path = files.create_local_backup(source, kind='counseling_school')
        db = Database(PASSWORD, path)
        for table, field, bad in (('case_reports', 'data_json', '{"values":{},"values":{},"definition":[]}'),
                                  ('case_reports', 'schema_version', 9),
                                  ('case_goal_reviews', 'counseling_id', 2),
                                  ('case_goal_changes', 'related_goal_id', 1),
                                  ('case_goal_changes', 'changes_json', '{"evaluation":"custom"}'),
                                  ('case_evidence', 'test_id', 2)):
            with self.subTest(table=table, field=field):
                position = 1 if table == 'case_evidence' else 0
                with db.session(write=True) as con:
                    params = table, position
                    original = con.execute('SELECT payload FROM partial_rows WHERE table_name=? AND position=?',
                                           params).fetchone()[0]
                    data = json.loads(original)
                    data[partial_backup.COLUMNS[table].index(field)] = bad
                    sql = 'UPDATE partial_rows SET payload=? WHERE table_name=? AND position=?'
                    con.execute(sql, (json.dumps(data), *params))
                with self.assertRaises(DatabaseError):
                    files.prepare_restore(target, path, PASSWORD, expected_kind='counseling_school')
                with db.session(write=True) as con:
                    con.execute(sql, (original, *params))
        db.lock()
        plan = files.prepare_restore(target, path, PASSWORD, expected_kind='counseling_school')
        apply = partial_backup._apply

        def fail_after_write(*args):
            apply(*args)
            raise DatabaseError('중단')

        with patch.object(partial_backup, '_apply', fail_after_write), self.assertRaisesRegex(DatabaseError, '중단'):
            files.apply_restore(target, plan, current_password=PASSWORD)
        self.assertEqual(snapshot(target, CASE_TABLES), before)
        self.assertTrue(SearchRepository(target).search('대상표식'))
        self.integrity(target)


class GoalTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.other, self.case = CaseRepository(self.db).summaries(1)
        self.repo = CaseDataRepository(self.db, self.case)
        self.journals = CounselingRepository(self.db)
        self.entry = self.journals.get(1)
        self.value = CaseGoalInput(goal='수업 참여', desired_change='발표하기', agreed_goal='주 2회',
                                   indicator='발표 횟수', intervention='시연', set_on='2026-01-01',
                                   review_on='2026-03-01', status='planned', evaluation='ten',
                                   evidence='관찰 근거', direction='higher', target='8')
        self.goal = self.repo.save_goal(self.value)

    def score(self, score=None, **fields):
        return GoalReviewInput(goal_id=self.goal.id, reviewed_on='2026-01-01', score=score, **fields)

    def test_goal_widget_summary_matches_list_and_uses_one_query(self):
        from contextlib import nullcontext
        from maeumnarae.core.dates import today_kst
        from maeumnarae.repositories.home.home_repo import HomeRepository

        home = HomeRepository(self.db)
        day = today_kst()
        old = day - timedelta(days=30)
        before = self.db.topic_versions(('goals',))
        # 기본 자료의 계획 중 목표에는 검토일을 두지 않는다.
        self.repo.save_goal(self.value.model_copy(update={'review_on': None}), self.goal.id, revision=1)
        def add(name, **fields):
            return self.repo.save_goal(CaseGoalInput(goal=name, set_on=old, **fields))

        zero = add('영점', evaluation='ten', review_on=day)
        text = add('서술', evaluation='narrative', review_on=day + timedelta(days=7))
        blank = add('변화만', review_on=day - timedelta(days=1))
        missing = add('검토일 없음')
        add('새 목표', status='planned', review_on=day + timedelta(days=8))
        add('달성 시점 불명', status='achieved')
        ended = add('이력 있음')
        self.repo.save_goal(CaseGoalInput(goal=ended.goal, status='achieved', set_on=old), ended.id, revision=1)
        for goal, fields in [(zero, dict(score=0)), (text, dict(notes='기록')), (blank, dict(change='변화'))]:
            self.repo.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on=day, **fields))
        self.assertNotEqual(before, self.db.topic_versions(('goals',)))
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            counts = home.goal_summary(day, 7, 30)
            con.set_trace_callback(None)
        self.assertEqual(len(queries), 1)
        self.assertEqual(counts, dict(active=4, upcoming=2, past=1, achieved=1, unrated=2))
        for metric, expected in counts.items():
            rows = home.goal_summary(day, 7, 30, metric)
            self.assertEqual(len(rows), expected)
            if metric == 'unrated':
                self.assertEqual({r['id'] for r in rows}, {blank.id, missing.id})
            if metric == 'achieved':
                self.assertEqual(rows[0]['id'], ended.id)
        self.assertEqual(home.goal_summary(day, 6, 31)['unrated'], 0)
        self.assertEqual(home.goal_summary(day, 6, 31)['upcoming'], 1)
        self.assertEqual(home.goal_summary(day + timedelta(days=30), 7, 30)['achieved'], 0)

    def test_goal_change_edit_preserves_evaluation_and_excludes_private_history(self):
        search = SearchRepository(self.db)
        search.rebuild()
        review = self.repo.save_review(self.score(0, evaluator='client', counseling_id=1))
        before = snapshot(self.db, ('case_goal_reviews',))
        self.assertEqual(self.repo.save_goal(self.value, self.goal.id, revision=1), self.goal)
        self.assertFalse(self.repo.goal_detail(self.goal.id)[0].changes)
        revised = self.value.model_copy(update=dict(goal='목표수정표식', direction='lower', target='0'))
        updated = self.repo.save_goal(revised, self.goal.id, revision=1, reason='  변경사유표식  ')
        self.assertEqual(updated.revision, 2)
        change, = self.repo.goal_detail(updated.id)[0].changes
        self.assertEqual((change.before, change.after), (self.value, revised))
        self.assertEqual(set(change.changed_fields), {'goal', 'direction', 'target'})
        self.assertEqual((change.reason, change.changed_at), ('변경사유표식', updated.updated_at))
        self.assertEqual(self.repo.reviews(updated.id), [review])
        self.assertEqual(snapshot(self.db, ('case_goal_reviews',)), before)
        self.assertNotIn(change.reason, self.repo.goal_history(updated.id).report_text())
        for _ in range(2):
            self.assertTrue(search.search('목표수정표식'))
            self.assertFalse(search.search('변경사유표식'))
            search.rebuild()
        with self.assertRaises(ConflictError):
            self.repo.save_goal(self.value, updated.id, revision=1, action='successor')
        with self.assertRaises(ValueError):
            self.repo.save_goal(self.value, updated.id, revision=2, reason='가' * 501)
        self.assertEqual(self.repo.goal_detail(updated.id)[0].changes, (change,))
        self.assertEqual(self.repo.goals(), [updated])

    def test_goal_change_links_cascades_and_atomicity(self):
        original = self.goal
        child = self.repo.save_goal(CaseGoalInput(goal='손 들기'), original.id, revision=1,
                                    action='subgoal', reason='세분화')
        self.assertIn(original, self.repo.goals())
        successor = self.repo.save_goal(CaseGoalInput(goal='발표하기'), original.id, revision=1,
                                        action='successor', reason='합의')
        ended = next(g for g in self.repo.goals() if g.id == original.id)
        self.assertEqual((ended.status, ended.revision), ('ended', 2))
        follow, sub = self.repo.goal_detail(original.id)[0].changes
        self.assertEqual((follow.action, follow.related_goal_id), ('successor', successor.id))
        self.assertEqual((sub.action, sub.related_goal_id), ('subgoal', child.id))
        self.assertEqual(self.repo.goal_detail(child.id)[0].changes, (sub,))
        self.assertEqual(self.repo.goal_detail(successor.id)[0].changes, (follow,))
        self.assertTrue(all(card.linked for card in self.repo.goal_cards()))
        for goal in (ended, child, successor):
            with self.assertRaises(ConflictError):
                self.repo.delete_goal(goal.id, goal.revision)
        with self.db.session(write=True) as con:
            con.execute("""CREATE TRIGGER fail_change BEFORE INSERT ON case_goal_changes
                           BEGIN SELECT RAISE(ABORT, 'rollback'); END""")
        tables = ('case_goals', 'case_goal_changes', 'case_goal_reviews')
        before = snapshot(self.db, tables)
        with self.assertRaises(ConflictError):
            self.repo.save_goal(self.value, child.id, revision=1, action='successor')
        self.assertEqual(snapshot(self.db, tables), before)
        with self.db.session(write=True) as con:
            con.execute('DROP TRIGGER fail_change')
        other = CaseDataRepository(self.db, self.other)
        parent = other.save_goal(self.value)
        other.save_goal(self.value, parent.id, revision=1, action='subgoal')
        DeletionRepository(self.db).delete('case', self.case.id)
        self.assertEqual(len(snapshot(self.db, tables)['case_goal_changes']), 1)
        DeletionRepository(self.db).delete('student', 1)
        self.assertFalse(any(snapshot(self.db, tables).values()))
        self.integrity(self.db)

    def test_goal_change_db_rejects_invalid_edges(self):
        child = self.repo.save_goal(self.value, self.goal.id, revision=1, action='subgoal')
        other = CaseDataRepository(self.db, self.other)
        foreign = other.save_goal(self.value)
        with self.assertRaises(ConflictError):
            other.save_goal(self.value, self.goal.id, revision=1, action='successor')
        for source, target in [(self.goal.id, self.goal.id), (child.id, self.goal.id), (self.goal.id, foreign.id)]:
            with self.subTest(source=source, target=target), self.assertRaises(ConflictError):
                with self.db.session(write=True) as con:
                    con.execute("""INSERT INTO case_goal_changes
                        (case_id,goal_id,related_goal_id,action,changed_at,reason,before_json,changes_json)
                        SELECT case_id,?,?,action,changed_at,reason,before_json,changes_json
                        FROM case_goal_changes""", (source, target))
        with self.assertRaises(ConflictError):
            with self.db.session(write=True) as con:
                con.execute("UPDATE case_goal_changes SET reason='변경'")
        self.assertEqual(len(self.repo.goal_detail(self.goal.id)[0].changes), 1)

    def test_active_histories_batch_and_latest_by_evaluator(self):
        from contextlib import nullcontext
        from maeumnarae.services.case_management.goals import compare

        self.assertFalse(self.repo.goal_histories(active_only=True))
        other = CaseDataRepository(self.db, self.other)
        other.save_goal(CaseGoalInput(goal='다른 사례'))
        goals = [self.repo.save_goal(CaseGoalInput(goal=f'목표{n}', position=5-n, evaluation='ten',
                                                   direction='higher')) for n in range(6)]
        for goal in goals[1:]:
            for who, score in [('client', 0), ('counselor', 9), ('client', 3), ('client', None), ('unknown', 5)]:
                self.repo.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                      evaluator=who, score=score))
        for status in ('scheduled', 'cancelled'):
            entry = self.journals.create(self.entry.model_copy(update={'status': status}))
            self.repo.save_review(GoalReviewInput(goal_id=goals[1].id, reviewed_on='2026-01-02',
                                                  counseling_id=entry.id, evaluator='client', score=10))
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            histories = self.repo.goal_histories(active_only=True)
            results = [h.current_evaluations() for h in histories]
            con.set_trace_callback(None)
        self.assertEqual(len(queries), 3)  # 사례 확인, 목표, 회기 번호를 포함한 평가
        self.assertEqual([h.goal for h in histories], goals[::-1])
        self.assertEqual(self.repo.goals(active_only=True), goals[::-1])
        self.assertEqual(self.repo.goal_histories(), ClosingRepository(self.db, self.case).goal_histories())
        self.assertIn(self.goal, self.repo.goals())
        self.assertFalse(results[-1])
        self.assertIsNone(compare(histories[0].records))
        for result in results[:-1]:
            self.assertEqual(set(result), {'client', 'counselor'})
            client = result['client']
            self.assertEqual((client.initial.result, client.latest.result), ('0', '3'))
            self.assertEqual(client.change_text, '3점 증가 · 개선 방향')
            self.assertEqual(result['counselor'].latest.result, '9')
            self.assertIsNone(result['counselor'].delta)

    def test_snapshot_changes_split_series_and_manual_achievement(self):
        from maeumnarae.services.case_management.closing import goal_rows

        goal, value = self.goal, self.value
        self.repo.save_review(self.score(0, evaluator='client'))
        for n, update in enumerate([dict(goal='발표'), dict(method='관찰'), dict(direction='lower'),
                                    dict(scale='주간'), dict(target='0'), dict(indicator='질문 횟수')], 1):
            value = value.model_copy(update=update)
            goal = self.repo.save_goal(value, goal.id, revision=goal.revision)
            self.assertFalse(self.repo.goal_history(goal.id).current_evaluations())
            self.repo.save_review(self.score(n, evaluator='client'))
        self.repo.save_review(self.score(0, evaluator='client'))
        history = self.repo.goal_history(goal.id)
        result = history.current_evaluations()['client']
        self.assertEqual((result.delta, result.change_text), (-6, '6점 감소 · 개선 방향'))
        self.assertEqual(history.goal.status, 'planned')
        self.assertEqual(history.records[0].review.criteria.goal, self.value.goal)
        self.repo.save_goal(value.model_copy(update=dict(status='achieved', intervention='연습')),
                            goal.id, revision=goal.revision)
        _, rows = goal_rows(self.repo.goal_history(goal.id))
        self.assertEqual([row['achieved'] for row in rows], [''] * 6 + ['달성'])
        self.assertEqual(rows[-1]['change'], '-6')

    def test_change_direction_and_non_numeric_results(self):
        for method, direction, scores, expected in [
                ('frequency', 'lower', (0, 2), '2회 증가 · 개선 방향과 반대'),
                ('ten', None, (3, 1), '2점 감소'), ('ten', 'lower', (0, 0), '변화 없음'),
                ('binary', None, (0, 1), ''), ('narrative', None, (None, None), '')]:
            goal = self.repo.save_goal(CaseGoalInput(goal=method, evaluation=method, direction=direction))
            for n, score in enumerate(scores):
                self.repo.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-02',
                                                      score=score, evaluator='other', notes=f'관찰{n}'))
            result = self.repo.goal_history(goal.id).current_evaluations()['other']
            self.assertEqual(result.change_text, expected)
            if method == 'narrative':
                self.assertEqual(result.latest.result, '관찰1')
        legacy = self.repo.save_goal(CaseGoalInput(goal='기존 자료'))
        self.repo.save_review(GoalReviewInput(goal_id=legacy.id, reviewed_on='2026-01-02',
                                              score=0, evaluator='client'))
        self.assertFalse(self.repo.goal_history(legacy.id).current_evaluations())

    def test_journal_history_cutoff_uses_session_time_then_id(self):
        start = self.entry.starts_at
        self.repo.save_review(self.score(0, counseling_id=1, evaluator='client'))
        for status in ('scheduled', 'cancelled'):
            skip = self.journals.create(self.entry.model_copy(update=dict(status=status)))
            self.repo.save_review(self.score(2, counseling_id=skip.id, evaluator='client'))
        current = self.journals.create(self.entry)
        self.repo.save_review(self.score(4, counseling_id=current.id, evaluator='client'))
        future = self.journals.create(self.entry)
        self.repo.save_review(self.score(9, counseling_id=future.id, evaluator='client'))
        self.repo.save_review(self.score(10, evaluator='client').model_copy(
            update={'reviewed_on': (start + timedelta(days=1)).date()}))
        _, edits, recent, previous = self.repo.journal_goal_context(current, start)
        self.assertEqual([r.score for r in edits], [4])
        self.assertEqual((previous.id, previous.number), (1, 1))
        self.assertEqual([r.score for r in previous.reviews], [0])
        self.assertIn('0점', next(iter(recent.values()))['client'][2])
        self.assertNotIn('9점', str(recent))
        _, _, recent, previous = self.repo.journal_goal_context(self.entry, start)
        self.assertIsNone(previous)
        self.assertFalse(recent)
        _, _, _, previous = self.repo.journal_goal_context(future, start)
        self.assertEqual((previous.id, previous.number), (current.id, 2))
        with self.assertRaises(NotFoundError):
            self.repo.journal_goal_context(self.journals.get(2), start)

    def test_previous_plans_use_only_immediately_preceding_completed_session(self):
        start = self.entry.starts_at
        self.assertFalse(self.repo.previous_plans(start, entry=self.entry))
        plans = [self.repo.save_review(self.score(counseling_id=self.entry.id, evaluator=who, next_plan=plan))
                 for who, plan in [('client', '발표 연습'), ('counselor', '한 번 질문하기')]]
        self.repo.save_review(self.score(counseling_id=self.entry.id, notes='계획 없음'))
        self.repo.save_review(self.score(next_plan='회기 외'))
        self.repo.save_goal(CaseGoalInput(goal='현재 목표'), self.goal.id, revision=1)
        for status in ('scheduled', 'cancelled'):
            entry = self.journals.create(self.entry.model_copy(update={'status': status}))
            self.repo.save_review(self.score(counseling_id=entry.id, next_plan='제외'))
        self.assertEqual(self.repo.previous_plans(start), plans)
        current = self.journals.create(self.entry.model_copy(update={'follow_up': '일지 후속 조치'}))
        self.assertEqual(self.repo.previous_plans(start, entry=current), plans)
        later = start + timedelta(hours=1)
        self.assertEqual(self.repo.previous_plans(later, entry=current), plans)
        self.assertFalse(self.repo.previous_plans(later))  # 직전 회기에 계획이 없으면 더 거슬러 올라가지 않는다.
        self.assertFalse(self.repo.previous_plans(start - timedelta(minutes=1)))
        with self.assertRaises(NotFoundError):
            self.repo.previous_plans(later, entry=self.journals.get(2))

    def test_criteria_history_scale_boundaries_and_manual_status(self):
        from maeumnarae.services.case_management.goals import STATUSES
        with self.assertRaises(ValueError):
            CaseGoalInput(goal='척도', evaluation='custom', scale_min=2, scale_max=2)
        with self.assertRaises(ValueError):
            CaseGoalInput(goal='척도', evaluation='ten', target='11')
        with self.assertRaises(ValueError):
            self.repo.save_review(self.score(-1))
        old = self.repo.save_review(self.score(10, evaluator='client'))
        self.assertEqual(self.repo.goals()[0].status, 'planned')
        goal = self.goal
        for status in STATUSES:
            goal = self.repo.save_goal(CaseGoalInput(goal='변경', status=status, evaluation='custom',
                                                     direction='lower', scale_min=-5, scale_max=5, target='-4'),
                                       goal.id, revision=goal.revision)
            self.assertEqual(goal.status, status)
        edited = self.repo.save_review(self.score(9, notes='수정'), old.id, revision=1)
        self.assertEqual(edited.criteria, old.criteria)
        self.assertEqual(edited.criteria.evidence, '관찰 근거')
        self.assertEqual(edited.criteria.review_on, self.goal.review_on)
        for value in (-5, 0, 5):
            self.repo.save_review(self.score(value))
        with self.assertRaises(ValueError):
            self.repo.save_review(self.score(6))
        with self.assertRaises(ValueError):
            self.repo.save_review(self.score(-1), old.id, revision=2)
        with self.assertRaises(ConflictError):
            self.repo.delete_goal(goal.id, goal.revision)
        with self.assertRaises(ConflictError), self.db.session(write=True) as con:
            con.execute('DELETE FROM case_goals WHERE id=?', (goal.id,))
        self.assertEqual(len(self.repo.reviews(goal.id)), 4)
        self.assertEqual(self.repo.reviews(goal.id)[-1].score, 9)

    def test_binary_frequency_and_narrative(self):
        from maeumnarae.services.case_management.goals import measured
        for method, score, invalid, result in [('binary', 0, 2, '미달성'), ('frequency', 0, -1, '0회'),
                                               ('narrative', None, 0, '참여함')]:
            goal = self.repo.save_goal(CaseGoalInput(goal=method, evaluation=method))
            value = self.score(score, notes='참여함', evaluator='other').model_copy(update={'goal_id': goal.id})
            self.repo.save_review(value)
            with self.assertRaises(ValueError):
                self.repo.save_review(value.model_copy(update={'score': invalid}))
            points, = self.repo.goal_history(goal.id).series()
            self.assertEqual(measured(points)[0].result, result)

    def test_goal_chart_separates_ranges_directions_and_missing_scores(self):
        from maeumnarae.views.journals.case_management.goal_progress import chart_options, periods

        goal = self.goal
        for limit, direction in [(5, 'lower'), (10, 'lower'), (10, 'higher')]:
            value = CaseGoalInput(goal='수업 참여', evaluation='custom', scale_min=-2,
                                  scale_max=limit, target='0', direction=direction)
            goal = self.repo.save_goal(value, goal.id, revision=goal.revision)
            for score in (4, None, 0):
                self.repo.save_review(self.score(score, evaluator='client', intervention='상담'))
        history, sessions = self.repo.goal_detail(goal.id)
        groups = periods(history.records)
        self.assertEqual([len(group) for group in groups], [3, 3, 3])
        for left, right in zip(groups, groups[1:]):
            with self.assertRaises(ValueError):
                chart_options(left + right)
        options = chart_options(groups[0], sessions)
        self.assertEqual((options['yAxis']['min'], options['yAxis']['max']), (-2, 5))
        self.assertTrue(all('회기 외' in label for label in options['xAxis']['data']))
        series, = options['series']
        self.assertEqual([item and item['value'] for item in series['data']], [4, None, 0])
        self.assertFalse(series['connectNulls'])
        self.assertEqual(history.current_evaluations()['client'].change_text, '4점 감소 · 개선 방향과 반대')

    def test_series_sessions_missing_values_and_shared_reference(self):
        from maeumnarae.repositories.journals.case_reference_repo import CaseReferenceRepository
        from maeumnarae.services.case_management.goals import measured
        from maeumnarae.views.journals.case_management.goal_progress import chart_options
        refs = CaseReferenceRepository(self.db, self.case)
        item, = refs.page('goal')
        previous = refs.snapshot(item)
        for status in ('scheduled', 'cancelled', 'completed'):
            self.journals.create(self.entry.model_copy(update={'status': status}))
        for journal, score in [(6, 6), (1, 0), (4, None), (5, None)]:
            self.repo.save_review(self.score(score, evaluator='client', counseling_id=journal, change='참여 변화'))
        self.repo.save_review(self.score(2, evaluator='counselor'))
        self.repo.save_goal(CaseGoalInput(goal='다른 기준', evaluation='custom', scale_min=0, scale_max=20),
                            self.goal.id, revision=1)
        self.repo.save_review(self.score(20, evaluator='client'))
        history = self.repo.goal_history(self.goal.id)
        self.assertEqual(len(history.series()), 3)
        points = next(group for group in history.series() if len(group) > 1)
        self.assertEqual([p.number for p in points], [1, None, None, 2])
        self.assertIn('예약', points[1].when)
        self.assertIn('취소', points[2].when)
        self.assertEqual([p.review.score for p in measured(points)], [0, 6])
        series, = chart_options(points)['series']
        self.assertEqual([d['value'] if d else None for d in series['data']], [0, None, None, 6])
        self.assertEqual(series['markLine']['data'], [{'yAxis': 8}])
        self.assertFalse(series['connectNulls'])
        self.assertNotEqual(previous.fingerprint, refs.snapshot(item).fingerprint)
        text, kind = refs.read(item)
        self.assertEqual(text, history.report_text())
        self.assertIn('참여 변화', text)
        self.assertIn('내담자 자기평가', text)
        self.assertNotIn('비밀표식', text)
        self.journals.delete(1)
        history = self.repo.goal_history(self.goal.id)
        self.assertEqual(len(history.records), 6)
        self.assertIsNone(next(p for p in history.records if p.review.score == 0).review.counseling_id)
        with self.assertRaises(NotFoundError):
            CaseDataRepository(self.db, self.other).goal_history(self.goal.id)

    def test_journal_atomic_create_update_and_conflicts(self):
        from maeumnarae.repositories.journals.case_data_repo import JournalReviews, ReviewEdit
        second = self.repo.save_goal(CaseGoalInput(goal='다른 목표', evaluation='frequency'))
        first = ReviewEdit(self.score(0, evaluator='client', change='변화', next_plan='다음', intervention='시연'), 1)
        unmeasured = ReviewEdit(self.score().model_copy(update={'goal_id': second.id}), 1)
        generation = self.db.session_generation
        def create(*edits):
            return self.journals.create(self.entry, reviews=JournalReviews(self.case, generation, None, edits))
        for bad in (ReviewEdit(self.score(11), 1), ReviewEdit(self.score(2), 2),
                    ReviewEdit(self.score().model_copy(update={'goal_id': 999}), 1)):
            with self.assertRaises((ValueError, DatabaseError)):
                create(first, bad)
            self.assertFalse(self.repo.reviews(self.goal.id))
            self.assertEqual(self.journals.count(student_id=1, case_id=1), 1)
        saved = create(first, unmeasured)
        goals, reviews = self.repo.journal_goals(saved)
        self.assertEqual(len(goals), 2)
        self.assertEqual([r.score for r in reviews], [0, None])
        old = reviews[0]
        self.assertEqual((old.change, old.next_plan, old.intervention), ('변화', '다음', '시연'))
        edit = ReviewEdit(self.score(4, evaluator='counselor'), 1, old)
        batch = JournalReviews(self.case, generation, saved.created_at, (edit,))
        self.journals.update(saved.id, saved, reviews=batch)
        changed = saved.model_copy(update={'title': '롤백될 내용'})
        with self.assertRaises(ConflictError):
            self.journals.update(saved.id, changed, reviews=batch)
        with self.assertRaises(ConflictError):
            self.journals.update(1, changed, reviews=JournalReviews(self.case, generation, self.entry.created_at, (edit,)))
        self.assertEqual(self.journals.get(saved.id).title, saved.title)
        self.assertEqual([r.score for r in self.repo.journal_goals(saved)[1]], [4, None])
        self.journals.update(saved.id, changed)
        self.assertEqual([r.score for r in self.repo.journal_goals(saved)[1]], [4, None])

    def test_reopen_preserves_search_goal_sequence_and_review_snapshot(self):
        self.repo.save_review(self.score(0))
        self.repo.save_goal(CaseGoalInput(goal='현재 목표', status='revised'), self.goal.id, revision=1)
        SearchRepository(self.db).rebuild()
        with self.db.session(write=True) as con:
            con.execute("UPDATE sqlite_sequence SET seq=12 WHERE name='case_goals'")
        before = snapshot(self.db, ('case_goals', 'case_goal_reviews'))
        self.db.lock()
        db = self.open(create=False)
        db.initialize()
        self.integrity(db)
        self.assertEqual(snapshot(db, before), before)
        repo = CaseDataRepository(db, self.case)
        review, = repo.reviews(self.goal.id)
        self.assertEqual((review.score, review.evaluator, review.criteria.goal), (0, 'unknown', self.value.goal))
        self.assertEqual(repo.save_goal(self.value).id, 13)
        self.assertTrue(SearchRepository(db).search('현재 목표'))
