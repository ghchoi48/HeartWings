"""선택한 학생과 사례에 한정한 상태·목표·평가·추수 계획·근거 저장소."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

from maeumnarae.core.case_models import (
    CaseEvidence, CaseEvidenceInput, CaseGoal, CaseGoalInput, CaseState, CaseStateInput, CaseSummary,
    Followup, FollowupInput, GoalCriteria, GoalReview, GoalReviewInput, case_record,
)
from maeumnarae.core.database import ConflictError, Database, NotFoundError
from maeumnarae.core.models import CounselingCase
from maeumnarae.services.case_management.goals import GoalHistory, Observation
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
        self.generation = database.session_generation

    @contextmanager
    def _session(self, *, write=False):
        with self.database.session(write=write) as con:
            self._check_case(con)
            yield con

    def _check_case(self, con):
        if self.database.session_generation != self.generation:
            raise ConflictError('세션이 변경되었습니다. 상담 사례를 다시 선택하세요.')
        row = con.execute('SELECT created_at FROM counseling_cases WHERE id=? AND student_id=?',
                          (self.case_id, self.student_id)).fetchone()
        if not row or datetime.fromisoformat(row[0]) != self.created_at:
            raise NotFoundError('상담 사례를 다시 선택하세요.')

    def goal_history(self, goal_id) -> GoalHistory:
        with self._session() as con:
            return self._goal_history(con, goal_id)

    def _goal_history(self, con, goal_id):
        goal = con.execute('SELECT * FROM case_goals WHERE id=? AND case_id=?',
                           (goal_id, self.case_id)).fetchone()
        if not goal:
            raise NotFoundError('이 사례의 목표를 찾을 수 없습니다.')
        return GoalHistory(case_record('case_goals', goal), tuple(self._observations(con, goal_id)))

    def _goals(self, con):
        return [case_record('case_goals', row) for row in con.execute(
            'SELECT * FROM case_goals WHERE case_id=? ORDER BY position,id', (self.case_id,))]

    def _goal_histories(self, con, check):
        """일괄 출력 시 회기 번호와 전체 평가를 한 번만 읽고 목표 표시 순서를 유지한다."""
        goals = self._goals(con)
        if not goals:
            return ()
        grouped = {goal.id: [] for goal in goals}
        for point in self._observations(con):
            check()
            grouped[point.review.goal_id].append(point)
        return tuple(GoalHistory(goal, tuple(grouped[goal.id])) for goal in goals)

    def _observations(self, con, goal_id=None):
        condition = '' if goal_id is None else 'AND r.goal_id=:goal'
        rows = con.execute(f"""
            WITH sessions AS (
                SELECT id,starts_at,status,
                    CASE WHEN status='completed' THEN
                        sum(status='completed') OVER (ORDER BY starts_at,id) END AS number
                FROM counseling WHERE case_id=:case AND student_id=:student)
            SELECT r.*,s.starts_at,s.status,s.number FROM case_goal_reviews r
            LEFT JOIN sessions s ON s.id=r.counseling_id
            WHERE r.case_id=:case {condition}
            ORDER BY r.goal_id,r.reviewed_on,s.starts_at,s.id,r.id""",
            dict(case=self.case_id, student=self.student_id, goal=goal_id))
        for row in rows:
            data = dict(row)
            start, status, number = data.pop('starts_at'), data.pop('status'), data.pop('number')
            yield Observation(case_record('case_goal_reviews', data),
                              datetime.fromisoformat(start) if start else None, status, number)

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
            return self._goals(con)

    def save_goal(self, value: CaseGoalInput, goal_id=None, *, revision=0) -> CaseGoal:
        return self._save('case_goals', self._input(value, CaseGoalInput), goal_id, revision)

    def delete_goal(self, goal_id, revision):
        with self._session(write=True) as con:
            if con.execute('SELECT 1 FROM case_goal_reviews WHERE case_id=? AND goal_id=?',
                           (self.case_id, goal_id)).fetchone():
                raise ConflictError('평가 이력이 있는 목표는 삭제할 수 없습니다. 목표 상태를 종료로 변경하세요.')
            require_change(con.execute('DELETE FROM case_goals WHERE case_id=? AND id=? AND revision=?',
                                       (self.case_id, goal_id, revision)))

    def reviews(self, goal_id, *, limit=100, offset=0) -> list[GoalReview]:
        check_page(limit, offset)
        with self._session() as con:
            return [case_record('case_goal_reviews', row) for row in con.execute(
                '''SELECT * FROM case_goal_reviews WHERE case_id=? AND goal_id=?
                   ORDER BY reviewed_on DESC,id DESC LIMIT ? OFFSET ?''', (self.case_id, goal_id, limit, offset))]

    def journal_goals(self, entry):
        with self._session() as con:
            goals = self._goals(con)
            if entry is None:
                return goals, []
            journal = con.execute('SELECT created_at FROM counseling WHERE id=? AND case_id=? AND student_id=?',
                                  (entry.id, self.case_id, self.student_id)).fetchone()
            if not journal or datetime.fromisoformat(journal[0]) != entry.created_at:
                raise NotFoundError('이 사례의 상담 일지를 다시 확인하세요.')
            reviews = [case_record('case_goal_reviews', row) for row in con.execute(
                'SELECT * FROM case_goal_reviews WHERE case_id=? AND counseling_id=? ORDER BY id',
                (self.case_id, entry.id))]
            return goals, reviews

    def save_review(self, value: GoalReviewInput, review_id=None, *, revision=0, goal_revision=None) -> GoalReview:
        with self._session(write=True) as con:
            return self._review(con, value, review_id, revision, goal_revision)

    def _review(self, con, value, review_id, revision, goal_revision):
        data = self._input(value, GoalReviewInput)
        if review_id is None:
            row = con.execute('SELECT * FROM case_goals WHERE case_id=? AND id=?',
                              (self.case_id, data['goal_id'])).fetchone()
            if not row:
                raise NotFoundError('이 사례의 목표를 찾을 수 없습니다.')
            if goal_revision is not None and row['revision'] != goal_revision:
                raise ConflictError('목표가 변경되었습니다. 평가 기준을 다시 확인하세요.')
            criteria = GoalCriteria(**{key: row[key] for key in GoalCriteria.model_fields})
            data['criteria_json'] = criteria.model_dump_json()
        return self._write(con, 'case_goal_reviews', data, review_id, revision)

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
            return self._write(con, table, data, record_id, revision)

    def _write(self, con, table, data, record_id, revision):
        self._check_source(con, data)
        keys = {'case_id': self.case_id}
        if table == 'case_goal_reviews' and record_id is not None:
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


@dataclass(frozen=True)
class ReviewEdit:
    value: GoalReviewInput
    goal_revision: int
    original: GoalReview | None = None


@dataclass(frozen=True)
class JournalReviews:
    case: CaseSummary
    generation: int
    entry_created: datetime | None
    edits: tuple[ReviewEdit, ...]

    def apply(self, database, con, entry, *, creating):
        """일지와 같은 트랜잭션에서 변경한 평가만 반영한다."""
        if (self.generation != database.session_generation or entry.case_id != self.case.id
                or entry.student_id != self.case.student_id
                or self.entry_created != (None if creating else entry.created_at)):
            raise ConflictError('상담 일지와 사례를 다시 확인하세요.')
        repo = CaseDataRepository(database, self.case)
        repo._check_case(con)
        for edit in self.edits:
            old = edit.original
            if edit.value.counseling_id not in (None, entry.id) or (old and (creating or not con.execute(
                    'SELECT 1 FROM case_goal_reviews WHERE id=? AND counseling_id=? AND case_id=?',
                    (old.id, entry.id, self.case.id)).fetchone())):
                raise ConflictError('다른 일지의 평가를 변경할 수 없습니다.')
            value = edit.value.model_copy(update={'counseling_id': entry.id})
            repo._review(con, value, old.id if old else None, old.revision if old else 0, edit.goal_revision)
