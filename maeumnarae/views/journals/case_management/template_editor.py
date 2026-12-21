"""섹션과 항목을 선택해 편집한다. 드래그 이벤트에는 화면 안의 위치 번호만 사용한다."""

from functools import partial

from nicegui import ui

from maeumnarae.services.case_management.templates import TYPES, TemplateError, named, new_field, new_section
from maeumnarae.views.shared.confirm_dialog import confirm_discard

CSS = '''
.template-book { --rule:color-mix(in srgb,currentColor 17%,transparent); overflow-wrap:anywhere; }
.template-book .form-split { display:grid; grid-template-columns:minmax(17rem, 40%) 1fr; width:100%;
    min-height:0; flex:1; border-top:1px solid var(--rule); }
.form-split > * { overflow:auto; padding:1rem; min-width:0; }
.form-split .form-index { border-right:1px solid var(--rule); }
.form-index .form-row { width:100%; align-items:center; gap:.25rem; flex-wrap:nowrap;
    border-radius:.5rem; padding:.15rem .3rem; }
.form-index .form-row:hover { background:color-mix(in srgb,currentColor 5%,transparent); }
.form-index .form-row.selected { background:color-mix(in srgb,var(--q-primary) 13%,transparent);
    box-shadow:inset 3px 0 var(--q-primary); }
.form-index .form-row .q-btn { text-align:left; text-transform:none; }
.form-index .form-row .q-btn__content { overflow-wrap:anywhere; }
.template-book :focus-visible { outline:2px solid var(--q-primary); outline-offset:2px; }
@media(max-width:740px) {
    .template-book .form-split { grid-template-columns:1fr; grid-template-rows:30% 1fr; }
    .form-split .form-index { border-bottom:1px solid var(--rule); border-right:0; }
    .form-split > * { padding:.5rem; }
}
'''


def text_input(data, key, label, *, long=False, changed=None):
    def update(event):
        data[key] = event.value or ''
        if changed:
            changed(data[key])
    box = ui.textarea if long else ui.input
    props = 'autogrow maxlength=1000' if long else 'maxlength=200'
    return box(label, value=data.get(key, ''), on_change=update).props('outlined dense ' + props).classes('w-full')


def action(icon, title, callback):
    return ui.button(icon=icon, color=None, on_click=callback).props(
        f'flat dense round aria-label="{title}"').tooltip(title)


