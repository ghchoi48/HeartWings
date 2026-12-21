"""사례 보고서 원본, 이전 버전, 편집 세션별 임시본과 개인 서식."""

import json

from maeumnarae.core.case_models import (
    HTML_FIELDS, CaseReport, CaseReportInput, CaseTemplate, CaseTemplateInput, ReportDraft, case_record,
)
from maeumnarae.core.database import ConflictError, Database, DatabaseError
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_data_repo import CaseScope, insert, require_change, stamp
from maeumnarae.repositories.shared._support import check_page, input_values, now_text

_KEY = 'case_id=? AND kind=? AND format=?'


class ReportReadError(DatabaseError):
    """지원하지 않는 문서는 새 문서로 취급하지 않는다."""


def _read(row, table='case_reports'):
    try:
        return case_record(table, row)
    except (ValueError, TypeError, RecursionError):
        raise ReportReadError('보고서의 형식이나 버전을 확인할 수 없습니다. 원본을 유지합니다.') from None


def _check_update(previous, body):
    original = _read(previous).data
    if isinstance(original, FormData):
        if body['definition'] != original.definition.model_dump(mode='json'):
            raise ConflictError('작성 당시 서식으로 보고서를 다시 열어 주세요.')
        for field in original.definition.fields():
            if field.type == 'linked' and body['values'].get(field.id) != original.values.get(field.id):
                raise ValueError('저장된 연동 정보는 변경할 수 없습니다.')
    elif isinstance(body['definition'], dict):
        raise ConflictError('기존 항목별 보고서는 다른 서식으로 바꿀 수 없습니다.')


def _content(data):
    body = data.pop('data')
    data['data_json'] = json.dumps(body, ensure_ascii=False, separators=(',', ':')) if body is not None else None
    return data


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
    return dict(case_id=case_id, kind=kind, format=mode, status=None, revision=1,
                template_id=None, template_version=None, schema_version=None, data_json=None,
                html=original[0], created_at=original[1], updated_at=original[2], author=original[3])


def _replace(con, key, previous, content):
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
    fields = ','.join(f'{name}=excluded.{name}' for name in data if name not in ('case_id', 'kind', 'format'))
    con.execute(f'''INSERT INTO case_reports ({",".join(data)}) VALUES ({",".join("?" for _ in data)})
                    ON CONFLICT(case_id,kind,format) DO UPDATE SET {fields}''', tuple(data.values()))


def archive_html_change(con, student_id, case_id, field, html, *, status=None, revision=None):
    """기존 사례 편집기에서 실제로 바뀐 열만 같은 트랜잭션에서 이력으로 옮긴다."""
    if not con.execute('SELECT 1 FROM counseling_cases WHERE id=? AND student_id=?', (case_id, student_id)).fetchone():
        return
    kind = next(k for k, column in HTML_FIELDS.items() if column == field)
    key = case_id, kind, 'legacy_html'
    previous = _current(con, *key)
    if revision is not None and previous['revision'] != revision:
        raise ConflictError('보고서가 변경되었습니다. 다시 열어 주세요.')
    if status is None:
        status = previous['status']
    if previous['html'] != html or previous['status'] != status:
        _replace(con, key, previous, dict(previous, status=status))


