"""참고자료 목록에는 본문을 싣지 않는다. 상세와 삽입 시에도 같은 범위를 확인한다."""

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime

from maeumnarae.core.database import DatabaseError, NotFoundError
from maeumnarae.core.dates import KST
from maeumnarae.core.models import FamilyInput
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
    session: int | None = None

    @property
    def caption(self):
        return f'{self.session}회기 · {self.title}' if self.session else self.title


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


def report_items(data, *, only=None):
    for section, fields in data.visible_sections():
        for field in fields:
            if only is not None and field.id not in only:
                continue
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
            return self._page(con, category, limit, offset)

    def _page(self, con, category, limit, offset):
        if category == 'family':
            row = con.execute('SELECT created_at FROM students WHERE id=?', (self.student_id,)).fetchone()
            return [Reference('family', self.student_id, '학생 가족 정보', row[0])] if row and not offset else []
        if category == 'hypothesis':
            report = self.get_in_session(con, 'formulation', 'structured')
            if not report or not isinstance(report.data, FormData):
                return []
            ids = {f.id for f in report.data.definition.fields() if f.type == 'hypotheses'}
            return [Reference('formulation', 'structured', label, report.created_at.isoformat(), key)
                    for key, label, _ in report_items(report.data) if key in ids][offset:offset + limit]
        if category in ('journal', 'early'):
            return [item for item, _ in self._journals(con, category, limit, offset)]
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

    def _journals(self, con, category, limit, offset, *, body=False):
        _, where, _, _, content = self._source('journal')
        order = 'ASC' if category == 'early' else 'DESC'
        if category == 'early':
            where += " AND status='completed'"
        # 회기 번호 계산과 정렬에는 본문을 넣지 않는다. 검색할 때만 공개 본문을 한 행씩 읽는다.
        columns = ',' + content if body else ''
        rows = con.execute(f"""WITH numbered AS (
                SELECT id, CASE WHEN status='completed'
                       THEN sum(status='completed') OVER (ORDER BY starts_at,id) END AS session
                FROM counseling WHERE {where})
            SELECT id,created_at,starts_at,title,session{columns}
            FROM numbered JOIN counseling USING(id)
            ORDER BY starts_at {order},id {order} LIMIT :n OFFSET :o""",
            dict(case=self.case_id, student=self.student_id, n=limit, o=offset))
        for row in rows:
            key, created, moment, label, number = row[:5]
            yield Reference('journal', key, reference_title('journal', moment, label), created, session=number), row[5:]

    def _matches(self, con, category, needle, display):
        if category == 'journal':
            for item, content in self._journals(con, category, -1, 0, body=bool(needle)):
                if not needle or needle in item.caption.casefold() or needle in display(*content).casefold():
                    yield item
            return
        start = 0
        while True:
            items = self._page(con, category, 32, start)
            for item in items:
                if needle and needle not in item.caption.casefold():
                    snap = self._snapshot(con, item)
                    if needle not in display(snap.value, snap.kind).casefold():
                        continue
                yield item
            if len(items) < 32:
                return
            start += len(items)

    def search(self, categories, query, display, *, limit=10, offset=0):
        """표시 가능한 본문과 제목만 로컬에서 찾는다. 한 번에 한 페이지의 결과만 반환한다."""
        check_page(limit, offset)
        needle = query.strip().casefold()
        found = []
        with self._session() as con:
            for category in categories:
                if category not in ('intake', 'formulation', 'journal', 'test', 'goal', 'followup', 'family'):
                    raise ValueError('현재 사례의 자료 종류를 선택하세요.')
                for item in self._matches(con, category, needle, display):
                    if offset:
                        offset -= 1
                        continue
                    found.append((category, item))
                    if len(found) == limit:
                        return found
        return found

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
        if item.source == 'family':
            row = con.execute('SELECT family_members FROM students WHERE id=? AND created_at=?',
                              (self.student_id, item.created)).fetchone()
            if not row or item.key != self.student_id:
                raise NotFoundError('학생 정보를 다시 확인하세요.')
            lines = []
            for member in FamilyInput(family_members=json.loads(row[0])).family_members:
                if member.name or member.relationship:
                    living = '동거' if member.lives_together else '비동거'
                    lines.append(' · '.join(filter(None, (member.relationship, member.name, living))))
            text = '\n'.join(lines)
            return Snapshot(item, text, 'text', _digest(text))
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
