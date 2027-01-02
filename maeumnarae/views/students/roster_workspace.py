"""학생·교사 명부 작업의 파일 선택, 검토, 완료 화면."""

from contextlib import ExitStack

from nicegui import ui
from maeumnarae.views.shared.settings_card import action_card


class RosterWorkspace:
    steps = ('학생 파일 선택', '학생 등록 대상 확인', '학생 등록 완료',
             '교사 파일 선택', '교사 등록 대상 확인', '교사 등록 완료')

    def __init__(self, title, *, reset_file, card_description, icon='group_add', on_finished=None, on_cancel=None,
                 skip_labels=('학생 등록 건너뛰기', '교사 등록 건너뛰기')):
        self.reset_file = reset_file
        self.on_cancel = on_cancel
        self.busy = False
        self.cancel_buttons = []
        self.skipped = set()
        self.skip_labels = skip_labels
        self.skip_buttons = []
        self.on_finished = on_finished
        self.start = self.dialog = self.pick = None
        with ExitStack() as stack:
            if on_finished is None:
                self.start = action_card(title, icon, card_description, self.open).props('aria-haspopup=dialog')
                self.dialog = stack.enter_context(ui.dialog().props('persistent'))
                container = ui.card().classes('roster-shell')
            else:
                container = ui.element('div').classes('roster-shell roster-inline')
            with container:
                with ui.element('section').classes('roster-panel').props(f'aria-label="{title}"'):
                    self.labels = []
                    with ui.element('nav').props(f'aria-label="{title} 진행 단계"'), ui.element('ol').classes('roster-steps'):
                        for index, name in enumerate(self.steps, 1):
                            with ui.element('li').classes('roster-step') as step:
                                ui.label(str(index)).classes('step-number').props('aria-hidden=true')
                                ui.label(name)
                            self.labels.append(step)
                    with ui.element('div').classes('roster-files') as self.files:
                        with ui.element('div').classes('roster-split'):
                            self.instructions = ui.element('div').classes('roster-instructions')
                            self.file_picker = ui.element('div').classes('roster-picker')
                        self.file_actions = ui.element('div').classes('roster-actions')
                    self.review = ui.element('div').classes('roster-review')
                    with ui.element('div').classes('roster-completion') as self.completion:
                        with ui.element('div').classes('roster-success').props('role=status'):
                            ui.icon('check_circle_outline', size='20px')
                            self.result = ui.label()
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
        if stage == 1:
            self.skipped.clear()
        for index, step in enumerate(self.labels, 1):
            group = 'students' if index <= 3 else 'teachers'
            skipped = group in self.skipped and index < stage
            state = 'step-skipped' if skipped else 'step-complete' if index < stage else ''
            step.classes(remove='step-complete step-skipped', add=state)
            step.props(f'aria-current={"step" if index == stage else "false"}')
            step.props(f'aria-label="{index}단계 {self.steps[index - 1]}{" 건너뜀" if skipped else ""}"')
        phase = (stage - 1) % 3
        for index, section in enumerate((self.files, self.review, self.completion)):
            section.set_visibility(phase == index)
        if phase == 2:
            self.done.set_text('완료' if stage == len(self.steps) else '교사 파일 선택으로')

    def cancel_button(self):
        button = ui.button('취소', on_click=self.cancel).props('outline').classes('roster-cancel')
        self.cancel_buttons.append(button)

    def cancel(self):
        if self.busy or self.completion.visible:
            return
        self.reset_file()
        if self.stage != 1:
            self.show(1)
            return
        # 첫 단계에서는 취소로 작업 창을 벗어날 수 있게 한다.
        if self.dialog is not None:
            self.dialog.close()
        elif self.on_cancel is not None:
            return self.on_cancel()

    def finish(self, message):
        self.result.text = message
        self.show(self.stage + 1)

    def file_button(self, upload, on_skip):
        # 파일 선택은 브라우저의 사용자 클릭 안에서 바로 실행한다.
        with self.file_actions:
            self.skip_button(on_skip)
            self.cancel_button()
            self.pick = ui.button().classes('roster-pick').bind_text_from(
                self, 'stage', lambda stage: '학생 명단 선택' if stage <= 3 else '교사 명단 선택')
            self.pick.on('click', js_handler=f'() => getElement({upload.id}).$refs.qRef.pickFiles()')

    def skip_button(self, on_skip):
        def skip():
            on_skip('students' if self.stage <= 3 else 'teachers')

        button = ui.button(on_click=skip).props('flat').classes('roster-skip')
        button.bind_text_from(self, 'stage', lambda stage: self.skip_labels[0 if stage <= 3 else 1])
        self.skip_buttons.append(button)

    def apply_busy(self, value):
        self.busy = value
        for control in (self.start, self.done, self.pick, *self.skip_buttons, *self.cancel_buttons):
            if control is not None:
                control.set_enabled(not value)
