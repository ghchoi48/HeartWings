"""섹션과 항목을 선택해 편집한다. 드래그 이벤트에는 화면 안의 위치 번호만 사용한다."""

from contextlib import contextmanager
from functools import partial

from nicegui import ui

from maeumnarae.core.report_forms import MAX_TEXT
from maeumnarae.services.case_management.formulation import APPROACHES
from maeumnarae.services.case_management.formulation_diagram import COMMON, GROUPS, LAYOUTS
from maeumnarae.services.case_management.report_roles import BASIC_INFO, BUILTINS, CATALOG, COMPARISON, SUMMARY
from maeumnarae.services.case_management.template_history import TemplateHistory
from maeumnarae.services.case_management.template_library import ENTRIES, library_fields
from maeumnarae.services.case_management.templates import (
    FIXED_SECTIONS, TYPES, TemplateError, named, new_field, new_section,
)
from maeumnarae.views.journals.case_management.template_preview import TemplatePreview
from maeumnarae.views.shared.confirm_dialog import confirm_discard

CSS = '''
.template-book { --rule:color-mix(in srgb,currentColor 17%,transparent); overflow-wrap:anywhere; }
.template-book .form-split { display:grid; grid-template-columns:clamp(14rem,21%,20rem) minmax(0,1fr) clamp(21rem,28%,27rem);
    width:100%; min-height:0; flex:1; border-top:1px solid var(--rule); }
.form-split > * { overflow:auto; padding:1rem; min-width:0; min-height:0; flex-wrap:nowrap; }
.form-split > * > * { flex-shrink:0; max-width:100%; }
.form-split .form-properties { border-left:1px solid var(--rule); }
.form-split .form-index { --field-indent:1rem; border-right:1px solid var(--rule); padding:.75rem; }
.template-book .form-tabs { display:none; }
.template-book .form-metadata { align-items:center; }
.form-properties .form-title .q-field__native { font-size:1rem; font-weight:600; }
.form-properties .q-expansion-item__container > .q-item { padding-inline:0; }
.form-properties .q-field { min-width:0; }
.form-properties .form-option { gap:.25rem; justify-content:flex-end; }
.form-properties .form-option > .q-field { flex:1 0 calc(100% - 2rem); }
.form-properties :is(.form-option,.form-prop-head) .q-btn { min-width:2.15rem; width:2.15rem; }
.form-index .form-row { width:100%; align-items:center; gap:.25rem; flex-wrap:nowrap;
    border-radius:.5rem; padding:.15rem .3rem; }
.form-index .form-child { margin-inline-start:var(--field-indent); }
.form-index .form-row.form-child { width:calc(100% - var(--field-indent)); }
.form-index .form-row:hover { background:color-mix(in srgb,currentColor 5%,transparent); }
.form-index .form-row.selected { background:color-mix(in srgb,var(--app-primary-accent,var(--q-primary)) 13%,transparent);
    box-shadow:inset 3px 0 var(--app-primary-accent,var(--q-primary)); }
.form-index .form-dragging {
    background:color-mix(in srgb,var(--app-primary-accent,var(--q-primary)) 12%,transparent);
    box-shadow:inset 3px 0 var(--app-primary-accent,var(--q-primary)); opacity:.68;
}
.form-index .form-row .q-btn { text-align:left; text-transform:none; }
.form-index .form-row .q-btn__content { overflow-wrap:anywhere; }
.template-book :focus-visible { outline:2px solid var(--app-primary-accent,var(--q-primary)); outline-offset:2px; }
.template-book .form-canvas {
    background:color-mix(in srgb,var(--app-primary-accent,var(--q-primary)) 5%,transparent);
    scroll-padding-block:1rem;
}
.form-canvas .form-card {
    flex:none; min-width:0; border:1px solid var(--rule); border-radius:.75rem; padding:1rem;
    background:var(--app-surface,white); scroll-margin-block:.6rem;
}
.form-canvas .form-card.active { border-color:var(--app-primary-accent,var(--q-primary)); box-shadow:inset 4px 0 var(--app-primary-accent,var(--q-primary)); }
.form-canvas .form-card.section { background:transparent; border-color:transparent; padding-block:.55rem; }
.form-canvas .section.active { border-color:var(--app-primary-accent,var(--q-primary)); }
.form-canvas .form-preview-title { text-align:left; display:flex; align-items:center; justify-content:space-between;
    width:100%; gap:.5rem; cursor:pointer; }
.form-canvas .form-preview-title:hover { text-decoration:underline; }
.form-canvas .section .form-preview-title { font-size:1.125rem; }
.form-canvas .form-preview-title > :last-child { flex-shrink:0; max-width:45%; }
.form-canvas .form-card :is(.q-editor,.q-field,.q-expansion-item) { max-width:100%; }
.form-canvas .form-card .q-editor__toolbar { flex-wrap:wrap; }
.form-canvas .form-card .q-editor__toolbar-group { flex-wrap:wrap; }
.form-canvas .report-multiline textarea { max-height:14rem; overflow:auto !important; }
@media(max-width:1120px) {
    .template-book .form-split { grid-template-columns:clamp(14rem,30%,19rem) minmax(0,1fr); }
    .template-book .form-tabs { display:flex; }
    .template-book .form-metadata { gap:.5rem; }
    .form-split[data-pane="properties"] .form-canvas,
    .form-split[data-pane="preview"] .form-properties { display:none; }
    .form-split .form-properties { border-left:none; }
}
@media(max-width:740px) {
    .template-book .form-split { grid-template-columns:1fr; grid-template-rows:30% minmax(0,1fr); }
    .form-split .form-index { border-bottom:1px solid var(--rule); border-right:0; }
    .form-split > * { padding:.5rem; }
}
@media(max-height:650px) {
    .template-book:has(.form-split) { gap:.4rem; }
    .template-book .form-header { padding-top:.45rem; }
    .form-split > * { padding:.65rem; }
}
'''


