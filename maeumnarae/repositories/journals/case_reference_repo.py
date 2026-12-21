"""참고자료 목록에는 본문을 싣지 않는다. 상세와 삽입 시에도 같은 범위를 확인한다."""

from dataclasses import dataclass
from datetime import datetime

from maeumnarae.core.database import NotFoundError
from maeumnarae.core.dates import KST
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.shared._support import check_page


@dataclass(frozen=True)
class Reference:
    source: str
    key: int | str
    title: str
    created: str = ''


# 목록과 상세에서 공통으로 사용하는 소유 관계. 열과 조건은 고정된 키로만 선택한다.
_SOURCES = {
    'journal': ('counseling', 'case_id=:case AND student_id=:student',
                'starts_at', 'title', 'content_markdown,content_format'),
    'action': ('counseling', "case_id=:case AND student_id=:student AND trim(follow_up)<>''",
               'starts_at', 'title', "follow_up,'text'"),
    'test': ('psychological_tests', '''student_id=:student AND EXISTS (
                SELECT 1 FROM case_evidence e WHERE e.case_id=:case AND e.test_id=psychological_tests.id)''',
             'test_date', 'title', 'content,content_format'),
    'goal': ('case_goals', 'case_id=:case', '-position', 'substr(goal,1,64)', "goal,'text'"),
    'plan': ('case_followups', 'case_id=:case', 'planned_on', "'추수 상담 계획'",
             "coalesce(planned_on || char(10),'') || plan,'text'"),
}


class CaseReferenceRepository(CaseReportRepository):
    def page(self, category, *, limit=10, offset=0) -> list[Reference]:
        check_page(limit, offset)
        with self._session() as con:
            if category in ('intake', 'formulation'):
                formats = con.execute("""SELECT format FROM case_reports
                    WHERE case_id=? AND kind=? AND format='structured'""", (self.case_id, category))
                items = [Reference(category, 'legacy_html', '자유서식')]
                items.extend(Reference(category, row[0], '항목별 보고서') for row in formats)
                return items[offset:offset + limit]
            parts = []
            for source in (('action', 'plan') if category == 'followup' else (category,)):
                table, where, date, title, _ = _SOURCES[source]
                parts.append(f"""SELECT '{source}' AS source,id,created_at,{date} AS moment,{title} AS label
                                 FROM {table} WHERE {where}""")
            rows = con.execute(' UNION ALL '.join(parts) + ' ORDER BY moment DESC,id DESC,source LIMIT :n OFFSET :o',
                               dict(case=self.case_id, student=self.student_id, n=limit, o=offset))
            result = []
            for source, key, created, moment, label in rows:
                if source in ('journal', 'action'):
                    moment = datetime.fromisoformat(moment).astimezone(KST).strftime('%Y.%m.%d %H:%M')
                if source != 'goal' and moment:
                    label = f'{moment} · {label}'
                result.append(Reference(source, key, label, created))
            return result

    def read(self, item: Reference):
        with self._session() as con:
            if item.source in ('intake', 'formulation'):
                report = self.get_in_session(con, item.source, item.key)
                if report:
                    return (report.html, 'html') if report.format == 'legacy_html' else (report.data, 'form')
            else:
                table, where, _, _, content = _SOURCES[item.source]
                row = con.execute(f'''SELECT {content} FROM {table}
                    WHERE {where} AND id=:key AND created_at=:created''',
                    dict(case=self.case_id, student=self.student_id, key=item.key, created=item.created)).fetchone()
                if row:
                    return tuple(row)
            raise NotFoundError('자료가 삭제되었거나 연결이 해제되었습니다. 목록을 다시 열어 주세요.')
