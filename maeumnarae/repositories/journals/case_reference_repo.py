"""참고자료 목록에는 본문을 싣지 않는다. 상세와 삽입 시에도 같은 범위를 확인한다."""

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime

from maeumnarae.core.database import DatabaseError, NotFoundError
from maeumnarae.core.dates import KST
from maeumnarae.core.report_forms import EvidenceLink, FormData
from maeumnarae.repositories.journals.case_data_repo import insert, stamp
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.shared._support import check_page


@dataclass(frozen=True)
class Reference:
    source: str
    key: int | str
    title: str
    created: str = ''
    field_id: str | None = None


@dataclass(frozen=True)
class Snapshot:
    item: Reference
    value: object
    kind: str
    fingerprint: str

    def link(self, role):
        item = self.item
        return EvidenceLink(source=item.source, key=item.key, created=item.created, field_id=item.field_id,
                            title=item.title, role=role, fingerprint=self.fingerprint)


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def report_items(data):
    for section, fields in data.visible_sections():
        for field in fields:
            value = data.values.get(field.id)
            if field.type == 'linked' or field.empty(value):
                continue
            if field.type == 'table':
                # 제공자·내용·출처·확인일은 행 단위로 구분한다.
                text = '\n\n'.join('\n'.join(f'{col.label} · {row[col.id]}' for col in field.columns
                                            if row.get(col.id)) for row in value)
            elif field.type == 'hypotheses':
                text = '\n\n'.join('\n'.join(f'{label} · {line}' for label, line in row.lines()) for row in value)
            else:
                text = '\n'.join(field.texts(value))
            yield field.id, f'{data.definition.name} · {section.title} · {field.label}', text


def reference_title(source, moment, label):
    if source in ('journal', 'action'):
        moment = datetime.fromisoformat(moment).astimezone(KST).strftime('%Y.%m.%d %H:%M')
    return f'{moment} · {label}' if source != 'goal' and moment else label


# 목록과 상세에서 공통으로 사용하는 소유 관계. 열과 조건은 고정된 키로만 선택한다.
_SOURCES = {
    'journal': ('counseling', 'case_id=:case AND student_id=:student',
                'starts_at', 'title', 'content_markdown,content_format'),
    'action': ('counseling', "case_id=:case AND student_id=:student AND trim(follow_up)<>''",
               'starts_at', 'title', "follow_up,'text'"),
    'test': ('psychological_tests', '''student_id=:student AND EXISTS (
                SELECT 1 FROM case_evidence e WHERE e.case_id=:case AND e.test_id=psychological_tests.id)''',
             'test_date', "target || ' · ' || title", 'content,content_format'),
    'unlinked_test': ('psychological_tests', '''student_id=:student AND NOT EXISTS (
                SELECT 1 FROM case_evidence e WHERE e.case_id=:case AND e.test_id=psychological_tests.id)''',
                      'test_date', "target || ' · ' || title", None),
    'goal': ('case_goals', 'case_id=:case', '-position', 'substr(goal,1,64)', "goal,'text'"),
    'plan': ('case_followups', 'case_id=:case', 'planned_on', "'추수 상담 계획'",
             "coalesce(planned_on || char(10),'') || plan,'text'"),
}


class CaseReferenceRepository(CaseReportRepository):
    def _source(self, source):
        return _SOURCES[source]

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
                table, where, date, title, _ = self._source(source)
                parts.append(f"""SELECT '{source}' AS source,id,created_at,{date} AS moment,{title} AS label
                                 FROM {table} WHERE {where}""")
            rows = con.execute(' UNION ALL '.join(parts) + ' ORDER BY moment DESC,id DESC,source LIMIT :n OFFSET :o',
                               dict(case=self.case_id, student=self.student_id, n=limit, o=offset))
            return [Reference(source, key, reference_title(source, moment, label), created)
                    for source, key, created, moment, label in rows]

    def connect_test(self, item, generation):
        """검사 목록에서 명시적으로 선택한 대상만 한 번 연결한다."""
        if item.source != 'unlinked_test':
            raise ValueError
        table, where, moment, title, _ = self._source(item.source)
        with self._session(write=True) as con:
            row = con.execute(f"""SELECT {moment},{title} FROM {table}
                WHERE {where} AND id=:key AND created_at=:created""",
                dict(case=self.case_id, student=self.student_id, key=item.key, created=item.created)).fetchone()
            if (self.database.session_generation != generation or not row
                    or reference_title(item.source, *row) != item.title):
                raise NotFoundError('검사 목록을 다시 확인하세요.')
            info = stamp(con)
            insert(con, 'case_evidence', dict(case_id=self.case_id, test_id=item.key,
                                              created_at=info['created_at'], author=info['author']))

    def intake_items(self):
        report = self.get('intake', 'structured')
        if not report:
            raise NotFoundError('접수 면접을 다시 확인하세요.')
        if not isinstance(report.data, FormData):
            return None
        return [Reference('intake', 'structured', label, report.created_at.isoformat(), key)
                for key, label, _ in report_items(report.data)]

    def read(self, item: Reference):
        snapshot = self.snapshot(item)
        return snapshot.value, snapshot.kind

    def snapshot(self, item):
        with self._session() as con:
            return self._snapshot(con, item)

    def _snapshot(self, con, item):
        if item.source in ('intake', 'formulation'):
            report = self.get_in_session(con, item.source, item.key)
            if report and (not item.created or item.created == report.created_at.isoformat()):
                item = replace(item, created=report.created_at.isoformat())
                if report.format == 'legacy_html':
                    return Snapshot(item, report.html, 'html', _digest(report.revision, report.html))
                if item.field_id is None:
                    return Snapshot(item, report.data, 'form', _digest(report.revision))
                if isinstance(report.data, FormData):
                    for key, title, text in report_items(report.data):
                        if key == item.field_id:
                            return Snapshot(replace(item, title=title), text, 'text',
                                            _digest(report.revision, title, text))
                    # 숨겨졌거나 비워진 항목의 이전 값은 표시하지 않는다.
                    return Snapshot(item, '', 'text', _digest(report.revision, None))
        else:
            table, where, date, title, content = self._source(item.source)
            if not content:
                raise ValueError
            row = con.execute(f"""SELECT {content},{date},{title},updated_at FROM {table}
                WHERE {where} AND id=:key AND created_at=:created""",
                dict(case=self.case_id, student=self.student_id, key=item.key, created=item.created)).fetchone()
            if row:
                label = reference_title(item.source, row[2], row[3])
                if item.source == 'goal':
                    text = self._goal_history(con, item.key).report_text()
                    return Snapshot(replace(item, title=label), text, 'text', _digest(*row, text))
                return Snapshot(replace(item, title=label), row[0], row[1], _digest(*row))
        raise NotFoundError('원본이 삭제되었거나 연결이 해제되었습니다.')

    def link_statuses(self, links):
        try:
            with self._session() as con:
                return {link: self.inspect_link(link, con)[0] for link in links}
        except DatabaseError:
            return {link: '원본 확인 불가' for link in links}

    def inspect_link(self, link: EvidenceLink, con=None):
        item = Reference(link.source, link.key, link.title, link.created, link.field_id)
        try:
            current = self._snapshot(con, item) if con is not None else self.snapshot(item)
        except NotFoundError:
            return '원본 삭제 또는 연결 해제', None
        except (DatabaseError, ValueError):
            return '원본 확인 불가', None
        status = '연결 당시와 동일' if current.fingerprint == link.fingerprint else '원본 수정됨'
        return status, current