# 드래그 중에는 Vue가 관리하는 DOM 순서를 바꾸지 않고 왼쪽 목록의 표시 순서만 조정한다.
DRAG = '''event => {
    const list = event.currentTarget;
    const source = event.target.closest('.form-row');
    if (!source || !event.target.matches('.form-grip')) return;
    const nodes = [...list.querySelectorAll(':scope > .form-row, :scope > .form-add')];
    const rows = nodes.filter(el => el.matches('.form-row'));
    const section = source.matches('.form-heading');
    const head = el => el.matches('.form-heading');
    const group = el => {
        const start = nodes.indexOf(el);
        const next = nodes.findIndex((node, i) => i > start && head(node));
        return nodes.slice(start, next < 0 ? nodes.length : next);
    };
    const moving = section ? group(source) : [source];
    const rest = nodes.filter(el => !moving.includes(el));
    let pending = null;
    let lastY = event.clientY + list.scrollTop;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('application/x-maeumnarae-row', String(rows.indexOf(source)));
    event.dataTransfer.setDragImage(source, 12, 14);

    function over(e) {
        const hit = e.target.closest('.form-row, .form-add');
        if (!hit || hit.matches('.form-fixed')) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'move';
        const y = e.clientY + list.scrollTop;
        const delta = y - lastY;
        if (moving.includes(hit)) {
            lastY = y;
            return;
        }
        let target = hit;
        while (!head(target) && (section || hit.matches('.form-add'))) {
            target = nodes[nodes.indexOf(target) - 1];
        }
        let after, position;
        if (section) {
            after = rest.indexOf(target) >= (pending?.position ?? nodes.indexOf(source));
            // 높이가 다른 섹션이 자리만 바꿔도 같은 포인터 아래에 새 대상이 생긴다.
            if (after ? delta <= 0 : delta >= 0) return;
            position = rest.indexOf(target) + (after ? group(target).length : 0);
        } else if (head(target)) {
            after = hit !== target;
            position = rest.indexOf(hit) + (after ? 0 : 1);
        } else {
            const rect = hit.getBoundingClientRect();
            after = e.clientY >= rect.top + rect.height / 2;
            position = rest.indexOf(hit) + Number(after);
        }
        lastY = y;
        if (pending?.position === position) return;
        pending = {target, after, position};
        const preview = rest.slice();
        preview.splice(position, 0, ...moving);
        preview.forEach((el, i) => el.style.order = i + 1);
    }

    function end(e) {
        list.removeEventListener('dragover', over);
        list.removeEventListener('drop', drop);
        list.removeEventListener('dragend', end);
        for (const el of nodes) {
            if (e.type !== 'drop' || !pending || pending.position === nodes.indexOf(source)) {
                el.style.removeProperty('order');
            }
            el.classList.remove('form-dragging');
        }
    }

    function drop(e) {
        e.preventDefault();
        const hit = e.target.closest('.form-row, .form-add');
        if (!hit || hit.matches('.form-fixed')) pending = null;
        if (pending && pending.position !== nodes.indexOf(source)) {
            emit({source: rows.indexOf(source), target: rows.indexOf(pending.target), after: pending.after});
        }
        end(e);
    }

    moving.forEach(el => el.classList.add('form-dragging'));
    list.addEventListener('dragover', over);
    list.addEventListener('drop', drop);
    list.addEventListener('dragend', end);
}'''


def scale_preview(field):
    low, high, step = field.get('minimum'), field.get('maximum'), field.get('step', 1)
    if not all(type(n) is int for n in (low, high, step)) or step <= 0 or low > high or (high - low) % step:
        ui.label('간격은 양의 정수이며 최댓값과 최솟값의 차이를 나누어떨어지게 해야 합니다.').classes('text-negative text-sm')
        return
    with ui.row().classes('w-full items-center gap-3 text-sm'):
        ui.label(str(low))
        if high > low:
            ui.slider(min=low, max=high, step=step, value=low).props('readonly snap tabindex=-1 track-size=6px thumb-size=20px').classes(
                'field-slider flex-1 min-w-0 pointer-events-none')
            ui.label(str(high))
        ui.label(f'간격 {step}').classes('opacity-70')


def action(icon, title, callback):
    return ui.button(icon=icon, color=None, on_click=callback).props(
        f'flat dense round aria-label="{title}"').tooltip(title)


