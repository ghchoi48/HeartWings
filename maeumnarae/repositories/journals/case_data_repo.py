"""선택한 학생과 사례에 한정한 상태·목표·평가·추수 계획·근거 저장소."""

from contextlib import contextmanager
from datetime import datetime

from maeumnarae.core.case_models import (
    CaseEvidence, CaseEvidenceInput, CaseGoal, CaseGoalInput, CaseState, CaseStateInput, CaseSummary,
    Followup, FollowupInput, GoalCriteria, GoalReview, GoalReviewInput, case_record,
)
from maeumnarae.core.database import ConflictError, Database, NotFoundError
from maeumnarae.core.models import CounselingCase
from maeumnarae.repositories.shared._support import check_page, input_values, now_text


def stamp(con):
    now = now_text()
    author = con.execute('SELECT counselor_name FROM school_settings WHERE id=1').fetchone()[0]
    return dict(created_at=now, updated_at=now, author=author)


def insert(con, table, data):
    # 테이블과 열은 저장소 상수와 재검증한 입력 모델에서만 가져온다.
    return con.execute(f'INSERT INTO {table} ({",".join(data)}) VALUES ({",".join("?" for _ in data)})',
                       tuple(data.values())).lastrowid


def require_change(cursor):
    if not cursor.rowcount:
        raise ConflictError('다른 창에서 변경했거나 삭제한 자료입니다. 다시 열어 주세요.')


class CaseScope:
    def __init__(self, database: Database, case: CounselingCase | CaseSummary):
        self.database = database
        self.student_id = case.student_id
        self.case_id = case.id
        self.created_at = case.created_at

    @contextmanager
    def _session(self, *, write=False):
        with self.database.session(write=write) as con:
            row = con.execute('SELECT created_at FROM counseling_cases WHERE id=? AND student_id=?',
                              (self.case_id, self.student_id)).fetchone()
            if not row or datetime.fromisoformat(row[0]) != self.created_at:
                raise NotFoundError('상담 사례를 다시 선택하세요.')
            yield con

    def _input(self, value, model):
        if getattr(value, 'case_id', self.case_id) != self.case_id:
            raise NotFoundError('선택한 사례의 자료가 아닙니다.')
        return input_values(value, model)

    def _check_source(self, con, data):
        if data.get('counseling_id') is not None and not con.execute(
                'SELECT 1 FROM counseling WHERE id=? AND case_id=? AND student_id=?',
                (data['counseling_id'], self.case_id, self.student_id)).fetchone():
            raise NotFoundError('이 사례의 상담 일지를 찾을 수 없습니다.')
        if data.get('test_id') is not None and not con.execute(
                'SELECT 1 FROM psychological_tests WHERE id=? AND student_id=?',
                (data['test_id'], self.student_id)).fetchone():
            raise NotFoundError('이 학생의 검사를 찾을 수 없습니다.')


