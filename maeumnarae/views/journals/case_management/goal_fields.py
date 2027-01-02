"""목표 기준과 일지·날짜별 평가의 공통 입력기."""

from nicegui import ui

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.core.case_models import CaseGoalInput, GoalReviewInput
from maeumnarae.core.dates import today_kst
from maeumnarae.services.case_management.goals import (
    BINARY, DIRECTIONS, EVALUATORS, GOAL_FIELDS, METHODS, REVIEW_FIELDS, STATUSES, measure,
)

GRID = 'w-full grid grid-cols-1 sm:grid-cols-2 gap-3 items-start'


def field(element):
    return element.props('outlined dense').classes('w-full min-w-0')


def integer(value):
    if value is None or not str(value).strip():
        return None
    try:
        return int(value)
    except ValueError:
        raise ValueError('척도와 점수에는 정수를 입력하세요.') from None


class GoalFields:
    def __init__(self, goal, candidate):
        self.goal = goal
        self.fields = f = {}
        f['goal'] = field(ui.input('* 목표명', value=goal.goal if goal else '')).props('maxlength=2000')
        if candidate:
            with ui.expansion('사례개념화의 목표·계획 참고', icon='description').classes('w-full'):
                ui.label(candidate).classes('whitespace-pre-wrap break-all')
                ui.label('합의한 내용을 아래에 직접 기록하세요.').classes('text-sm')
        with ui.element('div').classes(GRID):
            for key in ('desired_change', 'agreed_goal', 'indicator', 'intervention'):
                f[key] = field(ui.textarea(GOAL_FIELDS[key], value=getattr(goal, key, ''))).props(
                    'rows=2 maxlength=2000')
            for key in ('set_on', 'review_on'):
                day = getattr(goal, key, today_kst() if key == 'set_on' else None)
                f[key] = field(DateInput(GOAL_FIELDS[key], value=day.isoformat() if day else None)).props('clearable')
            f['status'] = field(ui.select(STATUSES, label='* 목표 상태', value=goal.status if goal else 'planned'))
            choices = dict(METHODS)
            if goal and goal.evaluation == 'legacy':
                choices['legacy'] = '기존 척도 미지정'
            f['evaluation'] = field(ui.select(choices, label='* 평가 방식', value=goal.evaluation if goal else 'narrative'))
            for key, label in (('scale_min', '최솟값'), ('scale_max', '최댓값')):
                number = getattr(goal, key, None)
                f[key] = field(ui.input(f'* {label}', value=str(number) if number is not None else ''))
            f['direction'] = field(ui.select(DIRECTIONS, label='개선 방향', value=getattr(goal, 'direction', None)))
            f['scale'] = field(ui.input('척도 설명 또는 관찰 기간', value=getattr(goal, 'scale', '')))
            f['baseline'] = field(ui.input('시작 수준', value=getattr(goal, 'baseline', '')))
            target = getattr(goal, 'target', '')
            f['target'] = field(ui.input('목표값', value=target))
            self.binary = field(ui.select(BINARY, label='목표값', value=int(target) if target and
                                          goal.evaluation == 'binary' else None)).props('clearable')
            for key in ('method', 'evidence'):
                f[key] = field(ui.textarea(GOAL_FIELDS[key], value=getattr(goal, key, ''))).props(
                    'rows=2 maxlength=2000')
        f['evaluation'].on_value_change(self.show_method)
        self.show_method()

    def show_method(self):
        f = self.fields
        method = f['evaluation'].value
        for key in ('scale_min', 'scale_max'):
            f[key].set_visibility(method == 'custom')
        numeric = method in ('ten', 'frequency', 'custom')
        f['direction'].set_visibility(numeric)
        if numeric and not f['direction'].value:
            f['direction'].value = 'higher'
        f['target'].set_visibility(method != 'binary')
        self.binary.set_visibility(method == 'binary')

    def read(self):
        data = {key: control.value for key, control in self.fields.items()}
        if not (data['goal'] or '').strip():
            raise ValueError('목표명을 입력하세요.')
        for key in ('set_on', 'review_on'):
            data[key] = data[key] or None
        for key in ('scale_min', 'scale_max'):
            data[key] = integer(data[key]) if data['evaluation'] == 'custom' else None
        if not self.fields['direction'].visible:
            data['direction'] = None
        if data['evaluation'] == 'binary':
            data['target'] = '' if self.binary.value is None else str(self.binary.value)
        return CaseGoalInput(**data, position=self.goal.position if self.goal else 0)


class ReviewFields:
    def __init__(self, goal, original=None, *, journal=False):
        self.goal, self.original = goal, original
        self.criteria = c = original.criteria if original else goal
        self.fields = f = {}
        ui.label(c.goal).classes('font-semibold break-all')
        ui.label(measure(c)).classes('text-sm break-all')
        if c.indicator:
            ui.label('행동 지표 · ' + c.indicator).classes('text-sm break-all')
        if original and c.goal != goal.goal:
            ui.label('현재 목표명 · ' + goal.goal).classes('text-sm break-all')
        with ui.element('div').classes(GRID):
            if original or not journal:
                day = original.reviewed_on if original else today_kst()
                f['reviewed_on'] = field(DateInput('* 평가일', value=day.isoformat()))
            else:
                ui.label('평가일은 상담 날짜로 저장됩니다.').classes('text-sm self-center')
            who = original.evaluator if original and original.evaluator != 'unknown' else None
            f['evaluator'] = field(ui.select(EVALUATORS, label='평가 주체', value=who)).props('clearable')
            score = original.score if original else None
            if c.evaluation == 'binary':
                f['score'] = field(ui.select(BINARY, value=score, label='달성 여부')).props('clearable')
            elif c.evaluation != 'narrative':
                label = '행동 빈도 (회)' if c.evaluation == 'frequency' else '평가 점수'
                if c.evaluation in ('ten', 'custom'):
                    label += f' ({c.bounds[0]}~{c.bounds[1]})'
                f['score'] = field(ui.input(label, value='' if score is None else str(score))).props('clearable')
        with ui.element('div').classes(GRID):
            for key, label in REVIEW_FIELDS.items():
                f[key] = field(ui.textarea(label, value=getattr(original, key, ''))).props('rows=2 maxlength=20000')
        self.initial = self.values()

    def values(self):
        return {key: control.value for key, control in self.fields.items()}

    def read(self, day=None):
        data = self.values()
        data.setdefault('reviewed_on', day)
        data['score'] = integer(data.get('score'))
        self.criteria.validate_score(data['score'])
        if not data['evaluator'] and (data['score'] is not None or data['notes'].strip()) and not (
                self.original and self.original.evaluator == 'unknown'
                and self.original.score == data['score'] and self.original.notes == data['notes']):
            raise ValueError('평가 주체를 선택하세요.')
        data['evaluator'] = data['evaluator'] or 'unknown'
        return GoalReviewInput(**data, goal_id=self.goal.id,
                               counseling_id=self.original.counseling_id if self.original else None)
