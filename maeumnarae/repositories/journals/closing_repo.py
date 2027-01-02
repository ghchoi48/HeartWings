"""종결 시점의 사례 집계와 상담자가 지정한 교사 자문 연결."""

from dataclasses import dataclass
from datetime import datetime

from maeumnarae.core.database import ConflictError
from maeumnarae.core.dates import KST
from maeumnarae.core.report_forms import FormData
from maeumnarae.core.rich_text import editor_text
from maeumnarae.repositories.journals.case_data_repo import insert, stamp
from maeumnarae.repositories.journals.case_reference_repo import CaseReferenceRepository, report_items
from maeumnarae.repositories.shared._support import check_page
from maeumnarae.services.case_management.closing import summary_values
from maeumnarae.services.case_management.report_roles import roles_for


@dataclass(frozen=True)
class Consultation:
    id: int
    created: str
    updated: str
    starts_at: str
    status: str
    teacher: str
    title: str
    linked_at: str | None


_CONSULTATIONS = """
    SELECT c.id,c.created_at,c.updated_at,c.starts_at,c.status,t.name,c.title,l.created_at
    FROM consultations c JOIN teachers t ON t.id=c.teacher_id
    LEFT JOIN case_consultations l ON l.consultation_id=c.id AND l.case_id=?
"""


class ClosingRepository(CaseReferenceRepository):
    def excerpts(self, kind, *, locations=False):
        if kind not in ('intake', 'formulation'):
            raise ValueError
        with self._session() as con:
            report = self.get_in_session(con, kind, 'structured')
            legacy = self.get_in_session(con, kind, 'legacy_html')
            items = []
            target = 'initial_concern' if kind == 'intake' else 'understanding'
            if report and isinstance(report.data, FormData):
                by_id = {fid: role for role, fid in roles_for(report.data.definition).items()}
                for field_id, label, text in report_items(report.data):
                    key = by_id.get(field_id, field_id)
                    if kind == 'intake':
                        if key not in ('referral_route', 'referral_types', 'referral_other',
                                       'presenting_problem', 'statements', 'body'):
                            continue
                        target = 'referral' if key.startswith('referral_') else 'initial_concern'
                    elif key == 'approach':
                        continue
                    item = (target, label, text)
                    items.append((item, report.created_at, (field_id,)) if locations else item)
            if text := editor_text(legacy.html):
                item = ('initial_concern' if kind == 'intake' else 'understanding', '기존 자유서식', text)
                items.append((item, legacy.created_at, ()) if locations else item)
            return items

    def goal_histories(self):
        with self._session() as con:
            return self._goal_histories(con, lambda: None)

    def summary(self):
        with self._session() as con:
            now = datetime.now(KST)
            info = con.execute("""SELECT c.title,s.started_on,s.closed_on,p.counselor_name
                FROM counseling_cases c LEFT JOIN case_states s ON c.id=s.case_id
                JOIN school_settings p ON p.id=1 WHERE c.id=? AND c.student_id=?""",
                (self.case_id, self.student_id)).fetchone()
            sessions = con.execute("""SELECT starts_at,duration_minutes,category,counseling_target,counseling_method
                FROM counseling WHERE case_id=? AND student_id=? AND status='completed'""",
                (self.case_id, self.student_id))
            tests = con.execute("""SELECT test_date,target,title FROM psychological_tests t
                WHERE student_id=? AND EXISTS (SELECT 1 FROM case_evidence e WHERE e.case_id=? AND e.test_id=t.id)
                ORDER BY test_date,id""", (self.student_id, self.case_id))
            teachers = con.execute("""SELECT count(*) FROM case_consultations l
                JOIN consultations c ON c.id=l.consultation_id
                WHERE l.case_id=? AND c.status='completed'""", (self.case_id,)).fetchone()[0]
            return summary_values(info, sessions, tests, teachers, now)

    def consultations(self, *, offset=0, limit=9):
        check_page(limit, offset)
        with self._session() as con:
            rows = con.execute(_CONSULTATIONS + """
                WHERE l.case_id IS NOT NULL OR c.status='completed'
                ORDER BY l.case_id IS NULL,c.starts_at DESC,c.id DESC LIMIT ? OFFSET ?""",
                (self.case_id, limit, offset))
            return [Consultation(*row) for row in rows]

    def change_consultation(self, item: Consultation):
        """번호가 재사용됐거나 표시 이후 원본·연결이 바뀌면 다시 선택한다."""
        with self._session(write=True) as con:
            row = con.execute(_CONSULTATIONS + ' WHERE c.id=?', (self.case_id, item.id)).fetchone()
            if not row or item != Consultation(*row) or (not item.linked_at and item.status != 'completed'):
                raise ConflictError('자문 목록을 다시 확인하세요.')
            if item.linked_at:
                con.execute('DELETE FROM case_consultations WHERE case_id=? AND consultation_id=?',
                            (self.case_id, item.id))
            else:
                info = stamp(con)
                insert(con, 'case_consultations', dict(case_id=self.case_id, consultation_id=item.id,
                                                       created_at=info['created_at'], author=info['author']))
