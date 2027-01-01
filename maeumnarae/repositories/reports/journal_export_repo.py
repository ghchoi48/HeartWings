"""업로드 서식에 필요한 메타데이터만 한 읽기 트랜잭션에서 조회한다."""
from dataclasses import dataclass
from datetime import date, datetime

from maeumnarae.core.dates import KST, school_year
from maeumnarae.core.database import Database
from maeumnarae.repositories.shared._support import utc_text
from maeumnarae.services.reports.reporting import date_bounds


@dataclass(frozen=True)
class JournalSnapshot:
    records: tuple[dict, ...]
    members: dict[int, tuple[int, ...]]
    students: tuple[dict, ...] = ()
    counselor_role: str = '전문상담교사'


class JournalExportRepository:
    def __init__(self, database: Database):
        self.database = database

    def school_years(self) -> list[int]:
        """모든 내보내기 대상 일지의 날짜에서 학년도를 구한다."""
        with self.database.session() as connection:
            timestamps = connection.execute('''
                SELECT starts_at FROM counseling
                UNION SELECT starts_at FROM special_education_logs
                UNION SELECT l.starts_at FROM group_counseling_logs l
                    JOIN counseling_groups g ON g.id=l.group_id
                UNION SELECT starts_at FROM consultations''').fetchall()
            days = connection.execute('''
                SELECT test_date AS day FROM psychological_tests
                UNION SELECT event_date AS day FROM education_events''').fetchall()
        dates = [datetime.fromisoformat(row['starts_at']).astimezone(KST).date() for row in timestamps]
        dates.extend(date.fromisoformat(row['day']) for row in days)
        return sorted({school_year(day) for day in dates}, reverse=True)

    def snapshot(self, *, start: date | None = None, end: date | None = None,
                 status: str = 'all', include_students=False) -> JournalSnapshot:
        conditions = []
        params = []
        days = ()
        if start is not None or end is not None:
            if start is None or end is None:
                raise ValueError('시작일과 종료일을 함께 입력해 주세요.')
            lower, upper = date_bounds(start, end)
            if start != date.min:  # 첫날 KST 자정은 UTC로 표현할 수 없다.
                conditions.append('l.starts_at >= ?')
                params.append(utc_text(lower))
            conditions.append('l.starts_at < ?')
            params.append(utc_text(upper))
            days = (start.isoformat(), end.isoformat())
        if status == 'completed':
            conditions.append("l.status = 'completed'")
        elif status == 'completed_scheduled':
            conditions.append("l.status IN ('completed', 'scheduled')")
        elif status != 'all':
            raise ValueError('내보낼 상태를 확인해 주세요.')
        timed_where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        # 검사와 교육은 상태가 없고 날짜는 현지 날짜 그대로 저장된다.
        test_where = ' WHERE test_date BETWEEN ? AND ?' if days else ''
        event_where = ' WHERE event_date BETWEEN ? AND ?' if days else ''

        # 학생 명부는 상담 대장 요청에만 포함한다. 연락처·본문·비밀 메모는 조회하지 않는다.
        with self.database.session() as connection:
            role = connection.execute('SELECT counselor_role FROM school_settings WHERE id=1').fetchone()[0]
            records = []
            records.extend(dict(row, kind='individual') for row in connection.execute('''
                SELECT id, student_id, starts_at, duration_minutes, status,
                       counseling_area AS area, counseling_target AS target, counseling_method AS method
                FROM counseling l''' + timed_where, params))
            records.extend(dict(row, kind='special') for row in connection.execute('''
                SELECT l.id, l.student_id, l.starts_at, l.duration_minutes, l.status,
                       l.counseling_area AS area, l.counseling_target AS target,
                       l.counseling_method AS method, e.law
                FROM special_education_logs l LEFT JOIN special_educations e ON e.id=l.case_id''' + timed_where, params))
            records.extend(dict(row, kind='group') for row in connection.execute('''
                SELECT l.id, l.group_id, l.starts_at, l.duration_minutes, l.status,
                       g.counseling_area AS area
                FROM group_counseling_logs l JOIN counseling_groups g ON g.id=l.group_id''' + timed_where, params))
            records.extend(dict(row, kind='consultation') for row in connection.execute('''
                SELECT id, starts_at, duration_minutes, status, consultation_area AS area
                FROM consultations l''' + timed_where, params))
            records.extend(dict(row, kind='test') for row in connection.execute('''
                SELECT id, student_id, test_date AS day, test_time AS clock, duration_minutes, target
                FROM psychological_tests''' + test_where, days))
            records.extend(dict(row, kind='education') for row in connection.execute('''
                SELECT id, event_date AS day, event_time AS clock, duration_minutes, category, participant_count
                FROM education_events''' + event_where, days))
            members = {}
            for row in connection.execute('SELECT group_id, student_id FROM group_counseling_members ORDER BY student_id'):
                members.setdefault(row['group_id'], []).append(row['student_id'])
            students = tuple(dict(row) for row in connection.execute(
                'SELECT id, grade, classroom, student_number, gender, name, status FROM students ORDER BY id'
            )) if include_students else ()
        return JournalSnapshot(tuple(records), {key: tuple(value) for key, value in members.items()}, students, role)
