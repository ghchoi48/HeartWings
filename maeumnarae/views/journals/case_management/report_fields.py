"""보고서 항목 컴포넌트. 화면 전환 전 changes()를 검증해 반영한 뒤에만 편집기를 닫는다."""

from copy import copy

from nicegui import ui

from maeumnarae.core.report_forms import FormData, FormField
from maeumnarae.core.rich_text import clean_html
from maeumnarae.services.case_management.closing import CLOSING_FORMS
from maeumnarae.services.case_management.closing_render import graph
from maeumnarae.services.case_management.report_editor import ReportEditor
from maeumnarae.views.journals.case_management.hypotheses import Hypotheses
from maeumnarae.views.shared.rich_text_editor import rich_text_editor


def report_rich_text(value: str):
    editor = rich_text_editor(value=clean_html(value)).classes('w-full').props('min-height=140px')
    editor.props['toolbar'] = [['bold', 'italic', 'underline', 'strike'], ['unordered', 'ordered'],
                               ['indent', 'outdent'], ['link'], ['left', 'center', 'right'], ['undo', 'redo']]
    # 정제 전 웹뷰가 클립보드의 외부 리소스를 읽지 않게 한다.
    editor.on('paste.capture', js_handler="""event => {
        event.preventDefault();
        const text = event.clipboardData?.getData('text/plain');
        if (text) document.execCommand('insertText', false, text);
    }""")
    editor.on('drop.capture', js_handler='event => event.preventDefault()')
    return editor


def report_preview(editor: ReportEditor, *, show_empty=False):
    return ui.html(editor.preview(show_empty=show_empty)).classes('w-full overflow-auto break-words')


class RepeatedRows:
    """행 추가·삭제 때 다른 행의 입력 컴포넌트와 포커스를 재생성하지 않는다."""

    def __init__(self, field: FormField, value, *, closing=False):
        self.field = field
        self.closing = closing
        self.rows = {}
        self.changed = None
        self.container = ui.column().classes('w-full gap-2')
        for item in value or ():
            self.add(item)
        names = {'plans': '목표 추가', 'outcomes': '평가 추가', 'custom': '비교 항목 추가'} if closing else {}
        ui.button(names.get(field.id, '행 추가' if field.columns else '항목 추가'), icon='add',
                  on_click=lambda: self.add()).props('flat dense')

    def add(self, item=None):
        with self.container, ui.row().classes('w-full items-start gap-2') as row:
            if self.closing:
                row.classes('closing-row closing-' + self.field.id)
                cells = self.rows[row] = {}
                for col in self.field.columns:
                    with ui.column().classes('w-full min-w-0 gap-1 cell-' + col.id):
                        cells[col.id] = ui.textarea(col.label, value=(item or {}).get(col.id, '')).props(
                            'autogrow outlined dense').classes('w-full')
                        if col.id == 'points':
                            ui.label('한 줄에 날짜 또는 회기 = 점수 형식으로 입력하세요. 예) 1회기 = 0').classes('text-sm')
                            plot = ui.html(graph(cells[col.id].value)).classes('w-full')
                            cells[col.id].on_value_change(lambda e: plot.set_content(graph(e.value or '')))
            elif self.field.columns:
                self.rows[row] = {
                    col.id: ui.textarea(col.label, value=(item or {}).get(col.id, '')).props(
                        'autogrow outlined dense').classes('flex-1 min-w-32')
                    for col in self.field.columns
                }
            else:
                self.rows[row] = ui.textarea(value=item or '').props('autogrow outlined dense').classes('flex-1')
            ui.button(icon='delete_outline', on_click=lambda: self.remove(row)).props('flat dense').tooltip('삭제')

        if self.changed:
            self._watch(self.rows[row])
            self.changed()

    def _watch(self, item):
        for control in (item.values() if self.field.columns else [item]):
            control.on_value_change(self.changed)

    def on_value_change(self, changed):
        self.changed = changed
        for item in self.rows.values():
            self._watch(item)

    def remove(self, row):
        del self.rows[row]
        row.delete()
        if self.changed:
            self.changed()

    @property
    def value(self):
        if self.field.columns:
            return [{key: cell.value or '' for key, cell in cells.items()} for cells in self.rows.values()]
        return [cell.value or '' for cell in self.rows.values()]


def _control(field, value, *, closing=False):
    if field.type == 'linked':
        return ui.label(value or '미입력').classes('whitespace-pre-wrap break-words')
    if field.type == 'hypotheses':
        return Hypotheses(field, value)
    if field.type in ('list', 'table'):
        return RepeatedRows(field, value, closing=closing)
    if field.type == 'rich_text':
        return report_rich_text(value or '')
    if field.type == 'checkbox':
        return ui.checkbox(value=value).props('toggle-indeterminate')
    if field.type == 'multiple':
        control = ui.select(field.options, value=list(value or ()), multiple=True, clearable=True)
    elif field.type == 'single':
        control = ui.select(field.options, value=value, clearable=not field.required)
    elif field.type in ('number', 'scale'):
        # QInput의 범위 밖 자동 보정을 피하고 원래 입력을 모델에서 검증한다.
        control = ui.number(value=value, step=1 if field.type == 'scale' else None)
        if field.type == 'scale':
            control.label = f'{field.minimum}~{field.maximum}'
    elif field.type == 'multiline':
        control = ui.textarea(value=value or '').props('autogrow rows=6').classes('report-multiline')
    elif field.type == 'date':
        control = ui.date_input(value=value or '', placeholder='YYYY-MM-DD').props('clearable')
    else:
        control = ui.input(value=value or '')
    return control.props('outlined dense').classes('w-full')