class CaseReportRepository(CaseScope):
    def get(self, kind, mode) -> CaseReport | None:
        with self._session() as con:
            return self.get_in_session(con, kind, mode)

    def get_in_session(self, con, kind, mode):
        row = _current(con, self.case_id, kind, mode)
        return _read(row) if row else None

    def save(self, value: CaseReportInput, *, revision=0, draft: ReportDraft | None = None) -> CaseReport:
        """항목별 원본 또는 자유서식 작성 상태 저장. 기존 본문 편집은 CaseRepository에서만 한다."""
        with self._session(write=True) as con:
            return self.save_in_session(con, value, revision=revision, draft=draft)

    def save_in_session(self, con, value, *, revision, draft=None):
        """소유 관계를 확인한 같은 트랜잭션에서 사례명과 본문을 함께 저장한다."""
        data = self._input(value, CaseReportInput)
        key = self.case_id, data['kind'], data['format']
        previous = _current(con, *key)
        if revision != (previous['revision'] if previous else 0):
            raise ConflictError('보고서가 변경되었습니다. 다시 열어 주세요.')
        if value.format == 'legacy_html' and previous['html'] != data['html']:
            raise ValueError('기존 자유서식의 본문이 다릅니다.')
        if previous and value.format == 'structured':
            _check_update(previous, data['data'])
        _content(data)
        if draft:
            if (draft.case_id, draft.kind, draft.format) != key or draft.base_revision != revision:
                raise ConflictError('임시본의 원본이 다릅니다.')
            self._discard(con, key, draft.session_id, draft.revision)
        if not previous or any(previous.get(name) != field for name, field in data.items()):
            _replace(con, key, previous, data)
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

    def drafts(self, kind, mode, *, limit=10, offset=0) -> list[ReportDraft]:
        check_page(limit, offset)
        with self._session() as con:
            return [_read(row, 'case_report_drafts') for row in con.execute(
                f'SELECT * FROM case_report_drafts WHERE {_KEY} ORDER BY updated_at DESC,session_id LIMIT ? OFFSET ?',
                (self.case_id, kind, mode, limit, offset))]

    def save_draft(self, value: CaseReportInput, session_id, *, base_revision, revision=0) -> ReportDraft:
        data = _content(self._input(value, CaseReportInput))
        key = self.case_id, data['kind'], data['format'], session_id
        with self._session(write=True) as con:
            previous = con.execute(f'SELECT * FROM case_report_drafts WHERE {_KEY} AND session_id=?', key).fetchone()
            if revision != (previous['revision'] if previous else 0) or (
                    previous and previous['base_revision'] != base_revision):
                raise ConflictError('임시본이 변경되었습니다. 다시 열어 주세요.')
            info = stamp(con)
            if previous:
                info.update(created_at=previous['created_at'], author=previous['author'])
            data.update(info, session_id=session_id, case_id=self.case_id, base_revision=base_revision,
                        revision=revision + 1)
            draft = case_record('case_report_drafts', data)
            if previous:
                self._discard(con, key[:3], session_id, revision)
            insert(con, 'case_report_drafts', data)
            return draft

    @staticmethod
    def _discard(con, key, session_id, revision):
        require_change(con.execute(f'DELETE FROM case_report_drafts WHERE {_KEY} AND session_id=? AND revision=?',
                                   (*key, session_id, revision)))

    def discard(self, kind, mode, session_id, revision):
        with self._session(write=True) as con:
            self._discard(con, (self.case_id, kind, mode), session_id, revision)


class CaseTemplateRepository:
    """개인 서식은 빈 정의만 보관한다. 작성한 문서와 외래 키를 공유하지 않는다."""

    def __init__(self, database: Database):
        self.database = database

    def list(self) -> list[CaseTemplate]:
        with self.database.session() as con:
            return [case_record('case_templates', row) for row in con.execute(
                'SELECT * FROM case_templates ORDER BY kind,name,template_id')]

    def save(self, value: CaseTemplateInput, *, version=0) -> CaseTemplate:
        data = input_values(value, CaseTemplateInput)
        data['definition_json'] = json.dumps(data.pop('definition'), ensure_ascii=False, separators=(',', ':'))
        with self.database.session(write=True) as con:
            if version == 0:
                insert(con, 'case_templates', dict(data, **stamp(con), template_version=1))
            else:
                data.update(updated_at=now_text(), version=version)
                require_change(con.execute('''UPDATE case_templates SET name=:name,definition_json=:definition_json,
                    updated_at=:updated_at,template_version=template_version+1
                    WHERE template_id=:template_id AND kind=:kind AND template_version=:version''', data))
            return case_record('case_templates', con.execute(
                'SELECT * FROM case_templates WHERE template_id=?', (data['template_id'],)).fetchone())

    def delete(self, template_id, version):
        with self.database.session(write=True) as con:
            require_change(con.execute('DELETE FROM case_templates WHERE template_id=? AND template_version=?',
                                       (template_id, version)))
