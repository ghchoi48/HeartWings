"""가상 일지로 업로드 서식과 내부결재 대장의 셀 순서 및 조회 범위를 검증한다."""
import sqlite3
import warnings
from contextlib import contextmanager
from datetime import date
from io import BytesIO
from unittest import TestCase

from openpyxl import load_workbook

from maeumnarae.core.database import SCHEMA
from maeumnarae.services.reports.journal_export import ExportOptions, export_journals, export_ledger


def data_rows(content):
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='Data Validation extension is not supported')
        book = load_workbook(BytesIO(content), read_only=True)
        try:
            return list(book.worksheets[0].iter_rows(min_row=2, values_only=True))
        finally:
            book.close()


def seed(db):
    for sql in SCHEMA:
        db.execute(sql)
    db.execute('PRAGMA foreign_keys = ON')
    db.executescript("""
        INSERT INTO students (id, name, grade, classroom, student_number, gender, guardian_contact, notes,
                              created_at, updated_at)
        VALUES (1,'가상가',2,'1','01','여','','','',''), (2,'가상나',2,'1','02','남','','','',''),
               (3,'가상다',2,'1','03','여','','','','');
        INSERT INTO counseling_cases (id, student_id, title, created_at, updated_at) VALUES (1,1,'사례','','');
        INSERT INTO teachers (id, name, created_at, updated_at) VALUES (1,'교사','','');
        INSERT INTO special_educations (id, student_id, title, law, created_at, updated_at)
        VALUES (1,2,'특별교육','교원지위법','','');
        INSERT INTO counseling_groups (id, name, facilitator, participants, purpose, notes, created_at,
                                       updated_at, counseling_area) VALUES (1,'집단','','','','','','','진로');
        INSERT INTO group_counseling_members (group_id, student_id) VALUES (1,2),(1,1);
    """)
    # KST 2/29 직전, 시작, 정오, 3/1 시작, 마지막 마이크로초, 3/2 시작
    for key, (stamp, status) in enumerate((
        ('2024-02-28T14:59:59.999999+00:00', 'completed'),
        ('2024-02-28T15:00:00.000000+00:00', 'completed'),
        ('2024-02-29T03:00:00.000000+00:00', 'scheduled'),
        ('2024-02-29T15:00:00.000000+00:00', 'cancelled'),
        ('2024-03-01T14:59:59.999999+00:00', 'completed'),
        ('2024-03-01T15:00:00.000000+00:00', 'completed'),
    ), 1):
        params = (key, stamp, status, 60 + key)
        db.execute("""INSERT INTO counseling (id, starts_at, status, duration_minutes, student_id, category,
            title, content_markdown, follow_up, created_at, updated_at, counseling_area, counseling_target,
            counseling_method, case_id) VALUES (?,?,?,?,1,'','','','','','','학습','보호자','전화상담',1)""", params)
        db.execute("""INSERT INTO consultations (id, starts_at, status, duration_minutes, teacher_id,
            title, created_at, updated_at, consultation_area) VALUES (?,?,?,?,1,'자문','','','학교학습')""", params)
        db.execute("""INSERT INTO group_counseling_logs (id, starts_at, status, duration_minutes, group_id,
            title, content_html, follow_up, created_at, updated_at) VALUES (?,?,?,?,1,'집단','','','','')""", params)
        db.execute("""INSERT INTO special_education_logs (id, starts_at, status, duration_minutes, student_id,
            case_id, category, title, content_markdown, content_format, counseling_method, counseling_target,
            counseling_area, follow_up, created_at, updated_at) VALUES (?,?,?,?,2,1,'','','','','','','','','','')""",
                   params)
    for key, day in enumerate(('2024-02-28', '2024-02-29', '2024-03-01', '2024-03-02'), 1):
        db.execute("""INSERT INTO psychological_tests (id, test_date, student_id, title, created_at, updated_at)
            VALUES (?,?,?,'검사','','')""", (key, day, 3 if key in (1, 4) else 1))
        db.execute("""INSERT INTO education_events (id, event_date, event_time, title, category, participant_count,
            duration_minutes, created_at, updated_at) VALUES (?,?,'09:00','교육','단체심리검사',10,30,'','')""",
                   (key, day))
    db.commit()


