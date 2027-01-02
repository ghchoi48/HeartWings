"""상담 목표 화면과 사례개념화·종결 보고서가 공유하는 평가 해석과 표시."""

from dataclasses import dataclass
from datetime import datetime

from maeumnarae.core.case_models import CaseGoal, GoalChange, GoalCriteria, GoalReview
from maeumnarae.core.dates import KST

STATUSES = {'planned': '계획', 'active': '진행 중', 'achieved': '달성', 'paused': '보류',
            'revised': '수정', 'ended': '종료'}
METHODS = {'narrative': '서술형 평가', 'ten': '0~10점 척도', 'custom': '사용자 지정 범위 척도',
           'binary': '달성 여부', 'frequency': '행동 빈도'}
EVALUATORS = {'client': '내담자 자기평가', 'counselor': '상담자 평가', 'other': '기타 평가'}
DIRECTIONS = {'higher': '높을수록 개선', 'lower': '낮을수록 개선'}
BINARY = {0: '미달성', 1: '달성'}
GOAL_FIELDS = {'desired_change': '내담자가 원하는 변화', 'agreed_goal': '합의한 상담 목표',
               'indicator': '구체적인 행동 지표', 'intervention': '개입 방법',
               'method': '확인 방법', 'evidence': '평가 근거', 'baseline': '시작 수준',
               'set_on': '목표 설정일', 'review_on': '목표 검토일'}
REVIEW_FIELDS = {'notes': '서술형 평가 및 근거', 'change': '변화 내용',
                 'intervention': '개입 내용', 'next_plan': '다음 회기 계획'}
CHANGE_FIELDS = {**GOAL_FIELDS, 'goal': '상담 목표', 'status': '목표 상태', 'position': '표시 순서',
                 'target': '목표 수준', 'scale': '척도 설명·관찰 기간', 'evaluation': '변화 확인 방법',
                 'scale_min': '최솟값', 'scale_max': '최댓값', 'direction': '개선 방향'}


def measure(criteria: GoalCriteria):
    parts = [METHODS.get(criteria.evaluation, '기존 척도 미지정')]
    if criteria.evaluation == 'custom':
        parts.append(f'{criteria.scale_min}~{criteria.scale_max}')
    if criteria.scale:
        parts.append(criteria.scale)
    if criteria.direction:
        parts.append(DIRECTIONS[criteria.direction])
    return ' · '.join(parts)


def value_text(criteria, value):
    if criteria.evaluation == 'binary':
        return BINARY[int(value)]
    if criteria.evaluation == 'frequency':
        return f'{value}회'
    return str(value)


def criteria_text(criteria):
    lines = [f'{name} · {getattr(criteria, key)}' for key, name in GOAL_FIELDS.items() if getattr(criteria, key)]
    if criteria.evaluation != 'legacy' or criteria.scale:
        lines.append(measure(criteria))
    if criteria.target:
        lines.append('목표값 · ' + value_text(criteria, criteria.target))
    return '\n'.join(lines)


def criteria_key(c: GoalCriteria):
    """평가 당시의 목표와 측정 기준. 검토일이나 개입 방법만 바뀌면 비교를 이어 간다."""
    return (c.goal, c.agreed_goal, c.indicator, c.method, c.evidence, c.evaluation,
            c.scale, c.scale_min, c.scale_max, c.direction, c.target)


