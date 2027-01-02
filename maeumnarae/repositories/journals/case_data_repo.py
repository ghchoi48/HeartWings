"""선택한 학생과 사례에 한정한 상태·목표·평가·추수 계획·근거 저장소."""

import json
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby

from maeumnarae.core.case_models import (
    CaseEvidence, CaseEvidenceInput, CaseGoal, CaseGoalInput, CaseState, CaseStateInput, CaseSummary,
    Followup, FollowupInput, GoalCriteria, GoalReview, GoalReviewInput, case_record,
)
from maeumnarae.core.database import ConflictError, Database, NotFoundError
from maeumnarae.core.dates import KST
from maeumnarae.core.models import Counseling, CounselingCase
from maeumnarae.services.case_management.goals import GoalCard, GoalHistory, Observation, goal_card, recent_results
from maeumnarae.repositories.shared._support import check_page, input_values, now_text, utc_text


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


@dataclass(frozen=True)
class PreviousSession:
    id: int
    starts_at: datetime
    number: int
    title: str
    content: str
    content_format: str
    follow_up: str
    reviews: tuple[GoalReview, ...]


# 회기 번호와 같은 시작 시각·ID 순서. 날짜를 옮기는 중에도 편집 중인 일지는 제외한다.
_BEFORE = """status='completed' AND id IS NOT :current
             AND (starts_at<:start OR (starts_at=:start AND (:current IS NULL OR id<:current)))"""


