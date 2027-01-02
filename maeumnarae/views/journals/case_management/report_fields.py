"""보고서 항목 컴포넌트. 화면 전환 전 changes()를 검증해 반영한 뒤에만 편집기를 닫는다."""

from copy import copy

from nicegui import ui

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.core.report_forms import FormData, FormField
from maeumnarae.core.rich_text import clean_html
from maeumnarae.services.case_management.report_guides import Guide, guides_for
from maeumnarae.services.case_management.report_roles import COMPARISON, closing_actions, roles_for
from maeumnarae.views.journals.case_management.report_scores import ScoreEditor, confirm_row, row_button
from maeumnarae.services.case_management.report_editor import ReportEditor
from maeumnarae.views.journals.case_management.hypotheses import Hypotheses
from maeumnarae.views.journals.case_management.report_writing import expand_button
from maeumnarae.views.shared.rich_text_editor import rich_text_editor


def report_rich_text(value: str):
    editor = rich_text_editor(value=clean_html(value)).classes('w-full').props('min-height=140px')
    editor.props['toolbar'] = [['bold', 'italic', 'underline', 'strike'], ['unordered', 'ordered'],
                               ['indent', 'outdent'], ['link'], ['left', 'center', 'right'], ['undo', 'redo']]
    editor.on('vnodeMounted', js_handler='''({el}) => {
        if (!el.closest('.case-writer')) return;
        const toolbar = el.querySelector('.q-editor__toolbar');
        if (!toolbar) return;
        toolbar.setAttribute('role','toolbar');
        toolbar.setAttribute('aria-label','글 서식 · 좌우 화살표로 이동');
        // Quasar가 선택 영역에 맞춰 도구의 tabindex를 다시 설정한 뒤에도 진입점은 한 곳만 둔다.
        const sync = () => {
            const tools = [...toolbar.querySelectorAll('a.q-btn:not(.disabled)')];
            const active = tools.includes(document.activeElement) ? document.activeElement : tools[0];
            for (const tool of tools) {
                const index = tool === active ? 0 : -1;
                if (tool.tabIndex !== index) tool.tabIndex = index;
            }
        };
        el.tabObserver = new MutationObserver(sync);
        el.tabObserver.observe(toolbar, {subtree:true, childList:true, attributeFilter:['tabindex','class']});
        sync();
    }''')
    editor.on('vnodeBeforeUnmount', js_handler='({el}) => el.tabObserver?.disconnect()')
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
        self.changed = self.sessions = None
        self.container = ui.column().classes('w-full gap-2')
        for item in value or ():
            self.add(item)
        names = {'plans': '목표 추가', 'outcomes': '평가 추가', 'custom': '비교 항목 추가'} if closing else {}
        ui.button(names.get(closing, '행 추가' if field.columns else '항목 추가'), icon='add',
                  on_click=lambda: self.add(focus=True)).props('flat dense')

    def add(self, item=None, *, notify=True, focus=False):
        with self.container, ui.row().classes('repeat-row w-full items-start gap-2') as row:
            if self.closing:
                row.classes('closing-row closing-' + self.closing)
                cells = self.rows[row] = {}
                for col in self.field.columns:
                    with ui.column().classes('w-full min-w-0 gap-1 cell-' + col.id):
                        value = (item or {}).get(col.id, '')
                        if self.closing == 'outcomes' and col.id == 'points':
                            cells[col.id] = ScoreEditor(col.label, value, self)
                        else:
                            cells[col.id] = ui.textarea(col.label, value=value).props(
                                'autogrow outlined dense').classes('w-full')
                if isinstance(cells.get('points'), ScoreEditor):
                    cells['points'].bind_criteria(cells.get('criteria'))
            elif self.field.columns:
                self.rows[row] = {
                    col.id: ui.textarea(col.label, value=(item or {}).get(col.id, '')).props(
                        'autogrow outlined dense').classes('flex-1 min-w-32')
                    for col in self.field.columns
                }
            else:
                self.rows[row] = ui.textarea(value=item or '').props('autogrow outlined dense').classes('flex-1')
            with ui.row().classes('repeat-actions items-center gap-1'):
                empty = ui.label('빈 행').classes('text-sm text-slate-600')
                row_button('delete_outline', '행 삭제', lambda: self.remove(row))

        cells = self.rows[row].values() if self.field.columns else [self.rows[row]]

        def show_empty():
            empty.set_visibility(not any((cell.value or '').strip() for cell in cells))

        show_empty()
        for cell in cells:
            cell.on_value_change(show_empty)

        if focus:
            first = next(iter(self.rows[row].values())) if self.field.columns else self.rows[row]
            if isinstance(first, ScoreEditor):
                first = first.points[0].label
            first.run_method('focus')

        if self.changed:
            self._watch(self.rows[row])
            if notify:
                self.changed()

    def set_rows(self, items):
        # 앞쪽의 동일한 행은 입력 요소와 실행 취소 기록을 그대로 둔다.
        current = self.value
        start = 0
        while start < min(len(current), len(items)) and current[start] == items[start]:
            start += 1
        for row in list(self.rows)[start:]:
            del self.rows[row]
            row.delete()
        for item in items[start:]:
            self.add(item, notify=False)
        if self.changed:
            self.changed()

    def _watch(self, item):
        for control in (item.values() if self.field.columns else [item]):
            control.on_value_change(self.changed)

    def on_value_change(self, changed):
        self.changed = changed
        for item in self.rows.values():
            self._watch(item)

    async def remove(self, row):
        item = self.rows[row]
        cells = item.values() if self.field.columns else [item]
        if not await confirm_row(row, any((cell.value or '').strip() for cell in cells)) or row.is_deleted:
            return
        del self.rows[row]
        row.delete()
        if self.changed:
            self.changed()

    @property
    def value(self):
        if self.field.columns:
            return [{key: cell.value or '' for key, cell in cells.items()} for cells in self.rows.values()]
        return [cell.value or '' for cell in self.rows.values()]


