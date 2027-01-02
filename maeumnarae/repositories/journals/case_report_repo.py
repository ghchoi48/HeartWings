"""사례 보고서 원본, 이전 버전, 편집 세션별 임시본과 개인 서식."""

import json
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

from maeumnarae.core.case_models import (
    HTML_FIELDS, CaseReport, CaseReportInput, CaseTemplate, CaseTemplateInput, GoalTemplate, GoalTemplateInput,
    ReportDraft, VersionNote, case_record,
)
from maeumnarae.core.case_schema import GOAL_TEMPLATE_SCHEMA
from maeumnarae.core.database import ConflictError, Database, NotFoundError
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_data_repo import insert, require_change, stamp
from maeumnarae.repositories.journals.report_draft_repo import (
    ReportDraftRepository, ReportReadError, content as _content, read_report as _read,
)
from maeumnarae.repositories.shared._support import check_page, input_values, now_text

_KEY = 'case_id=? AND kind=? AND format=?'


def _same_document(previous, data):
    # 필드 순서 차이는 무시하되 이전 평면 서식의 False와 0은 구별한다.
    old = previous.model_dump(mode='json', include=set(CaseReportInput.model_fields))
    return json.dumps(old, sort_keys=True, ensure_ascii=False) == json.dumps(data, sort_keys=True, ensure_ascii=False)


def _check_update(original, body):
    if isinstance(original, FormData):
        if body['definition'] != original.definition.model_dump(mode='json'):
            raise ConflictError('작성 당시 서식으로 보고서를 다시 열어 주세요.')
        for field in original.definition.fields():
            if field.type == 'linked' and body['values'].get(field.id) != original.values.get(field.id):
                raise ValueError('저장된 연동 정보는 변경할 수 없습니다.')
    elif isinstance(body['definition'], dict):
        raise ConflictError('기존 항목별 보고서는 다른 서식으로 바꿀 수 없습니다.')


def _current(con, case_id, kind, mode):
    if kind not in HTML_FIELDS or mode not in ('legacy_html', 'structured'):
        raise ValueError('지원하지 않는 보고서입니다.')
    row = con.execute(f'SELECT * FROM case_reports WHERE {_KEY}', (case_id, kind, mode)).fetchone()
    if mode == 'structured':
        return dict(row) if row else None
    original = con.execute(f'SELECT {HTML_FIELDS[kind]},created_at,updated_at,author FROM counseling_cases WHERE id=?',
                           (case_id,)).fetchone()
    if row:
        return dict(row, html=original[0])
    # 구버전 원본은 읽기만으로 메타데이터를 만들지 않는다.
    return dict(case_id=case_id, kind=kind, format=mode, revision=1,
                template_id=None, template_version=None, schema_version=None, data_json=None,
                html=original[0], created_at=original[1], updated_at=original[2], author=original[3])


def _replace(con, key, previous, content, note=None):
    """직전 원본을 보존한다. 현재본을 지웠다 다시 만들어도 번호를 재사용하지 않는다."""
    if previous:
        insert(con, 'case_report_versions', previous)
        version = previous['revision'] + 1
        info = dict(created_at=previous['created_at'], updated_at=now_text(), author=previous['author'])
    else:
        version = con.execute(f'SELECT coalesce(max(revision),0)+1 FROM case_report_versions WHERE {_KEY}',
                              key).fetchone()[0]
        info = stamp(con)
    data = dict(content, **info, case_id=key[0], revision=version)
    data.pop('html', None)
    if note is not None or previous and 'change_reason' in previous:
        data.update(input_values(note or VersionNote(), VersionNote))
    fields = ','.join(f'{name}=excluded.{name}' for name in data if name not in ('case_id', 'kind', 'format'))
    con.execute(f'''INSERT INTO case_reports ({",".join(data)}) VALUES ({",".join("?" for _ in data)})
                    ON CONFLICT(case_id,kind,format) DO UPDATE SET {fields}''', tuple(data.values()))


def archive_html_change(con, student_id, case_id, field, html, *, revision=None, note=None, review=None):
    """기존 사례 편집기에서 실제로 바뀐 열만 같은 트랜잭션에서 이력으로 옮긴다."""
    if not con.execute('SELECT 1 FROM counseling_cases WHERE id=? AND student_id=?', (case_id, student_id)).fetchone():
        return
    kind = next(k for k, column in HTML_FIELDS.items() if column == field)
    key = case_id, kind, 'legacy_html'
    previous = _current(con, *key)
    if revision is not None and previous['revision'] != revision:
        raise ConflictError('보고서가 변경되었습니다. 다시 열어 주세요.')
    original = _read(previous)
    if review is None:
        # 일반 사례 편집 경로에서도 완료된 자유서식이 수정되면 검토 대상으로 돌린다.
        review = original.review
        if previous['html'] != html and review.state == 'complete':
            review = review.model_copy(update={'state': 'review'})
    if previous['html'] != html or original.review != review:
        _replace(con, key, previous, dict(previous, review_json=review.encoded()), note)


