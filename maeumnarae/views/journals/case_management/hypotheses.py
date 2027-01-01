"""가설마다 검토 기록과 원본 위치를 함께 보존하는 공통 반복 입력기."""

from nicegui import ui

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.core.report_forms import EVIDENCE_ROLES, MAX_TEXT, Hypothesis


class HypothesisRow:
    def __init__(self, owner, item):
        self.owner = owner
        self.links = {}
        with ui.column().classes('w-full gap-3 py-3 border-t') as self.region:
            with ui.row().classes('w-full items-center'):
                self.heading = ui.label().classes('font-semibold')
                ui.space()
                ui.button('가설 삭제', icon='delete_outline', color=None,
                          on_click=lambda: owner.remove(self)).props('flat dense')
            self.inputs = {}
            for key, label in [('content', '가설 내용'), ('supporting', '뒷받침하는 기록'),
                               ('conflicting', '일치하지 않는 기록'), ('questions', '추가 확인이 필요한 사항')]:
                self.inputs[key] = ui.textarea(label, value=getattr(item, key)).props(
                    f'outlined dense autogrow maxlength={MAX_TEXT}').classes('w-full')
            with ui.row().classes('w-full gap-2'):
                for key, label in [('reviewed_on', '검토일'), ('revised_on', '수정일')]:
                    self.inputs[key] = DateInput(label, value=getattr(item, key), placeholder='YYYY.MM.DD').props(
                        'clearable stack-label outlined dense').classes('flex-1 min-w-40')
            for control in self.inputs.values():
                control.on_value_change(owner.notify)
            self.sources = ui.column().classes('w-full gap-2')
            for link in item.links:
                self.attach(link, initial=True)

    def attach(self, link, *, initial=False):
        if link in self.links:
            return False
        with self.sources, ui.column().classes('w-full gap-1') as group:
            ui.label(EVIDENCE_ROLES[link.role]).classes('text-sm font-semibold')
            with ui.row().classes('w-full items-center gap-2'):
                ui.button(link.title, icon='source', on_click=lambda: self.owner.open_source(self, link)).props(
                    'flat dense align=left').classes('flex-1 text-left break-all').tooltip('원본 확인')
                status = ui.label('원본 확인 전' if initial else '연결 당시와 동일').classes('text-sm')
                ui.button(icon='link_off', color=None, on_click=lambda: self.detach(link)).props(
                    'flat dense aria-label="근거 연결 해제"').tooltip('가설에서 연결 해제')
        self.links[link] = group, status
        if not initial:
            self.owner.notify()
        return True

    def detach(self, link):
        group, _ = self.links.pop(link)
        group.delete()
        self.owner.notify()

    @property
    def value(self):
        return Hypothesis(links=tuple(self.links), **{k: c.value or '' for k, c in self.inputs.items()})


class Hypotheses:
    def __init__(self, field, value):
        self.field = field
        self.rows = []
        self.changed = self.open_source = None
        self.container = ui.column().classes('w-full gap-3')
        for item in value or ():
            self.add(item)
        ui.button('가설 추가', icon='add', on_click=lambda: self.add()).props('outline dense')

    def add(self, item=None):
        with self.container:
            row = HypothesisRow(self, item or Hypothesis(links=()))
        self.rows.append(row)
        self.number_rows()
        self.notify()
        return row

    def remove(self, row):
        self.rows.remove(row)
        row.region.delete()
        self.number_rows()
        self.notify()

    def number_rows(self):
        for index, row in enumerate(self.rows, 1):
            row.heading.text = f'{self.field.label} {index}'

    def notify(self):
        if self.changed:
            self.changed()

    def on_value_change(self, changed):
        self.changed = changed

    @property
    def value(self):
        return tuple(row.value for row in self.rows)
