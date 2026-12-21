"""상담 목표 화면과 사례개념화·종결 보고서가 공유하는 평가 해석과 표시."""

from dataclasses import dataclass
from datetime import datetime

from maeumnarae.core.case_models import CaseGoal, GoalCriteria, GoalReview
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


@dataclass(frozen=True)
class GoalHistory:
    goal: CaseGoal
    records: tuple[Observation, ...]

    def series(self):
        """주체와 측정 기준이 같은 기록만 묶고 미측정 회기는 그래프의 빈 자리로 남긴다."""
        groups = {}
        for point in self.records:
            r = point.review
            c = r.criteria
            key = (r.evaluator, c.evaluation, c.scale, c.scale_min, c.scale_max, c.direction,
                   c.target, c.indicator, c.agreed_goal)
            if r.evaluator == 'unknown' or c.evaluation == 'legacy':
                continue
            groups.setdefault(key, []).append(point)
        return tuple(groups.values())

    def report_text(self):
        lines = [self.goal.goal]
        if self.goal.evaluation != 'legacy' or self.goal.status != 'active':
            lines.append('목표 상태 · ' + STATUSES[self.goal.status])
        lines.append(criteria_text(self.goal))
        lines.extend('\n' + point.detail() for point in self.records)
        return '\n'.join(line for line in lines if line)


def measured(points):
    return [p for p in points if p.review.score is not None or
            (p.review.criteria.evaluation == 'narrative' and p.review.notes)]
