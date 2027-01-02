"""목표 기준과 일지·날짜별 평가의 공통 입력기."""

from nicegui import ui
from pydantic import ValidationError

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.core.case_models import CaseGoalInput, GoalReviewInput
from maeumnarae.core.dates import today_kst
from maeumnarae.services.case_management.goals import (
    BINARY, EVALUATORS, GOAL_FIELDS, METHODS, REVIEW_FIELDS, STATUSES, measure,
)

GRID = 'w-full grid grid-cols-1 sm:grid-cols-2 gap-3 items-start'
SCORE_DIRECTIONS = {'higher': '점수가 높아질수록 좋아져요', 'lower': '점수가 낮아질수록 좋아져요'}
COUNT_DIRECTIONS = {'higher': '횟수가 늘수록 좋아져요', 'lower': '횟수가 줄수록 좋아져요'}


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
    DETAILS = ('desired_change', 'agreed_goal', 'indicator', 'intervention', 'method', 'evidence',
               'set_on', 'review_on')

    def __init__(self, goal, candidate):
        self.goal = goal
        self.fields = f = {}
        ui.label('기본 설정').classes('font-semibold')
        ui.label('목표와 평가 기준을 바꿔도 이전 평가는 당시 기준으로 남습니다.' if goal else
                 '상담 목표만 입력해도 저장할 수 있습니다.').classes('text-sm')
        if candidate:
            with ui.expansion('사례개념화의 목표·계획 참고', icon='description').classes('w-full app-primary-soft'):
                ui.label(candidate).classes('whitespace-pre-wrap break-all overflow-auto p-3 w-full').style(
                    'max-height: 20vh')
                ui.label('참고한 내용 중 합의한 목표를 아래에 직접 입력하세요.').classes('text-sm px-3 pb-2')
        f['goal'] = field(ui.input('* 상담 목표', value=getattr(goal, 'goal', ''),
                                   placeholder='예) 수업 시간에 내 생각 말하기')).props('maxlength=2000')
        with ui.element('div').classes(GRID):
            f['status'] = field(ui.select(STATUSES, label='* 목표 상태', value=getattr(goal, 'status', 'planned')))
            choices = dict(METHODS)
            if goal and goal.evaluation == 'legacy':
                choices['legacy'] = '기존 척도 미지정'
            f['evaluation'] = field(ui.select(choices, label='* 변화 확인 방법',
                                              value=getattr(goal, 'evaluation', 'narrative')))
            for key, label in (('scale_min', '최솟값'), ('scale_max', '최댓값')):
                number = getattr(goal, key, None)
                f[key] = field(ui.input(f'* {label}', value=str(number) if number is not None else ''))
            f['scale'] = field(ui.input('척도 설명', value=getattr(goal, 'scale', ''))).props('maxlength=2000')
            f['direction'] = field(ui.select(SCORE_DIRECTIONS, label='개선 방향',
                                             value=getattr(goal, 'direction', 'higher'))).props('clearable')
            f['baseline'] = field(ui.input('시작 수준', value=getattr(goal, 'baseline', ''))).props('maxlength=2000')
            target = getattr(goal, 'target', '')
            f['target'] = field(ui.input('목표 수준', value=target)).props('maxlength=2000')
            self.binary = field(ui.select(BINARY, label='목표 수준', value=int(target) if target and
                                          goal.evaluation == 'binary' else None)).props('clearable')
        self.details = ui.expansion('상세 설정', icon='tune').classes('w-full')
        with self.details, ui.column().classes('w-full px-3 pb-3 gap-3'):
            ui.label('상담 목표는 목록에 보이는 이름입니다. 합의한 상담 목표에는 내담자와 정한 내용을 자세히 적으세요.').classes('text-sm')
            with ui.element('div').classes(GRID):
                for key in self.DETAILS:
                    if key in ('set_on', 'review_on'):
                        day = getattr(goal, key, today_kst() if key == 'set_on' else None)
                        f[key] = field(DateInput(GOAL_FIELDS[key], value=day.isoformat() if day else None)).props(
                            'clearable')
                    else:
                        label = '확인 방법 (누가 어떻게 관찰하나요?)' if key == 'method' else GOAL_FIELDS[key]
                        f[key] = field(ui.textarea(label, value=getattr(goal, key, ''))).props('rows=2 maxlength=2000')
                    f[key].on_value_change(self.update_details)
        self.default_day = f['set_on'].value if not goal else None
        self.update_details()
        self.show_method()
        f['evaluation'].on_value_change(self.show_method)
        self.initial = self.input_state()

    def input_state(self):
        return tuple(control.value for control in self.fields.values()) + (self.binary.value,)

    def apply_template(self, template, *, use_method):
        keys = ['goal', 'indicator', 'intervention']
        if use_method:
            keys.extend(('evaluation', 'direction'))
        for key in keys:
            self.fields[key].value = getattr(template, key)
            self.fields[key].error = None
        self.show_method()
        self.update_details()
        if template.indicator or template.intervention:
            self.details.value = True

    def update_details(self):
        filled = any(self.fields[k].value for k in self.DETAILS if k != 'set_on')
        filled = filled or self.fields['set_on'].value != self.default_day
        self.details.text = '상세 설정 · 입력한 내용 있음' if filled else '상세 설정'

    def show_method(self):
        f = self.fields
        method = f['evaluation'].value
        for key in ('scale_min', 'scale_max'):
            f[key].set_visibility(method == 'custom')
        frequency = method == 'frequency'
        numeric = method in ('ten', 'frequency', 'custom')
        direction = f['direction']
        direction.set_options(COUNT_DIRECTIONS if frequency else SCORE_DIRECTIONS, value=direction.value)
        direction.set_visibility(numeric)
        f['scale'].set_visibility(numeric or method == 'legacy' or bool(f['scale'].value))
        f['scale'].label = '관찰 기간 (예: 일주일 동안)' if frequency else '척도 설명'
        f['baseline'].label = '시작 수준 (관찰 기간 중 횟수)' if frequency else '시작 수준'
        f['target'].label = {'frequency': '목표 수준 (회)', 'ten': '목표 수준 (0~10점)',
                             'custom': '목표 수준 (점)'}.get(method, '목표 수준')
        f['target'].set_visibility(method != 'binary')
        self.binary.set_visibility(method == 'binary')
        for key in ('scale_min', 'scale_max', 'target'):
            f[key].error = None

    def invalid(self, key, message):
        if key in self.DETAILS:
            self.details.value = True
        control = self.fields[key]
        control.error = message
        control.run_method('focus')
        raise ValueError(f'{control.label.lstrip("* ")} · {message}')

    def read(self):
        for control in self.fields.values():
            control.error = None
        data = {key: control.value for key, control in self.fields.items()}
        if not (data['goal'] or '').strip():
            self.invalid('goal', '상담 목표를 입력하세요.')
        for key in ('set_on', 'review_on'):
            data[key] = data[key] or None
        method = data['evaluation']
        for key in ('scale_min', 'scale_max'):
            try:
                data[key] = integer(data[key]) if method == 'custom' else None
            except ValueError:
                self.invalid(key, '정수를 입력하세요.')
            if method == 'custom' and data[key] is None:
                self.invalid(key, '척도 범위를 정수로 입력하세요.')
        if method == 'custom' and data['scale_min'] >= data['scale_max']:
            self.invalid('scale_max', '최댓값은 최솟값보다 크게 입력하세요.')
        if not self.fields['direction'].visible:
            data['direction'] = self.goal.direction if self.goal and method == self.goal.evaluation else None
        if method == 'binary':
            data['target'] = '' if self.binary.value is None else str(self.binary.value)
        try:
            return CaseGoalInput(**data, position=self.goal.position if self.goal else 0)
        except ValidationError as error:
            issue = error.errors()[0]
            key = issue['loc'][0] if issue['loc'] else 'target'
            if key in ('set_on', 'review_on'):
                self.invalid(key, '달력에서 날짜를 선택하거나 올바른 연월일을 입력하세요.')
            if issue['type'] == 'string_too_long':
                self.invalid(key, '2,000자 이내로 입력하세요.')
            if key in ('scale_min', 'scale_max'):
                self.invalid(key, '−2,147,483,648부터 2,147,483,647 사이의 정수를 입력하세요.')
            if key == 'target':
                self.invalid(key, '0 이상의 정수로 횟수를 입력하세요.' if method == 'frequency' else
                             '척도 범위 안의 정수를 입력하세요.')
            self.invalid(key, '항목을 선택하세요.')


