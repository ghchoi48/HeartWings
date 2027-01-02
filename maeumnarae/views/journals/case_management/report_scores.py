"""기존 평가 문자열과 같은 값을 제공하는 변화 그래프 편집기."""

from dataclasses import dataclass, replace

from nicegui import ui

from maeumnarae.services.case_management.closing_render import graph
from maeumnarae.services.case_management.report_scores import (
    ScoreLine, parse_scores, score_bounds, score_error, serialize_scores,
)
from maeumnarae.views.shared.confirm_dialog import confirm_discard


def row_button(icon, title, action):
    button = ui.button(icon=icon, on_click=action).props(f'flat dense aria-label="{title}"').tooltip(title)
    # 마우스로 다른 행을 지울 때 입력 중이던 요소의 포커스를 빼앗지 않는다.
    button.on('mousedown.prevent', js_handler='() => {}')
    if icon == 'delete_outline':
        # 서버가 확인 창을 열기 전에 같은 입력 요소와 선택 범위를 웹뷰에만 기억한다.
        button.on('click.capture', js_handler="""event => {
            const row = event.currentTarget.closest('.score-row,.repeat-row');
            const list = row.parentElement, input = document.activeElement;
            const next = row.nextElementSibling || row.previousElementSibling;
            const fallback = next?.querySelector('textarea,input') || list.nextElementSibling;
            const start = input.selectionStart, end = input.selectionEnd;
            list.restoreRowFocus = () => {
                const target = input.isConnected && input !== document.body ? input : fallback;
                if (!target?.isConnected) return;
                target.focus({preventScroll:true});
                if (target === input && start != null) target.setSelectionRange(start,end);
            };
        }""")
    return button


async def confirm_row(row, filled):
    confirmed = not filled or await confirm_discard('이 행에 입력한 내용도 함께 삭제합니다.',
                                                     title='행을 삭제할까요?', confirm_text='삭제', cancel_text='취소')
    if not row.is_deleted:
        ui.run_javascript(f"""requestAnimationFrame(() => {{
            const list = document.getElementById('c{row.parent_slot.parent.id}');
            list?.restoreRowFocus?.();
            if (list) delete list.restoreRowFocus;
        }})""")
    return confirmed


@dataclass
class Point:
    line: ScoreLine
    row: ui.row
    label: ui.input
    score: ui.input
    up: ui.button
    down: ui.button

    def values(self):
        return self.line, self.label.value or '', self.score.value or ''