class MultipleChoice:
    def __init__(self, field, value):
        self._value = list(value or ())
        self.options = field.options
        self.boxes = {}
        with ui.column().classes('w-full gap-2 py-1'):
            for key, label in field.options.items():
                box = ui.checkbox(label, value=key in self._value,
                                  on_change=lambda e, k=key: self.toggle(k, e.value)).props('dense')
                self.boxes[key] = box

    def toggle(self, key, checked):
        if checked and key not in self._value:
            self._value = [*self._value, key]
        elif not checked:
            self._value = [item for item in self._value if item != key]

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        self.set_value(value)

    def set_value(self, value):
        self._value = list(value or ())
        for key, box in self.boxes.items():
            box.set_value(key in self._value)

    def on_value_change(self, callback):
        for box in self.boxes.values():
            box.on_value_change(callback)


def clear_answer(control):
    ui.button('선택 해제', on_click=lambda: control.set_value(None)).props('flat dense').bind_visibility_from(
        control, 'value', backward=lambda value: value is not None)


def scale_control(field, value):
    low, high, step = field.minimum, field.maximum, field.step
    if low == high:
        control = ui.radio({low: str(low)}, value=value)
    else:
        with ui.row().classes('w-full items-center gap-2 no-wrap'):
            def adjust(direction):
                current = control.value
                if current is None:
                    control.value = low
                else:
                    control.value = max(low, min(high, current + step * direction))

            row_button('remove', '한 단계 낮추기', lambda: adjust(-1))
            ui.label(str(low))
            control = ui.slider(min=low, max=high, step=step, value=value).props(
                'snap label track-size=6px thumb-size=20px aria-label="척도 점수"').classes('field-slider flex-1 min-w-0')
            ui.label(str(high))
            row_button('add', '한 단계 높이기', lambda: adjust(1))
    with ui.row().classes('w-full items-center gap-2 text-sm'):
        ui.label().props('role=status').classes('font-medium').bind_text_from(
            control, 'value', backward=lambda v: '미응답' if v is None else f'선택값 {v:g}점')
        if low != high:
            ui.label(f'간격 {step}').classes('opacity-70')
        ui.space()
        clear_answer(control)
    return control


