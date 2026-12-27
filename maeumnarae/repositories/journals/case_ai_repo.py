"""보고서 AI에 제공할 자료만 현재 사례에서 다시 읽는다. 검색 결과는 선택 후보일 뿐이다."""

from dataclasses import dataclass, field
from datetime import datetime

import markdown2

from maeumnarae.core.case_models import HTML_FIELDS
from maeumnarae.core.database import ConflictError, NotFoundError
from maeumnarae.core.dates import KST
from maeumnarae.core.report_forms import FormData
from maeumnarae.core.rich_text import editor_text
from maeumnarae.repositories.journals.case_reference_repo import (
    CaseReferenceRepository, Reference, reference_title, report_items,
)
from maeumnarae.repositories.journals.transcript_repo import timestamp
from maeumnarae.repositories.search_repo import record_filter
from maeumnarae.repositories.shared._support import check_page


@dataclass(frozen=True)
class Material:
    item: Reference = field(repr=False)
    text: str = field(repr=False)
    version: str
    moment: datetime | None = None


# 발화 번호는 해당 축어록의 수정 번호 안에서만 유효하다. 파일명·녹음·다른 발화는 반환하지 않는다.
_UTTERANCES = """
    FROM counseling c JOIN transcripts t ON t.counseling_id=c.id
    JOIN json_each(t.segments) j
    WHERE c.student_id=:student AND c.case_id=:case AND c.status='completed' AND j.type='object'
"""
_MISSING = '선택한 기록이 바뀌었거나 삭제되었습니다. 다시 선택해 주세요.'


def _utterance(key, revision, owner, created, start, index, second):
    day = datetime.fromisoformat(start).astimezone(KST).strftime('%Y.%m.%d %H:%M')
    return Reference('utterance', key, f'{day} · 축어록 {key} · {index + 1}번째 발화 ({timestamp(second)})',
                     f'{owner}/{created}/{revision}', str(index))


class CaseAIRepository(CaseReferenceRepository):
    def _source(self, source):
        if source not in ('journal', 'test', 'goal', 'plan', 'action'):
            raise ValueError('지원하지 않는 자료입니다.')
        table, where, moment, label, content = super()._source(source)
        if table == 'counseling':
            where += " AND status='completed'"
        return table, where, moment, label, content

    def _last_formulation(self, con):
        # 근거 연결만 있는 빈 자유 서식은 기준일에서 제외한다.
        rows = con.execute("""SELECT updated_at FROM case_reports
                              WHERE case_id=? AND kind='formulation'
                              AND (format='structured' OR revision>1 OR EXISTS (
                                  SELECT 1 FROM counseling_cases c
                                  WHERE c.id=case_reports.case_id AND c.report_html<>''))""",
                           (self.case_id,))
        return max((datetime.fromisoformat(row[0]) for row in rows), default=None)

    def last_formulation(self):
        with self._session() as con:
            return self._last_formulation(con)

    def candidates(self, category, *, query='', limit=10, offset=0, since=None):
        check_page(limit, offset)
        if since is None and category in ('goal', 'plan', 'action'):
            return self.page(category, limit=limit, offset=offset)
        params = dict(case=self.case_id, student=self.student_id, n=limit, o=offset)
        with self._session() as con:
            if category in HTML_FIELDS:
                return [m.item for m in self._report_materials(con, category)][offset:offset + limit]
            if category == 'utterance':
                rows = con.execute("""SELECT t.id,t.revision,c.id,c.created_at,c.starts_at,j.key,
                                      json_extract(j.value,'$.start')""" + _UTTERANCES +
                                   ' ORDER BY c.starts_at DESC,c.id DESC,t.id,j.key LIMIT :n OFFSET :o', params)
                return [_utterance(*row) for row in rows]
            table, where, moment, label, _ = self._source(category)
            if since is not None:
                # julianday는 같은 밀리초 안에서 순서를 잃는다. 적용 직전 검사와 동일하게 비교한다.
                con.create_function('created_after', 1, lambda value: datetime.fromisoformat(value) > since)
                where += ' AND created_after(created_at)'
            match = record_filter(con, table, query, params) if category in ('journal', 'test') else '1'
            rows = con.execute(f"""SELECT id,created_at,{moment},{label} FROM {table}
                WHERE {where} AND {match} ORDER BY {moment} DESC,id DESC LIMIT :n OFFSET :o""", params)
            return [Reference(category, key, reference_title(category, date, title), created)
                    for key, created, date, title in rows]

    def _report_materials(self, con, kind, mode=None):
        if mode in (None, 'legacy_html'):
            report = self.get_in_session(con, kind, 'legacy_html')
            text = editor_text(report.html)
            if text:
                item = Reference(kind, 'legacy_html', '자유서식', report.created_at.isoformat())
                yield Material(item, text, str(report.revision))
        if mode in (None, 'structured'):
            report = self.get_in_session(con, kind, 'structured')
            if not report or not isinstance(report.data, FormData):
                return
            allowed = {f.id for f in report.data.definition.fields()
                       if f.printable and f.type not in ('linked', 'hypotheses')
                       and f.id not in ('student', 'counselor', 'case_title')}
            for key, title, text in report_items(report.data):
                if key in allowed:
                    item = Reference(kind, 'structured', title, report.created_at.isoformat(), key)
                    yield Material(item, text, str(report.revision))

    def _read(self, con, item):
        if item.source == 'utterance':
            row = con.execute("""SELECT t.id,t.revision,c.id,c.created_at,c.starts_at,j.key,
                json_extract(j.value,'$.start'),json_extract(j.value,'$.text'),
                (SELECT value FROM json_each(t.roles) WHERE key=json_extract(j.value,'$.speaker'))"""
                + _UTTERANCES + ' AND t.id=:key AND j.key=:idx',
                dict(case=self.case_id, student=self.student_id, key=item.key, idx=int(item.field_id))).fetchone()
            if row and _utterance(*row[:7]) == item and row[7].strip() and row[8]:
                return Material(item, f'{row[8]} · {row[7].strip()}', item.created)
        elif item.source in HTML_FIELDS:
            for material in self._report_materials(con, item.source, item.key):
                if material.item == item:
                    return material
        else:
            current = self._snapshot(con, item)
            if current.item == item:
                text = current.value
                if current.kind == 'markdown':
                    text = markdown2.markdown(text, extras=['fenced-code-blocks', 'tables'])
                if current.kind in ('html', 'markdown'):
                    text = editor_text(text)
                if text.strip():
                    moment = None
                    if item.source == 'journal':
                        row = con.execute('SELECT starts_at FROM counseling WHERE id=? AND case_id=? AND student_id=?',
                                          (item.key, self.case_id, self.student_id)).fetchone()
                        moment = datetime.fromisoformat(row[0])
                    return Material(item, text.strip(), current.fingerprint, moment)
                raise ValueError('선택한 자료에 본문이 없습니다.')
        raise NotFoundError(_MISSING)

    def preview(self, item):
        with self._session() as con:
            return self._read(con, item)

    def confirm(self, materials, since=None):
        """한 트랜잭션에서 사용자가 본 원문과 비교한다. 모델은 이 트랜잭션 밖에서 실행한다."""
        with self._session() as con:
            if since is not None and self._last_formulation(con) != since:
                raise ConflictError(_MISSING)
            for original in materials:
                if self._read(con, original.item) != original:
                    raise ConflictError(_MISSING)
            return self.database.shared_write_revision