class CaseScope:
    def __init__(self, database: Database, case: CounselingCase | CaseSummary):
        self.database = database
        self.student_id = case.student_id
        self.case_id = case.id
        self.created_at = case.created_at
        self.generation = database.session_generation

    @contextmanager
    def _session(self, *, write=False, topic=None):
        with self.database.session(write=write, topic=topic) as con:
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

    def _goals(self, con, *, active_only=False):
        condition = "AND status='active'" if active_only else ''
        return [case_record('case_goals', row) for row in con.execute(
            f'SELECT * FROM case_goals WHERE case_id=? {condition} ORDER BY position,id', (self.case_id,))]

    def goal_histories(self, *, active_only=False) -> tuple[GoalHistory, ...]:
        with self._session() as con:
            return self._goal_histories(con, active_only=active_only)

    def _goal_histories(self, con, check=None, *, active_only=False):
        """회기 번호와 평가를 한 번만 읽고 평가가 없는 목표도 표시 순서대로 반환한다."""
        goals = self._goals(con, active_only=active_only)
        if not goals:
            return ()
        grouped = {goal.id: [] for goal in goals}
        for point in self._observations(con, active_only=active_only):
            if check is not None:
                check()
            grouped[point.review.goal_id].append(point)
        return tuple(GoalHistory(goal, tuple(grouped[goal.id])) for goal in goals)

    def _observations(self, con, goal_id=None, *, active_only=False, preview=False, before=None):
        condition = '' if goal_id is None else 'AND r.goal_id=:goal'
        sessions = ''
        params = dict(case=self.case_id, student=self.student_id, goal=goal_id)
        if before:
            params.update(before)
            sessions = 'AND ' + _BEFORE
            condition += ' AND r.reviewed_on<=:day AND (r.counseling_id IS NULL OR s.id IS NOT NULL)'
        if active_only:
            condition += " AND r.goal_id IN (SELECT id FROM case_goals WHERE case_id=:case AND status='active')"
        # 목록용 발췌는 카드 문구로만 변환한다. 수정·출력에는 항상 전체 행을 사용한다.
        columns = """r.id,r.case_id,r.goal_id,r.counseling_id,r.reviewed_on,r.evaluator,r.score,
                     r.criteria_json,r.created_at,r.updated_at,r.revision,
                     substr(r.notes,1,161) AS notes,substr(r.change,1,161) AS change""" if preview else 'r.*'
        rows = con.execute(f"""
            WITH sessions AS (
                SELECT id,starts_at,status,
                    CASE WHEN status='completed' THEN
                        sum(status='completed') OVER (ORDER BY starts_at,id) END AS number
                FROM counseling WHERE case_id=:case AND student_id=:student {sessions})
            SELECT {columns},s.starts_at,s.status,s.number FROM case_goal_reviews r
            LEFT JOIN sessions s ON s.id=r.counseling_id
            WHERE r.case_id=:case {condition}
            ORDER BY r.goal_id,r.reviewed_on,s.starts_at,s.id,r.id""",
            params)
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
    def goal_detail(self, goal_id):
        """목표와 양방향 변경 이력, 그래프의 빈 회기를 채울 시각을 한 트랜잭션에서 읽는다."""
        with self._session() as con:
            history = self._goal_history(con, goal_id)
            changes = tuple(case_record('case_goal_changes', row) for row in con.execute(
                """SELECT * FROM case_goal_changes WHERE case_id=? AND (goal_id=? OR related_goal_id=?)
                   ORDER BY id DESC""", (self.case_id, goal_id, goal_id)))
            sessions = ()
            if history.records:
                sessions = tuple((row[0], datetime.fromisoformat(row[1]).astimezone(KST)) for row in con.execute(
                    """SELECT id,starts_at FROM counseling WHERE case_id=? AND student_id=? AND status='completed'
                       ORDER BY starts_at,id""", (self.case_id, self.student_id)))
            return GoalHistory(history.goal, history.records, changes), sessions

    def linked_journal(self, point: Observation):
        """클릭한 평가가 아직 같은 일지에 연결되어 있을 때만 공개 본문과 후속 조치를 읽는다."""
        review = point.review
        with self._session() as con:
            row = con.execute("""
                SELECT c.title,c.content_markdown,c.content_format,c.follow_up,c.starts_at,c.status
                FROM case_goal_reviews r JOIN counseling c ON c.id=r.counseling_id AND c.case_id=r.case_id
                WHERE r.case_id=? AND c.student_id=? AND r.goal_id=? AND r.id=? AND r.revision=?
                  AND c.id=?""", (self.case_id, self.student_id, review.goal_id, review.id,
                                  review.revision, review.counseling_id)).fetchone()
            if (not row or review.case_id != self.case_id or datetime.fromisoformat(row['starts_at']) != point.starts_at
                    or row['status'] != point.status):
                raise NotFoundError('연결된 상담 일지가 바뀌었습니다. 목표를 다시 열어 주세요.')
            return row['title'], row['content_markdown'], row['content_format'], row['follow_up']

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

    def goals(self, *, active_only=False) -> list[CaseGoal]:
        with self._session() as con:
            return self._goals(con, active_only=active_only)

    def goal_cards(self) -> list[GoalCard]:
        with self._session() as con:
            goals, linked = {}, set()
            for row in con.execute("""
                    WITH links AS (SELECT goal_id,related_goal_id FROM case_goal_changes
                                   WHERE case_id=:case AND related_goal_id IS NOT NULL)
                    SELECT *, id IN (SELECT goal_id FROM links UNION ALL SELECT related_goal_id FROM links) AS linked
                    FROM case_goals WHERE case_id=:case ORDER BY position,id""", {'case': self.case_id}):
                data = dict(row)
                if data.pop('linked'):
                    linked.add(data['id'])
                goals[data['id']] = case_record('case_goals', data)
            if not goals:
                return []
            cards = {}
            for key, points in groupby(self._observations(con, preview=True), lambda p: p.review.goal_id):
                cards[key] = goal_card(goals[key], tuple(points), linked=key in linked)
            return [cards[key] if key in cards else goal_card(g, (), linked=key in linked) for key, g in goals.items()]

    def save_goal(self, value: CaseGoalInput, goal_id=None, *, revision=0, action='edit', reason='') -> CaseGoal:
        data = self._input(value, CaseGoalInput)
        reason = (reason or '').strip()
        if len(reason) > 500:
            raise ValueError('변경 사유는 500자 이내로 입력하세요.')
        if action not in ('edit', 'successor', 'subgoal') or (goal_id is None and (action != 'edit' or reason)):
            raise ValueError('변경할 기존 목표를 선택하세요.')
        with self._session(write=True, topic='goals') as con:
            if goal_id is None:
                return self._write(con, 'case_goals', data, None, revision)
            row = con.execute('SELECT * FROM case_goals WHERE case_id=? AND id=? AND revision=?',
                              (self.case_id, goal_id, revision)).fetchone()
            if not row:
                raise ConflictError('목표가 변경되었거나 삭제되었습니다. 다시 확인하세요.')
            original = case_record('case_goals', row)
            before = self._input(original, CaseGoalInput)
            changes = {key: val for key, val in data.items() if val != before[key]}
            if action == 'edit':
                if not changes:
                    if reason:
                        raise ValueError('변경 사유를 남기려면 목표 내용도 수정하세요.')
                    return original
                saved = self._write(con, 'case_goals', data, goal_id, revision)
            else:
                if action == 'successor' and original.status != 'ended':
                    self._write(con, 'case_goals', {'status': 'ended'}, goal_id, revision)
                saved = self._write(con, 'case_goals', data, None, 0)
            # 변경 전 한 벌과 달라진 필드만 보관한다. 평가의 criteria_json은 건드리지 않는다.
            insert(con, 'case_goal_changes', dict(
                case_id=self.case_id, goal_id=goal_id, related_goal_id=None if action == 'edit' else saved.id,
                action=action, changed_at=utc_text(saved.updated_at), reason=reason,
                before_json=json.dumps(before, ensure_ascii=False), changes_json=json.dumps(changes, ensure_ascii=False)))
            return saved

    def delete_goal(self, goal_id, revision):
        with self._session(write=True, topic='goals') as con:
            if con.execute('SELECT 1 FROM case_goal_reviews WHERE case_id=? AND goal_id=?',
                           (self.case_id, goal_id)).fetchone():
                raise ConflictError('평가 이력이 있는 목표는 삭제할 수 없습니다. 목표 상태를 종료로 변경하세요.')
            if con.execute("""SELECT 1 FROM case_goal_changes WHERE case_id=? AND related_goal_id IS NOT NULL
                              AND (goal_id=? OR related_goal_id=?)""", (self.case_id, goal_id, goal_id)).fetchone():
                raise ConflictError('다른 목표와 연결되어 있습니다. 삭제 대신 목표 상태를 종료로 변경하세요.')
            require_change(con.execute('DELETE FROM case_goals WHERE case_id=? AND id=? AND revision=?',
                                       (self.case_id, goal_id, revision)))

    def reviews(self, goal_id, *, limit=100, offset=0) -> list[GoalReview]:
        check_page(limit, offset)
        with self._session() as con:
            return [case_record('case_goal_reviews', row) for row in con.execute(
                '''SELECT * FROM case_goal_reviews WHERE case_id=? AND goal_id=?
                   ORDER BY reviewed_on DESC,id DESC LIMIT ? OFFSET ?''', (self.case_id, goal_id, limit, offset))]

    def _check_journal(self, con, entry):
        journal = con.execute('SELECT created_at FROM counseling WHERE id=? AND case_id=? AND student_id=?',
                              (entry.id, self.case_id, self.student_id)).fetchone()
        if not journal or datetime.fromisoformat(journal[0]) != entry.created_at:
            raise NotFoundError('이 사례의 상담 일지를 다시 확인하세요.')

    def journal_goals(self, entry):
        with self._session() as con:
            return self._goals(con), self._journal_reviews(con, entry)

    def _journal_reviews(self, con, entry):
        if entry is None:
            return []
        self._check_journal(con, entry)
        return [case_record('case_goal_reviews', row) for row in con.execute(
            'SELECT * FROM case_goal_reviews WHERE case_id=? AND counseling_id=? ORDER BY id',
            (self.case_id, entry.id))]

    def _before(self, starts_at, entry):
        return dict(case=self.case_id, student=self.student_id, start=utc_text(starts_at),
                    day=starts_at.astimezone(KST).date().isoformat(), current=entry.id if entry else None)

    def _previous(self, con, before):
        row = con.execute(f"""
            WITH prior AS (
                SELECT id, starts_at, count(*) OVER () AS number FROM counseling
                WHERE case_id=:case AND student_id=:student AND {_BEFORE}
                ORDER BY starts_at DESC,id DESC LIMIT 1)
            SELECT p.id,p.starts_at,p.number,c.title,c.content_markdown,c.content_format,c.follow_up
            FROM prior p JOIN counseling c ON c.id=p.id""", before).fetchone()
        if not row:
            return None
        reviews = con.execute("""
            SELECT r.* FROM case_goal_reviews r JOIN case_goals g ON g.id=r.goal_id AND g.case_id=r.case_id
            WHERE r.case_id=? AND r.counseling_id=? AND r.reviewed_on<=?
            ORDER BY g.position,g.id,r.id""", (self.case_id, row['id'], before['day']))
        return PreviousSession(row['id'], datetime.fromisoformat(row['starts_at']).astimezone(KST),
                               row['number'], row['title'], row['content_markdown'], row['content_format'],
                               row['follow_up'], tuple(case_record('case_goal_reviews', r) for r in reviews))

    def journal_goal_context(self, entry, starts_at):
        """입력 도중 날짜가 불완전하면 기존 편집 자료만 돌려준다."""
        with self._session() as con:
            goals = self._goals(con)
            reviews = self._journal_reviews(con, entry)
            if starts_at is None:
                return goals, reviews, {}, None
            before = self._before(starts_at, entry)
            recent = recent_results(self._observations(con, preview=True, before=before)) if goals else {}
            return goals, reviews, recent, self._previous(con, before)

    def previous_plans(self, starts_at: datetime, *, entry: Counseling | None = None) -> list[GoalReview]:
        with self._session() as con:
            if entry is not None:
                self._check_journal(con, entry)
            previous = self._previous(con, self._before(starts_at, entry))
            return [r for r in previous.reviews if r.next_plan] if previous else []

    def save_review(self, value: GoalReviewInput, review_id=None, *, revision=0, goal_revision=None) -> GoalReview:
        with self._session(write=True, topic='goals') as con:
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
        with self._session(write=True, topic='goals') as con:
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
