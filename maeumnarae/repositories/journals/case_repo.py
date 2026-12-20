"""상담 사례 및 사례 개념화 보고서 저장소."""

from datetime import datetime

from maeumnarae.core.case_models import HTML_FIELDS, CaseSummary, ReportStatus, CaseReportInput
from maeumnarae.core.database import ConflictError, Database, NotFoundError
from maeumnarae.core.dates import today_kst
from maeumnarae.repositories.journals.case_data_repo import insert, stamp
from maeumnarae.core.models import CounselingCase, CounselingCaseInput
from maeumnarae.repositories.journals.case_report_repo import archive_html_change
from maeumnarae.repositories.shared._support import input_values, now_text


class CaseRepository:
    def __init__(self, database: Database):
        self.database = database

    def list(self, student_id: int) -> list[CounselingCase]:
        with self.database.session() as connection:
            rows = connection.execute(
                'SELECT * FROM counseling_cases WHERE student_id=? ORDER BY id DESC', (student_id,)).fetchall()
            return [CounselingCase.model_validate(dict(row)) for row in rows]

    def summaries(self, student_id: int) -> list[CaseSummary]:
        # 보고서마다 자유서식 현재본은 최대 한 행이다. 회기는 조인 전에 사례별로 집계한다.
        with self.database.session() as con:
            rows = con.execute('''
                WITH sessions AS (
                    SELECT case_id, count(*) FILTER (WHERE status='completed') AS completed_count,
                           max(starts_at) FILTER (WHERE status='completed') AS last_completed,
                           count(*) FILTER (WHERE status='scheduled' AND starts_at>=?) AS scheduled_count
                    FROM counseling WHERE student_id=? GROUP BY case_id
                )
                SELECT c.id,c.student_id,c.title,c.created_at,c.updated_at,
                       s.status,s.status_changed_on,s.started_on,s.closed_on,coalesce(s.revision,0) AS revision,
                       i.status AS intake,f.status AS formulation,r.status AS closing,
                       coalesce(j.completed_count,0) AS completed_count,j.last_completed,
                       coalesce(j.scheduled_count,0) AS scheduled_count
                FROM counseling_cases c LEFT JOIN case_states s ON s.case_id=c.id
                LEFT JOIN sessions j ON j.case_id=c.id
                LEFT JOIN case_reports i ON i.case_id=c.id AND i.kind='intake' AND i.format='legacy_html'
                LEFT JOIN case_reports f ON f.case_id=c.id AND f.kind='formulation' AND f.format='legacy_html'
                LEFT JOIN case_reports r ON r.case_id=c.id AND r.kind='closing' AND r.format='legacy_html'
                WHERE c.student_id=? ORDER BY c.id DESC''', (now_text(), student_id, student_id))
            return [CaseSummary.model_validate(dict(row)) for row in rows]

    def save(self, value: CounselingCaseInput, case_id: int | None = None, report_field: str = 'report_html',
             *, status: ReportStatus | None = None, expected: CaseSummary | None = None,
             revision: int | None = None, register: bool = False) -> CounselingCase:
        if report_field not in HTML_FIELDS.values():
            raise ValueError('지원하지 않는 보고서입니다.')
        data = input_values(value, CounselingCaseInput)
        kind = next(k for k, field in HTML_FIELDS.items() if field == report_field)
        if status is not None:
            CaseReportInput(kind=kind, format='legacy_html', status=status, html=data[report_field])
        data['updated_at'] = now_text()
        with self.database.session(write=True) as connection:
            if case_id is None:
                cursor = connection.execute('''INSERT INTO counseling_cases
                    (student_id, title, report_html, intake_html, closing_html, created_at, updated_at)
                    VALUES (:student_id, :title, :report_html, :intake_html, :closing_html, :updated_at, :updated_at)''', data)
                case_id = cursor.lastrowid
                if register or status is not None:
                    info = dict(stamp(connection), case_id=case_id, revision=1)
                    if register:
                        insert(connection, 'case_states', dict(info, status='intake',
                               status_changed_on=today_kst().isoformat()))
                    for name in HTML_FIELDS:
                        if register or name == kind:
                            insert(connection, 'case_reports', dict(info, kind=name, format='legacy_html',
                                   status=status if name == kind and status else 'not_started'))
            else:
                if expected is not None:
                    row = connection.execute('SELECT created_at,updated_at FROM counseling_cases WHERE id=? AND student_id=?',
                                             (case_id, data['student_id'])).fetchone()
                    if (not row or expected.id != case_id or expected.student_id != data['student_id']
                            or datetime.fromisoformat(row[0]) != expected.created_at
                            or datetime.fromisoformat(row[1]) != expected.updated_at):
                        raise ConflictError('상담 사례가 변경되거나 삭제되었습니다. 다시 열어 주세요.')
                archive_html_change(connection, data['student_id'], case_id, report_field, data[report_field],
                                    status=status, revision=revision)
                data['id'] = case_id
                cursor = connection.execute(f'''UPDATE counseling_cases SET title=:title,
                    {report_field}=:{report_field}, updated_at=:updated_at
                    WHERE id=:id AND student_id=:student_id''', data)
                if not cursor.rowcount:
                    raise NotFoundError('상담 사례를 찾을 수 없습니다.')
            row = connection.execute('SELECT * FROM counseling_cases WHERE id=?', (case_id,)).fetchone()
            return CounselingCase.model_validate(dict(row))