class ReportFields:
    def __init__(self, data: FormData):
        self.form = data.definition
        self.controls = {}
        self.groups = {}
        self.hidden_ids = set()
        self.sections = {}
        self.actions = {}
        self.sources = {}
        closing = self.form in CLOSING_FORMS
        for section, fields in self.form.ordered():
            with ui.column().classes('w-full gap-5 report-section') as block:
                self.sections[block] = fields
                ui.label(section.title).classes('text-lg font-semibold')
                if closing:
                    block.classes('closing-section closing-' + section.id)
                    if section.id in ('basic', 'summary', 'intake', 'formulation', 'goals', 'assessment', 'support_plan'):
                        self.actions[section.id] = ui.column().classes('closing-actions w-full gap-2')
                for field in fields:
                    with ui.column().classes('w-full gap-1') as group:
                        self.groups[field.id] = group
                        ui.label(field.label + (' (필수)' if field.required else '')).classes('font-medium')
                        if not field.printable:
                            ui.label('출력 제외').classes('text-sm font-medium')
                        if field.hint:
                            ui.label(field.hint).classes('text-sm')
                        if closing:
                            group.classes('field-' + field.id)
                        control = _control(field, data.values.get(field.id), closing=closing)
                        if field.type != 'linked':
                            self.controls[field.id] = control
                        if field.type in ('single', 'multiple', 'checkbox'):
                            self.sources[field.id] = control
                            control.on_value_change(self.refresh_visibility)
        if len(self.groups) == 1 and isinstance(next(iter(self.controls.values()), None), ui.textarea):
            next(iter(self.groups.values())).classes('report-single-body')
        self.refresh_visibility()
        self.initial = self._values()

    def refresh_visibility(self):
        visible = self.form.visible_ids({key: control.value for key, control in self.sources.items()})
        for key, group in self.groups.items():
            group.set_visibility(key in visible and key not in self.hidden_ids)
        for block, fields in self.sections.items():
            block.set_visibility(any(self.groups[f.id].visible for f in fields))

    def _values(self):
        values = {}
        for field in self.form.fields():
            if field.id not in self.controls:
                continue
            value = self.controls[field.id].value
            if field.type == 'date':
                value = value or ''
            if field.type == 'multiple':
                value = list(value or [])
            if field.type == 'scale' and isinstance(value, float) and value.is_integer():
                value = int(value)
            values[field.id] = value
        return values

    def changes(self):
        # 표시용 빈 문자열·목록을 원래의 미입력 값에 덮어쓰지 않는다.
        return {key: value for key, value in self._values().items() if value != self.initial[key]}

    def apply(self, editor: ReportEditor):
        editor.update(self.changes())
        self.initial = self._values()


class ReportContent:
    """작성 화면이 재사용할 본문 영역. 전환 실패 시 기존 입력기를 그대로 둔다."""

    def __init__(self, editor: ReportEditor):
        self.editor = editor
        self.message = ui.label().classes('text-sm empty:hidden').props('role=status')
        self.region = ui.column().classes('w-full')
        self.show()

    def show(self):
        self.message.text = self.editor.notice
        self.region.clear()
        with self.region:
            if self.editor.mode == 'legacy_html':
                self.content = report_rich_text(self.editor.html).classes('report-free')
                self.captured_html = self.content.value
            elif self.editor.mode == 'structured' and isinstance(self.editor.data, FormData):
                self.content = ReportFields(self.editor.data)
            else:
                self.content = report_preview(self.editor)

    def pending(self):
        if isinstance(self.content, ReportFields):
            return bool(self.content.changes())
        return self.editor.mode == 'legacy_html' and self.content.value != self.captured_html

    def snapshot(self, source):
        """편집기와 변경 감지 기준을 그대로 두고 입력된 값의 사본만 만든다."""
        editor = copy(self.editor)
        editor.switch(source)
        if self.editor.mode == source:
            if source == 'legacy_html':
                editor.set_html(self.content.value or '')
            elif isinstance(self.content, ReportFields):
                editor.update(self.content.changes())
        return editor.for_save()

    def capture(self):
        try:
            if self.editor.mode == 'legacy_html':
                self.editor.set_html(self.content.value or '')
                self.captured_html = self.content.value
            elif isinstance(self.content, ReportFields):
                self.content.apply(self.editor)
        except ValueError:
            self.message.text = '입력 형식과 길이, 허용 범위를 확인해 주세요. 작성한 내용은 유지됩니다.'
            return False
        self.message.text = self.editor.notice
        return True

    def switch(self, mode):
        if not self.capture():
            return False
        try:
            self.editor.switch(mode)
        except ValueError:
            self.message.text = self.editor.notice or '사용할 수 있는 보고서 서식이 없습니다.'
            return False
        self.show()
        return True
