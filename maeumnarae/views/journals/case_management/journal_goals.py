"""개인상담 일지에 표시한 목표와 실제로 기록할 행을 구분한다."""

from datetime import date, datetime

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository, JournalReviews, ReviewEdit
from maeumnarae.services.case_management.goals import (
    BINARY, EVALUATORS, REVIEW_FIELDS, STATUSES, card_value, criteria_key, measure,
)
from maeumnarae.views.journals.case_management.goal_fields import GRID, ReviewInput, field, integer
from maeumnarae.views.journals.case_management.previous_session import PreviousSessionPanel
from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.views.shared.time_inputs import parse_time


class JournalReview(ReviewInput):
    def __init__(self, goal, original, recent):
        super().__init__(goal, original)
        c, f = self.criteria, self.fields
        with ui.row().classes('w-full gap-2 items-start'):
            ui.label(c.goal).classes('font-semibold flex-1 min-w-0 break-all')
            if original and original.score is None and not (
                    c.evaluation in ('narrative', 'legacy') and original.notes):
                ui.label('이 회기에 다룸 · 저장 당시 미평가').classes('text-sm')
            ui.badge(STATUSES[goal.status]).props('outline')
        if original and c.goal != goal.goal:
            ui.label('현재 목표명 · ' + goal.goal).classes('text-sm break-all')
        target = card_value(c, c.target) if c.target else '미설정'
        ui.label(f'{measure(c)} · 목표 수준 {target}').classes('text-sm break-all')
        if c.indicator:
            ui.label('행동 지표 · ' + c.indicator).classes('text-sm break-all')
        self.recent = ui.label().classes('text-sm break-all whitespace-pre-wrap')
        self.show_recent(recent)
        who = original.evaluator if original and original.evaluator != 'unknown' else None
        with ui.row().classes('w-full items-center gap-2') as quick:
            f['evaluator'] = field(ui.select(EVALUATORS, label='평가 주체', value=who)).props(
                'clearable').classes('flex-1 min-w-40')
            if c.evaluation == 'narrative':
                self.text('change').classes('flex-1 min-w-48')
            else:
                self.score_input(original.score if original else None)
        self.details = ui.expansion('상세 평가', icon='notes').classes('w-full')
        with self.details, ui.element('div').classes(GRID + ' p-2') as detail:
            if original:
                f['reviewed_on'] = field(DateInput('* 평가일', value=original.reviewed_on.isoformat()))
            for key in REVIEW_FIELDS:
                if key not in f:
                    self.text(key)
        if c.evaluation == 'narrative':
            # 간편 입력과 상세 입력에서 같은 변화 내용 필드를 사용한다.
            self.details.on_value_change(lambda e: f['change'].move(detail if e.value else quick, 1))
        self.error = ui.label().classes('text-sm text-negative empty:hidden').props('role=alert')
        self.actions = ui.row().classes('w-full items-center justify-end gap-2')
        with self.actions:
            self.addressed = None if original else ui.checkbox('다룬 사실만 기록').props('dense').classes('text-sm mr-auto')
        for control in f.values():
            control.on_value_change(self.update_summary)
        self.update_summary()
        self.initial = self.values()

    def update_summary(self):
        self.error.text = ''
        filled = any(self.fields[key].value for key in REVIEW_FIELDS)
        self.details.text = '상세 평가 · 입력한 내용 있음' if filled else '상세 평가'
        if self.addressed is not None:
            self.addressed.set_visibility(not self.has_content())

    def show_recent(self, recent, expanded_id=None):
        values = recent.get((self.goal.id, criteria_key(self.criteria)), {})
        lines = [label for source, _, label in values.values() if not expanded_id or source != expanded_id]
        self.recent.set_visibility(bool(lines) or not values)
        self.recent.text = '최근 평가 · ' + ('\n'.join(lines) or '같은 기준의 평가 없음')

    def text(self, key):
        control = field(ui.textarea(REVIEW_FIELDS[key], value=getattr(self.original, key, '')))
        self.fields[key] = control.props('rows=2 maxlength=20000')
        return control

    def score_input(self, score):
        c = self.criteria
        if c.bounds and c.bounds[1] - c.bounds[0] <= 10:
            low, high = c.bounds
            choices = BINARY if c.evaluation == 'binary' else {n: str(n) for n in range(low, high + 1)}
            control = ui.toggle(choices, value=score, clearable=True).props(
                'dense unelevated toggle-color=primary aria-label="평가 값"').classes('max-w-full').style(
                    'flex-wrap: wrap')
            ui.label().classes('text-sm').bind_text_from(
                control, 'value', backward=lambda v: '미평가' if v is None else card_value(c, v))
        else:
            frequency = c.evaluation == 'frequency'
            label = '행동 빈도 (회)' if frequency else '평가 점수'
            if c.evaluation == 'custom':
                label += f' ({c.scale_min}~{c.scale_max})'
            control = field(ui.input(label, value='' if score is None else str(score))).props(
                'clearable').classes('flex-1 min-w-36')
            control.on_value_change(lambda: setattr(control, 'error', None))
            if frequency:
                control.props('inputmode=numeric')
                for step, icon, name in [(-1, 'remove', '1회 감소'), (1, 'add', '1회 증가')]:
                    ui.button(icon=icon, on_click=lambda n=step: self.adjust(n)).props(
                        f'outline dense aria-label="{name}"')
            elif c.evaluation == 'custom' and c.scale_min >= 0:
                control.props('inputmode=numeric')
        self.fields['score'] = control

    def adjust(self, step):
        control = self.fields['score']
        try:
            value = integer(control.value)
            if value is None and step < 0:
                return
            value = max(0, (value or 0) + step)
            self.criteria.validate_score(value)
        except ValueError as error:
            control.error = str(error)
            return
        control.error = None
        control.value = str(value)

    def has_content(self):
        score = self.fields.get('score')
        return ((score is not None and score.value is not None and bool(str(score.value).strip()))
                or any((self.fields[key].value or '').strip() for key in REVIEW_FIELDS))

    def values(self):
        data = super().values()
        if data.get('score') == '':
            data['score'] = None
        return data

    def changed(self):
        if self.original:
            return self.values() != self.initial
        # 평가 주체만 고르거나 선택을 해제한 경우에는 빈 평가를 만들지 않는다.
        return self.addressed.value or self.has_content()

    def reset(self):
        for key, value in self.initial.items():
            self.fields[key].value = value
        if self.addressed is not None:
            self.addressed.value = False
        self.update_summary()
        self.details.close()


