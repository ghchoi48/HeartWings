"""상담 사례 및 사례 개념화 보고서 저장소."""

import json
from datetime import datetime

from maeumnarae.core.case_models import HTML_FIELDS, CaseSummary, CaseReportInput, ReportReview, VersionNote, decode_json
from maeumnarae.core.database import ConflictError, Database, NotFoundError
from maeumnarae.core.dates import today_kst
from maeumnarae.repositories.journals.case_data_repo import insert, stamp
from maeumnarae.core.models import CounselingCase, CounselingCaseInput, Student
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository, archive_html_change
from maeumnarae.repositories.journals.report_draft_repo import ReportDraftRepository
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
        # 회기는 조인 전에 사례별로 집계한다.
        with self.database.session() as con:
            rows = con.execute('''
                WITH sessions AS (
                    SELECT case_id, count(*) FILTER (WHERE status='completed') AS completed_count,
                           max(starts_at) FILTER (WHERE status='completed') AS last_completed,
                           count(*) FILTER (WHERE status='scheduled' AND starts_at>=?) AS scheduled_count
                    FROM counseling WHERE student_id=? GROUP BY case_id
                )
                SELECT c.id,c.student_id,c.title,c.created_at,c.updated_at,
                       trim(c.intake_html)<>'' AS intake_html, trim(c.report_html)<>'' AS report_html,
                       trim(c.closing_html)<>'' AS closing_html,
                       (SELECT json_group_array(json_array(r.kind,r.format,r.review_json))
                        FROM case_reports r WHERE r.case_id=c.id) AS reports,
                       s.status,s.status_changed_on,s.started_on,s.closed_on,coalesce(s.revision,0) AS revision,
                       coalesce(j.completed_count,0) AS completed_count,j.last_completed,
                       coalesce(j.scheduled_count,0) AS scheduled_count
                FROM counseling_cases c LEFT JOIN case_states s ON s.case_id=c.id
                LEFT JOIN sessions j ON j.case_id=c.id
                WHERE c.student_id=? ORDER BY c.id DESC''', (now_text(), student_id, student_id))
            summaries = []
            for row in rows:
                data = dict(row)
                states = {kind: {'legacy_html': 'writing'} for kind, column in HTML_FIELDS.items() if data.pop(column)}
                for kind, mode, encoded in json.loads(data.pop('reports')):
                    try:
                        state = (ReportReview.model_validate(decode_json(encoded)).state
                                 if encoded is not None else 'writing')
                    except (ValueError, RecursionError):
                        state = 'review'
                    states.setdefault(kind, {})[mode] = state
                summaries.append(CaseSummary(**data, report_states=states))
            return summaries

    def save(self, value: CounselingCaseInput, case_id: int | None = None, report_field: str = 'report_html',
             *, expected: CaseSummary | None = None,
             revision: int | None = None, register: bool = False) -> CounselingCase:
        with self.database.session(write=True) as connection:
            return self._save_case(connection, value, case_id, report_field,
                                   expected=expected, revision=revision, register=register)

    def save_document(self, student: Student, title: str, document: CaseReportInput, *,
                      expected: CaseSummary | CounselingCase | None, revision: int, generation: int,
                      draft=None, other_draft=None, drop_other=False, note: VersionNote | None = None):
        """새 사례 등록도 본문과 한 번에 처리하고 커밋한 수정 번호를 그대로 돌려준다."""
        if hasattr(document, 'case_id') and (expected is None or document.case_id != expected.id):
            raise NotFoundError('선택한 사례의 자료가 아닙니다.')
        field = HTML_FIELDS[document.kind]
        value = CounselingCaseInput(student_id=student.id, title=title, **{field: document.html or ''})
        structured = document.format == 'structured'
        with self.database.session(write=True) as connection:
            owner = connection.execute('SELECT created_at FROM students WHERE id=?', (student.id,)).fetchone()
            if (self.database.session_generation != generation or not owner
                    or datetime.fromisoformat(owner[0]) != student.created_at):
                raise ConflictError('학생을 다시 선택해 주세요.')
            store = ReportDraftRepository(self.database, expected, student=student)
            if draft:
                store.finish(connection, draft, document.kind, document.format, revision)
            if note:
                note = VersionNote.model_validate(input_values(note, VersionNote))
                if note.counseling_id and not connection.execute(
                        """SELECT 1 FROM counseling WHERE id=? AND case_id=? AND student_id=?
                           AND status='completed'""",
                        (note.counseling_id, expected.id if expected else None, student.id)).fetchone():
                    raise ConflictError('이 사례의 완료된 상담 회기를 다시 선택하세요.')
            case = self._save_case(connection, value, expected.id if expected else None, field,
                                   expected=expected,
                                   revision=revision, register=expected is None, structured=structured,
                                   note=None if structured else note, review=document.review)
            if other_draft:
                store.finish_title(connection, case.id, other_draft, document.kind, document.format, drop_other)
            reports = CaseReportRepository(self.database, case)
            if structured:
                return case, reports.save_in_session(connection, document, revision=revision, note=note)
            return case, reports.get_in_session(connection, document.kind, 'legacy_html')

    @staticmethod
    def _save_case(connection, value, case_id, report_field, *, expected, revision, register, structured=False,
                   note=None, review=None):
        if report_field not in HTML_FIELDS.values():
            raise ValueError('지원하지 않는 보고서입니다.')
        data = input_values(value, CounselingCaseInput)
        kind = next(k for k, field in HTML_FIELDS.items() if field == report_field)
        data['updated_at'] = now_text()
        if case_id is None:
            cursor = connection.execute('''INSERT INTO counseling_cases
                (student_id, title, report_html, intake_html, closing_html, created_at, updated_at)
                VALUES (:student_id, :title, :report_html, :intake_html, :closing_html, :updated_at, :updated_at)''', data)
            case_id = cursor.lastrowid
            if register:
                info = dict(stamp(connection), case_id=case_id, revision=1)
                insert(connection, 'case_states', dict(info, status='intake', status_changed_on=today_kst().isoformat()))
                if not structured and (data[report_field] or review and review.encoded()
                                       or note and (note.change_reason or note.counseling_id)):
                    metadata = note.model_dump() if note else {}
                    insert(connection, 'case_reports', dict(info, **metadata, kind=kind, format='legacy_html',
                                                            review_json=review.encoded() if review else None))
        else:
            if expected is not None:
                row = connection.execute('SELECT created_at,updated_at FROM counseling_cases WHERE id=? AND student_id=?',
                                         (case_id, data['student_id'])).fetchone()
                if (not row or expected.id != case_id or expected.student_id != data['student_id']
                        or datetime.fromisoformat(row[0]) != expected.created_at
                        or datetime.fromisoformat(row[1]) != expected.updated_at):
                    raise ConflictError('상담 사례가 변경되거나 삭제되었습니다. 다시 열어 주세요.')
            if structured:
                if expected.title != data['title']:
                    connection.execute('UPDATE counseling_cases SET title=?,updated_at=? WHERE id=?',
                                       (data['title'], data['updated_at'], case_id))
            else:
                archive_html_change(connection, data['student_id'], case_id, report_field, data[report_field],
                                    revision=revision, note=note, review=review)
                data['id'] = case_id
                cursor = connection.execute(f'''UPDATE counseling_cases SET title=:title,
                    {report_field}=:{report_field}, updated_at=:updated_at
                    WHERE id=:id AND student_id=:student_id''', data)
                if not cursor.rowcount:
                    raise NotFoundError('상담 사례를 찾을 수 없습니다.')
        row = connection.execute('SELECT * FROM counseling_cases WHERE id=?', (case_id,)).fetchone()
        return CounselingCase.model_validate(dict(row))
