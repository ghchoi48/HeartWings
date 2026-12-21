"""개인상담 일지에서 선택한 목표와 저장된 회기별 평가를 편집한다."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository, JournalReviews, ReviewEdit
from maeumnarae.services.case_management.goals import STATUSES
from maeumnarae.views.journals.case_management.goal_fields import ReviewFields, field


class JournalGoals:
    def __init__(self, database, case, entry):
        self.repo = CaseDataRepository(database, case)
        self.case, self.entry = case, entry
        self.rows = []
        self.loaded = self.loading = self.saving = False
        self.ticket = 0
        self.panel = ui.expansion('상담 목표 (선택)', icon='flag', on_value_change=self.expand).classes('w-full')
        with self.panel:
            self.body = ui.column().classes('w-full min-w-0 p-3 gap-3')

    def active(self):
        db = self.repo.database
        return not self.panel.is_deleted and not db.is_locked and db.session_generation == self.repo.generation

    async def expand(self):
        if self.panel.value and not self.loaded and not self.loading and not self.saving:
            await self.reload()

    async def reload(self):
        if not self.active():
            return
        self.ticket += 1
        ticket = self.ticket
        self.loaded = False
        self.loading = True
        self.body.clear()
        self.rows.clear()
        with self.body:
            message = ui.label('목표를 불러오는 중…')
        try:
            goals, reviews = await run.io_bound(self.repo.journal_goals, self.entry)
        except (DatabaseError, ValueError):
            if self.active() and ticket == self.ticket:
                message.text = '목표를 불러오지 못했습니다. 접었다가 다시 펼쳐 주세요.'
            return
        finally:
            if ticket == self.ticket:
                self.loading = False
        if not self.active() or ticket != self.ticket:
            return
        self.loaded = True
        self.goals = {g.id: g for g in goals}
        if not goals:
            message.text = '상단의 상담 목표에서 이 사례의 목표를 먼저 추가하세요.'
            return
        message.text = '다룬 목표를 추가하세요. 같은 목표도 평가 주체별로 따로 기록할 수 있습니다.'
        with self.body:
            with ui.row().classes('w-full items-center'):
                self.choice = field(ui.select(self.options(), label='이번 회기에서 다룬 목표')).classes('flex-1')
                ui.button('기록 추가', icon='add', on_click=self.add_selected).props('outline').bind_enabled_from(
                    self.choice, 'value', lambda v: v is not None)
            self.container = ui.column().classes('w-full gap-4')
            for review in reviews:
                self.add(self.goals[review.goal_id], review)

    def options(self):
        return {g.id: f'[{STATUSES[g.status]}] {g.goal}' for g in self.goals.values()}

    async def refresh_choices(self):
        if not self.changed():
            await self.reload()
            return
        # 작성 중인 평가의 기준과 입력은 유지하고 새로 선택할 수 있는 목표만 갱신한다.
        try:
            goals = await run.io_bound(self.repo.goals)
        except (DatabaseError, ValueError):
            if self.active():
                ui.notify('상담 목표 목록을 갱신하지 못했습니다.', type='warning')
            return
        if self.active():
            self.goals = {g.id: g for g in goals}
            self.choice.set_options(self.options(), value=None)
            if any(not row.original and self.goals.get(row.goal.id) != row.goal for row in self.rows):
                ui.notify('작성 중인 목표가 바뀌었습니다. 변경된 목표의 기록을 다시 추가하세요.', type='warning')

    def add_selected(self):
        if self.active() and not self.saving and self.choice.value in self.goals:
            self.add(self.goals[self.choice.value])
            self.choice.value = None

    def add(self, goal, original=None):
        with self.container, ui.column().classes('w-full gap-3') as section:
            ui.separator()
            row = ReviewFields(goal, original, journal=True)
            self.rows.append(row)
            if not original:
                def remove():
                    if not self.saving and row in self.rows:
                        self.rows.remove(row)
                        section.delete()
                ui.button('추가 취소', icon='remove_circle_outline', on_click=remove).props('flat dense')

    def changed(self):
        return [row for row in self.rows if not row.original or row.initial != row.values()]

    def batch(self, day):
        edits = tuple(ReviewEdit(row.read(day), row.goal.revision, row.original) for row in self.changed())
        if edits:
            return JournalReviews(self.case, self.repo.generation, self.entry.created_at if self.entry else None, edits)

    def freeze(self, saving):
        self.saving = saving
        self.body.props('inert' if saving else '', remove='' if saving else 'inert')

    async def saved(self, entry):
        self.entry = entry
        if self.loaded or self.loading or self.panel.value:
            await self.reload()
