"""목록별 할 일과 완료 내역, 기한·우선순위를 관리한다."""

from datetime import datetime

from nicegui import run, ui

from maeumnarae.core.dates import KST, today_kst
from maeumnarae.widgets.base import BuiltinWidget

from maeumnarae.core.database import DatabaseError

PRIORITIES = {'high': '높음', 'normal': '보통', 'low': '낮음'}


class TodoList(BuiltinWidget):
    kind = 'todo'
    title = '할 일'
    icon = 'checklist'

    size = (8, 10)
    topics = ('todo',)
    initial_load = 'reload'

    def __init__(self, context):
        super().__init__(context)
        self.repository = context.home
        self.instance_id = context.instance_id
        self.busy = False
        self.loading = False
        self.selected = None
        self.rows = {}
        self.loaded_version = None
        self.generation = 0

    def build_header_actions(self):
        self.selector = ui.select({}, on_change=self.select).props(
            'dense borderless aria-label="할 일 목록"').classes('todo-list-select')
        with ui.button(icon='more_horiz').props('flat round dense aria-label="목록 관리"'):
            with ui.menu():
                ui.menu_item('목록 만들기', on_click=self.new_list)
                ui.menu_item('목록 수정', on_click=self.edit_list)
        self.add_button = ui.button(icon='add', on_click=self.toggle_input).props(
            'flat round dense aria-label="새 할 일 입력" aria-expanded=false')

    def toggle_input(self):
        show = not self.entry.visible
        self.entry.set_visibility(show)
        self.add_button.props(f'aria-expanded={str(show).lower()}')
        if show:
            self.input.run_method('focus')

    def build(self) -> None:
        with ui.column().classes('w-full gap-3 flex-nowrap') as self.body:
            with ui.row().classes('todo-controls w-full items-center flex-nowrap gap-2') as self.entry:
                self.input = ui.input(placeholder='내용을 입력하세요').props(
                    'outlined prefix="새 할 일" aria-label="새 할 일" maxlength=300').classes('widget-field flex-1 min-w-32')
                self.input.on('keydown.enter', self.add)
                ui.button(icon='check', on_click=self.add).props('round flat dense aria-label="할 일 추가"').classes('shrink-0')
            self.entry.set_visibility(False)
            self.summary = ui.label().classes('todo-summary text-xs text-slate-500')
            self.items = ui.column().classes('todo-detail w-full gap-1')
            with ui.expansion('완료한 할 일 (0)', icon='task_alt').props('dense').classes('todo-detail w-full') as self.completed:
                self.history = ui.column().classes('w-full gap-1')

    async def reload(self):
        version = self.repository.database.topic_versions(self.topics)
        if version == self.loaded_version:
            return
        generation = self.generation
        try:
            state = await run.io_bound(self.repository.todo_state, self.instance_id)
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
            return
        if self.body.is_deleted or self.generation != generation:
            return
        self.render(state)
        self.loaded_version = version

    def render(self, state):
        self.loading = True
        try:
            self.selected = state['selected_todo_list']
            options = {entry['id']: entry['name'] for entry in state['todo_lists']}
            if self.selector.options != options or self.selector.value != self.selected:
                self.selector.set_options(options, value=self.selected)
        finally:
            self.loading = False
        items = [item for item in state['todos'] if item.get('list_id', 1) == self.selected]
        pending = sorted((item for item in items if not item['done']), key=lambda item: (
            {'high': 0, 'normal': 1, 'low': 2}[item.get('priority', 'normal')], item.get('due_date') or '9999', -item['id']))
        done = sorted((item for item in items if item['done']),
                      key=lambda item: (item.get('completed_at', ''), item['id']), reverse=True)
        self.summary.text = f'남은 할 일 {len(pending)}개 · 완료 {len(done)}개'
        self.completed.text = f'완료한 할 일 ({len(done)})'
        today = today_kst().isoformat()
        visible = {item['id']: item for item in items}
        for key, (old, day, element) in list(self.rows.items()):
            if old != visible.get(key) or day != today:
                element.delete()
                del self.rows[key]
        for container, group, empty in ((self.items, pending, '남은 할 일이 없습니다.'),
                                        (self.history, done, '완료한 할 일이 없습니다.')):
            with container:
                if not group:
                    if not container.default_slot.children:
                        ui.label(empty).classes('text-sm text-slate-400')
                    continue
                children = container.default_slot.children
                if children and isinstance(children[0], ui.label):
                    children[0].delete()
                for index, item in enumerate(group):
                    key = item['id']
                    if key not in self.rows:
                        self.rows[key] = (item, today, self.row(item))
                    element = self.rows[key][2]
                    if children[index] is not element:
                        element.move(container, index)

    def row(self, item):
        due = item.get('due_date', '')
        overdue = due and not item['done'] and due < today_kst().isoformat()
        priority = item.get('priority', 'normal')
        with ui.column().classes('w-full gap-0 border-b border-slate-100 pb-2') as row:
            with ui.row().classes('w-full items-center flex-nowrap gap-1 overflow-x-auto'):
                ui.checkbox(value=bool(item['done']), on_change=lambda e: self.change(
                    self.repository.complete_todo, item['id'], e.value)).props(
                        'aria-label="할 일 완료"').classes('shrink-0')
                title = ui.input(value=item['title']).props(
                    'dense borderless maxlength=300 aria-label="할 일 내용 수정"').classes(
                        'flex-1 min-w-0' + (' line-through text-slate-400' if item['done'] else ''))
                saving_title = False

                async def save_title():
                    nonlocal saving_title
                    value = (title.value or '').strip()
                    if saving_title or self.busy or value == item['title']:
                        return
                    if not value:
                        title.value = item['title']
                        ui.notify('할 일 내용을 입력해 주세요.', type='warning')
                        return
                    saving_title = True
                    try:
                        await self.update_details(item, title=value)
                    finally:
                        saving_title = False

                def cancel_title():
                    title.value = item['title']

                title.on('keydown.enter', save_title)
                title.on('blur', save_title)
                title.on('keydown.escape', cancel_title)
                with ui.chip(PRIORITIES[priority],
                             color={'high': 'red-1', 'normal': 'app-primary-soft', 'low': 'grey-2'}[priority],
                             text_color={'high': 'red-9', 'normal': 'primary', 'low': 'grey-8'}[priority]).props(
                        'dense clickable aria-label="우선순위 수정"').classes('shrink-0').tooltip('우선순위 수정'):
                    with ui.menu():
                        for value, label in PRIORITIES.items():
                            ui.menu_item(label, on_click=lambda value=value: self.update_details(
                                item, priority=value))
                with ui.button(due or '기한 없음', color='negative' if overdue else None).props(
                        'flat dense size=sm no-caps aria-label="기한 수정"').classes('text-sm shrink-0').tooltip(
                        '기한 지남 · 기한 수정' if overdue else '기한 수정'):
                    with ui.menu().classes('field-picker date-picker') as due_menu:
                        async def set_due(value):
                            due_menu.close()
                            await self.update_details(item, due_date=value or '')

                        ui.date(value=due or None, on_change=lambda e: set_due(e.value)).props('mask=YYYY-MM-DD minimal flat')
                        with ui.row().classes('picker-actions'):
                            ui.button('기한 없음', on_click=lambda: set_due('')).props('outline')
                            ui.button('오늘', on_click=lambda: set_due(today_kst().isoformat()))
                ui.button(icon='close', on_click=lambda: self.change(self.repository.delete_todo, item['id'])).props(
                    'flat round size=sm aria-label="할 일 삭제"').classes('shrink-0')
            if item.get('completed_at'):
                date = datetime.fromisoformat(item['completed_at']).astimezone(KST)
                ui.label(f'{date:%m/%d %H:%M} 완료').classes('text-xs text-slate-400 pl-3')
        return row

    async def update_details(self, item, *, title=None, due_date=None, priority=None):
        old = (item['title'], item.get('due_date', ''), item.get('priority', 'normal'))
        fields = (old[0] if title is None else title, old[1] if due_date is None else due_date,
                  old[2] if priority is None else priority)
        if fields != old:
            await self.change(self.repository.edit_todo, item['id'], *fields, self.instance_id)

    async def select(self, event):
        if self.loading or event.value is None or event.value == self.selected:
            return
        await self.change(self.repository.select_todo_list, event.value, self.instance_id)

    def new_list(self):
        with ui.dialog() as dialog, ui.card().classes('w-80 max-w-full'):
            ui.label('새 할 일 목록').classes('text-lg font-bold')
            name = ui.input('목록 이름').props('outlined maxlength=60').classes('w-full')
            async def save():
                if await self.change(self.repository.add_todo_list, name.value or '', self.instance_id):
                    dialog.close()
            name.on('keydown.enter', save)
            with ui.row():
                ui.button('취소', on_click=dialog.close).props('flat')
                ui.button('만들기', on_click=save)
        dialog.open()

    def edit_list(self):
        list_id = self.selected
        if list_id is None or self.busy:
            return
        with ui.dialog() as dialog, ui.card().classes('w-80 max-w-full'):
            ui.label('할 일 목록 수정').classes('text-lg font-bold')
            name = ui.input('목록 이름', value=self.selector.options[list_id]).props(
                'outlined maxlength=60').classes('w-full')

            async def save():
                if await self.change(self.repository.edit_todo_list, list_id, name.value or ''):
                    dialog.close()

            async def delete():
                if await self.change(self.repository.delete_todo_list, list_id):
                    dialog.close()

            name.on('keydown.enter', save)
            with ui.row().classes('w-full justify-end'):
                ui.button('취소', on_click=dialog.close).props('flat')
                ui.button('저장', on_click=save)
            ui.separator()
            ui.label('목록을 삭제하면 포함된 할 일과 완료 내역도 모두 삭제됩니다.').classes('text-sm text-slate-500')
            ui.label('마지막 목록을 삭제하면 빈 기본 목록이 생성됩니다.').classes('text-xs text-slate-500')
            confirm = ui.checkbox('이 목록과 할 일을 삭제하겠습니다.')
            ui.button('목록 삭제', icon='delete', color='negative', on_click=delete).props(
                'flat').bind_enabled_from(confirm, 'value')
        dialog.open()

    async def add(self):
        if self.selected is not None:
            await self.change(self.repository.add_todo, self.input.value or '', self.selected,
                              '', 'normal', clear=True)

    async def change(self, action, *args, clear=False):
        if self.busy:
            return False
        self.busy = True
        self.generation += 1
        version, = self.repository.database.topic_versions(self.topics)
        self.selector.disable()
        self.body.classes(add='pointer-events-none opacity-60')
        try:
            state = await run.io_bound(action, *args)
            if self.body.is_deleted:
                return True
            if clear:
                self.input.value = ''
            if state is None:
                self.loaded_version = None
                await self.reload()
            else:
                self.render(state)
                self.loaded_version = (version + 1,)
            return True
        except (DatabaseError, ValueError) as error:
            ui.notify(str(error), type='negative')
            self.loaded_version = None
            self.rows.clear()
            self.items.clear()
            self.history.clear()
            await self.reload()
            return False
        finally:
            self.selector.enable()
            self.body.classes(remove='pointer-events-none opacity-60')
            self.busy = False