class ReviewInput:
    def __init__(self, goal, original=None):
        self.goal, self.original = goal, original
        self.criteria = original.criteria if original else goal
        self.fields = {}

    def values(self):
        return {key: control.value for key, control in self.fields.items()}

    def read(self, day=None):
        data = self.values()
        data.setdefault('reviewed_on', day)
        data['score'] = integer(data.get('score'))
        self.criteria.validate_score(data['score'])
        if (not self.original and day is None and data['score'] is None
                and not any((data[key] or '').strip() for key in REVIEW_FIELDS)):
            raise ValueError('평가 결과나 변화, 개입, 다음 회기 계획 중 하나를 입력하세요.')
        if not data['evaluator'] and (data['score'] is not None or data['notes'].strip()) and not (
                self.original and self.original.evaluator == 'unknown'
                and self.original.score == data['score'] and self.original.notes == data['notes']):
            raise ValueError('평가 주체를 선택하세요.')
        data['evaluator'] = data['evaluator'] or 'unknown'
        return GoalReviewInput(**data, goal_id=self.goal.id,
                               counseling_id=self.original.counseling_id if self.original else None)


class ReviewFields(ReviewInput):
    def __init__(self, goal, original=None):
        super().__init__(goal, original)
        c, f = self.criteria, self.fields
        ui.label(c.goal).classes('font-semibold break-all')
        ui.label(measure(c)).classes('text-sm break-all')
        if c.indicator:
            ui.label('행동 지표 · ' + c.indicator).classes('text-sm break-all')
        if original and c.goal != goal.goal:
            ui.label('현재 목표명 · ' + goal.goal).classes('text-sm break-all')
        with ui.element('div').classes(GRID):
            day = original.reviewed_on if original else today_kst()
            f['reviewed_on'] = field(DateInput('* 평가일', value=day.isoformat()))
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