def change_text(change: GoalChange):
    def display(goal, key):
        value = getattr(goal, key)
        if value is None or value == '':
            return '미설정'
        if key == 'target':
            return value_text(goal, value)
        labels = {'status': STATUSES, 'evaluation': METHODS, 'direction': DIRECTIONS}
        if key == 'evaluation' and value == 'legacy':
            return '기존 척도 미지정'
        return labels[key][value] if key in labels else str(value)

    headings = {'edit': ('변경 전', '변경 후'), 'successor': ('이전 목표 (종료)', '후속 목표'),
                'subgoal': ('상위 목표', '세부 목표')}
    before, after = headings[change.action]
    lines = [f'{before} · {change.before.goal}', f'{after} · {change.after.goal}']
    if change.action != 'edit':
        source = display(change.before, 'status')
        status = f'{source} → 종료' if change.action == 'successor' else f'{source} 유지'
        lines.append(f'기존 목표 상태 · {status}')
        lines.append(f'{after} 상태 · {display(change.after, "status")}')
    for key in change.changed_fields:
        if key != 'goal' and (key != 'status' or change.action == 'edit'):
            lines.append(f'{CHANGE_FIELDS[key]} · {display(change.before, key)} → {display(change.after, key)}')
    if change.reason:
        lines.append('변경 사유 · ' + change.reason)
    return '\n'.join(lines)


@dataclass(frozen=True)
class Observation:
    review: GoalReview
    starts_at: datetime | None
    status: str | None
    number: int | None

    @property
    def when(self):
        day = self.review.reviewed_on.isoformat()
        if not self.starts_at:
            return day + ' · 연결 회기 없음'
        session = f'{self.number}회기' if self.number else {'scheduled': '예약', 'cancelled': '취소'}[self.status]
        return f'{day} · {session} ({self.starts_at.astimezone(KST):%Y.%m.%d %H:%M})'

    @property
    def result(self):
        r = self.review
        if r.score is not None:
            return value_text(r.criteria, r.score)
        if r.criteria.evaluation in ('narrative', 'legacy') and r.notes:
            return r.notes
        return '미평가'

    def detail(self):
        r = self.review
        lines = [self.when, EVALUATORS.get(r.evaluator, '평가 주체 미지정'), f'평가 당시 목표 · {r.criteria.goal}',
                 criteria_text(r.criteria)]
        if r.score is not None or self.result == '미평가':
            lines.append('평가 · ' + self.result)
        lines.extend(f'{label} · {getattr(r, key)}' for key, label in REVIEW_FIELDS.items() if getattr(r, key))
        return '\n'.join(line for line in lines if line)

    @property
    def in_summary(self):
        return self.status in (None, 'completed')

    @property
    def is_measured(self):
        r = self.review
        return r.score is not None or (r.criteria.evaluation == 'narrative' and bool(r.notes))

    @property
    def series_key(self):
        r = self.review
        if r.evaluator != 'unknown' and r.criteria.evaluation != 'legacy':
            return r.goal_id, r.evaluator, criteria_key(r.criteria)
        return None


@dataclass(frozen=True)
class GoalComparison:
    initial: Observation
    latest: Observation

    @property
    def has_multiple(self) -> bool:
        return self.initial.review.id != self.latest.review.id

    @property
    def delta(self) -> int | None:
        if not self.has_multiple or self.initial.review.criteria.evaluation not in ('ten', 'custom', 'frequency'):
            return None
        return self.latest.review.score - self.initial.review.score

    @property
    def change_text(self) -> str:
        delta = self.delta
        if delta is None:
            return ''
        if delta == 0:
            return '변화 없음'
        criteria = self.initial.review.criteria
        unit = '회' if criteria.evaluation == 'frequency' else '점'
        text = f'{abs(delta)}{unit} {"증가" if delta > 0 else "감소"}'
        if not criteria.direction:
            return text
        improving = (delta > 0) == (criteria.direction == 'higher')
        return text + (' · 개선 방향' if improving else ' · 개선 방향과 반대')


def measured(points):
    return [p for p in points if p.is_measured]


def compare(points) -> GoalComparison | None:
    """시간순인 한 계열에서 예약·취소와 미평가를 제외하고 첫 평가와 마지막 평가를 고른다."""
    readings = measured(p for p in points if p.in_summary)
    if not readings:
        return None
    key = readings[0].series_key
    if key is None or any(p.series_key != key for p in readings):
        return None
    return GoalComparison(readings[0], readings[-1])