class CaseDataRepository(CaseScope):
    def state(self) -> CaseState | None:
        with self._session() as con:
            row = con.execute('SELECT * FROM case_states WHERE case_id=?', (self.case_id,)).fetchone()
            return case_record('case_states', row) if row else None

    def save_state(self, value: CaseStateInput, *, revision=0) -> CaseState:
        return self._save('case_states', self._input(value, CaseStateInput), None, revision)

    def delete_state(self, revision):
        with self._session(write=True) as con:
            require_change(con.execute('DELETE FROM case_states WHERE case_id=? AND revision=?',
                                       (self.case_id, revision)))

    def goals(self) -> list[CaseGoal]:
        with self._session() as con:
            return [case_record('case_goals', row) for row in con.execute(
                'SELECT * FROM case_goals WHERE case_id=? ORDER BY position,id', (self.case_id,))]

    def save_goal(self, value: CaseGoalInput, goal_id=None, *, revision=0) -> CaseGoal:
        return self._save('case_goals', self._input(value, CaseGoalInput), goal_id, revision)

    def delete_goal(self, goal_id, revision):
        with self._session(write=True) as con:
            if con.execute('SELECT 1 FROM case_goal_reviews WHERE case_id=? AND goal_id=?',
                           (self.case_id, goal_id)).fetchone():
                raise ConflictError('평가가 있는 목표는 종료 처리하거나 평가를 먼저 삭제하세요.')
            require_change(con.execute('DELETE FROM case_goals WHERE case_id=? AND id=? AND revision=?',
                                       (self.case_id, goal_id, revision)))

    def reviews(self, goal_id, *, limit=100, offset=0) -> list[GoalReview]:
        check_page(limit, offset)
        with self._session() as con:
            return [case_record('case_goal_reviews', row) for row in con.execute(
                '''SELECT * FROM case_goal_reviews WHERE case_id=? AND goal_id=?
                   ORDER BY reviewed_on DESC,id DESC LIMIT ? OFFSET ?''', (self.case_id, goal_id, limit, offset))]

    def save_review(self, value: GoalReviewInput, review_id=None, *, revision=0) -> GoalReview:
        return self._save('case_goal_reviews', self._input(value, GoalReviewInput), review_id, revision)

    def delete_review(self, review_id, revision):
        with self._session(write=True) as con:
            require_change(con.execute('DELETE FROM case_goal_reviews WHERE case_id=? AND id=? AND revision=?',
                                       (self.case_id, review_id, revision)))

    def followups(self) -> list[Followup]:
        with self._session() as con:
            return [case_record('case_followups', row) for row in con.execute(
                'SELECT * FROM case_followups WHERE case_id=? ORDER BY planned_on,id', (self.case_id,))]

    def save_followup(self, value: FollowupInput, followup_id=None, *, revision=0) -> Followup:
        return self._save('case_followups', self._input(value, FollowupInput), followup_id, revision)

    def delete_followup(self, followup_id, revision):
        with self._session(write=True) as con:
            require_change(con.execute('DELETE FROM case_followups WHERE case_id=? AND id=? AND revision=?',
                                       (self.case_id, followup_id, revision)))

    def _save(self, table, data, record_id, revision):
        """신규는 revision=0, 수정은 조회한 번호로 제한한다. 평가 기준은 최초 저장 때 고정한다."""
        with self._session(write=True) as con:
            self._check_source(con, data)
            keys = {'case_id': self.case_id}
            if table == 'case_goal_reviews':
                goal = con.execute('SELECT goal,method,baseline,target,scale FROM case_goals WHERE case_id=? AND id=?',
                                   (self.case_id, data['goal_id'])).fetchone()
                if not goal:
                    raise NotFoundError('이 사례의 목표를 찾을 수 없습니다.')
                if record_id is None:
                    data['criteria_json'] = GoalCriteria(**dict(goal)).model_dump_json()
                else:
                    keys['goal_id'] = data.pop('goal_id')
            if table != 'case_states' and record_id is not None:
                keys['id'] = record_id
            if not revision and record_id is None:
                if table == 'case_states' and con.execute(
                        'SELECT 1 FROM case_states WHERE case_id=?', (self.case_id,)).fetchone():
                    raise ConflictError('사례 상태가 변경되었습니다. 다시 열어 주세요.')
                new_id = insert(con, table, dict(**keys, **data, **stamp(con), revision=1))
                if table != 'case_states':
                    keys['id'] = new_id
            elif revision > 0 and (record_id is not None or table == 'case_states'):
                data['updated_at'] = now_text()
                fields = ','.join(f'{field}=?' for field in data)
                where = ' AND '.join(f'{field}=?' for field in keys)
                require_change(con.execute(f'UPDATE {table} SET {fields},revision=revision+1 WHERE {where} AND revision=?',
                                           (*data.values(), *keys.values(), revision)))
            else:
                raise ValueError('수정할 자료와 수정 번호를 확인하세요.')
            where = ' AND '.join(f'{field}=?' for field in keys)
            return case_record(table, con.execute(f'SELECT * FROM {table} WHERE {where}', tuple(keys.values())).fetchone())

    def evidence(self) -> list[CaseEvidence]:
        with self._session() as con:
            return [case_record('case_evidence', row) for row in con.execute(
                'SELECT * FROM case_evidence WHERE case_id=? ORDER BY id', (self.case_id,))]

    def link(self, value: CaseEvidenceInput) -> CaseEvidence:
        data = self._input(value, CaseEvidenceInput)
        with self._session(write=True) as con:
            self._check_source(con, data)
            if data['format'] == 'legacy_html':
                # 명시적으로 근거를 연결할 때만 기존 원본의 키를 만든다.
                con.execute('''INSERT INTO case_reports(case_id,kind,format,revision,created_at,updated_at,author)
                               SELECT id,?,'legacy_html',1,created_at,updated_at,author
                               FROM counseling_cases WHERE id=?
                               ON CONFLICT(case_id,kind,format) DO NOTHING''', (data['kind'], self.case_id))
            elif data['kind'] and not con.execute(
                    'SELECT 1 FROM case_reports WHERE case_id=? AND kind=? AND format=?',
                    (self.case_id, data['kind'], data['format'])).fetchone():
                raise NotFoundError('해당 보고서를 찾을 수 없습니다.')
            data.update(stamp(con), case_id=self.case_id)
            del data['updated_at']
            return CaseEvidence(**data, id=insert(con, 'case_evidence', data))

    def unlink(self, evidence_id):
        with self._session(write=True) as con:
            require_change(con.execute('DELETE FROM case_evidence WHERE case_id=? AND id=?',
                                       (self.case_id, evidence_id)))
