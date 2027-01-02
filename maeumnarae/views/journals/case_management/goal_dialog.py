"""사례별 목표와 평가 기록. 수치 그래프는 앱에 포함된 ECharts로 그린다."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.services.case_management.formulation import goal_candidate
from maeumnarae.services.case_management.goals import STATUSES, brief, card_value
from maeumnarae.views.journals.case_management.goal_fields import GoalFields, ReviewFields, field
from maeumnarae.views.journals.case_management.goal_progress import GoalDetail
from maeumnarae.views.journals.case_management.goal_templates import GoalTemplates
from maeumnarae.views.shared.confirm_dialog import confirm_discard, dialog_host


class GoalDialog:
    def __init__(self, database, case, active):
        self.repo = CaseDataRepository(database, case)
        self.case = case
        self.active = active
        self.ticket = 0
        self.archive_open = False
        self.add_only = False
        self.busy = self.changed = False
        self.templates = None
        self.dialog = ui.dialog().props('persistent')
        with self.dialog, ui.card().style('width: 840px; max-width: 96vw; max-height: 92vh').classes(
                'gap-3 p-4 sm:p-6 flex-nowrap'):
            with ui.row().classes('w-full items-center shrink-0'):
                ui.label('상담 목표').classes('text-xl font-bold')
                ui.label(case.title).classes('text-sm flex-1 min-w-0 truncate')
                self.close = ui.button('닫기', on_click=lambda: self.dialog.submit(self.changed)).props('flat')
            self.toolbar = ui.row().classes('w-full items-center justify-between shrink-0')
            self.body = ui.column().classes('w-full min-w-0 min-h-0 overflow-auto flex-nowrap gap-3 p-1')
            self.body.on('scroll', js_handler="""e => {
                if (e.target.querySelector('.goal-list')) e.target.dataset.goalScroll = e.target.scrollTop;
            }""")
            self.error = ui.label().classes('text-sm text-negative empty:hidden').props('role=alert')
            self.actions = ui.row().classes('w-full items-center justify-end shrink-0 empty:hidden')

    def current(self, ticket):
        return self.active() and not self.dialog.is_deleted and self.ticket == ticket

    def clear(self):
        self.ticket += 1
        self.detail = self.editor = None
        self.forms = []
        self.origin = self.change_action = self.reason = None
        self.cards = {}
        self.toolbar.clear()
        self.toolbar.set_visibility(False)
        self.body.clear()
        self.error.text = ''
        self.actions.clear()
        self.close.enable()
        return self.ticket

    async def load(self, selected=None):
        ticket = self.clear()
        try:
            cards = await run.io_bound(self.repo.goal_cards)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                self.error.text = '목표를 불러오지 못했습니다. 닫고 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        with self.toolbar:
            active = sum(c.goal.status == 'active' for c in cards)
            achieved = sum(c.goal.status == 'achieved' for c in cards)
            ui.label(f'진행 중 {active}개 · 달성 {achieved}개').classes('font-semibold')
            ui.button('목표 추가', icon='add', on_click=lambda: self.edit()).props('unelevated')
        self.toolbar.set_visibility(True)
        with self.body:
            self.content = ui.column().classes('goal-list w-full min-w-0 gap-3 shrink-0')
        groups = [('진행 중인 목표', ('active',)), ('계획 중인 목표', ('planned',)),
                  ('보류 및 수정 목표', ('paused', 'revised')), ('달성 및 종료된 목표', ('achieved', 'ended'))]
        with self.content:
            if not cards:
                ui.label('내담자와 합의한 첫 목표를 추가하세요.')
            for title, statuses in groups:
                items = [c for c in cards if c.goal.status in statuses]
                if not items:
                    continue
                title = f'{title} ({len(items)})'
                if 'ended' in statuses:
                    opened = self.archive_open or any(c.goal.id == selected for c in items)
                    self.archive_open = opened
                    archive = ui.expansion(title, value=opened, on_value_change=self.archive_changed).classes(
                        'w-full shrink-0 font-semibold')
                    with archive:
                        group = ui.column().classes('w-full gap-3')
                else:
                    ui.label(title).classes('font-semibold')
                    group = ui.column().classes('w-full gap-3 shrink-0')
                with group:
                    for card in items:
                        self.render_card(card)
        self.locate(selected)

    def archive_changed(self, event):
        self.archive_open = event.value

    def locate(self, goal_id):
        # 새 목록의 배치가 끝난 뒤 화면 밖으로 벗어난 카드만 이동한다.
        card = self.cards.get(goal_id)
        if card is not None:
            card.classes('selected-goal app-primary-border').props('tabindex="-1"')
        ui.run_javascript(f"""requestAnimationFrame(() => {{
            const pane = document.getElementById('c{self.body.id}');
            if (!pane?.querySelector('.goal-list')) return;
            pane.scrollTop = Number(pane.dataset.goalScroll || 0);
            const selected = pane.querySelector('.selected-goal');
            selected?.focus({{preventScroll:true}});
            selected?.scrollIntoView({{block:'nearest'}});
        }})""")

    def render_card(self, card):
        goal = card.goal
        with ui.card().props('flat bordered').classes('w-full min-w-0 gap-2 p-3 font-normal') as panel:
            self.cards[goal.id] = panel
            with ui.row().classes('w-full items-start gap-2 flex-nowrap'):
                ui.badge(STATUSES[goal.status]).props('outline').classes('shrink-0 mt-1')
                ui.label(goal.goal).classes('flex-1 min-w-0 font-semibold break-all line-clamp-2')
                with ui.button(icon='more_horiz').props('flat round dense aria-label="기타 메뉴"'):
                    with ui.menu().props('auto-close'):
                        if card.has_reviews or card.linked:
                            why = '평가 기록이 있어' if card.has_reviews else '다른 목표와 연결되어 있어'
                            ui.label(why + ' 삭제할 수 없습니다.').classes('text-sm p-3')
                            ui.menu_item('목표 종료', on_click=lambda: self.change_status(goal, 'ended')).set_enabled(
                                goal.status != 'ended')
                        else:
                            ui.menu_item('목표 삭제', on_click=lambda: self.delete(goal)).classes('text-negative')
            if goal.desired_change:
                ui.label('원하는 변화 · ' + brief(goal.desired_change)).classes('text-sm break-all')
            with ui.column().classes('w-full gap-1 text-sm break-all'):
                for line in card.lines:
                    ui.label(line)
            with ui.row().classes('w-full gap-x-5 gap-y-1 text-sm break-all'):
                ui.label('목표 수준 · ' + (card_value(goal, goal.target) if goal.target else '미설정'))
                if goal.review_on:
                    ui.label(f'검토 예정일 · {goal.review_on}')
            with ui.row().classes('w-full gap-2 items-center'):
                ui.button('평가 기록', icon='add', on_click=lambda: self.review(goal)).props('outline dense')
                ui.button('상세 보기', on_click=lambda: self.select(goal.id)).props('flat dense')
                ui.button('목표 수정', on_click=lambda: self.edit(goal)).props('flat dense')
                with ui.button('상태 변경').props('flat dense icon-right=expand_more'):
                    with ui.menu():
                        reason = ui.input('변경 사유 (선택)').props('outlined dense maxlength=500').classes('m-2')
                        for key, label in STATUSES.items():
                            ui.menu_item(label, on_click=lambda k=key: self.change_status(goal, k, reason.value)).set_enabled(
                                key != goal.status)

    async def change_status(self, goal, status, reason=''):
        if self.busy or not self.active() or goal.status == status:
            return
        ticket = self.ticket
        self.busy = True
        self.body.props('inert')
        self.toolbar.props('inert')
        self.close.disable()
        try:
            value = goal.model_copy(update={'status': status})
            await run.io_bound(self.repo.save_goal, value, goal.id, revision=goal.revision, reason=reason)
            if self.current(ticket):
                self.changed = True
                await self.load(goal.id)
        except (DatabaseError, ValueError) as error:
            if self.current(ticket):
                self.error.text = str(error) if isinstance(error, DatabaseError) else '목표 상태를 확인하세요.'
        finally:
            self.busy = False
            if not self.dialog.is_deleted:
                self.body.props(remove='inert')
                self.toolbar.props(remove='inert')
                self.close.enable()

    async def select(self, goal_id):
        ticket = self.clear()
        with self.actions:
            ui.button('목표 목록', icon='arrow_back', on_click=lambda: self.load(goal_id)).props('flat')
        try:
            history, sessions = await run.io_bound(self.repo.goal_detail, goal_id)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                self.error.text = '평가 기록을 읽지 못했습니다. 목표를 다시 확인하세요.'
            return
        if not self.current(ticket):
            return
        goal = history.goal
        with self.body:
            with ui.row().classes('w-full items-center gap-2'):
                ui.badge(STATUSES[goal.status]).props('outline')
                ui.label(goal.goal).classes('flex-1 min-w-0 font-bold text-lg break-all')
                ui.button('목표 수정', icon='edit', on_click=lambda: self.edit(goal)).props('flat dense')
            self.detail = GoalDetail(self, history, sessions)

    def form(self, title, selected):
        ticket = self.clear()
        self.close.disable()
        with self.body:
            ui.label(title).classes('font-bold text-lg')
        with self.actions:
            ui.button('취소', on_click=lambda: self.cancel(selected)).props('flat')
            ui.button('저장', icon='save', on_click=self.save)
        return ticket

    async def cancel(self, selected):
        if self.busy or not self.active():
            return
        ticket = self.ticket
        self.busy = True
        try:
            dirty = any(form.input_state() != form.initial for form in self.forms)
            if isinstance(self.editor, ReviewFields):
                dirty = self.editor.values() != self.editor.initial
            if (dirty or (self.reason and self.reason.value)) and not await confirm_discard():
                return
            if self.current(ticket):
                if self.add_only:
                    self.dialog.submit(False)
                else:
                    await self.load(selected)
        finally:
            self.busy = False

    async def edit(self, goal=None):
        ticket = self.form('목표 수정' if goal else '목표 추가', goal.id if goal else None)
        candidate = None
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
                reference = candidate[1] if candidate else None
                with ui.row().classes('w-full gap-2 shrink-0'):
                    ui.button('서식 불러오기', icon='library_books',
                              on_click=lambda: self.open_templates(False)).props('outline dense')
                    ui.button('내 서식으로 저장', icon='bookmark_add',
                              on_click=lambda: self.open_templates(True)).props('flat dense')
                if goal is None:
                    self.editor = GoalFields(None, reference)
                    self.forms.append(self.editor)
                else:
                    self.edit_options(goal, reference)

    async def open_templates(self, create):
        if self.busy or self.templates or not self.active() or not isinstance(self.editor, GoalFields):
            return
        with dialog_host(self.body):
            self.templates = GoalTemplates(self)
            try:
                await self.templates.open(create)
            finally:
                self.templates = None

    def edit_options(self, goal, reference):
        self.origin = goal
        self.change_action = field(ui.select({
            'edit': '기존 목표 내용 수정', 'successor': '기존 목표 종료 후 새 목표로 연결',
            'subgoal': '기존 목표에 세부 목표 추가',
        }, label='수정 방법', value='edit'))
        hint = ui.label().classes('text-sm break-all whitespace-pre-wrap app-primary-soft p-2 w-full')
        self.reason = field(ui.textarea('변경 사유 (선택)')).props('rows=2 maxlength=500')
        with ui.column().classes('w-full gap-3 shrink-0') as current:
            self.editor = original = GoalFields(goal, reference)
            self.forms.append(original)
        extra = ui.column().classes('w-full gap-3 shrink-0')
        new_goal = None

        def switch():
            nonlocal new_goal
            action = self.change_action.value
            editing = action == 'edit'
            current.set_visibility(editing)
            extra.set_visibility(not editing)
            hint.set_visibility(not editing)
            self.error.text = ''
            if not editing:
                text = '저장하면 이 목표를 종료합니다.' if action == 'successor' else '이 목표의 내용과 상태는 유지됩니다.'
                hint.text = f'기존 목표 · {brief(goal.goal)}\n{text} 아래에는 새 목표만 입력하세요.'
                if new_goal is None:
                    with extra:
                        new_goal = GoalFields(None, reference)
                        self.forms.append(new_goal)
            self.editor = original if editing else new_goal

        self.change_action.on_value_change(switch)
        switch()

    def review(self, goal, original=None):
        self.form('평가 수정' if original else '회기 외 평가 추가', goal.id)
        with self.body:
            self.editor = ReviewFields(goal, original)

    async def save(self):
        if self.busy or not self.editor or not self.active():
            return
        ticket = self.ticket
        self.busy = True
        try:
            editor = self.editor
            value = editor.read()
            self.body.props('inert')
            self.actions.props('inert')
            if isinstance(editor, GoalFields):
                goal = self.origin
                saved = await run.io_bound(self.repo.save_goal, value, goal.id if goal else None,
                                           revision=goal.revision if goal else 0,
                                           action=self.change_action.value if goal else 'edit',
                                           reason=self.reason.value if goal else '')
                selected = saved.id
            else:
                goal = editor.goal
                old = editor.original
                await run.io_bound(self.repo.save_review, value, old.id if old else None,
                                   revision=old.revision if old else 0, goal_revision=goal.revision)
                selected = goal.id
            if self.current(ticket):
                self.changed = True
                if self.add_only:
                    self.editor = None
                    self.dialog.submit(selected)
                else:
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
        if self.busy or not self.active():
            return
        ticket = self.ticket
        self.busy = True
        try:
            if not await confirm_discard('이 목표와 변경 이력을 삭제할까요?', confirm_text='목표 삭제', cancel_text='취소'):
                return
            if self.current(ticket):
                await run.io_bound(self.repo.delete_goal, goal.id, goal.revision)
                if self.current(ticket):
                    self.changed = True
                    await self.load()
        except DatabaseError as error:
            if self.current(ticket):
                self.error.text = str(error)
        finally:
            self.busy = False