def field_control(field, value, *, closing=False):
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
        return MultipleChoice(field, value)
    if field.type == 'single':
        if field.dropdown:
            return ui.select(field.options, value=value, clearable=not field.required).props(
                'outlined dense').classes('w-full')
        control = ui.radio(field.options, value=value).props('dense').classes('w-full space-y-2 py-1')
        if not field.required:
            clear_answer(control)
        return control
    if field.type == 'scale':
        return scale_control(field, value)
    if field.type == 'number':
        control = ui.number(value=value, step=None)
    elif field.type == 'multiline':
        control = ui.textarea(value=value or '').props('autogrow rows=6').classes('report-multiline')
    elif field.type == 'date':
        control = DateInput(value=value or '', placeholder='YYYY.MM.DD').props('clearable')
    else:
        control = ui.input(value=value or '')
    return control.props('outlined dense').classes('w-full')


def field_heading(field, guide: Guide | None, expandable, *, markable=False):
    title = f'* {field.label}' if field.required else field.label
    if guide is None and not expandable and not markable:
        ui.label(title).classes('font-medium')
        return
    with ui.row().classes('writer-long-heading w-full items-center gap-1 no-wrap') as heading:
        ui.label(title).classes('font-medium min-w-0')
        if guide is None:
            if expandable:
                expand_button()
            return heading
        with ui.button(icon='help_outline', color=None).props('flat round dense aria-expanded=false').classes(
                'report-help shrink-0') as button:
            ui.tooltip('작성 도움말').props('anchor="top middle" self="bottom middle"')
        button.props['aria-label'] = f'{field.label} 작성 도움말'
        if expandable:
            expand_button()
    with ui.column().classes('hidden w-full gap-2 p-3 rounded-lg border border-slate-200 text-sm select-text') as panel:
        ui.label(guide.description)
        ui.label('생각해 볼 질문').classes('font-semibold')
        ui.label('\n'.join('• ' + question for question in guide.questions)).classes('whitespace-pre-line')
        ui.label('작성 예시 · 가상 사례').classes('font-semibold')
        ui.label(guide.example)
    button.props['aria-controls'] = f'c{panel.id}'
    # 마우스로 열어도 입력란의 선택 범위와 포커스를 유지한다. 키보드 조작은 그대로 둔다.
    button.on('mousedown', js_handler='event => event.preventDefault()')
    button.on('click', js_handler='''event => {
        const button = event.currentTarget;
        const panel = document.getElementById(button.getAttribute('aria-controls'));
        const hidden = panel.classList.toggle('hidden');
        button.setAttribute('aria-expanded', String(!hidden));
    }''')
    return heading


