"""사례별 목표와 평가 기록. 수치 그래프는 앱에 포함된 ECharts로 그린다."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.services.case_management.formulation import goal_candidate
from maeumnarae.services.case_management.goals import (
    EVALUATORS, STATUSES, criteria_text, measure, measured, value_text,
)
from maeumnarae.views.journals.case_management.goal_fields import GoalFields, ReviewFields, field
from maeumnarae.views.shared.confirm_dialog import confirm_discard


def chart_options(points):
    c = points[0].review.criteria
    label_color = "document.body.classList.contains('body--dark') ? '#cbd5e1' : '#475569'"
    axis = {'type': 'value', 'min': c.bounds[0], 'minInterval': 1,
            'axisLabel': {':color': label_color}, 'splitLine': {'lineStyle': {'color': '#94a3b855'}}}
    if c.evaluation != 'frequency':
        axis['max'] = c.bounds[1]
    if c.evaluation == 'binary':
        axis['axisLabel'][':formatter'] = "v => v === 1 ? '달성' : '미달성'"
    series = {'type': 'line', 'data': [p.review.score for p in points], 'connectNulls': False,
              'symbol': 'circle', 'symbolSize': 9, 'itemStyle': {'color': '#0d9488'}}
    if c.target:
        series['markLine'] = {'silent': True, 'symbol': 'none', 'lineStyle': {'color': '#d97706'},
                              'label': {'show': False}, 'data': [{'yAxis': int(c.target)}]}
        if c.evaluation == 'frequency':
            axis['max'] = max(1, int(c.target), *(p.review.score for p in points if p.review.score is not None))
    return {'animation': False, 'tooltip': {'trigger': 'axis', 'renderMode': 'richText'},
            'grid': {'containLabel': True, 'top': 20, 'left': 12, 'right': 16, 'bottom': 8},
            'xAxis': {'type': 'category', 'data': [p.when.split(' (')[0].replace(' · ', '\n') for p in points],
                      'axisLabel': {'hideOverlap': True, ':color': label_color}}, 'yAxis': axis, 'series': [series]}


def show_series(points):
    readings = measured(points)
    if not readings:
        return
    r = points[0].review
    c = r.criteria
    ui.separator()
    ui.label(EVALUATORS[r.evaluator]).classes('font-semibold')
    ui.label(measure(c)).classes('text-sm break-all')
    if c.indicator:
        ui.label('행동 지표 · ' + c.indicator).classes('text-sm break-all')
    if c.target:
        with ui.row().classes('items-center gap-2'):
            if c.bounds:
                ui.element('span').style('width:24px;border-top:2px dashed #d97706')
            ui.label('목표값 · ' + value_text(c, c.target)).classes('text-sm break-all')
    if c.bounds:
        def inspect(event):
            if 0 <= event.data_index < len(points):
                detail.text = points[event.data_index].detail()
                detail.set_visibility(True)

        ui.echart(chart_options(points), on_point_click=inspect).classes('w-full').style('height:230px')
        detail = ui.label().classes('app-primary-soft p-3 w-full break-all whitespace-pre-wrap')
        detail.set_visibility(False)
    with ui.element('div').classes('w-full grid grid-cols-1 sm:grid-cols-2 gap-3'):
        for name, point in (('초기 평가', readings[0]), ('최근 평가', readings[-1])):
            with ui.column().classes('gap-1 min-w-0'):
                ui.label(name).classes('text-sm font-semibold')
                ui.label(point.result).classes('text-lg font-semibold break-all whitespace-pre-wrap')
                ui.label(point.when).classes('text-sm')


class GoalDialog:
    def __init__(self, database, case, active):
        self.repo = CaseDataRepository(database, case)
        self.case = case
        self.active = active
        self.ticket = 0
        self.busy = self.changed = False
        self.dialog = ui.dialog().props('persistent')
        with self.dialog, ui.card().style('width: 840px; max-width: 96vw; max-height: 92vh').classes(
                'gap-3 p-4 sm:p-6 flex-nowrap'):
            with ui.row().classes('w-full items-center'):
                ui.label('상담 목표').classes('text-xl font-bold')
                ui.label(case.title).classes('text-sm flex-1 min-w-0 truncate')
                self.close = ui.button('닫기', on_click=lambda: self.dialog.submit(self.changed)).props('flat')
            self.body = ui.column().classes('w-full min-h-0 overflow-auto flex-nowrap gap-3 p-1')
            self.error = ui.label().classes('text-sm text-negative').props('role=alert')
            self.actions = ui.row().classes('w-full items-center justify-end')

    def current(self, ticket):
        return self.active() and not self.dialog.is_deleted and self.ticket == ticket

    def clear(self):
        self.ticket += 1
        self.body.clear()
        self.error.text = ''
        self.actions.clear()
        self.close.enable()
        return self.ticket

    async def load(self, selected=None):
        ticket = self.clear()
        try:
            goals = await run.io_bound(self.repo.goals)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                self.error.text = '목표를 불러오지 못했습니다. 닫고 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        with self.body:
            with ui.row().classes('w-full items-center'):
                if goals:
                    options = {g.id: f'[{STATUSES[g.status]}] {g.goal}' for g in goals}
                    selected = selected if selected in options else goals[0].id
                    choice = field(ui.select(options, label='목표 선택', value=selected)).classes('flex-1')
                    choice.on_value_change(lambda e: self.select(e.value))
                ui.button('목표 추가', icon='add', on_click=lambda: self.edit()).props('outline')
            self.content = ui.column().classes('w-full gap-3 min-w-0')
            if not goals:
                ui.label('내담자와 합의한 첫 목표를 추가하세요.')
        if goals:
            await self.select(selected)

    async def select(self, goal_id):
        self.ticket += 1
        ticket = self.ticket
        self.content.clear()
        self.error.text = ''
        try:
            history = await run.io_bound(self.repo.goal_history, goal_id)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                self.error.text = '평가 기록을 읽지 못했습니다. 목표를 다시 확인하세요.'
            return
        if not self.current(ticket):
            return
        goal = history.goal
        with self.content:
            with ui.row().classes('w-full items-center gap-2'):
                ui.badge(STATUSES[goal.status]).props('outline')
                ui.label(goal.goal).classes('flex-1 min-w-0 font-bold text-lg break-all')
                ui.button('목표 수정', icon='edit', on_click=lambda: self.edit(goal)).props('flat dense')
                if not history.records:
                    ui.button('삭제', color='negative', on_click=lambda: self.delete(goal)).props('flat dense')
            if goal.agreed_goal:
                ui.label(goal.agreed_goal).classes('whitespace-pre-wrap break-all')
            with ui.expansion('목표 및 평가 기준', icon='flag').classes('w-full'):
                ui.label(criteria_text(goal) or '등록된 기준이 없습니다.').classes('whitespace-pre-wrap break-all p-3')
            with ui.row().classes('w-full items-center justify-between'):
                ui.label('회기별 변화').classes('text-lg font-bold')
                ui.button('평가 추가', icon='add', on_click=lambda: self.review(goal)).props('outline')
            if not history.records:
                ui.label('상담 일지에서 목표를 선택하거나 회기와 별도로 평가를 추가하세요.')
                return
            for points in history.series():
                show_series(points)
            ui.separator()
            ui.label(f'평가 기록 {len(history.records)}건').classes('font-bold')
            ui.label('평가가 있는 목표는 종료 처리해 이력을 보존하세요.').classes('text-sm')
            records = ui.column().classes('w-full gap-1')
            self.details(records, history, 0)

    def details(self, records, history, offset):
        records.clear()
        limit = 10
        latest = history.records[::-1]
        with records:
            for point in latest[offset:offset + limit]:
                who = EVALUATORS.get(point.review.evaluator, '평가 주체 미지정')
                with ui.expansion(f'{point.when} · {who} · {point.result[:45]}').classes('w-full break-all'):
                    ui.label(point.detail()).classes('p-3 whitespace-pre-wrap break-all')
                    if point.review.counseling_id is None:
                        ui.button('평가 수정', on_click=lambda p=point: self.review(history.goal, p.review)).props('flat')

            with ui.row():
                if offset:
                    ui.button('이전', on_click=lambda: self.details(records, history, offset - limit)).props('flat')
                if offset + limit < len(latest):
                    ui.button('다음', on_click=lambda: self.details(records, history, offset + limit)).props('flat')

    def form(self, title, selected):
        ticket = self.clear()
        self.close.disable()
        with self.body:
            ui.label(title).classes('font-bold text-lg')
        with self.actions:
            ui.button('취소', on_click=lambda: self.load(selected)).props('flat')
            ui.button('저장', icon='save', on_click=self.save)
        return ticket

    async def edit(self, goal=None):
        ticket = self.form('목표 수정' if goal else '목표 추가', goal.id if goal else None)
        self.editor = None
        candidate = None
        if not goal:
            try:
                report = await run.io_bound(CaseReportRepository(self.repo.database, self.case).get,
                                            'formulation', 'structured')
                if report and isinstance(report.data, FormData):
                    candidate = goal_candidate(report.data)
            except (DatabaseError, ValueError):
                if self.current(ticket):
                    self.error.text = '사례개념화의 목표·계획을 불러오지 못했습니다. 직접 작성할 수 있습니다.'
        if self.current(ticket):
            with self.body:
                self.editor = GoalFields(goal, candidate[1] if candidate else None)

    def review(self, goal, original=None):
        self.form('평가 수정' if original else '회기 외 평가 추가', goal.id)
        with self.body:
            self.editor = ReviewFields(goal, original)

    async def save(self):
        if self.busy or not self.editor or not self.active():
            return
        ticket = self.ticket
        self.busy = True
        self.body.props('inert')
        self.actions.props('inert')
        try:
            editor = self.editor
            value = editor.read()
            goal = editor.goal
            if isinstance(editor, GoalFields):
                saved = await run.io_bound(self.repo.save_goal, value, goal.id if goal else None,
                                           revision=goal.revision if goal else 0)
                selected = saved.id
            else:
                old = editor.original
                await run.io_bound(self.repo.save_review, value, old.id if old else None,
                                   revision=old.revision if old else 0, goal_revision=goal.revision)
                selected = goal.id
            if self.current(ticket):
                self.changed = True
                await self.load(selected)
        except DatabaseError as error:
            if self.current(ticket):
                self.error.text = str(error)
        except (ValueError, TypeError) as error:
            if self.current(ticket):
                self.error.text = (str(error) if type(error) is ValueError
                                   else '날짜, 글자 수, 척도 범위와 정수 입력을 확인하세요.')
        finally:
            self.busy = False
            if not self.dialog.is_deleted:
                self.body.props(remove='inert')
                self.actions.props(remove='inert')

    async def delete(self, goal):
        ticket = self.ticket
        if not await confirm_discard('이 목표를 삭제할까요?', confirm_text='목표 삭제', cancel_text='취소'):
            return
        if self.current(ticket):
            try:
                await run.io_bound(self.repo.delete_goal, goal.id, goal.revision)
                if self.current(ticket):
                    self.changed = True
                    await self.load()
            except DatabaseError as error:
                if self.current(ticket):
                    self.error.text = str(error)
