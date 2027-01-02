"""등록 전에는 학생, 등록 후에는 사례에만 연결되는 편집 세션별 임시본."""

import json
from datetime import datetime

from maeumnarae.core.case_models import CaseReportInput, ReportDraft, ReportReview, case_record
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.repositories.journals.case_data_repo import CaseScope, insert, require_change, stamp
from maeumnarae.repositories.shared._support import check_page

_OWNER = 'case_id IS ? AND student_id IS ? AND kind=?'
_KEY = _OWNER + ' AND format=? AND session_id=?'


class ReportReadError(DatabaseError):
    """지원하지 않는 문서는 새 문서로 취급하지 않는다."""


def read_report(row, table='case_reports'):
    try:
        return case_record(table, row)
    except (ValueError, TypeError, RecursionError):
        raise ReportReadError('보고서의 형식이나 버전을 확인할 수 없습니다. 원본을 유지합니다.') from None


def content(data):
    data['review_json'] = ReportReview.model_validate(data.pop('review')).encoded()
    body = data.pop('data')
    data['data_json'] = json.dumps(body, ensure_ascii=False, separators=(',', ':')) if body is not None else None
    return data


class ReportDraftRepository(CaseScope):
    def __init__(self, database, case, *, student=None):
        if case is not None:
            super().__init__(database, case)
        else:
            self.database = database
            self.generation = database.session_generation
            self.case_id = None
            self.student_id = student.id
            self.created_at = student.created_at
        self.owner = self.case_id, None if case else self.student_id

    def _check_case(self, con):
        if self.case_id is not None:
            return super()._check_case(con)
        row = con.execute('SELECT created_at FROM students WHERE id=?', (self.student_id,)).fetchone()
        if (self.generation != self.database.session_generation or not row
                or datetime.fromisoformat(row[0]) != self.created_at):
            raise ConflictError('학생을 다시 선택해 주세요.')

    def draft_count(self, kind):
        with self._session() as con:
            return self._draft_count(con, kind)

    def _draft_count(self, con, kind):
        return con.execute(f'SELECT count(*) FROM case_report_drafts WHERE {_OWNER}',
                           (*self.owner, kind)).fetchone()[0]

    def drafts(self, kind, mode=None, *, limit=10, offset=0) -> list[ReportDraft]:
        check_page(limit, offset)
        with self._session() as con:
            return [read_report(row, 'case_report_drafts') for row in con.execute(
                f'''SELECT * FROM case_report_drafts WHERE {_OWNER} AND (? IS NULL OR format=?)
                    ORDER BY updated_at DESC,session_id,format LIMIT ? OFFSET ?''',
                (*self.owner, kind, mode, mode, limit, offset))]

    def save_draft(self, value: CaseReportInput, session_id, *, base_revision, revision=0,
                   case_title=None) -> ReportDraft:
        if getattr(value, 'student_id', self.owner[1]) != self.owner[1]:
            raise NotFoundError('선택한 학생의 자료가 아닙니다.')
        data = content(self._input(value, CaseReportInput))
        key = *self.owner, value.kind, value.format, session_id
        with self._session(write=True) as con:
            previous = con.execute(f'SELECT * FROM case_report_drafts WHERE {_KEY}', key).fetchone()
            if revision != (previous['revision'] if previous else 0) or (
                    previous and previous['base_revision'] != base_revision):
                raise ConflictError('임시본이 변경되었습니다. 다시 열어 주세요.')
            data.update(case_title=case_title, session_id=session_id, case_id=self.case_id,
                        student_id=self.owner[1], base_revision=base_revision)
            if previous and all(previous[k] == v for k, v in data.items()):
                return read_report(previous, 'case_report_drafts')
            info = stamp(con)
            if previous:
                info.update(created_at=previous['created_at'], author=previous['author'])
            data.update(info, revision=revision + 1)
            draft = case_record('case_report_drafts', data)
            if previous:
                self._discard(con, value.kind, value.format, session_id, revision)
            insert(con, 'case_report_drafts', data)
            return draft

    def _discard(self, con, kind, mode, session_id, revision):
        require_change(con.execute(f'DELETE FROM case_report_drafts WHERE {_KEY} AND revision=?',
                                   (*self.owner, kind, mode, session_id, revision)))

    def discard(self, kind, mode, session_id, revision):
        with self._session(write=True) as con:
            self._discard(con, kind, mode, session_id, revision)

    def discard_all(self, drafts):
        with self._session(write=True) as con:
            for draft in drafts:
                self.finish(con, draft, draft.kind, draft.format, draft.base_revision)

    def finish(self, con, draft, kind, mode, revision):
        if ((draft.case_id, draft.student_id) != self.owner or (draft.kind, draft.format) != (kind, mode)
                or draft.base_revision != revision):
            raise ConflictError('임시본의 원본이 다릅니다.')
        require_change(con.execute(f'''DELETE FROM case_report_drafts WHERE {_KEY}
                                       AND revision=? AND base_revision=?''',
                                   (*self.owner, kind, mode, draft.session_id, draft.revision, revision)))

    def recover(self, draft, new_session, revision):
        """비교 후 선택한 임시본만 새 편집 세션으로 인계한다. 정식 원본은 건드리지 않는다."""
        with self._session(write=True) as con:
            if self.case_id:
                row = con.execute('SELECT revision FROM case_reports WHERE case_id=? AND kind=? AND format=?',
                                  (self.case_id, draft.kind, draft.format)).fetchone()
                if (row[0] if row else int(draft.format == 'legacy_html')) != revision:
                    raise ConflictError('원본이 변경되었습니다. 다시 열어 비교해 주세요.')
            key = *self.owner, draft.kind, draft.format, draft.session_id
            row = con.execute(f'SELECT * FROM case_report_drafts WHERE {_KEY}', key).fetchone()
            if not row or read_report(row, 'case_report_drafts') != draft:
                raise ConflictError('임시본이 변경되었습니다. 다시 열어 주세요.')
            updated = dict(row, session_id=new_session, revision=draft.revision + 1, base_revision=revision)
            result = case_record('case_report_drafts', updated)
            self.finish(con, draft, draft.kind, draft.format, draft.base_revision)
            insert(con, 'case_report_drafts', updated)
            return result

    def finish_title(self, con, case_id, draft, kind, saved_mode, drop_other):
        """사례명은 공통이다. 다른 형식의 본문은 보존하고 첫 등록이면 새 사례로 이전한다."""
        if draft.format == saved_mode or draft.kind != kind:
            raise ConflictError('다른 문서의 임시본입니다.')
        if drop_other:
            self.finish(con, draft, kind, draft.format, draft.base_revision)
        elif self.case_id is None or draft.case_title is not None:
            key = *self.owner, kind, draft.format, draft.session_id
            row = con.execute(f'SELECT * FROM case_report_drafts WHERE {_KEY}', key).fetchone()
            self.finish(con, draft, kind, draft.format, draft.base_revision)
            insert(con, 'case_report_drafts', dict(row, case_id=case_id, student_id=None, case_title=None,
                                                   revision=draft.revision + 1))