class CaseReportRepository(ReportDraftRepository):
    def editor_snapshot(self, kind):
        """같은 읽기 시점의 두 원본과 임시본 건수. 미지원 항목식도 자유서식은 계속 연다."""
        with self._session() as con:
            legacy = self.get_in_session(con, kind, 'legacy_html')
            count = self._draft_count(con, kind)
            try:
                current = self.get_in_session(con, kind, 'structured')
            except ReportReadError as error:
                return legacy, None, count, str(error)
            return legacy, current, count, ''

    def get(self, kind, mode) -> CaseReport | None:
        with self._session() as con:
            return self.get_in_session(con, kind, mode)

    def get_in_session(self, con, kind, mode):
        row = _current(con, self.case_id, kind, mode)
        return _read(row) if row else None

    def save(self, value: CaseReportInput, *, revision=0, draft: ReportDraft | None = None,
             note: VersionNote | None = None) -> CaseReport:
        """항목별 원본 저장. 기존 본문 편집은 CaseRepository에서만 한다."""
        with self._session(write=True) as con:
            return self.save_in_session(con, value, revision=revision, draft=draft, note=note)

    def save_in_session(self, con, value, *, revision, draft=None, note=None):
        """소유 관계를 확인한 같은 트랜잭션에서 사례명과 본문을 함께 저장한다."""
        data = self._input(value, CaseReportInput)
        key = self.case_id, data['kind'], data['format']
        previous = _current(con, *key)
        if revision != (previous['revision'] if previous else 0):
            raise ConflictError('보고서가 변경되었습니다. 다시 열어 주세요.')
        if value.format == 'legacy_html' and previous['html'] != data['html']:
            raise ValueError('기존 자유서식의 본문이 다릅니다.')
        original = _read(previous) if previous else None
        if original and value.format == 'structured':
            _check_update(original.data, data['data'])
        if draft:
            self.finish(con, draft, value.kind, value.format, revision)
        if original and _same_document(original, data):
            return original
        _replace(con, key, previous, _content(data), note)
        return case_record('case_reports', _current(con, *key))

    def delete_structured(self, kind, revision):
        key = self.case_id, kind, 'structured'
        with self._session(write=True) as con:
            previous = _current(con, *key)
            if not previous or previous['revision'] != revision:
                raise ConflictError('보고서가 변경되었습니다. 다시 열어 주세요.')
            _read(previous)
            insert(con, 'case_report_versions', previous)
            con.execute(f'DELETE FROM case_reports WHERE {_KEY}', key)

    def history(self, kind, mode, *, limit=10, offset=0) -> list[CaseReport]:
        check_page(limit, offset)
        with self._session() as con:
            return [_read(row, 'case_report_versions') for row in con.execute(
                f'SELECT * FROM case_report_versions WHERE {_KEY} ORDER BY revision DESC LIMIT ? OFFSET ?',
                (self.case_id, kind, mode, limit, offset))]

    def sessions(self):
        with self._session() as con:
            rows = con.execute('''SELECT id,starts_at FROM counseling WHERE student_id=? AND case_id=?
                                  AND status='completed' ORDER BY starts_at,id''', (self.student_id, self.case_id))
            return {row[0]: (number, datetime.fromisoformat(row[1])) for number, row in enumerate(rows, 1)}

    def versions(self, kind, mode, *, limit=20, offset=0):
        # 목록과 비교 대상 선택에는 과거 본문을 읽지 않는다.
        check_page(limit, offset)
        with self._session() as con:
            rows = con.execute(f'''SELECT revision,updated_at,change_reason,counseling_id
                                   FROM case_report_versions WHERE {_KEY}
                                   ORDER BY revision DESC LIMIT ? OFFSET ?''',
                               (self.case_id, kind, mode, limit, offset))
            return [(row[0], datetime.fromisoformat(row[1]), row[2], row[3]) for row in rows]

    @staticmethod
    def _version(con, key, number):
        row = con.execute(f'SELECT * FROM case_report_versions WHERE {_KEY} AND revision=?',
                          (*key, number)).fetchone()
        if not row:
            raise NotFoundError('해당 버전을 찾을 수 없습니다.')
        return _read(row, 'case_report_versions')

    def version(self, kind, mode, number):
        with self._session() as con:
            return self._version(con, (self.case_id, kind, mode), number)

    def restore(self, kind, mode, number, *, revision, expected_updated_at=None):
        """선택한 이력의 검증된 원본만 복사한다. 작성 당시의 정의와 연동 값도 복원한다."""
        key = self.case_id, kind, mode
        with self._session(write=True) as con:
            previous = _current(con, *key)
            updated = con.execute('SELECT updated_at FROM counseling_cases WHERE id=?', (self.case_id,)).fetchone()
            if (revision != (previous['revision'] if previous else 0)
                    or expected_updated_at and datetime.fromisoformat(updated[0]) != expected_updated_at):
                raise ConflictError('보고서 또는 사례가 변경되었습니다. 다시 열어 주세요.')
            source = self._version(con, key, number)
            data = input_values(source, CaseReportInput)
            if previous:
                original = _read(previous)
                if _same_document(original, data):
                    return original
            note = VersionNote(change_reason=f'버전 {number} 복원', counseling_id=source.counseling_id)
            _replace(con, key, previous, _content(data), note)
            if mode == 'legacy_html':
                con.execute(f'''UPDATE counseling_cases SET {HTML_FIELDS[kind]}=?,
                                updated_at=(SELECT updated_at FROM case_reports WHERE {_KEY}) WHERE id=?''',
                            (source.html, *key, self.case_id))
            return self.get_in_session(con, kind, mode)