class TemplateEditor:
    def __init__(self, draft, message):
        self.draft, self.message = draft, message
        self.selected = draft.sections[0]['fields'][0]
        with ui.row().classes('w-full px-5 items-start gap-3'):
            text_input(draft.data, 'name', '서식 이름').classes('flex-1 min-w-40')
            text_input(draft.data, 'description', '설명 (선택)', long=True).props('rows=1', remove='autogrow').classes('flex-1 min-w-40')
        with ui.element('div').classes('form-split'):
            self.index = ui.column().classes('form-index gap-1')
            self.details = ui.column().classes('gap-4')
        self.show()

    def show(self):
        self.index.clear()
        with self.index:
            with ui.row().classes('w-full items-center justify-between'):
                ui.label('서식 구성').classes('font-bold text-lg')
                ui.button('섹션 추가', icon='add', on_click=self.add_section).props('outline dense')
            ui.label('손잡이를 끌거나 항목 설정에서 화살표로 이동하세요.').classes('text-sm mb-2')
            self.rows = []
            for section in self.draft.sections:
                self.row(section, self.draft.sections)
                for field in section['fields']:
                    self.row(field, section['fields'])
                ui.button('항목 추가', icon='add', on_click=partial(self.add_field, section)).props(
                    'flat dense').classes('ml-7')
        self.select(self.selected)
        # 긴 서식에서도 이동하거나 추가한 항목이 화면에 남게 한다.
        with self.index:
            ui.run_javascript(f'''requestAnimationFrame(() => document.getElementById("c{self.index.id}")
                ?.querySelector(".selected")?.scrollIntoView({{block:"nearest"}}))''')

    def row(self, item, items):
        number = len(self.rows)
        section = 'fields' in item
        with ui.row().classes('form-row') as row:
            if not section:
                row.classes('pl-6')
            else:
                row.classes('font-bold mt-2')
            grip = ui.icon('drag_indicator').props('draggable=true').classes('cursor-grab')
            grip.on('dragstart', js_handler=f'''event => {{
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.setData('application/x-maeumnarae-row', '{number}');
            }}''')
            row.on('dragover', js_handler='event => event.preventDefault()')
            row.on('drop', lambda e: self.drop(e.args, number), js_handler='''event => {
                event.preventDefault();
                const id = event.dataTransfer.getData('application/x-maeumnarae-row');
                if (/^[0-9]+$/.test(id)) emit(Number(id));
            }''')
            title = ui.button(item.get('title', item.get('label')) or '이름 없음', color=None,
                              on_click=partial(self.select, item)).props('flat dense align=left').classes('flex-1 min-w-0')
            if not section:
                ui.label(TYPES[item['type']]).classes('text-xs opacity-75')
        self.rows.append((item, items, row, title))

    def select(self, item):
        self.selected = item
        self.details.clear()
        for other, items, row, title in self.rows:
            row.classes(remove='selected')
            if other is not item:
                continue
            row.classes(add='selected')
            section = 'fields' in item
            index = items.index(item)
            with self.details:
                with ui.row().classes('w-full items-center gap-2'):
                    ui.label('섹션 설정' if section else '항목 설정').classes('text-lg font-bold')
                    ui.space()
                    for step, icon, name in [(-1, 'arrow_upward', '위로 이동'), (1, 'arrow_downward', '아래로 이동')]:
                        action(icon, name, partial(self.move, items, index, items, index + step)).set_enabled(
                            0 <= index + step < len(items))
                    action('delete_outline', '섹션 삭제' if section else '항목 삭제', partial(self.remove, items, item))
                text_input(item, 'title' if section else 'label', '섹션 이름' if section else '항목 이름',
                           changed=lambda value, button=title: button.set_text(value or '이름 없음'))
                if section:
                    ui.button('이 섹션에 항목 추가', icon='add', on_click=partial(self.add_field, item)).props('outline')
                else:
                    self.properties(item, items, index)

    def properties(self, field, items, index):
        def relocate(event):
            target = self.draft.sections[event.value]['fields']
            if target is not items:
                self.move(items, index, target, len(target))

        with ui.row().classes('w-full gap-2'):
            sections = {i: s['title'] or '이름 없음' for i, s in enumerate(self.draft.sections)}
            current = next(i for i, s in enumerate(self.draft.sections) if s['fields'] is items)
            ui.select(sections, label='소속 섹션', value=current, on_change=relocate).props(
                'dense outlined').classes('flex-1 min-w-36')
            ui.select(TYPES, label='입력 형식', value=field['type'],
                      on_change=lambda e: self.change_type(field, e.value)).props('dense outlined').classes('flex-1 min-w-36')
        text_input(field, 'hint', '작성 안내 문구', long=True)
        with ui.row().classes('w-full gap-2'):
            for key, title in [('required', '필수'), ('printable', '출력에 포함'), ('searchable', '통합검색에 포함')]:
                if key == 'searchable' and field['type'] in ('linked', 'hypotheses'):
                    continue
                ui.checkbox(title, value=field.get(key, key == 'printable'),
                            on_change=lambda e, k=key: field.update({k: e.value}))
        if field['type'] == 'linked':
            ui.label('작성할 때 학생 이름과 학년도, 학년·반·번호가 자동으로 표시됩니다. 서식 파일에는 포함되지 않습니다.')
        if field['type'] in ('single', 'multiple', 'table'):
            self.options(field)
        if field['type'] in ('scale', 'number'):
            with ui.row().classes('w-full'):
                for key, label in [('minimum', '최솟값'), ('maximum', '최댓값')]:
                    ui.number(label, value=field.get(key), step=1,
                              on_change=lambda e, k=key: field.update({
                                  k: int(e.value) if e.value is not None and float(e.value).is_integer() else e.value})
                              ).props('dense outlined').classes('flex-1 min-w-32')
        self.condition(field)

    def options(self, field):
        table = field['type'] == 'table'
        name = '표 열' if table else '선택지'
        options = field['columns' if table else 'choices']

        def add():
            if len(options) < 200:
                options.append(named(f'{name} {len(options) + 1}'))
                self.select(field)

        def remove(option):
            if self.draft.referenced(field, option):
                self.message.text = '이 선택지를 사용하는 표시 조건을 먼저 해제하세요.'
                return
            options.remove(option)
            self.select(field)

        with ui.row().classes('w-full items-center justify-between'):
            ui.label(name).classes('font-semibold')
            ui.button(name + ' 추가', icon='add', on_click=add).props('flat dense').set_enabled(len(options) < 200)
        for i, option in enumerate(options):
            with ui.row().classes('w-full items-center gap-2'):
                text_input(option, 'label', f'{name} {i + 1}').classes('flex-1 min-w-0')
                action('remove_circle_outline', name + ' 삭제', partial(remove, option)).set_enabled(len(options) > 1)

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
            ui.select(options(sources[rule['field_id']]), label='이 값을 선택하면 표시', value=rule['equals'],
                      on_change=lambda e: rule.update(equals=e.value)).props('outlined dense').classes('w-full')

    def change_type(self, field, kind):
        if kind == field['type']:
            return
        if kind in ('single', 'multiple') and field['type'] in ('single', 'multiple'):
            field['type'] = kind
            self.show()
            return
        if self.draft.referenced(field):
            self.message.text = '이 항목을 사용하는 표시 조건을 먼저 해제하세요.'
            self.select(field)
            return
        for key in ('choices', 'columns', 'minimum', 'maximum', 'max_length'):
            field.pop(key, None)
        field['type'] = kind
        if kind in ('single', 'multiple'):
            field['choices'] = [named('선택지 1'), named('선택지 2')]
        elif kind == 'table':
            field['columns'] = [named('열 1'), named('열 2')]
        elif kind == 'scale':
            field.update(minimum=1, maximum=5)
        elif kind in ('linked', 'hypotheses'):
            field['searchable'] = False
        self.show()

    def drop(self, source, destination):
        if type(source) is not int or not 0 <= source < len(self.rows) or source == destination:
            return
        item, items, *_ = self.rows[source]
        target, targets, *_ = self.rows[destination]
        if 'fields' in item and 'fields' not in target:
            return
        if 'fields' not in item and 'fields' in target:
            targets = target['fields']
            position = len(targets) - int(items is targets)
        else:
            position = targets.index(target)
        self.move(items, items.index(item), targets, position)

    def move(self, items, index, targets, position):
        try:
            item = items[index]
            self.draft.move(items, index, targets, position)
            self.selected = item
            self.message.text = ''
        except TemplateError as error:
            self.message.text = str(error)
        self.show()

    async def remove(self, items, item):
        if 'fields' in item and item['fields'] and not await confirm_discard(
                '이 섹션과 안에 있는 모든 항목을 삭제할까요?', confirm_text='섹션 삭제'):
            return
        if self.details.is_deleted:
            return
        try:
            self.draft.remove(items, item)
        except TemplateError as error:
            self.message.text = str(error)
            return
        self.selected = self.draft.sections[0] if self.draft.sections else None
        self.show()

    def add_section(self):
        self.add(self.draft.sections, new_section())

    def add_field(self, section):
        self.add(section['fields'], new_field())

    def add(self, items, item):
        if len(self.draft.fields()) >= 200 or len(items) >= 200:
            self.message.text = '섹션과 항목은 각각 200개까지 추가할 수 있습니다.'
            return
        items.append(item)
        self.selected = item
        self.show()