@dataclass(frozen=True)
class GoalHistory:
    goal: CaseGoal
    records: tuple[Observation, ...]
    changes: tuple[GoalChange, ...] = ()

    def series(self):
        """주체와 측정 기준이 같은 기록만 묶고 미측정 회기는 그래프의 빈 자리로 남긴다."""
        groups = {}
        for point in self.records:
            key = point.series_key
            if key is not None:
                groups.setdefault(key, []).append(point)
        return tuple(groups.values())

    def for_summary(self):
        """완료 회기와 회기 외 평가만 요약과 종결 보고서에 사용한다."""
        return GoalHistory(self.goal, tuple(p for p in self.records if p.in_summary))

    def current_evaluations(self) -> dict[str, GoalComparison]:
        """현재 기준으로 평가한 주체별 초기·최근 기록. 이전 기준의 점수로 채우지 않는다."""
        current = criteria_key(self.goal)
        results = {}
        for points in self.series():
            review = points[0].review
            if criteria_key(review.criteria) == current and (result := compare(points)):
                results[review.evaluator] = result
        return results

    def report_text(self):
        lines = [self.goal.goal]
        if self.goal.evaluation != 'legacy' or self.goal.status != 'active':
            lines.append('목표 상태 · ' + STATUSES[self.goal.status])
        lines.append(criteria_text(self.goal))
        lines.extend('\n' + point.detail() for point in self.records)
        return '\n'.join(line for line in lines if line)


def brief(text, limit=100):
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit] + '…'


def card_value(criteria, value):
    if criteria.evaluation in ('ten', 'custom'):
        return f'{value}점'
    if criteria.evaluation == 'frequency' and criteria.scale:
        return f'{brief(criteria.scale, 30)} {value}회'
    return brief(value_text(criteria, value))


def recent_results(points):
    """시간순 발췌에서 같은 목표·기준·주체의 마지막 평가를 표시용으로만 남긴다."""
    results = {}
    for point in points:
        r = point.review
        if not point.in_summary or not point.is_measured:
            continue
        series = point.series_key
        if series is None:
            continue
        goal_id, evaluator, criteria = series
        value = brief(r.notes) if r.score is None else card_value(r.criteria, r.score)
        label = f'{EVALUATORS[evaluator]} · {value} ({r.reviewed_on})'
        results.setdefault((goal_id, criteria), {})[evaluator] = (r.counseling_id, r.reviewed_on, label)
    return results


@dataclass(frozen=True)
class GoalCard:
    goal: CaseGoal
    has_reviews: bool
    lines: tuple[str, ...]
    linked: bool = False


def goal_card(goal: CaseGoal, records: tuple[Observation, ...], *, linked=False) -> GoalCard:
    """카드에는 현재 기준의 비교와 주체별 마지막 변화만 남긴다."""
    results = GoalHistory(goal, records).current_evaluations()
    changes = {}
    current = criteria_key(goal)
    for point in records:
        r = point.review
        if point.in_summary and r.change and criteria_key(r.criteria) == current:
            changes[r.evaluator] = point
    lines = []
    for who in (*EVALUATORS, 'unknown'):
        result, change = results.get(who), changes.get(who)
        label = EVALUATORS.get(who, '평가 주체 미지정')
        if result:
            latest = result.latest.review
            when = latest.reviewed_on.isoformat()
            if result.latest.number:
                when += f' · {result.latest.number}회기'
            if goal.evaluation == 'narrative':
                text = brief(latest.notes)
            else:
                text = card_value(goal, latest.score)
                if result.has_multiple:
                    text = f'{card_value(goal, result.initial.review.score)} → {text}'
            lines.append(f'{label} · {text} · {when}')
            if result.change_text:
                lines.append('초기 대비 ' + result.change_text)
        if change:
            lines.append(f'{label} 변화 · {change.review.reviewed_on} · {brief(change.review.change)}')
    if not results:
        lines.insert(0, '현재 기준으로 표시할 평가가 없습니다.' if records else '아직 평가 기록이 없습니다.')
    return GoalCard(goal, bool(records), tuple(lines), linked)
