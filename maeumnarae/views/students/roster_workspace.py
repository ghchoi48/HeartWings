"""학생·교사 명부 작업의 파일 선택, 검토, 완료 화면."""

from contextlib import ExitStack

from nicegui import ui
from maeumnarae.views.shared.settings_card import action_card


class RosterWorkspace:
    def __init__(self, title, steps, *, card_description, icon='group_add', on_finished=None):
        self.steps = steps
        self.skip_buttons = []
        self.on_finished = on_finished
        self.start = self.close = self.dialog = None
        with ExitStack() as stack:
            if on_finished is None:
                self.start = action_card(title, icon, card_description, self.open).props('aria-haspopup=dialog')
                self.dialog = stack.enter_context(ui.dialog().props('persistent'))
                container = ui.card().classes('w-full !max-w-6xl max-h-[90vh] overflow-auto p-6 gap-4')
            else:
                container = ui.column().classes('w-full min-w-0 gap-4')
            with container:
                with ui.row().classes('w-full items-center justify-between'):
                    ui.label(title).classes('text-xl font-bold text-slate-800')
                    if self.dialog is not None:
                        self.close = ui.button(icon='close', on_click=self.dialog.close).props('flat round aria-label="작업 창 닫기"')
                self.labels = []
                with ui.row().classes('w-full items-center gap-2'):
                    for index, label in enumerate(steps, 1):
                        if index > 1:
                            ui.icon('chevron_right', size='18px').classes('text-slate-400')
                        self.labels.append(ui.label(f'{index}  {label}').classes('rounded-full px-3 py-2 text-sm font-medium'))
                self.files = ui.column().classes('w-full gap-4')
                self.review = ui.column().classes('w-full min-w-0 gap-3')
                with ui.column().classes('w-full items-center py-6 gap-4') as self.completion:
                    ui.icon('check_circle', size='40px').classes('text-primary')
                    self.result = ui.label().classes('text-lg font-semibold').props('role=status')
                    self.done = ui.button('완료', on_click=self.advance)
        self.show(1)

    def open(self):
        if self.stage == len(self.steps):
            self.show(1)
        self.dialog.open()

    def advance(self):
        if self.stage == len(self.steps):
            if self.on_finished is not None:
                return self.on_finished()
            self.dialog.close()
        elif self.completion.visible:
            self.show(self.stage + 1)

    def show(self, stage):
        self.stage = stage
        for index, label in enumerate(self.labels, 1):
            active = index == stage
            label.classes(remove='bg-primary text-white bg-slate-100 text-slate-500',
                          add='bg-primary text-white' if active else 'bg-slate-100 text-slate-500')
        phase = (stage - 1) % 3
        for index, section in enumerate((self.files, self.review, self.completion)):
            section.set_visibility(index == phase)
        if self.close is not None:
            self.close.set_visibility(phase == 0)
        if phase == 2:
            self.done.set_text('완료' if stage == len(self.steps) else self.steps[stage] + '으로')

    def finish(self, message):
        self.result.text = message
        self.show(self.stage + 1)

    def add_skip_buttons(self, student_label, teacher_label, on_skip):
        with self.files.parent_slot, ui.row().classes('w-full justify-end'):
            for kind, label, stages in [('students', student_label, (1, 2)), ('teachers', teacher_label, (4, 5))]:
                button = ui.button(label, on_click=lambda kind=kind: on_skip(kind)).props('flat')
                button.bind_visibility_from(self, 'stage', backward=lambda stage, stages=stages: stage in stages)
                self.skip_buttons.append(button)

    def apply_busy(self, busy):
        for button in (self.start, self.close, self.done, *self.skip_buttons):
            if button is not None:
                button.set_enabled(not busy)