class ReportFields:
    def __init__(self, data: FormData, *, writer=False):
        self.form = data.definition
        self.controls = {}
        self.groups = {}
        self.headings = {}
        self.hidden_ids = set()
        self.sections = {}
        self.actions = {}
        self.sources = {}
        self.roles = roles_for(self.form)
        by_id = {fid: role for role, fid in self.roles.items()}
        guides = guides_for(self.form, self.roles)
        closing = self.form.kind == 'closing' and bool(self.roles)
        actions = closing_actions(self.roles) if closing else {}
        for section, fields in self.form.ordered():
            with ui.column().classes('w-full gap-5 report-section') as block:
                self.sections[block] = fields
                ui.label(section.title).classes('text-lg font-semibold')
                if section.description:
                    ui.label(section.description).classes('text-sm whitespace-pre-wrap w-full col-span-full')
                if closing:
                    ids = {f.id for f in fields}
                    block.classes('closing-section')
                    if any(by_id.get(fid) in COMPARISON for fid in ids):
                        block.classes('closing-comparison')
                    for key, targets in actions.items():
                        if ids & targets and key not in self.actions:
                            block.classes('closing-' + key)
                            self.actions[key] = ui.column().classes('closing-actions w-full gap-2')
                for field in fields:
                    with ui.column().classes('w-full gap-1') as group:
                        self.groups[field.id] = group
                        expandable = writer and field.type in ('multiline', 'rich_text')
                        if expandable:
                            group.classes('writer-long')
                        heading = field_heading(field, guides.get(field.id), expandable,
                                                markable=writer and field.type != 'linked')
                        if writer and field.type != 'linked':
                            self.headings[field.id] = heading
                        if not field.printable:
                            ui.label('출력 제외').classes('text-sm font-medium')
                        if field.hint:
                            ui.label(field.hint).classes('text-sm')
                        role = by_id.get(field.id)
                        if closing and role:
                            group.classes('field-' + role)
                        table_role = role if closing and role in ('plans', 'outcomes', 'custom') else None
                        control = field_control(field, data.values.get(field.id), closing=table_role)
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

    def score_problem(self, baseline):
        # 미리보기 전환으로 입력기가 다시 만들어져도 저장 당시의 값과 비교한다.
        for key, control in self.controls.items():
            if not isinstance(control, RepeatedRows) or control.closing != 'outcomes':
                continue
            original = baseline.values.get(key) if isinstance(baseline, FormData) else ()
            prior = {(row.get('points', ''), row.get('criteria', '')) for row in original or ()}
            for i, cells in enumerate(control.rows.values(), 1):
                points = cells['points']
                if points.error and (points.value, cells['criteria'].value or '') not in prior:
                    return key, f'평가 {i} · {points.error}'

    def first_error(self):
        # 저장이 실패했을 때만 개별 항목을 검사한다. 전체 용량 등 문서 단위 오류는 그대로 둔다.
        changes = self.changes()
        for field in self.form.fields():
            if field.id not in changes or not self.groups[field.id].visible:
                continue
            value = changes[field.id]
            try:
                field.check(tuple(value) if isinstance(value, list) else value)
            except ValueError:
                if field.type == 'date':
                    reason = '날짜를 확인해 주세요. 예) 2026.03.02'
                elif field.type in ('number', 'scale'):
                    reason = '숫자를 확인해 주세요.'
                    if field.minimum is not None:
                        reason += f' 최솟값 {field.minimum}'
                    if field.maximum is not None:
                        reason += f' 최댓값 {field.maximum}'
                    if field.type == 'scale':
                        reason += f' 간격 {field.step}'
                elif field.type in ('text', 'multiline', 'rich_text', 'list', 'table'):
                    reason = f'입력 형식과 길이를 확인해 주세요. 최대 {field.max_length:,}자입니다.'
                elif field.type == 'hypotheses':
                    reason = '검토일과 수정일을 확인해 주세요.'
                else:
                    reason = '선택한 값을 확인해 주세요.'
                return field.id, reason
        return None

    def apply(self, editor: ReportEditor):
        editor.update(self.changes())
        self.initial = self._values()


class ReportContent:
    """작성 화면이 재사용할 본문 영역. 전환 실패 시 기존 입력기를 그대로 둔다."""

    def __init__(self, editor: ReportEditor):
        self.editor = editor
        self.message = ui.label().classes('text-sm empty:hidden').props('role=status')
        self.region = ui.column().classes('writer-content w-full')
        self.show()

    def show(self):
        self.message.text = self.editor.notice
        self.region.clear()
        with self.region:
            if self.editor.mode == 'legacy_html':
                with ui.column().classes('writer-long w-full gap-2'):
                    with ui.row().classes('writer-long-heading'):
                        ui.label('보고서 본문').classes('font-medium')
                        expand_button()
                    self.content = report_rich_text(self.editor.html).classes('report-free')
                self.captured_html = self.content.value
            elif self.editor.mode == 'structured' and isinstance(self.editor.data, FormData):
                self.content = ReportFields(self.editor.data, writer=True)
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
