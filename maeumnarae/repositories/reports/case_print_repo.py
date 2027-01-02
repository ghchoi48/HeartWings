"""학생·사례·생성 시각·세션을 확인한 단일 읽기에서 선택한 정식 저장본만 가져온다."""

from datetime import datetime
from types import SimpleNamespace

from maeumnarae.core.dates import KST
from maeumnarae.core.case_models import HTML_FIELDS
from maeumnarae.core.relationship_maps import TITLES
from maeumnarae.repositories.journals.diagram_repo import read_diagram
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.services.case_management.closing import outcome
from maeumnarae.services.case_management.followups import STATUSES
from maeumnarae.services.case_management.goals import GoalHistory, criteria_text, STATUSES as GOAL_STATUS
from maeumnarae.services.case_management.intake import student_summary
from maeumnarae.services.reports.case_print_models import (
    Block, CasePrintRequest, CaseSnapshot, Document, map_document, report_document,
)


def _join(*parts):
    return ' · '.join(str(x) for x in parts if x)


def _snapshot(request, documents, info):
    school = request.school and not request.mask_personal
    counselor = request.counselor and not request.mask_personal
    redact = tuple(x for x in (info['title'] if request.mask_personal else '',
                               info['name'] if request.hide_name else '',
                               '' if school else info['school_name'],
                               '' if counselor else info['counselor_name']) if x)
    description = _join(None if request.mask_personal else info['title'],
                        info['school_name'] if school else '',
                        f"상담자 {info['counselor_name']}" if counselor and info['counselor_name'] else '')
    if request.target != 'combined':
        description = _join('학생 (가림)' if request.hide_name else info['name'], description)
    return CaseSnapshot(request, tuple(documents), description, redact)


def report_preview_snapshot(database, report, student_name, title) -> CaseSnapshot:
    """작성 중인 한 서식에 인쇄 기본값을 적용한다. DB에서는 가림에 필요한 정보만 읽는다."""
    request = CasePrintRequest(target=report.kind, legacy=(report.kind,) if report.format == 'legacy_html' else ())
    with database.session() as con:
        settings = con.execute('SELECT school_name, counselor_name FROM school_settings WHERE id=1').fetchone()
    info = dict(settings, name=student_name, title=title)
    document = report_document(report.kind, report, request)
    return _snapshot(request, (document,) if document.blocks else (), info)


class CasePrintRepository(CaseReportRepository):
    def structured_kinds(self):
        with self._session() as con:
            return {row[0] for row in con.execute(
                "SELECT kind FROM case_reports WHERE case_id=? AND format='structured'", (self.case_id,))}

    def snapshot(self, request: CasePrintRequest, *, cancelled=None) -> CaseSnapshot:
        selected = request.selected()

        def check():
            if cancelled is not None and cancelled.is_set():
                raise ValueError('출력이 취소되었습니다.')

        with self._session() as con:
            check()
            info = con.execute("""SELECT c.title,s.name,s.school_year,s.grade,s.classroom,s.student_number,s.status,
                                   p.school_name,p.counselor_name
                FROM counseling_cases c JOIN students s ON s.id=c.student_id JOIN school_settings p ON p.id=1
                WHERE c.id=? AND c.student_id=?""", (self.case_id, self.student_id)).fetchone()
            documents = []
            histories = None
            for key in selected:
                check()
                if key in TITLES:
                    doc = map_document(key, read_diagram(con, self.student_id, self.case_id, key), request)
                elif key in HTML_FIELDS:
                    mode = 'legacy_html' if key in request.legacy else 'structured'
                    doc = report_document(key, self.get_in_session(con, key, mode), request)
                elif key == 'student':
                    student = SimpleNamespace(**dict(info))
                    if request.hide_name:
                        student.name = '학생 (가림)'
                    text = '개인정보 가림' if request.mask_personal else student_summary(student)
                    doc = Document(key, (Block('', text),))
                elif key in ('goals', 'charts'):
                    if histories is None:
                        histories = self._goal_histories(con, check)
                    doc = Document(key, tuple(self._goals_and_charts(key, histories)))
                elif key == 'journals':
                    doc = Document(key, tuple(self._journals(con, check)))
                elif key == 'tests':
                    doc = Document(key, tuple(self._tests(con, check)))
                elif key == 'followups':
                    doc = Document(key, tuple(self._followups(con)))
                if doc.blocks or doc.relationship_map:
                    documents.append(doc)
                elif not request.skip_empty:
                    documents.append(Document(key, (Block('', '미작성'),), doc.subtitle))
            return _snapshot(request, documents, info)

    @staticmethod
    def _goals_and_charts(key, histories):
        for n, history in enumerate(histories, 1):
            goal = history.goal
            if key == 'charts':
                records = tuple(p for p in history.records if p.status in (None, 'completed'))
                for points in GoalHistory(goal, records).series():
                    criteria = points[0].review.criteria
                    if not criteria.bounds or not any(p.review.score is not None for p in points):
                        continue
                    row = outcome(goal, points)
                    bounds = None if criteria.evaluation == 'frequency' else criteria.bounds
                    yield Block(row['criteria'], row['points'], 'graph', f"목표 {n} · {row['goal']}", bounds)
                continue
            text = '\n'.join(filter(None, (GOAL_STATUS[goal.status], criteria_text(goal))))
            yield Block(f'목표 {n} · {goal.goal}', text)
            for point in history.records:
                when, _, detail = point.detail().partition('\n')
                yield Block(when, detail)

    def _journals(self, con, check):
        rows = con.execute("""SELECT starts_at,duration_minutes,title,counseling_method,counseling_target,
                              counseling_area,content_markdown,content_format,follow_up
            FROM counseling WHERE student_id=? AND case_id=? AND status='completed' ORDER BY starts_at,id""",
            (self.student_id, self.case_id))
        for n, (start, minutes, title, method, target, area, content, fmt, follow) in enumerate(rows, 1):
            check()
            when = datetime.fromisoformat(start).astimezone(KST)
            heading = _join(f'{n}회기', f'{when:%Y.%m.%d %H:%M}', f'{minutes}분' if minutes else '', title)
            yield Block(_join(method, target, area), content, fmt, heading)
            if follow:
                yield Block('후속 조치', follow)

    def _tests(self, con, check):
        rows = con.execute("""SELECT test_date,test_time,target,title,content,content_format
            FROM psychological_tests t WHERE student_id=? AND EXISTS (
                SELECT 1 FROM case_evidence e WHERE e.case_id=? AND e.test_id=t.id)
            ORDER BY test_date,test_time,id""", (self.student_id, self.case_id))
        for day, clock, target, title, content, fmt in rows:
            check()
            yield Block(_join(day, clock, target, title), content, fmt)

    def _followups(self, con):
        rows = con.execute("""SELECT f.planned_on,f.plan,f.method,f.postponed,j.starts_at,j.status,j.counseling_method
            FROM case_followups f LEFT JOIN counseling j
            ON j.id=f.counseling_id AND j.case_id=f.case_id AND j.student_id=?
            WHERE f.case_id=? ORDER BY coalesce(j.starts_at,f.planned_on),f.id""", (self.student_id, self.case_id))
        for day, plan, method, postponed, start, status, current_method in rows:
            if start:
                day = datetime.fromisoformat(start).astimezone(KST).strftime('%Y.%m.%d %H:%M')
                method = current_method
            if status == 'scheduled' and postponed:
                status = 'postponed'
            yield Block(_join(day, STATUSES.get(status, '예약 미연결'), method), plan)