class _PersonalTemplates:
    def __init__(self, database: Database):
        self.database = database
        self.generation = database.session_generation

    @contextmanager
    def _session(self, *, write=False):
        with self.database.session(write=write) as con:
            if self.database.session_generation != self.generation:
                raise ConflictError('DB가 변경되었습니다. 서식 관리를 다시 열어 주세요.')
            yield con


class GoalTemplateRepository(_PersonalTemplates):
    def list(self) -> list[GoalTemplate]:
        with self._session() as con:
            if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goal_templates'").fetchone():
                return []
            return [GoalTemplate.model_validate(dict(row)) for row in con.execute(
                'SELECT * FROM goal_templates ORDER BY area,name')]

    def save(self, value: GoalTemplateInput, original: GoalTemplate | None = None) -> GoalTemplate:
        data = GoalTemplateInput.model_validate(value.model_dump()).model_dump()
        key = original.template_id if original else uuid4().hex
        with self._session(write=True) as con:
            con.execute(GOAL_TEMPLATE_SCHEMA)
            if con.execute('SELECT 1 FROM goal_templates WHERE name=? AND template_id<>?',
                           (data['name'], key)).fetchone():
                raise ConflictError('같은 이름의 내 서식이 있습니다. 다른 이름을 입력하세요.')
            if original is None:
                insert(con, 'goal_templates', dict(data, template_id=key, template_version=1))
            else:
                data.update(template_id=key, version=original.template_version)
                require_change(con.execute("""UPDATE goal_templates SET name=:name,area=:area,goal=:goal,
                    indicator=:indicator,intervention=:intervention,evaluation=:evaluation,direction=:direction,
                    template_version=template_version+1 WHERE template_id=:template_id AND template_version=:version""",
                                           data))
            row = con.execute('SELECT * FROM goal_templates WHERE template_id=?', (key,)).fetchone()
            return GoalTemplate.model_validate(dict(row))

    def delete(self, template: GoalTemplate):
        with self._session(write=True) as con:
            require_change(con.execute('DELETE FROM goal_templates WHERE template_id=? AND template_version=?',
                                       (template.template_id, template.template_version)))


class CaseTemplateRepository(_PersonalTemplates):
    """개인 서식은 빈 정의만 보관한다. 작성한 문서와 외래 키를 공유하지 않는다."""

    def list(self) -> list[CaseTemplate]:
        with self._session() as con:
            return [case_record('case_templates', row) for row in con.execute(
                'SELECT * FROM case_templates ORDER BY kind,name,template_id')]

    def default(self, kind) -> CaseTemplate | None:
        with self._session() as con:
            row = con.execute('SELECT * FROM case_templates WHERE kind=? AND is_default=1', (kind,)).fetchone()
            return case_record('case_templates', row) if row else None

    def set_default(self, kind, template: CaseTemplate | None):
        if kind not in HTML_FIELDS or template and template.kind != kind:
            raise ValueError('서식 종류를 확인하세요.')
        with self._session(write=True) as con:
            con.execute('UPDATE case_templates SET is_default=0 WHERE kind=? AND is_default=1', (kind,))
            if template:
                template.form()
                require_change(con.execute("""UPDATE case_templates SET is_default=1
                    WHERE template_id=? AND kind=? AND template_version=?""",
                    (template.template_id, kind, template.template_version)))

    def save(self, value: CaseTemplateInput, *, version=0) -> CaseTemplate:
        data = input_values(value, CaseTemplateInput)
        if data['template_id'].startswith('school.'):
            raise ValueError('기본 제공 서식은 복제해서 수정하세요.')
        data['definition_json'] = json.dumps(data.pop('definition'), ensure_ascii=False, separators=(',', ':'))
        with self._session(write=True) as con:
            if con.execute("""SELECT 1 FROM case_templates
                    WHERE kind=:kind AND name=:name AND template_id<>:template_id""", data).fetchone():
                raise ConflictError('같은 종류에 같은 이름의 서식이 있습니다. 다른 이름으로 저장하세요.')
            if version == 0:
                insert(con, 'case_templates', dict(data, **stamp(con), template_version=1))
            else:
                data.update(updated_at=now_text(), version=version)
                require_change(con.execute("""UPDATE case_templates SET name=:name,description=:description,
                    definition_json=:definition_json,updated_at=:updated_at,template_version=template_version+1
                    WHERE template_id=:template_id AND kind=:kind AND template_version=:version""", data))
            return case_record('case_templates', con.execute(
                'SELECT * FROM case_templates WHERE template_id=?', (data['template_id'],)).fetchone())

    def delete(self, template_id, version):
        with self._session(write=True) as con:
            require_change(con.execute('DELETE FROM case_templates WHERE template_id=? AND template_version=?',
                                       (template_id, version)))