class JournalExportTest(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        seed(self.db)
        self.db.row_factory = self.track_row
        self.db.set_authorizer(self.authorize)
        self.reads = []

    @staticmethod
    def authorize(action, table, column, database, source):
        if action == sqlite3.SQLITE_READ and column in ('content', 'content_markdown', 'content_html', 'private_note_html'):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def track_row(self, cursor, values):
        row = sqlite3.Row(cursor, values)
        if 'starts_at' in row.keys() or 'day' in row.keys():
            self.reads[-1] += 1
        return row

    @contextmanager
    def session(self):
        self.reads.append(0)
        with self.db:
            self.db.execute('BEGIN')
            yield self.db

    def test_workbooks(self):
        feb, mar = date(2024, 2, 29), date(2024, 3, 1)
        # (날짜 ID, 자정 일지 ID, 교육 이후 일지 ID) 순서로 기존 출력 순서를 고정한다.
        all_days = [(1, None, 1), (2, 2, 3), (3, 4, 5), (4, 6, None)]
        for start, end, days in (
            (None, None, all_days),
            (feb, mar, all_days[1:3]),
            (feb, feb, all_days[1:2]),
            (mar, mar, all_days[2:3]),
            (date(2024, 3, 3), date(2024, 3, 3), []),
        ):
            for status, excluded in (('all', ()), ('completed', (3, 4)), ('completed_scheduled', (4,))):
                with self.subTest(start=start, end=end, status=status):
                    options = ExportOptions(start, end, status=status)
                    self.reads.clear()
                    upload = export_journals(self, options)
                    ledger = export_ledger(self, options)
                    self.check_results(upload, ledger, days, excluded)
                    # 변경 전에는 두 내보내기 모두 기간·상태와 관계없이 32행을 읽었다.
                    self.assertEqual(self.reads, [upload.count, ledger.count])

    def check_results(self, upload, ledger, days, excluded):
        rows, issues = [], []
        sessions = 0
        for day_id, midnight, later in days:
            day = ('20240228', '20240229', '20240301', '20240302')[day_id - 1]
            year = 2023 if day_id <= 2 else 2024

            def add(major, middle, area, people, student, hours, minutes, title=None, method='면담'):
                rows.append(('전문상담', 'Wee클래스', major, middle, area, people, year, day, student,
                             None, None, title or area, title or area, hours, minutes, '전문상담교사', method))

            def timed(key):
                add('자문', '교원자문', '학교학습', 1, None, 1, key)
                add('상담', '집단상담', '진로', 2, '1, 2', 1, key)
                add('상담', '학부모상담', '학습', 1, 1, 1, key, method='전화상담')
                add('교육', '프로그램운영', '기타', 1, 2, 1, key, '교권보호 특별교육')

            if midnight and midnight not in excluded:
                timed(midnight)
                sessions += 1
            add('검사', '심리검사', '개인심리검사', 1, 3 if day_id in (1, 4) else 1, None, None)
            issues.append(f'엑셀 {len(rows) + 1}행 · 심리검사 #{day_id} · {date.fromisoformat(day)}: 상담시간 확인 필요(빈칸)')
            add('검사', '심리검사', '집단심리검사', 10, None, 0, 30)
            if later and later not in excluded:
                timed(later)
                sessions += 1

        counts = dict.fromkeys(('자문', '집단상담', '개인상담', '특별교육'), sessions) if sessions else {}
        if days:
            counts.update({'심리검사': len(days), '교육/행사': len(days)})
        for result in (upload, ledger):
            self.assertEqual((result.count, result.counts, result.issues), (len(rows), counts, tuple(issues)))
        self.assertEqual(data_rows(upload.content), [row[:8] + row[9:] for row in rows])
        self.assertEqual(data_rows(ledger.content), rows)
        students = [(1, 2, '1', '01', '여', '가상가'), (2, 2, '1', '02', '남', '가상나')] if days else []
        if len(days) == 4:
            students.append((3, 2, '1', '03', '여', '가상다'))
        self.assertEqual(data_rows(ledger.students_content), students)
        self.assertEqual(ledger.student_count, len(students))
