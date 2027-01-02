"""보고서에서 가져올 사본을 비교하고 한 번에 적용하거나 되돌린다."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.report_forms import FormData
from maeumnarae.services.case_management.report_import import MAPPING, append_rows, collect, trace_for
from maeumnarae.services.case_management.report_roles import BASIC_INFO, SUMMARY
from maeumnarae.views.journals.case_management.references import appended_text
from maeumnarae.views.journals.case_management.report_fields import ReportFields, RepeatedRows
from maeumnarae.views.journals.case_management.report_sources import SourceTracker, comparison, preview


class Selection:
    """미리 본 원본과 입력값을 적용 직전에 다시 대조한다."""

    def __init__(self, tools, items, message, reload_items, close, *, popup=None):
        self.tools = tools
        self.view = tools.view
        self.items = items
        self.message = message
        self.reload = reload_items
        self.close = close
        self.popup = popup
        self.summary = popup is None
        self.before = {}
        self.boxes = {}
        self.modes = {}
        self.busy = False

    def render(self):
        keys = set(self.tools.roles().values())
        rows, same = [], []
        for _, fields in self.view.form.ordered():
            for field in fields:
                key = field.id
                if key not in self.items or key not in keys:
                    continue
                item = self.items[key]
                current = self.view.controls[key].value
                empty = field.empty(current)
                if field.empty(item.value) and (empty or not self.summary):
                    continue
                if current == item.value:
                    same.append((field, item))
                else:
                    self.before[key] = current
                    rows.append((field, item, empty))
        if rows:
            self.message.text = '빈 항목만 미리 선택했습니다. 기존 내용은 확인한 뒤 선택하세요.'
            with ui.row().classes('gap-1 items-center'):
                ui.button('전체 선택', on_click=lambda: self.select(True)).props('flat dense')
                ui.button('전체 해제', on_click=lambda: self.select(False)).props('flat dense')
        else:
            self.message.text = ('현재 집계와 같습니다.' if self.summary else '새로 가져올 항목이 없습니다.')
        with ui.column().classes('w-full min-h-0 gap-3 overflow-auto pr-2'):
            if self.view.form.kind == 'intake':
                snapshot = self.tools.dialog.editor.data.values
                for field in self.view.form.fields():
                    if field.type == 'linked' and self.view.groups[field.id].visible and snapshot.get(field.id):
                        comparison(f'{field.label} · 최초 정보 유지', snapshot[field.id])
            # 빈 항목을 먼저, 같은 그룹 안에서는 서식 순서대로 보여 준다.
            for field, item, empty in sorted(rows, key=lambda row: not row[2]):
                key = field.id
                with ui.column().classes('w-full gap-2 border border-slate-200 rounded-xl p-3'):
                    with ui.row().classes('w-full items-center gap-2'):
                        self.boxes[key] = ui.checkbox(field.label, value=empty).classes(
                            'max-w-full break-all font-medium').props('dense')
                        if not empty and item.append:
                            self.modes[key] = ui.radio({'append': '끝에 추가', 'replace': '교체'},
                                                       value='append').props('inline dense').classes('gap-3 ml-auto')
                    if empty:
                        comparison(item.source, preview(field, item.value))
                    else:
                        with ui.element('div').classes('grid w-full grid-cols-1 sm:grid-cols-2 gap-3'):
                            comparison('기존 내용' if item.append else '선택하면 교체할 내용',
                                       preview(field, self.before[key]))
                            comparison(item.source, preview(field, item.value))
            if same and not self.summary:
                with ui.expansion(f'이미 반영된 항목 {len(same)}개').classes('w-full'):
                    for field, item in same:
                        comparison(f'{item.source} · {field.label}', preview(field, item.value))

    def select(self, value):
        for box in self.boxes.values():
            box.value = value

    def live(self):
        return (not self.message.is_deleted and self.tools.view is self.view and self.tools.live()
                and (self.popup is None or self.popup.value))

    async def apply(self):
        if self.busy or not self.live():
            return
        keys = [k for k, box in self.boxes.items() if box.value]
        if not keys:
            self.message.text = '가져올 항목을 선택하세요.'
            return
        append = {k for k, mode in self.modes.items() if mode.value == 'append'}
        self.busy = True
        try:
            current = await run.io_bound(self.reload)
        except (DatabaseError, ValueError):
            current = {}
        finally:
            self.busy = False
        if not self.live():
            return
        # 집계 시각은 조회할 때마다 달라지므로 미리 본 시각을 쓴다.
        if current.keys() != self.items.keys() or any(
                current[k] != item for k, item in self.items.items() if k != self.view.roles.get('as_of')):
            self.message.text = ('집계 대상이 바뀌었습니다. 다시 집계해 주세요.' if self.summary else
                                 '원본이 바뀌었거나 확인할 수 없습니다. 다시 불러와 주세요.')
            return
        roles = {key: role for role, key in self.tools.roles().items()}
        changes = {}
        for key in keys:
            old = self.before[key]
            if key not in roles or self.view.controls[key].value != old:
                self.message.text = '작성 내용이 바뀌었습니다. 다시 불러와 주세요.'
                return
            value = self.items[key].value
            if key in append:
                if isinstance(value, list):
                    value = append_rows(roles[key], old, value)
                else:
                    value = appended_text(old, 'multiline', value)
            changes[key] = value
        try:
            count = self.tools.write(changes, items=self.items, append=append)
        except ValueError:
            self.message.text = '항목 형식이나 분량을 확인하세요. 작성한 내용은 유지됩니다.'
            return
        self.close()
        ui.notify(f'{count}개 항목을 가져왔습니다.' if count else '같은 내용이 이미 있습니다.')


class ImportTools:
    def __init__(self, dialog):
        self.dialog = dialog
        self.view = None
        self.last = {}
        self.loading = self.writing = False
        with ui.row().classes('items-center gap-2') as self.bar:
            self.button = ui.button('기존 기록에서 가져오기', icon='library_add', on_click=self.open).props('outline dense')
            self.tracker = SourceTracker(self)
            self.undo_button = ui.button('가져오기 취소', icon='undo', on_click=self.undo).props('flat dense')

    def bind(self, view):
        if view is not self.view:
            self.forget()
            self.view = view if isinstance(view, ReportFields) else None
            self.tracker.bind()
        kind = self.dialog.kind
        targets = {key for mapping in MAPPING.get(kind, {}).values() for key in mapping}
        if kind == 'closing':
            targets |= BASIC_INFO | SUMMARY | {'plans', 'outcomes'}
        if kind == 'intake':
            targets.add('family_members')
        self.bar.set_visibility(bool(self.view and targets.intersection(self.view.roles)
                                     and (self.dialog.case or kind == 'intake' or self.tracker.button.visible)))

    def live(self):
        d = self.dialog
        return self.view is not None and d.live() and d.body.content is self.view and not d.saving and not d.confirming

    def roles(self):
        # 간편 접수의 상세 항목은 가져온 직후 상세 화면에서 보여 준다.
        visible = self.view.form.visible_ids({k: c.value for k, c in self.view.sources.items()})
        return {role: key for role, key in self.view.roles.items() if key in visible}

    def forget(self):
        self.last = {}
        self.undo_button.set_visibility(False)

    def write(self, values, *, items=None, append=(), restore=None, acknowledge=False):
        controls = self.view.controls
        data = self.dialog.editor.data
        changed = {k: v for k, v in values.items() if controls[k].value != v or acknowledge or restore is not None}
        if not changed:
            return 0
        origins = dict(data.origins)
        fields = {f.id: f for f in self.view.form.fields()}
        for key, value in changed.items():
            previous = origins.pop(key, None)
            if restore is not None:
                if restore[key]:
                    origins[key] = restore[key]
            elif items and items[key].origin:
                origins[key] = trace_for(fields[key], value, items[key].origin, previous if key in append else None)
        # 서식 제한을 먼저 검사한다. 편집 중인 값은 기존 capture/snapshot 경로에서만 확정한다.
        data.updated({**self.view.changes(), **changed}, origins=origins)
        updated = data.updated({}, origins=origins)
        before = {k: controls[k].value for k in changed}
        self.writing = True
        try:
            for key, value in changed.items():
                control = controls[key]
                if isinstance(control, RepeatedRows):
                    control.set_rows(value)
                else:
                    control.value = value
        finally:
            self.writing = False
        self.dialog.editor.data = updated
        if restore is None:
            self.last = {k: (old, controls[k].value, data.origins.get(k)) for k, old in before.items()}
            self.undo_button.set_visibility(True)
        self.tracker.bind()
        if self.view.hidden_ids.intersection(changed):
            self.dialog.switch('detail')
        self.dialog.input_changed()
        return len(changed)

    def undo(self):
        if not self.live() or not self.last:
            return
        changes = {k: old for k, (old, applied, _) in self.last.items() if self.view.controls[k].value == applied}
        try:
            self.write(changes, restore={k: self.last[k][2] for k in changes})
        except ValueError:
            ui.notify('입력 형식이나 분량을 확인한 뒤 다시 취소하세요.', type='warning')
            return
        skipped = len(self.last) - len(changes)
        self.forget()
        ui.notify(f'이후 수정한 {skipped}개 항목은 유지했습니다.' if skipped else '가져오기를 취소했습니다.')

    def blank(self, close):
        if not self.live() or not self.dialog.can_select():
            return
        # 서식의 기본값과 읽기 전용 학생 정보는 보존한다.
        defaults = FormData.new(self.view.form).values
        keys = self.dialog.automatic.keys() & self.view.controls.keys()
        values = {}
        for field in self.view.form.fields():
            if field.id in keys:
                fallback = [] if field.type == 'table' else None if field.type == 'number' else ''
                values[field.id] = defaults.get(field.id, fallback)
        self.write(values)
        close()

    async def open(self):
        if not self.live() or self.loading:
            return
        d, view, roles = self.dialog, self.view, self.roles()
        case = d.case
        self.loading = True

        def reload_items():
            return collect(d.cases.database, case, d.student, d.kind, roles)

        try:
            items = await run.io_bound(reload_items)
        except (DatabaseError, ValueError):
            if self.live() and self.view is view:
                ui.notify('자료를 가져올 수 없습니다. 학생과 사례를 다시 확인하세요.', type='warning')
            return
        finally:
            self.loading = False
        if not self.live() or self.view is not view or case is not d.case:
            return
        with d.card, ui.dialog() as popup, ui.card().classes(
                'w-[44rem] max-w-[95vw] max-h-[92vh] flex-nowrap gap-2'):
            popup.on('hide', popup.delete)
            with ui.row().classes('w-full items-center gap-2'):
                ui.label('기존 기록에서 가져오기').classes('text-lg font-semibold')
                ui.space()
                ui.button('닫기', on_click=popup.close).props('flat dense')
            message = ui.label().classes('text-sm').props('role=status')
            selection = Selection(self, items, message, reload_items, popup.close, popup=popup)
            selection.render()
            with ui.row().classes('w-full items-center justify-end gap-2'):
                if d.can_select():
                    ui.button('빈 서식으로 시작', on_click=lambda: self.blank(popup.close)).props('flat').tooltip(
                        '자동으로 채운 내용을 비웁니다. 최초 학생 정보와 서식 기본값은 유지합니다.')
                if selection.boxes:
                    ui.button('선택한 항목 가져오기', on_click=selection.apply).props('unelevated')
        popup.open()
        return selection
