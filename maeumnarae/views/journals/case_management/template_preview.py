"""서식 편집용 미리보기. 임시 입력은 각 화면의 컨트롤 안에서만 유지한다."""

from functools import partial

from nicegui import ui

from maeumnarae.core.report_forms import FormField, ReportForm
from maeumnarae.views.journals.case_management.report_fields import field_control


def input_spec(item):
    # 이름을 지우고 다시 입력하는 동안에도 원래 입력란을 보여 준다.
    data = dict(item, label=item['label'].strip() or '이름 없음')
    for key in ('choices', 'columns'):
        if key in item:
            data[key] = [dict(o, label=o['label'].strip() or '이름 없음') for o in item[key]]
    return FormField.model_validate(data)


class PreviewCard:
    def __init__(self, preview, item):
        self.item = item
        self.preview = preview
        self.spec = self.control = None
        self.section = 'fields' in item
        with ui.column().classes('form-card w-full gap-2') as self.box:
            if self.section:
                self.box.classes('section')
            with ui.element('button').props('type=button').classes('form-preview-title').on(
                    'click', partial(preview.pick, item, True)) as self.button:
                self.title = ui.label().classes('font-semibold')
                self.flags = ui.label().classes('text-sm empty:hidden')
            self.hint = ui.label().classes('text-sm whitespace-pre-wrap empty:hidden')
            self.hidden_note = ui.label('표시 조건이 맞지 않아 편집 중에만 보입니다.').classes('text-sm')
            if not self.section:
                self.body = ui.column().classes('w-full gap-2 min-w-0')
                self.box.on('click.capture', partial(preview.pick, item, False), js_handler="""event => {
                    if (!event.target.closest('.form-preview-title') && !event.currentTarget.matches('.active')) emit();
                }""")
        self.update()

    def update(self):
        item = self.item
        title = item.get('title' if self.section else 'label') or '이름 없음'
        self.title.text = f'* {title}' if item.get('required') else title
        self.hint.text = item.get('description' if self.section else 'hint', '')
        flags = []
        if not item.get('printable', True):
            flags.append('출력 제외')
        if item.get('detailed'):
            flags.append('상세 접수')
        if item.get('show_when'):
            flags.append('조건부 표시')
        self.flags.text = ' · '.join(flags)

    def refresh_control(self):
        if self.section:
            return
        try:
            spec = input_spec(self.item)
        except ValueError:
            self.body.clear()
            self.control = self.spec = None
            with self.body:
                ui.label('항목 설정을 확인하면 입력란이 표시됩니다.').classes('text-sm')
            return
        old = self.spec
        self.spec = spec
        if old and old.model_copy(update=dict(label=spec.label, hint=spec.hint, printable=spec.printable,
                                              searchable=spec.searchable, show_when=spec.show_when,
                                              required=old.required if spec.type == 'single' else spec.required)) == spec:
            return
        value = spec.initial_choice
        if old and old.type == spec.type and old.initial_choice == spec.initial_choice and spec.type != 'linked':
            value = self.control.value
            if spec.type == 'single' and value not in spec.options:
                value = spec.initial_choice
            if spec.type == 'multiple':
                value = [key for key in value if key in spec.options]
            if spec.type == 'scale' and value is not None:
                if not spec.minimum <= value <= spec.maximum or (value - spec.minimum) % spec.step:
                    value = None
        elif spec.type == 'table':
            value = [{}]
        elif spec.type == 'linked':
            value = '작성할 때 학생 정보가 표시됩니다.'
        self.body.clear()
        with self.body:
            closing = spec.role if spec.role in ('plans', 'outcomes', 'custom') else False
            self.control = field_control(spec, value, closing=closing)
        if spec.type in ('single', 'multiple', 'checkbox'):
            self.control.on_value_change(self.preview.visibility)


class TemplatePreview:
    def __init__(self, draft, pick):
        self.draft = draft
        self.pick = pick
        self.cards = {}
        self.selected = self.form = None
        with ui.column().classes('form-canvas gap-3') as self.pane:
            ui.label('작성 미리보기').classes('text-lg font-bold')
            ui.label('입력한 예시는 저장되지 않습니다. 항목 이름을 누르면 속성을 편집할 수 있습니다.').classes('text-sm')
            self.name = ui.label().classes('text-lg font-semibold')
            self.description = ui.label().classes('text-sm whitespace-pre-wrap empty:hidden')
            self.stack = ui.column().classes('w-full gap-3')
        self.heading()

    def heading(self):
        self.name.text = self.draft.data['name'] or '이름 없는 서식'
        self.description.text = self.draft.data.get('description', '')

    def sync(self):
        # 항목을 옮겨도 작성해 본 값과 입력 요소를 유지한다. DOM을 직접 재배치하지 않는다.
        items = list(self.draft.items())
        for key in self.cards.keys() - {id(item) for item in items}:
            self.cards.pop(key).box.delete()
        with self.stack:
            for i, item in enumerate(items):
                key = id(item)
                if key not in self.cards:
                    self.cards[key] = PreviewCard(self, item)
                card = self.cards[key]
                card.update()
                card.refresh_control()
                if self.stack.default_slot.children[i] is not card.box:
                    card.box.move(self.stack, i)
        self.conditions()

    def conditions(self):
        self.form = None
        if any(i.get('show_when') for i in self.draft.items()):
            try:
                self.form = ReportForm(template_id='preview', template_version=1, name='미리보기',
                                       kind=self.draft.data['kind'], sections=self.draft.sections)
            except ValueError:
                # 빈 섹션 등 편집 도중의 미완성 서식도 계속 편집할 수 있다.
                pass
        self.visibility()

    def visibility(self):
        visible = None
        if self.form:
            values = {card.spec.id: card.control.value for card in self.cards.values()
                      if card.spec and card.spec.type in ('single', 'multiple', 'checkbox')}
            visible = self.form.visible_ids(values)
        for section in self.draft.sections:
            shown = False
            for item in section['fields']:
                card = self.cards[id(item)]
                hidden = visible is not None and item['id'] not in visible
                card.hidden_note.set_visibility(hidden)
                card.box.set_visibility(not hidden or item is self.selected)
                shown |= card.box.visible
            card = self.cards[id(section)]
            card.hidden_note.set_visibility(not shown and bool(section['fields']))
            card.box.set_visibility(shown or section is self.selected or not section['fields'])

    def highlight(self, item):
        for current in (self.selected, item):
            if current is not None and id(current) in self.cards:
                card = self.cards[id(current)]
                active = current is item
                card.box.classes(add='active' if active else None, remove=None if active else 'active')
                card.button.props(f'aria-pressed={str(active).lower()}')
        self.selected = item
        self.visibility()