class JournalGoals:
    def __init__(self, database, case, entry, fields, continuation, *, current, register):
        self.repo = CaseDataRepository(database, case)
        self.case, self.entry = case, entry
        self.current, self.register = current, register
        self.rows = []
        self.loaded = self.loading = self.saving = False
        self.ticket = 0
        self.day, self.time = fields['starts_on'], fields['starts_time']
        self.previous = PreviousSessionPanel(continuation, fields['follow_up'], self.can_use_previous,
                                             self.update_recent)
        for control in (self.day, self.time):
            control.on_value_change(self.date_changed)
        self.panel = ui.expansion('상담 목표 (선택)', icon='flag', value=True,
                                  on_value_change=self.expand).classes('w-full')
        with self.panel:
            self.body = ui.column().classes('w-full min-w-0 p-3 gap-3')

    def active(self):
        db = self.repo.database
        return (not self.panel.is_deleted and self.current() and not db.is_locked
                and db.session_generation == self.repo.generation)

    async def expand(self):
        if self.panel.value and not self.loaded and not self.loading and not self.saving:
            await self.reload()

    def moment(self):
        try:
            moment = datetime.combine(date.fromisoformat(self.day.value), parse_time(self.time.value), KST)
        except (ValueError, TypeError):
            return None
        if self.entry and self.entry.starts_at.replace(second=0, microsecond=0) == moment:
            return self.entry.starts_at
        return moment

    def can_use_previous(self):
        return self.active() and not self.saving and not self.loading and self.moment() == self.reference_time

    def update_recent(self):
        for row in self.rows:
            row.show_recent(self.recent, self.previous.expanded_id)

    async def date_changed(self):
        if not self.active() or self.saving:
            return
        self.previous.clear()
        self.recent = {}
        self.update_recent()
        await self.reload(date_only=True)

    async def reload(self, *, saved=False, added_id=None, date_only=False):
        if not self.active():
            return
        self.ticket += 1
        ticket = self.ticket
        moment = self.moment()
        self.loading = True
        if saved or not self.loaded:
            self.loaded = False
            self.body.clear()
            self.rows.clear()
            with self.body:
                message = ui.label('목표를 불러오는 중…')
        try:
            goals, reviews, recent, previous = await run.io_bound(self.repo.journal_goal_context, self.entry, moment)
        except (DatabaseError, ValueError):
            if self.active() and ticket == self.ticket:
                if self.loaded:
                    ui.notify('상담 목표 목록을 갱신하지 못했습니다.', type='warning')
                else:
                    message.text = '목표를 불러오지 못했습니다. 접었다가 다시 펼쳐 주세요.'
            return
        finally:
            if ticket == self.ticket:
                self.loading = False
        if not self.active() or ticket != self.ticket or moment != self.moment():
            return
        self.reference_time = moment
        self.recent = recent
        self.previous.render(previous, recent)
        if date_only and self.loaded:
            self.update_recent()
            return
        self.goals = {g.id: g for g in goals}
        if self.loaded and any(r.changed() or r.extra or r.fields['evaluator'].value != r.initial['evaluator']
                               for r in self.rows):
            self.update_choices()
            self.show_added(added_id)
            return
        self.loaded = True
        self.body.clear()
        self.rows.clear()
        with self.body:
            if not goals:
                ui.label('이 사례에 등록된 상담 목표가 없습니다.').classes('text-sm')
                ui.button('상담 목표 등록', icon='add', on_click=self.add_goal).props('outline')
                return
            ui.label('평가할 때는 주체를 선택하세요. 선택한 점수를 다시 누르면 해제됩니다. '
                     '점수 없이 변화나 개입만 적어도 됩니다.').classes('text-sm')
            self.container = ui.column().classes('w-full gap-3')
            for review in reviews:
                self.add(self.goals[review.goal_id], review)
            self.add_active()
            self.show_added(added_id)
            with ui.row().classes('w-full items-center gap-2'):
                self.choice = field(ui.select(self.options(), label='다른 목표 선택')).classes('flex-1 min-w-40')
                ui.button('추가', icon='add', on_click=self.add_selected).props('outline').bind_enabled_from(
                    self.choice, 'value', lambda v: v is not None)
                ui.button('상담 목표 등록', on_click=self.add_goal).props('flat')

    async def add_goal(self):
        if self.active() and not self.saving:
            await self.register()

    def options(self):
        return {g.id: f'[{STATUSES[g.status]}] {g.goal}' for g in self.goals.values()}

    def add_active(self):
        displayed = {row.goal.id for row in self.rows}
        for goal in self.goals.values():
            if goal.status == 'active' and goal.id not in displayed:
                self.add(goal)

    def show_added(self, goal_id):
        if goal_id in self.goals and not any(r.goal.id == goal_id for r in self.rows):
            self.add(self.goals[goal_id], extra=True)

    def update_choices(self):
        self.choice.set_options(self.options(), value=None)
        for row in list(self.rows):
            row.show_recent(self.recent)
            if not row.original and self.goals.get(row.goal.id) != row.goal:
                if row.changed():
                    ui.notify('작성 중인 목표가 바뀌었습니다. 새 기준을 확인한 뒤 다시 추가하세요.', type='warning')
                else:
                    self.remove(row)
        self.add_active()

    def add_selected(self):
        if self.active() and not self.saving and self.choice.value in self.goals:
            self.add(self.goals[self.choice.value], extra=True)
            self.choice.value = None

    def remove(self, row):
        self.rows.remove(row)
        row.section.delete()

    def cancel(self, row):
        if not self.active() or self.saving or row not in self.rows:
            return
        if row.extra or (not row.original and self.goals.get(row.goal.id) != row.goal):
            self.remove(row)
            self.add_active()
        else:
            row.reset()

    def add(self, goal, original=None, *, extra=False):
        with self.container, ui.card().props('flat bordered').classes('w-full min-w-0 p-3 gap-2') as section:
            row = JournalReview(goal, original, self.recent)
            if self.previous.expanded_id:
                row.show_recent(self.recent, self.previous.expanded_id)
            row.section, row.extra = section, extra
            self.rows.append(row)
            with row.actions:
                ui.button('다른 주체 평가 추가', icon='add', on_click=lambda: self.add_another(goal.id)).props('flat dense')
                ui.button('입력 취소', on_click=lambda: self.cancel(row)).props('flat dense')

    def add_another(self, goal_id):
        if self.active() and not self.saving and goal_id in self.goals:
            self.add(self.goals[goal_id], extra=True)

    def changed(self):
        return [row for row in self.rows if row.changed()]

    def batch(self, day):
        if not self.active():
            raise ValueError('상담 사례를 다시 선택하세요.')
        edits = []
        for row in self.changed():
            try:
                edits.append(ReviewEdit(row.read(day), row.goal.revision, row.original))
            except (ValueError, TypeError) as error:
                row.error.text = str(error) if type(error) is ValueError else '평가일과 입력 내용을 확인하세요.'
                row.details.open()
                raise
        if edits:
            return JournalReviews(self.case, self.repo.generation, self.entry.created_at if self.entry else None,
                                  tuple(edits))

    def freeze(self, saving):
        self.saving = saving
        self.body.props('inert' if saving else '', remove='' if saving else 'inert')

    async def saved(self, entry):
        self.entry = entry
        await self.reload(saved=True)