class ScoreEditor:
    def __init__(self, title, text, table):
        self.table = table
        self.handlers = []
        self.criteria = None
        self.points = []
        self.value = text
        with ui.row().classes('w-full gap-2 items-center'):
            ui.label(title).classes('font-medium')
            ui.space()
            self.toggle = ui.button('원문 편집', on_click=self.switch).props('flat dense')
        self.note = ui.label().classes('text-sm empty:hidden')
        self.raw = ui.textarea('점수 원문', value=text).props('outlined rows=6').classes('w-full')
        self.raw.on_value_change(self.edit_raw)
        with ui.column().classes('w-full gap-2') as self.grid:
            self.rows = ui.column().classes('w-full gap-2')
            ui.button('점수 행 추가', icon='add', on_click=lambda: self.add(focus=True)).props('flat dense')
        self.warning = ui.label().props('role=status').classes('text-sm font-medium empty:hidden')
        self.plot = ui.html('').classes('w-full break-all')
        lines = parse_scores(text)
        self.show(lines if lines is None or len(lines) <= 100 else None)

    def on_value_change(self, changed):
        self.handlers.append(changed)

    def bind_criteria(self, criteria):
        self.criteria = criteria
        if criteria:
            criteria.on_value_change(self.render)
        self.render()

    def show(self, lines):
        self.raw.set_visibility(lines is None)
        self.grid.set_visibility(lines is not None)
        self.toggle.text = '표로 편집' if lines is None else '원문 편집'
        self.rows.clear()
        self.points.clear()
        if lines is None:
            self.note.text = '원문을 그대로 유지합니다. 한 줄에 한 항목씩 입력하세요. 예) 1회기 = 0'
            self.raw.value = self.value
        else:
            for line in lines or [ScoreLine()]:
                self.add(line)
            self.order_buttons()
        self.render()

    def switch(self):
        if self.raw.visible:
            lines = parse_scores(self.value)
            if lines is None:
                self.warning.text = '표로 바꿀 수 없는 줄이 있습니다. 원문을 확인하세요.'
                return
            self.show(lines)
        else:
            self.show(None)
        for handler in self.handlers:
            handler()

    def edit_raw(self, event):
        if self.raw.visible:
            self.update(event.value or '')

    def update(self, value):
        different = value != self.value
        self.value = value
        self.render()
        if different:
            for handler in self.handlers:
                handler()

    def edit_table(self):
        self.update(serialize_scores(p.values() for p in self.points))

    def render(self):
        criteria = self.criteria.value if self.criteria else ''
        bounds = score_bounds(criteria or '')
        if self.grid.visible:
            self.note.text = '회기나 날짜를 직접 입력할 수 있습니다. 빈 점수는 미평가입니다.'
            if bounds:
                self.note.text += (f' 점수 범위 {bounds[0]}~{bounds[1]}' if bounds[1] != 2**31 - 1
                                   else ' 횟수는 0 이상입니다.')
        self.error = ''
        if self.grid.visible:
            entries = ((p.label.value or '', p.score.value or '') for p in self.points)
        else:
            lines = parse_scores(self.value)
            entries = ((line.label, line.score) for line in lines or ())
        for i, (label, raw) in enumerate(entries, 1):
            reason = score_error(label, raw, bounds)
            if reason:
                self.error = f'{i}행 · {reason}'
                break
        self.warning.text = self.error
        axis = bounds if bounds and bounds[1] != 2**31 - 1 else None
        self.plot.set_content(graph(self.value, bounds=axis, editing=self.grid.visible))

    def add(self, line=ScoreLine(), *, focus=False):
        with self.rows, ui.row().classes('score-row w-full items-center gap-2') as row:
            label = ui.input('회기 또는 날짜', value=line.label).props('outlined dense').classes('min-w-0 w-full')
            with label.add_slot('append'):
                with row_button('event', '상담 회기 선택', None):
                    menu = ui.menu().classes('max-h-64')
                    menu.on('before-show', lambda: self.sessions(menu, label))
            score = ui.input('점수', value=line.score, placeholder='미평가').props('outlined dense').classes(
                'min-w-0 w-full')
            with ui.row().classes('no-wrap gap-1 justify-end'):
                up = row_button('arrow_upward', '위로 이동', lambda: self.move(point, -1))
                down = row_button('arrow_downward', '아래로 이동', lambda: self.move(point, 1))
                row_button('delete_outline', '점수 행 삭제', lambda: self.remove(point))
        label.bind_label_from(score, 'value', lambda value: '* 회기 또는 날짜' if (value or '').strip() else '회기 또는 날짜')
        point = Point(line, row, label, score, up, down)
        self.points.append(point)
        label.on_value_change(self.edit_table)
        score.on_value_change(self.edit_table)
        if focus:
            self.order_buttons()
            label.run_method('focus')

    async def sessions(self, menu, label):
        menu.clear()
        with menu:
            ui.label('회기를 불러오는 중…').classes('p-3')
        options = await self.table.sessions() if self.table.sessions else {}
        if menu.is_deleted:
            return
        menu.clear()
        with menu:
            if not options:
                ui.label('선택할 완료 회기가 없습니다. 직접 입력해 주세요.').classes('p-3')
            for name in options.values():
                ui.menu_item(name, on_click=lambda s=name: label.set_value(s))

    def order_buttons(self):
        for index, point in enumerate(self.points):
            point.up.set_enabled(index > 0)
            point.down.set_enabled(index + 1 < len(self.points))

    def move(self, point, step):
        target = self.points.index(point) + step
        if 0 <= target < len(self.points):
            # 줄바꿈은 관측값이 아닌 줄의 위치에 속한다. 마지막 개행 유무도 유지한다.
            other = self.points[target]
            point.line, other.line = (replace(point.line, ending=other.line.ending),
                                      replace(other.line, ending=point.line.ending))
            self.points.remove(point)
            self.points.insert(target, point)
            point.row.move(self.rows, target)
            self.order_buttons()
            self.edit_table()

    async def remove(self, point):
        _, label, score = point.values()
        if await confirm_row(point.row, label.strip() or score.strip()) and not point.row.is_deleted:
            if point is self.points[-1] and len(self.points) > 1:
                previous = self.points[-2]
                previous.line = replace(previous.line, ending=point.line.ending)
            self.points.remove(point)
            point.row.delete()
            self.order_buttons()
            self.edit_table()
