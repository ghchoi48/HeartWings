"""세밀한 홈 격자와 위젯 배치 편집."""

from copy import deepcopy
from functools import partial
from pathlib import Path
from random import choice
from uuid import uuid4

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import today_kst
from maeumnarae.views.home import dashboard_layout as layout
from maeumnarae.views.home.widget_host import SharedRequests, WidgetCard, WidgetContext
from maeumnarae.widgets import WIDGETS


class Dashboard(ui.element, component=Path(__file__).resolve().parents[3] / 'resources/home/dashboard.js'):
    def _handle_delete(self):
        self.dispose()
        super()._handle_delete()


WELCOME_MESSAGES = (
    '오늘도 만나서 반가워요.',
    '마음을 잇는 하루를 함께 시작해요.',
    '오늘도 따뜻한 만남이 기다리고 있어요.',
    '선생님의 하루를 응원해요.',
    '잠시 숨을 고르고 하루를 시작해 볼까요?',
    '오늘도 선생님의 따뜻한 마음을 응원해요.',
    '작은 미소로 하루를 열어 보세요.',
    '선생님 자신을 돌보는 시간도 챙겨 주세요.',
    '오늘도 함께할 수 있어 기뻐요.',
    '편안한 마음으로 오늘을 준비해요.',
)


class HomeView:
    def __init__(self, repository, teachers, on_students, *, on_calendar=None, on_open_schedule=None,
                 on_open_linked=None, is_active=None, calendar_window=None, on_goals=None):
        self.repository = repository
        self.teachers = teachers
        self.on_students = on_students
        self.navigation = (on_calendar, on_open_schedule, on_open_linked)
        self.calendar_window = calendar_window
        self.on_goals = on_goals
        self.is_active = is_active or (lambda: True)
        self.welcome_message = choice(WELCOME_MESSAGES)
        self.state = None
        self.cards = {}
        self.requests = SharedRequests()
        self.editing = False
        self.busy = False
        self.serial = 0
        self.columns = None

    def set_counselor_name(self, name: str) -> None:
        name = name.strip()
        self.greeting.text = f'{name + " " if name else ""}선생님, {self.welcome_message}'

    def build(self, counselor_name: str = ''):
        with ui.column().classes('home-workspace w-full'):
            with ui.row().classes('home-heading w-full items-center gap-3'):
                ui.label('오늘의 업무').classes('text-3xl font-bold')
                self.date = ui.label().classes('text-slate-600')
                self.current_day = None
                self.update_date()
                ui.space()
                self.privacy = ui.switch('이름 감추기', value=True, on_change=self.mask_names).props(
                    'dense left-label').classes('name-privacy-toggle')
                self.edit_button = ui.button('위젯 편집', icon='dashboard_customize', on_click=self.toggle_edit).props('outline')
                self.edit_button.disable()
            with self.date:
                with ui.tooltip():
                    ui.label('오늘도, 마음을 잇는 시간').classes('font-bold')
                    self.greeting = ui.label()
                    self.set_counselor_name(counselor_name)
            with ui.row().classes('w-full items-center gap-3') as self.controls:
                self.add_button = ui.button('위젯 추가', icon='add', on_click=self.open_picker).props('outline')
                self.add_button.disable()
                self.add_button.set_visibility(False)
                self.status = ui.label('위젯을 불러오는 중입니다…').classes('text-sm text-slate-500')
            self.empty = ui.label('아직 배치된 위젯이 없습니다. 위젯 편집을 눌러 추가하세요.')
            self.empty.set_visibility(False)
            self.retry = ui.button('다시 불러오기', on_click=self.load)
            self.retry.set_visibility(False)
            self.grid = Dashboard().classes('w-full')
            self.grid._props['maxColumns'] = layout.MAX_COLUMNS
            self.grid.dispose = self.dispose
            self.grid.on('columns', self.change_columns)
            self.grid.on('commit', self.geometry)
            self.grid.on('visibility', self.visibility)
            self.grid.on('cardSize', self.card_size)
            ui.timer(0, self.load, once=True)
            ui.timer(1, self.update_widgets)

    async def load(self):
        try:
            self.state = await run.io_bound(self.repository.dashboard)
            self.retry.set_visibility(False)
            self.render()
        except (DatabaseError, ValueError) as error:
            self.status.text = str(error)
            self.retry.set_visibility(True)

    def toggle_edit(self):
        if not self.busy:
            self.editing = not self.editing
            self.render()

    def dispose(self):
        for card in self.cards.values():
            card.cancel()
        self.cards.clear()
        self.requests.cancel()

    def mask_names(self):
        for card in self.cards.values():
            card.context.hide_names = self.privacy.value

    def update_date(self):
        day = today_kst()
        if self.current_day != day:
            self.current_day = day
            self.date.text = f'{day.year}년 {day.month}월 {day.day}일 {"월화수목금토일"[day.weekday()]}요일'

    def update_widgets(self):
        self.update_date()
        if not self.is_active() and not self.privacy.value:
            self.privacy.value = True
        for card in self.cards.values():
            card.update()

    def visibility(self, event):
        if card := self.cards.get(event.args['id']):
            card.visible = event.args['visible']
            card.update()

    def card_size(self, event):
        if card := self.cards.get(event.args['id']):
            large = bool(event.args['large'])
            if hasattr(card.view, 'set_large'):
                card.view.set_large(large)
            card.update()

    def change_columns(self, event):
        columns = event.args['columns']
        if type(columns) is int and columns in layout.COLUMNS:
            self.columns = columns
            if self.state is not None:
                self.update_grid()

    def update_grid(self):
        if self.columns is None:
            return
        cards = layout.layout_for_columns(self.state['layouts'], self.columns)
        cards = [item for item in cards if item['id'] in self.cards]
        self.grid._props.update(columns=self.columns, layout=cards, editing=self.editing,
                                serial=self.serial, revision=self.state['revision'])
        self.grid.update()

    def render(self):
        settings = self.state.get('goal_options', {})
        instances = {key: kind for key, kind in self.state['instances'].items()
                     if self.editing or not settings.get(key, {}).get('hidden')}
        for ident in self.cards.keys() - instances.keys():
            self.cards.pop(ident).delete()
        with self.grid:
            for ident, kind in instances.items():
                if ident not in self.cards:
                    context = WidgetContext(ident, self.repository, self.teachers, *self.navigation,
                                            self.is_active, self.requests.fetch, calendar_window=self.calendar_window,
                                            hide_names=self.privacy.value, on_goals=self.on_goals,
                                            save_options=partial(self.save_options, ident))
                    self.cards[ident] = WidgetCard(WIDGETS[kind], context, self.remove)
                if kind == 'goals':
                    self.cards[ident].view.configure(settings.get(ident))
                    self.cards[ident].update()
        self.serial += 1
        self.update_grid()
        self.edit_button.text = '편집 완료' if self.editing else '위젯 편집'
        self.edit_button.enable()
        self.controls.set_visibility(self.editing)
        self.add_button.set_visibility(self.editing)
        self.add_button.enable()
        self.empty.set_visibility(not instances)
        self.status.text = '이동 손잡이를 끌거나 방향키로 이동 · 가장자리에서 크기 조절 · 자동 저장'

    def open_picker(self):
        if self.busy or self.state is None or not self.editing:
            return
        with ui.dialog() as dialog, ui.card().classes('w-[480px] max-w-full p-6'):
            ui.label('위젯 추가').classes('text-xl font-bold')
            ui.label('추가한 뒤 제목을 끌어 이동하고 가장자리로 크기를 조절하세요.').classes('text-sm text-slate-500')

            async def add(kind):
                if self.busy or not self.editing:
                    return
                state = deepcopy(self.state)
                ident = uuid4().hex
                state['instances'][ident] = kind
                size = state['sizes'].get(kind, WIDGETS[kind].size)
                for columns, cards in state['layouts'].items():
                    cards.append(layout.first_free(cards, int(columns), size, ident))
                if await self.commit(state):
                    dialog.close()
            with ui.column().classes('w-full gap-2'):
                for kind, widget in WIDGETS.items():
                    ui.button(widget.title, icon=widget.icon, on_click=partial(add, kind)).props(
                        'outline align=left').classes('w-full')
            with ui.row().classes('self-end'):
                ui.button('닫기', on_click=dialog.close).props('flat')
        dialog.open()

    async def geometry(self, event):
        if self.busy or self.state is None:
            return
        try:
            payload = event.args
            if not self.editing or payload['revision'] != self.state['revision']:
                self.render()
                return
            columns, cards = payload['columns'], payload['layout']
            layout.validate(cards, columns, self.state['instances'])
            state = deepcopy(self.state)
            state['layouts'][str(columns)] = cards
            await self.commit(state)
        except (KeyError, TypeError, ValueError):
            ui.notify('배치 정보를 확인해 주세요.', type='negative')
            self.render()

    async def save_options(self, ident, options):
        if not self.editing or self.busy or ident not in self.cards:
            return False
        state = deepcopy(self.state)
        state.setdefault('goal_options', {})[ident] = options
        return await self.commit(state)

    async def remove(self, ident):
        if self.editing and not self.busy and ident in self.cards:
            state = deepcopy(self.state)
            del state['instances'][ident]
            state.get('goal_options', {}).pop(ident, None)
            for columns, cards in state['layouts'].items():
                state['layouts'][columns] = [card for card in cards if card['id'] != ident]
            await self.commit(state)

    async def commit(self, state):
        if self.busy:
            return False
        self.busy = True
        self.edit_button.disable()
        self.add_button.disable()
        self.grid.classes(add='pointer-events-none opacity-60')
        try:
            self.state = await run.io_bound(self.repository.save_dashboard, state)
            return True
        except (DatabaseError, ValueError) as error:
            ui.notify(str(error), type='negative')
            try:
                self.state = await run.io_bound(self.repository.dashboard)
            except DatabaseError:
                pass  # The last acknowledged snapshot is still available locally.
            return False
        finally:
            self.busy = False
            self.grid.classes(remove='pointer-events-none opacity-60')
            self.render()