class TemplateEditor:
    def __init__(self, draft, message):
        self.draft, self.message = draft, message
        draft.pin_sections()
        self.history = TemplateHistory(draft)
        self.undo_button = self.redo_button = None
        editable = draft.sections[draft.fixed_count:]
        self.selected = editable[0]['fields'][0] if editable else draft.sections[0]
        self.kind = draft.data['kind']
        with ui.row().classes('form-metadata w-full px-5 gap-3'):
            self.name = self.text_input(draft.data, 'name', '* 서식 이름', changed=lambda _: self.preview.heading())
            self.name.classes('flex-1 min-w-40')
            self.description = self.text_input(draft.data, 'description', '설명 (선택)', long=True,
                                               changed=lambda _: self.preview.heading())
            self.description.props('rows=1', remove='autogrow').classes('flex-1 min-w-40')
            if self.kind == 'formulation':
                ui.button('도식 구성', icon='account_tree', on_click=self.configure_diagram).props('flat')
            with ui.dropdown_button('기본 섹션 가져오기', icon='playlist_add', auto_close=True).props('flat'):
                with ui.list():
                    for section in BUILTINS[self.kind].sections:
                        if section.id in FIXED_SECTIONS[self.kind]:
                            continue
                        ui.menu_item(section.title, on_click=partial(self.insert_section, section.id))
            self.tabs = ui.toggle({'preview': '미리보기', 'properties': '속성'}, value='properties',
                                  on_change=self.change_pane).props('dense no-caps').classes('form-tabs')
        with ui.element('div').classes('form-split').props('data-pane=properties') as self.split:
            self.index = ui.column().classes('form-index gap-1')
            self.split.on('keydown', lambda e: self.restore(redo=e.args, keyboard=True), js_handler="""e => {
                if (e.defaultPrevented || e.isComposing || e.keyCode === 229 || e.altKey ||
                    !(e.ctrlKey || e.metaKey) || e.target.isContentEditable ||
                    e.target.closest('input,textarea,select,.q-editor,.q-field,.form-card')) return;
                const key = e.key.toLowerCase();
                if (key !== 'z' && key !== 'y') return;
                e.preventDefault();
                if (!e.repeat) emit(key === 'y' || e.shiftKey);
            }""")
            self.index.on('dragstart', self.drop, js_handler=DRAG)
            self.preview = TemplatePreview(self.draft, self.pick)
            self.details = ui.column().classes('form-properties gap-3')
            # 대화상자가 처음 열리거나 배율이 바뀐 뒤 선택 위치를 다시 맞춘다.
            self.split.on('vnodeMounted', js_handler="""({el}) => {
                el.templateSize = new ResizeObserver(() => {
                    if (!el.offsetWidth) return;
                    for (const node of el.querySelectorAll('.form-row.selected, .form-card.active')) {
                        if (node.offsetWidth) node.scrollIntoView({block:'nearest'});
                    }
                });
                el.templateSize.observe(el);
            }""")
            self.split.on('vnodeBeforeUnmount', js_handler='({el}) => el.templateSize?.disconnect()')
        self.show()

    def history_buttons(self):
        self.undo_button = action('undo', '실행 취소', self.restore)
        self.redo_button = action('redo', '다시 실행', partial(self.restore, redo=True))
        self.update_buttons()

    def update_buttons(self):
        if self.undo_button is not None:
            self.undo_button.set_enabled(bool(self.history.past))
            self.redo_button.set_enabled(bool(self.history.future))

    @contextmanager
    def edit(self, group=None):
        with self.history.edit(self.selected, group):
            yield
        self.update_buttons()

    def restore(self, *, redo=False, keyboard=False):
        if not (self.history.future if redo else self.history.past):
            return
        self.selected = self.history.restore(self.selected, redo=redo)
        self.name.value = self.draft.data.get('name', '')
        self.description.value = self.draft.data.get('description', '')
        self.preview.heading()
        self.message.text = ''
        self.show()
        self.update_buttons()
        if keyboard:
            self.split.client.run_javascript(f"""requestAnimationFrame(() => {{
                const index = document.querySelector('#c{self.split.id} .form-index');
                (index?.querySelector('.selected button') || index?.querySelector('button'))?.focus();
            }})""")

    def text_input(self, data, key, label, *, long=False, changed=None):
        def update(event):
            value = event.value or ''
            if data.get(key, '') == value:
                return
            with self.edit((id(data), key)):
                data[key] = value
            if changed:
                changed(value)

        box = ui.textarea if long else ui.input
        props = 'autogrow maxlength=1000' if long else 'maxlength=200'
        return box(label, value=data.get(key, ''), on_change=update).props('dense ' + props).classes('w-full')

    async def configure_diagram(self):
        catalog = CATALOG[self.kind]
        fields = self.draft.fields()
        assignments = {f['role']: f['id'] for f in fields if f.get('role')}
        controls = {}

        def remember():
            assignments.update({key: box.value for key, box in controls.items()})

        def render():
            remember()
            grid.clear()
            controls.clear()
            with grid:
                for row in LAYOUTS[layout.value] + COMMON:
                    with ui.column().classes('w-full gap-3'):
                        for node in row:
                            with ui.column().classes('flex-1 min-w-48 gap-2'):
                                for key in GROUPS.get(node, (node,)):
                                    spec = catalog[key]
                                    options = {'': '연결 안 함'}
                                    options.update({f['id']: f['label'] or '이름 없음' for f in fields
                                                    if f['type'] == spec.type and f.get('role', key) == key})
                                    controls[key] = ui.select(options, label=spec.label, value=assignments.get(key, '')
                                                              ).props('outlined dense').classes('w-full')

        def apply():
            remember()
            selected = [fid for fid in assignments.values() if fid]
            if len(selected) != len(set(selected)):
                warning.text = '한 항목은 한 위치에만 연결할 수 있습니다.'
                return
            mapping = {fid: key for key, fid in assignments.items() if fid}
            with self.edit():
                for field in fields:
                    if field.get('role') in assignments:
                        field.pop('role')
                    if field['id'] in mapping:
                        field['role'] = mapping[field['id']]
            dialog.submit(True)

        with ui.dialog() as dialog, ui.card().classes('w-full max-w-2xl flex-nowrap'):
            ui.label('사례개념화 도식 구성').classes('text-lg font-bold')
            ui.label('작성 서식 역할의 객관식 질문에 상담 접근 방식을 연결하세요. 도식에는 표시 중인 출력 항목만 들어갑니다.').classes('text-sm')
            layout = ui.select({k: APPROACHES[k][0] for k in LAYOUTS}, value='integrated',
                               label='상담 접근 방식').props('outlined dense').classes('w-full')
            grid = ui.column().classes('w-full overflow-auto flex-nowrap')
            warning = ui.label().classes('text-negative empty:hidden')
            with ui.row().classes('w-full justify-end'):
                ui.button('취소', on_click=dialog.close).props('flat')
                ui.button('적용', on_click=apply)
            render()
            layout.on_value_change(render)
        try:
            if await dialog and not self.details.is_deleted:
                self.show()
        finally:
            if not dialog.is_deleted:
                dialog.delete()

    def show(self):
        self.index.clear()
        with self.index:
            with ui.row().classes('w-full items-center justify-between'):
                ui.label('서식 구성').classes('font-bold text-lg')
                ui.button('섹션 추가', icon='add', on_click=self.add_section).props('outline dense')
            ui.button('상담 항목 라이브러리', icon='library_add', on_click=self.open_library).props(
                'flat dense').classes('w-full')
            ui.label('손잡이를 끌거나 속성의 화살표로 순서를 바꾸세요.').classes('text-sm mb-2')
            self.rows = []
            self.type_labels = {}
            for section in self.draft.sections:
                self.row(section, self.draft.sections)
                for field in section['fields']:
                    self.row(field, section['fields'])
                if not self.draft.is_fixed(section):
                    ui.button('항목 추가', icon='add', on_click=partial(self.add_field, section)).props(
                        'flat dense').classes('form-child form-add')
        self.locations = {id(item): (items, row, title) for item, items, row, title in self.rows}
        self.preview.sync()
        self.select(self.selected)

    def row(self, item, items):
        section = 'fields' in item
        with ui.row().classes('form-row') as row:
            if not section:
                row.classes('form-child')
            else:
                row.classes('form-heading font-bold mt-2')
            if self.draft.is_fixed(item):
                row.classes('form-fixed')
                ui.icon('lock_outline').classes('opacity-60').tooltip('고정 항목')
            else:
                ui.icon('drag_indicator').props('draggable=true').classes('form-grip cursor-grab')
            title = ui.button(item.get('title', item.get('label')) or '이름 없음', color=None,
                              on_click=partial(self.select, item)).props('flat dense align=left').classes('flex-1 min-w-0')
            if not section:
                self.type_labels[id(item)] = ui.label(TYPES[item['type']]).classes('text-xs opacity-75')
        self.rows.append((item, items, row, title))

    def update(self, item, **changes):
        if changes:
            with self.edit():
                item.update(changes)
        if id(item) in self.preview.cards:
            self.preview.cards[id(item)].update()
            if item.get('type') == 'single' and 'required' in changes:
                self.preview.cards[id(item)].refresh_control()

    def rebuild_input(self, item):
        card = self.preview.cards[id(item)]
        card.update()
        card.refresh_control()
        self.preview.conditions()

    def rename(self, item, title, value):
        title.set_text(value or '이름 없음')
        self.update(item)

    def change_pane(self, event):
        self.split.props['data-pane'] = event.value
        self.scroll_to_selection()

    def scroll_to_selection(self, *, from_preview=False):
        if self.selected is None:
            return
        row = self.locations[id(self.selected)][1]
        card = self.preview.cards[id(self.selected)]
        targets = [row.id] if from_preview else [row.id, card.box.id]
        self.split.client.run_javascript(f"""requestAnimationFrame(() => {{
            for (const id of {targets}) {{
                const el = document.getElementById('c' + id);
                if (el?.offsetWidth) el.scrollIntoView({{block:'nearest'}});
            }}
        }})""")

    def pick(self, item, properties):
        if id(item) not in self.locations:
            return
        if properties:
            self.tabs.value = 'properties'
        if item is not self.selected:
            self.select(item, from_preview=True)

    def select(self, item, *, from_preview=False):
        if item is not None and id(item) not in self.locations:
            return
        self.details.clear()
        if item is None:
            with self.details:
                ui.label('왼쪽에서 섹션을 추가하세요.')
            return
        old = self.selected
        if old is not item:
            self.history.group = None
        self.selected = item
        if old is not None and id(old) in self.locations:
            _, previous, button = self.locations[id(old)]
            previous.classes(remove='selected')
            button.props('aria-pressed=false')
        items, row, title = self.locations[id(item)]
        row.classes(add='selected')
        title.props('aria-pressed=true')
        if old is item:
            self.rebuild_input(item)
        else:
            self.split.client.run_javascript(f"document.getElementById('c{self.details.id}')?.scrollTo(0,0)")
        self.preview.highlight(item)
        with self.details:
            self.edit_card(item, items, title)
        self.scroll_to_selection(from_preview=from_preview)

    def edit_card(self, item, items, title):
        section = 'fields' in item
        index = items.index(item)
        fixed = self.draft.is_fixed(item)
        with ui.row().classes('w-full items-center gap-1 form-prop-head'):
            ui.label('섹션 속성' if section else '항목 속성').classes('text-lg font-bold')
            if not fixed:
                ui.space()
                for step, icon, name in [(-1, 'arrow_upward', '위로 이동'), (1, 'arrow_downward', '아래로 이동')]:
                    action(icon, name, partial(self.move, items, index, items, index + step)).set_enabled(
                        0 <= index + step < len(items) and not self.draft.is_fixed(items[index + step]))
                action('content_copy', '섹션 복제' if section else '항목 복제', partial(self.duplicate, items, item))
                action('delete_outline', '섹션 삭제' if section else '항목 삭제', partial(self.remove, items, item))
        if fixed:
            with ui.row().classes('items-center gap-2'):
                ui.icon('lock_outline').classes('text-primary')
                ui.label(item['title'] if section else item['label']).classes('font-semibold')
                ui.label('고정 섹션' if section else '고정 항목').classes('text-sm opacity-70')
            if section:
                for field in item['fields']:
                    ui.label(field['label'])
            else:
                ui.label(TYPES[item['type']]).classes('text-sm')
            return
        if section:
            ui.label(f'섹션 {index + 1} / {len(items)}').classes('text-primary text-sm font-semibold')
        with ui.column().classes('w-full gap-3'):
            self.text_input(item, 'title' if section else 'label', '* 섹션 이름' if section else '* 항목 이름',
                       changed=partial(self.rename, item, title)).props('filled').classes(
                           'form-title w-full')
            if not section:
                types = {k: label for k, label in TYPES.items() if k != 'linked' or self.kind != 'intake'}
                ui.select(types, label='* 입력 형식', value=item['type'],
                          on_change=lambda e: self.change_type(item, e.value)).props('dense outlined').classes('w-full')
        if section:
            self.text_input(item, 'description', '섹션 설명 (선택)', long=True, changed=lambda _: self.update(item))
            if self.kind == 'intake':
                ui.switch('상세 접수에서만 표시', value=item.get('detailed', False),
                          on_change=lambda e: self.update(item, detailed=e.value)).props('dense')
            if any(self.draft.sources(item)):
                ui.label('섹션 전체 표시 조건').classes('font-semibold')
                self.condition(item)
        else:
            self.properties(item, items, index)
        if section:
            ui.button('항목 추가', icon='add', on_click=partial(self.add_field, item)).props('flat dense')

    def properties(self, field, items, index):
        def relocate(event):
            target = self.draft.sections[event.value]['fields']
            if target is not items:
                self.move(items, index, target, len(target))

        with ui.row().classes('w-full items-center gap-4'):
            ui.switch('필수', value=field.get('required', False),
                      on_change=lambda e: self.update(field, required=e.value)).props('dense')
            ui.checkbox('출력에 포함', value=field.get('printable', True),
                        on_change=lambda e: self.update(field, printable=e.value)).props('dense')
        self.text_input(field, 'hint', '작성 안내 문구 (선택)', long=True, changed=lambda _: self.update(field))
        if field['type'] == 'linked':
            ui.label('작성할 때 학생 이름과 학년도, 학년·반·번호가 자동으로 표시됩니다. 서식 파일에는 포함되지 않습니다.')
        self.role_settings(field)
        if field['type'] in ('single', 'multiple', 'table'):
            self.options(field)
        if field['type'] in ('scale', 'number'):
            self.bounds(field)
        with ui.expansion('세부 설정', icon='tune', value=bool(field.get('show_when'))).props('dense').classes('w-full'):
            with ui.column().classes('w-full gap-3 py-2'):
                sections = {i: s['title'] or '이름 없음' for i, s in enumerate(self.draft.sections)
                            if not self.draft.is_fixed(s)}
                current = next(i for i, s in enumerate(self.draft.sections) if s['fields'] is items)
                ui.select(sections, label='* 소속 섹션', value=current, on_change=relocate).props(
                    'dense outlined').classes('w-full')
                if field['type'] not in ('linked', 'hypotheses'):
                    ui.checkbox('통합검색에 포함', value=field.get('searchable', False),
                                on_change=lambda e: self.update(field, searchable=e.value)).props('dense')
                if field['type'] in ('text', 'multiline', 'rich_text', 'list', 'table'):
                    ui.number('최대 글자 수', value=field.get('max_length', MAX_TEXT), min=1, max=MAX_TEXT, step=1,
                              on_change=lambda e: self.update(field, max_length=int(e.value or MAX_TEXT))).props(
                                  'outlined dense').classes('w-full')
                self.condition(field)

    def bounds(self, field):
        scale = field['type'] == 'scale'
        inputs = [('minimum', '최솟값'), ('maximum', '최댓값')]
        if scale:
            inputs.append(('step', '간격'))

        def update(key, event):
            value = event.value
            with self.edit((id(field), key)):
                field[key] = int(value) if value is not None and float(value).is_integer() else value
            self.rebuild_input(field)
            if scale:
                preview.clear()
                with preview:
                    scale_preview(field)

        with ui.row().classes('w-full gap-2'):
            for key, label in inputs:
                ui.number(f'* {label}' if scale else label, value=field.get(key, 1 if key == 'step' else None), step=1,
                          on_change=partial(update, key)).props('dense outlined').classes('flex-1 min-w-24')
        if scale:
            preview = ui.column().classes('w-full')
            with preview:
                scale_preview(field)

    def options(self, field):
        table = field['type'] == 'table'
        name = '표 열' if table else '선택지'
        options = field['columns' if table else 'choices']

        def change_display(event):
            with self.edit():
                field['dropdown'] = event.value
            self.select(field)

        if field['type'] == 'single':
            ui.label('별표로 처음 선택할 값을 지정하거나 해제할 수 있습니다.').classes('text-sm opacity-70')
            with ui.row().classes('items-center gap-4'):
                ui.label('표시 방식').classes('font-semibold')
                ui.radio({False: '라디오 버튼', True: '드롭다운'}, value=field.get('dropdown', False),
                         on_change=change_display).props('inline dense')

        def add():
            if len(options) < 200:
                with self.edit():
                    options.append(named(f'{name} {len(options) + 1}'))
                self.select(field)

        def remove(option):
            if self.draft.referenced(field, option):
                self.message.text = '이 선택지를 사용하는 표시 조건을 먼저 해제하세요.'
                return
            with self.edit():
                if field.get('initial_choice') == option['id']:
                    field.pop('initial_choice', None)
                options.remove(option)
            self.select(field)

        with ui.row().classes('w-full items-center justify-between'):
            ui.label(name).classes('font-semibold')
            ui.button(name + ' 추가', icon='add', on_click=add).props('flat dense').set_enabled(len(options) < 200)
        def reorder(i, offset):
            with self.edit():
                options.insert(i + offset, options.pop(i))
            self.select(field)

        def choose_default(option):
            with self.edit():
                if field.get('initial_choice') == option['id']:
                    field.pop('initial_choice', None)
                else:
                    field['initial_choice'] = option['id']
            self.select(field)

        spec = CATALOG[self.kind].get(field.get('role'))
        slots = spec.columns if table and spec else spec.choices if field.get('role') == 'approach' else ()
        for i, option in enumerate(options):
            with ui.row().classes('form-option w-full items-center gap-2'):
                if field.get('dropdown'):
                    ui.label(f'{i + 1}.').classes('opacity-60')
                else:
                    ui.icon({'table': 'view_column', 'single': 'radio_button_unchecked',
                             'multiple': 'check_box_outline_blank'}[field['type']]).classes('opacity-60')
                self.text_input(option, 'label', f'* {name} {i + 1}', changed=lambda _: self.rebuild_input(field))
                if field['type'] == 'single':
                    selected = field.get('initial_choice') == option['id']
                    action('star' if selected else 'star_border', '기본값 해제' if selected else '기본값으로 지정',
                           partial(choose_default, option)).classes('text-primary' if selected else '')
                action('arrow_upward', name + ' 위로', partial(reorder, i, -1)).set_enabled(i > 0)
                action('arrow_downward', name + ' 아래로', partial(reorder, i, 1)).set_enabled(i < len(options) - 1)
                action('remove_circle_outline', name + ' 삭제', partial(remove, option)).set_enabled(len(options) > 1)

            if slots:
                taken = {o['id'] for o in options if o is not option}
                available = {'': '연결 안 함', **{o.id: o.label for o in slots if o.id not in taken}}
                ui.select(available, label='데이터 연결' if table else '상담 접근 방식',
                          value=option['id'] if option['id'] in available else '',
                          on_change=lambda e, o=option: self.assign_slot(field, o, e.value)).props(
                              'outlined dense').classes('w-full')

    def assign_slot(self, field, option, slot):
        with self.edit():
            self.draft.set_slot(field, option, slot)
        self.select(field)

    def role_settings(self, field):
        catalog = CATALOG[self.kind]
        taken = {f.get('role') for f in self.draft.fields() if f is not field}
        choices = {k: f.label for k, f in catalog.items() if f.type == field['type'] and k not in taken}
        if not choices:
            return

        def change(event):
            with self.edit():
                if event.value:
                    field['role'] = event.value
                    spec = catalog[event.value]
                    if spec.minimum is not None and field.get('minimum') is None:
                        field['minimum'] = spec.minimum
                else:
                    field.pop('role', None)
            self.select(field)

        role = field.get('role')
        ui.select({'': '연결 안 함', **choices}, label='항목 역할', value=role or '',
                  on_change=change).props('outlined dense').classes('w-full')
        if not role:
            return
        spec = catalog[role]
        if role in BASIC_INFO | SUMMARY:
            note = '새 보고서에 사례 정보 또는 완료된 상담 기록을 자동으로 반영합니다.'
        elif role in COMPARISON:
            note = '보고서와 PDF에서 같은 섹션의 상담 전후 항목을 비교표로 표시합니다.'
        elif role == 'family_members':
            note = '처음 작성할 때 학생 가족 정보를 불러옵니다. 이후 새 구성원을 추가할 수 있습니다.'
        elif self.kind == 'formulation':
            note = '상담 접근 방식에 따라 도식과 상담 목표 후보에 연결됩니다.'
        elif role in ('client_expectations', 'initial_observation', 'initial_plan', 'events', 'difficulties'):
            note = '초안 검토 화면에서 이 항목을 문구를 추가할 위치로 제안합니다.'
        elif self.kind == 'intake':
            note = '종결 보고서에서 이 항목의 내용을 가져올 수 있습니다.'
        else:
            note = '작성 화면에 연결된 자료를 불러오거나 관리하는 버튼이 표시됩니다.'
        ui.label(note).classes('text-sm opacity-75')
        slots = spec.columns if spec.columns else spec.choices if role == 'approach' else ()
        if slots:
            items = field['columns' if spec.columns else 'choices']
            linked = {o['id'] for o in items}
            missing = [s for s in slots if s.id not in linked]
            if missing:
                def fill():
                    if len(items) + len(missing) > 200:
                        self.message.text = '선택지와 열은 각각 200개까지 추가할 수 있습니다.'
                        return
                    # 새 항목의 빈 기본 열과 선택지는 중복해서 남기지 않는다.
                    prefix = '열' if spec.columns else '선택지'
                    with self.edit():
                        if (not linked.intersection(s.id for s in slots) and len(items) == 2
                                and [o['label'] for o in items] == [f'{prefix} 1', f'{prefix} 2']
                                and not field.get('initial_choice') and not self.draft.referenced(field)):
                            items.clear()
                        items.extend(dict(id=o.id, label=o.label) for o in missing)
                    self.select(field)
                ui.button('연결되지 않은 기본 열 추가' if spec.columns else '나머지 접근 방식 추가',
                          icon='playlist_add', on_click=fill).props('flat dense')

    def condition(self, field):
        sources = {f['id']: f for f in self.draft.sources(field)}
        if not sources:
            ui.label('앞에 선택형 또는 예 / 아니요 항목을 추가하면 표시 조건을 설정할 수 있습니다.').classes('text-sm')
            return

        def options(source):
            if source['type'] == 'checkbox':
                return {True: '예', False: '아니요'}
            return {item['id']: item['label'] for item in source['choices']}

        def change(event):
            with self.edit():
                if event.value:
                    field['show_when'] = dict(field_id=event.value, equals=next(iter(options(sources[event.value]))))
                else:
                    field.pop('show_when', None)
            self.select(field)

        rule = field.get('show_when')
        choices = {'': '항상 표시', **{key: f['label'] or '이름 없음' for key, f in sources.items()}}
        ui.select(choices, label='표시 조건의 기준 항목', value=rule['field_id'] if rule else '',
                  on_change=change).props('outlined dense').classes('w-full')
        if rule:
            ui.select(options(sources[rule['field_id']]), label='* 이 값을 선택하면 표시', value=rule['equals'],
                      on_change=lambda e: self.update_rule(rule, e.value)).props('outlined dense').classes('w-full')

    def update_rule(self, rule, value):
        with self.edit():
            rule['equals'] = value
        self.preview.conditions()

    def change_type(self, field, kind):
        if self.draft.is_fixed(field) or kind == field['type']:
            return
        if kind in ('single', 'multiple') and field['type'] in ('single', 'multiple'):
            with self.edit():
                field.pop('dropdown', None)
                field.pop('role', None)
                field.pop('initial_choice', None)
                field['type'] = kind
            self.type_changed(field)
            return
        if self.draft.referenced(field):
            self.message.text = '이 항목을 사용하는 표시 조건을 먼저 해제하세요.'
            self.select(field)
            return
        with self.edit():
            for key in ('choices', 'dropdown', 'role', 'initial_choice', 'columns', 'minimum', 'maximum', 'step', 'max_length'):
                field.pop(key, None)
            field['type'] = kind
            if kind in ('single', 'multiple'):
                field['choices'] = [named('선택지 1'), named('선택지 2')]
            elif kind == 'table':
                field['columns'] = [named('열 1'), named('열 2')]
            elif kind == 'scale':
                field.update(minimum=1, maximum=5, step=1)
            elif kind in ('linked', 'hypotheses'):
                field['searchable'] = False
        self.type_changed(field)

    def type_changed(self, field):
        self.type_labels[id(field)].text = TYPES[field['type']]
        if self.selected is not field:
            self.rebuild_input(field)
        self.select(field)

    def drop(self, event):
        data = event.args
        if not isinstance(data, dict) or type(data.get('after')) is not bool:
            return
        source, destination = data.get('source'), data.get('target')
        if any(type(i) is not int or not 0 <= i < len(self.rows) for i in (source, destination)):
            return
        item, items, *_ = self.rows[source]
        target, targets, *_ = self.rows[destination]
        if item is target or self.draft.is_fixed(item) or self.draft.is_fixed(target):
            return
        if 'fields' in item and 'fields' not in target:
            return
        index = items.index(item)
        if 'fields' not in item and 'fields' in target:
            targets = target['fields']
            position = len(targets) if data['after'] else 0
        else:
            position = targets.index(target) + int(data['after'])
        if items is targets and index < position:
            position -= 1
        if items is not targets or index != position:
            self.move(items, index, targets, position)

    def move(self, items, index, targets, position):
        try:
            item = items[index]
            with self.edit():
                self.draft.move(items, index, targets, position)
            self.selected = item
            self.message.text = ''
        except TemplateError as error:
            self.message.text = str(error)
        self.show()

    async def remove(self, items, item):
        if 'fields' in item and item['fields']:
            fields = item['fields']
            roles = sum(bool(f.get('role')) for f in fields)
            impact = f'‘{item["title"] or "이름 없음"}’ 섹션과 항목 {len(fields)}개를 삭제할까요?'
            if roles:
                impact += f' 항목 역할 {roles}개도 해제됩니다.'
            if not await confirm_discard(impact + ' 기존 보고서는 그대로 유지됩니다.', confirm_text='섹션 삭제'):
                return
        if self.details.is_deleted:
            return
        try:
            with self.edit():
                self.draft.remove(items, item)
        except TemplateError as error:
            self.message.text = str(error)
            return
        self.selected = self.draft.sections[0] if self.draft.sections else None
        self.show()

    async def open_library(self):
        section = next((s for s in self.draft.sections if s is self.selected or
                        any(f is self.selected for f in s['fields'])), None)
        if section is None or self.draft.is_fixed(section):
            ui.notify('편집할 수 있는 섹션을 먼저 선택하거나 추가하세요.', type='info')
            return
        rows = {}
        categories = {'': '전체 분류', **{e.category: e.category for e in ENTRIES}}

        def filter_rows():
            for entry, (row, _) in rows.items():
                row.set_visibility(entry.matches(category.value, query.value or ''))
            empty.set_visibility(not any(row.visible for row, _ in rows.values()))

        def selected():
            return [entry for entry, (_, box) in rows.items() if box.value]

        def count():
            size = len(selected())
            add.text = f'선택한 {size}개 추가'
            add.set_enabled(0 < size <= remaining)
            limit.text = f'최대 {remaining}개까지 추가할 수 있습니다.' if size > remaining else ''

        remaining = 200 - len(self.draft.fields())
        with self.split.client.content:
            dialog = ui.dialog()
        with dialog, ui.card().classes('w-full max-w-3xl flex-nowrap gap-3').style('max-height:90dvh'):
            ui.label('상담 항목 라이브러리').classes('text-xl font-bold')
            ui.label('추가할 섹션 · ' + (section['title'] or '이름 없음')).classes('font-semibold truncate w-full')
            ui.label('같은 보고서의 비어 있는 역할만 연결합니다. 기존 연결은 그대로 유지됩니다.').classes('text-sm')
            with ui.row().classes('w-full gap-2'):
                category = ui.select(categories, value='', label='분류').props('outlined dense').classes('flex-1')
                query = ui.input('항목 이름 검색').props('outlined dense clearable').classes('flex-1')
            with ui.column().classes('w-full overflow-auto flex-nowrap gap-1 min-h-0'):
                empty = ui.label('일치하는 항목이 없습니다.').classes('text-sm')
                for entry in ENTRIES:
                    with ui.column().classes('w-full shrink-0 gap-1 py-2') as row:
                        with ui.row().classes('w-full items-center gap-2'):
                            box = ui.checkbox(entry.label, on_change=count).props('dense').classes('font-medium')
                            ui.label(entry.category + ' · ' + TYPES[entry.source.type]).classes('text-sm opacity-75')
                        ui.label(entry.description).classes('text-sm pl-7')
                        rows[entry] = row, box
            category.on_value_change(filter_rows)
            query.on_value_change(filter_rows)
            limit = ui.label().classes('text-sm text-negative empty:hidden')
            with ui.row().classes('w-full items-center justify-end gap-2'):
                ui.button('취소', on_click=dialog.close).props('flat')
                add = ui.button(on_click=lambda: dialog.submit(selected()))
            filter_rows()
            count()
        try:
            entries = await dialog
            if entries and not self.details.is_deleted:
                self.add_library(section, entries)
        finally:
            if not dialog.is_deleted:
                dialog.delete()

    def add_library(self, section, entries):
        try:
            fields = library_fields(self.draft, section, entries)
        except TemplateError as error:
            self.message.text = str(error)
            return
        if not fields:
            return
        with self.edit():
            section['fields'].extend(fields)
        self.selected = fields[0]
        self.message.text = ''
        self.show()

    def insert_section(self, section_id):
        try:
            with self.edit():
                self.selected = self.draft.insert_section(section_id)
        except TemplateError as error:
            self.message.text = str(error)
            return
        self.message.text = ''
        self.show()

    def duplicate(self, items, item):
        try:
            copy = self.draft.duplicate(item, manual_student=True)
        except TemplateError as error:
            self.message.text = str(error)
            return
        with self.edit():
            items.insert(items.index(item) + 1, copy)
        self.selected = copy
        self.message.text = ''
        fields = item.get('fields', [item])
        notices = []
        if any(f.get('role') for f in fields):
            notices.append('항목 역할과 도식 연결은 원본에만 유지됩니다.')
        if any(f['type'] == 'linked' for f in fields):
            notices.append('학생 정보 자동 표시 항목은 직접 입력하는 장문형으로 복제했습니다.')
        if notices:
            ui.notify(' '.join(notices), type='info')
        self.show()

    def add_section(self):
        self.add(self.draft.sections, new_section())

    def add_field(self, section):
        if self.draft.is_fixed(section):
            return
        self.add(section['fields'], new_field())

    def add(self, items, item):
        if len(self.draft.fields()) >= 200 or len(items) >= 200:
            self.message.text = '섹션과 항목은 각각 200개까지 추가할 수 있습니다.'
            return
        with self.edit():
            items.append(item)
        self.selected = item
        self.show()
