"""동일 평가 기준 구간의 그래프와 전체 평가 타임라인."""

from itertools import groupby

from nicegui import run, ui

from maeumnarae.views.shared.confirm_dialog import dialog_host

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.services.case_management.goals import (
    CHANGE_FIELDS, EVALUATORS, GoalHistory, brief, card_value, change_text, compare, criteria_key, criteria_text, measure,
)
from maeumnarae.views.journals.case_management.previous_session import journal_reader


# 동적 속성은 앱 테마와 고정 문구만 참조한다. 상담 원문은 그래프에 전달하지 않는다.
def _color(variable, light, dark):
    return (f"getComputedStyle(document.body).getPropertyValue('--app-{variable}').trim() || "
            f"(document.body.classList.contains('body--dark') ? '{dark}' : '{light}')")


_INK = _color('ink', '#475569', '#e2e8f0')
_SIZE = 'Math.round(parseFloat(getComputedStyle(document.documentElement).fontSize) * .8125) || 13'
_STYLES = {
    'client': ('circle', 'solid', _color('primary-accent', '#0f766e', '#5eead4')),
    'counselor': ('diamond', 'dashed', _color('caution', '#b45309', '#fdba74')),
    'other': ('rect', 'dotted', _color('group', '#7c3aed', '#c4b5fd')),
}
_TOOLTIP = """items => {
    const lines = [items[0]?.axisValue || ''];
    for (const p of items) {
        const n = p.data?.value;
        lines.push(p.seriesName + ' · ' + (n == null ? '미평가' : RESULT));
    }
    return lines.join('\\n');
}"""


def periods(records):
    """같은 기준으로 돌아온 경우에도 그 사이의 변경을 건너뛰지 않는다."""
    return [tuple(group) for _, group in groupby(records, key=lambda p: criteria_key(p.review.criteria))]


def _slots(points, sessions):
    # 같은 회기·평가일의 서로 다른 주체는 같은 축에 표시한다. 반복 평가와 회기 외 평가는 따로 둔다.
    slots = []
    numbers = set()

    def key(point):
        r = point.review
        return r.reviewed_on, r.counseling_id or -r.id

    for (day, _), group in groupby(points, key):
        members = list(group)
        first = members[0]
        rows, counts = [], {}
        for p in members:
            who = p.review.evaluator
            index = counts.get(who, 0)
            counts[who] = index + 1
            if index == len(rows):
                rows.append({})
            rows[index][who] = p
        if first.number:
            numbers.add(first.number)
            label = f'{first.number}회기'
        else:
            label = {None: '회기 외', 'scheduled': '예약', 'cancelled': '취소'}[first.status]
        for row in rows:
            slots.append((day, first.starts_at, first.review.counseling_id, label, row))
    if numbers:
        for n in range(min(numbers) + 1, min(max(numbers), len(sessions) + 1)):
            if n not in numbers:
                entry_id, start = sessions[n - 1]
                slots.append((start.date(), start, entry_id, f'{n}회기', {}))
    slots.sort(key=lambda s: (s[0], s[1] is not None, s[1], s[2]))
    return slots


def chart_options(points, sessions=()):
    if not points:
        raise ValueError('표시할 평가가 없습니다.')
    c = points[0].review.criteria
    if not c.bounds or any(p.review.goal_id != points[0].review.goal_id or
                           criteria_key(p.review.criteria) != criteria_key(c) for p in points):
        raise ValueError('같은 목표와 수치 평가 기준만 한 그래프에 표시할 수 있습니다.')
    slots = _slots(points, sessions)
    labels, seen = [], {}
    for day, _, _, label, _ in slots:
        key = f'{day}\n{label}'
        seen[key] = seen.get(key, 0) + 1
        labels.append(key if seen[key] == 1 else f'{key} ({seen[key]})')
    axis = {'type': 'value', 'min': c.bounds[0], 'max': c.bounds[1], 'minInterval': 1,
            'axisLabel': {':color': _INK, ':fontSize': _SIZE}, 'splitLine': {'lineStyle': {'color': '#94a3b855'}}}
    result = "n + '점'"
    if c.evaluation == 'frequency':
        scores = (p.review.score for p in points if p.in_summary and p.series_key and p.is_measured)
        axis['max'] = max(1, int(c.target or 0), max(scores, default=0))
        result = "n + '회'"
    if c.evaluation == 'binary':
        axis['interval'] = 1
        axis['axisLabel'][':formatter'] = "v => v === 1 ? '달성' : '미달성'"
        result = "n === 1 ? '달성' : '미달성'"
    series = []
    for who, (symbol, style, color) in _STYLES.items():
        values = [row.get(who) for *_, row in slots]
        readings = [p for p in values if p and p.is_measured and p.in_summary]
        if not readings:
            continue
        ends = {readings[0].review.id, readings[-1].review.id}
        data = []
        for point, (*_, row) in zip(values, slots):
            if not point or not point.in_summary or point.review.score is None:
                data.append(None)
                continue
            r = point.review
            item = dict(value=r.score, reviewId=str(r.id), symbolSize=15 if r.id in ends else 8)
            # 같은 회기에 같은 점수를 준 주체도 각각 선택할 수 있게 점만 좌우로 분리한다.
            same = [k for k in _STYLES if k in row and row[k].review.score == r.score]
            if len(same) > 1:
                item['symbolOffset'] = [(same.index(who) - (len(same) - 1) / 2) * 12, 0]
            data.append(item)
        line = {'type': 'line', 'name': EVALUATORS[who], 'data': data, 'connectNulls': False,
                'symbol': symbol, 'showAllSymbol': True, 'clip': False,
                'lineStyle': {'type': style, 'width': 2}, 'itemStyle': {':color': color}}
        if c.evaluation == 'binary':
            line['step'] = 'end'
        if c.target:
            line['markLine'] = {'silent': True, 'symbol': 'none', 'label': {'show': False},
                                'lineStyle': {'color': '#94a3b8', 'type': 'dashed', 'width': 2},
                                'data': [{'yAxis': int(c.target)}]}
        series.append(line)
    zoom = len(slots) > 12
    options = {
        'animation': False, 'textStyle': {':fontFamily': 'getComputedStyle(document.body).fontFamily', ':fontSize': _SIZE},
        'legend': {'type': 'scroll', 'top': 0, 'left': 0, 'right': 0, 'selectedMode': 'multiple',
                   'textStyle': {':color': _INK, ':fontSize': _SIZE}, 'pageTextStyle': {':color': _INK}},
        'tooltip': {'trigger': 'axis', 'renderMode': 'richText', 'confine': True,
                    ':formatter': _TOOLTIP.replace('RESULT', result)},
        'grid': {'containLabel': True, 'top': 48, 'left': 10, 'right': 16, 'bottom': 46 if zoom else 8},
        'xAxis': {'type': 'category', 'data': labels,
                  'axisLabel': {'hideOverlap': True, ':color': _INK, ':fontSize': _SIZE}},
        'yAxis': axis, 'series': series,
    }
    if zoom:
        options['dataZoom'] = [{'type': 'slider', 'height': 21, 'bottom': 6, 'showDetail': False,
                                'startValue': len(slots) - 12, 'endValue': len(slots) - 1}]
    return options


class GoalDetail:
    PAGE_SIZE = 10

    def __init__(self, owner, history, sessions):
        self.owner, self.history, self.sessions = owner, history, sessions
        self.ticket = owner.ticket
        self.latest = history.records[::-1]
        self.positions = {p.review.id: i for i, p in enumerate(self.latest)}
        self.periods = periods(history.records)
        self.criteria_changes = [change for change in history.changes if change.action == 'edit'
                                 and criteria_key(change.before) != criteria_key(change.after)]
        self.starts = {group[0].review.id: i for i, group in enumerate(self.periods)}
        self.chart = self.selected = self.reader = None
        goal = history.goal
        count = sum(p.in_summary and p.is_measured for p in self.latest)
        with ui.row().classes('w-full items-center justify-between shrink-0'):
            ui.label(f'변화 요약 · 평가 {count}건 · 전체 기록 {len(self.latest)}건').classes('font-semibold')
            ui.button('평가 추가', icon='add', on_click=lambda: owner.review(goal)).props('outline')
        self.change_panel = ui.expansion(f'목표 변경 이력 · {len(history.changes)}건', icon='history').classes(
            'w-full shrink-0')
        with self.change_panel:
            self.criteria_only = ui.checkbox('평가 기준 변경만 보기', on_change=lambda: self.change_page(0))
            self.criteria_only.set_visibility(bool(self.criteria_changes) and len(self.criteria_changes) < len(history.changes))
            self.change_list = ui.column().classes('w-full gap-2 px-2 pb-2')
        self.change_panel.on_value_change(self.expand_changes)
        if len(self.periods) > 1:
            options = {i: f'기준 {i + 1} · {group[0].review.reviewed_on} ~ {group[-1].review.reviewed_on}'
                       for i, group in enumerate(self.periods)}
            self.choice = ui.select(options, label='평가 기준별 구간', value=len(options) - 1).props(
                'outlined dense').classes('w-full')
            self.choice.on_value_change(lambda e: self.draw(e.value))
        self.summary = ui.column().classes('w-full gap-2 shrink-0')
        self.draw(len(self.periods) - 1)
        with ui.expansion('현재 목표 및 평가 기준', icon='flag').classes('w-full shrink-0'):
            ui.label(criteria_text(goal) or '등록된 기준이 없습니다.').classes('whitespace-pre-wrap break-all p-2')
        if self.latest:
            ui.separator()
            ui.label('변화 타임라인').classes('text-lg font-semibold')
            if self.criteria_changes:
                ui.button(f'평가 기준 변경 {len(self.criteria_changes)}건 보기', icon='history',
                          on_click=lambda: self.show_changes(criteria_only=True)).props('flat dense')
            self.timeline = ui.column().classes('w-full gap-2 shrink-0')
            self.page(0)
        else:
            ui.label('상담 일지에서 목표를 다루거나 회기와 별도로 평가를 추가하세요.')

    def expand_changes(self, event):
        if event.value and not list(self.change_list):
            self.change_page(0)

    def show_changes(self, *, criteria_only=False):
        self.criteria_only.value = criteria_only
        self.change_panel.value = True
        self.locate(self.change_panel)

    def change_page(self, offset):
        changes = self.criteria_changes if self.criteria_only.value else self.history.changes
        self.change_list.clear()
        with self.change_list:
            if not changes:
                ui.label('저장된 변경 이력이 없습니다.')
            self.navigation(len(changes), offset, self.change_page)
            for change in changes[offset:offset + self.PAGE_SIZE]:
                action = {'edit': '목표 수정', 'successor': '종료 후 후속 목표 연결', 'subgoal': '세부 목표 추가'}[change.action]
                if change.action == 'edit' and criteria_key(change.before) != criteria_key(change.after):
                    action = '평가 기준 변경'
                when = change.changed_at.astimezone(KST).strftime('%Y.%m.%d %H:%M:%S')
                fields = ' · '.join(CHANGE_FIELDS[k] for k in change.changed_fields)
                with ui.expansion(f'{when} · {action}', caption=fields or None).classes('w-full break-all'):
                    ui.label(change_text(change)).classes('px-3 pb-2 whitespace-pre-wrap break-all')
                    if change.related_goal_id:
                        outgoing = change.goal_id == self.history.goal.id
                        other = change.related_goal_id if outgoing else change.goal_id
                        if change.action == 'successor':
                            label = '후속 목표 보기' if outgoing else '이전 목표 보기'
                        else:
                            label = '세부 목표 보기' if outgoing else '상위 목표 보기'
                        ui.button(label, icon='open_in_new', on_click=lambda key=other: self.owner.select(key)).props(
                            'flat dense')

    def draw(self, index):
        self.summary.clear()
        self.chart = None
        goal = self.history.goal
        points = self.periods[index] if self.periods else ()
        c = points[0].review.criteria if points else goal
        with self.summary:
            if self.criteria_changes:
                when = self.criteria_changes[0].changed_at.astimezone(KST)
                ui.label(f'최근 평가 기준 수정 · {when:%Y.%m.%d %H:%M}').classes('text-sm font-semibold')
            if criteria_key(c) != criteria_key(goal):
                ui.label('평가 당시 목표 · ' + c.goal).classes('font-semibold break-all')
                ui.label('현재와 다른 기준으로 평가한 기록입니다.').classes('text-sm')
            if len(self.periods) > 1:
                ui.label(f'기준 {index + 1} · 이 구간의 기록 {len(points)}건').classes('text-sm')
                if index:
                    ui.label('기준 변경 후 첫 기록 · ' + points[0].when).classes('text-sm')
            target = card_value(c, c.target) if c.target else '미설정'
            ui.label(f'{measure(c)} · 목표 수준 {target}').classes('text-sm break-all')
            if points and (len(self.periods) > 1 or criteria_key(c) != criteria_key(goal)):
                with ui.expansion('이 구간의 평가 기준').classes('w-full'):
                    ui.label(criteria_text(c)).classes('whitespace-pre-wrap break-all p-2')
            results = [result for group in GoalHistory(goal, points).series() if (result := compare(group))]
            for result in results:
                self.show_result(result)
            if not results:
                ui.label('비교 가능한 평가가 없습니다.' if points else '아직 평가 기록이 없습니다.')
            if any(not p.in_summary or p.series_key is None for p in points):
                ui.label('예약·취소 또는 평가 주체나 척도가 없는 기록은 타임라인에서 확인하세요.').classes('text-sm')
            if results and c.bounds:
                hint = '큰 점은 초기·최근 평가입니다. 점을 누르면 해당 기록이 열립니다.'
                if c.target:
                    hint += ' 가로 점선은 목표 수준입니다.'
                if len(results) > 1:
                    hint += ' 범례를 눌러 표시할 주체를 선택하세요.'
                ui.label(hint).classes('text-sm')
                self.chart = ui.echart(chart_options(points, self.sessions), on_point_click=self.inspect).classes(
                    'w-full min-w-0 shrink-0').style('height: 290px')

    def show_result(self, result):
        first, last = result.initial, result.latest
        r = last.review
        change_label, change = '초기 대비 변화', result.change_text
        if r.criteria.evaluation == 'narrative':
            change_label, change = '최근 평가의 변화 내용', r.change or '기록 없음'
        elif not result.has_multiple:
            change = '평가 1건'
        elif r.criteria.evaluation == 'binary':
            change = '변화 없음' if first.result == last.result else f'{first.result} → {last.result}'

        def value(point):
            return card_value(r.criteria, point.review.score) if r.score is not None else point.result

        with ui.column().classes('w-full gap-1 app-primary-soft rounded-lg p-3'):
            ui.label(EVALUATORS[r.evaluator]).classes('font-semibold')
            with ui.element('div').classes('w-full grid grid-cols-2 sm:grid-cols-4 gap-2'):
                for name, text in [('초기 평가', value(first)), ('최근 평가', value(last)),
                                   (change_label, change), ('최근 평가일', r.reviewed_on.isoformat())]:
                    with ui.column().classes('gap-1 min-w-0'):
                        ui.label(name).classes('text-sm')
                        ui.label(brief(text, 80)).classes('font-semibold break-all')
            if r.score is not None and r.change:
                ui.label('최근 평가의 변화 내용 · ' + brief(r.change)).classes('text-sm break-all')

    def inspect(self, event):
        if event.sender is not self.chart or not self.owner.current(self.ticket):
            return
        series = self.chart.options['series']
        if not 0 <= event.series_index < len(series):
            return
        data = series[event.series_index]['data']
        if not 0 <= event.data_index < len(data) or not data[event.data_index]:
            return
        key = int(data[event.data_index]['reviewId'])
        self.page(self.positions[key] // self.PAGE_SIZE * self.PAGE_SIZE, key)

    def page(self, offset, selected=None):
        self.timeline.clear()
        self.selected = selected
        self.offset = offset
        with self.timeline:
            self.navigation(len(self.latest), offset, self.page)
            for point in self.latest[offset:offset + self.PAGE_SIZE]:
                r = point.review
                if self.starts.get(r.id):
                    index = self.starts[r.id]
                    ui.button(f'기준 {index + 1} 시작 · 요약 보기', icon='timeline',
                              on_click=lambda i=index: self.choose(i)).props('flat dense')
                who = EVALUATORS.get(r.evaluator, '평가 주체 미지정')
                caption = brief(r.change or r.intervention, 75) or None
                when = point.when if r.counseling_id else f'{r.reviewed_on} · 회기 외 평가'
                result = card_value(r.criteria, r.score) if r.score is not None else point.result
                title = f'{when} · {who} · {brief(result, 45)}'
                with ui.expansion(title, caption=caption, value=r.id == selected).classes(
                        'w-full break-all rounded-lg') as item:
                    ui.label(point.detail()).classes('p-3 whitespace-pre-wrap break-all')
                    if r.counseling_id is None:
                        ui.button('평가 수정', on_click=lambda p=point: self.owner.review(
                            self.history.goal, p.review)).props('flat')
                    else:
                        ui.button('연결된 상담일지 보기', icon='description',
                                  on_click=lambda p=point: self.open_journal(p)).props('flat')
                if r.id == selected:
                    item.classes('app-primary-soft border app-primary-border')
                    self.locate(item)

    def navigation(self, total, offset, render):
        if total > self.PAGE_SIZE:
            with ui.row().classes('w-full items-center justify-between'):
                ui.button('이전', on_click=lambda: render(offset - self.PAGE_SIZE)).props('flat dense').set_enabled(
                    offset > 0)
                ui.label(f'{offset + 1}–{min(total, offset + self.PAGE_SIZE)} / {total}')
                ui.button('다음', on_click=lambda: render(offset + self.PAGE_SIZE)).props('flat dense').set_enabled(
                    offset + self.PAGE_SIZE < total)

    def choose(self, index):
        self.choice.value = index
        self.locate(self.summary)

    @staticmethod
    def locate(item):
        ui.run_javascript(f"""requestAnimationFrame(() => {{
            document.getElementById('c{item.id}')?.scrollIntoView({{block:'start'}});
        }})""")

    async def open_journal(self, point):
        if self.reader is not None or not self.owner.current(self.ticket):
            return
        try:
            content = await run.io_bound(self.owner.repo.linked_journal, point)
        except (DatabaseError, ValueError):
            if self.owner.current(self.ticket):
                ui.notify('연결된 상담 일지를 확인할 수 없습니다. 목표를 다시 열어 주세요.', type='warning')
            return
        if self.reader is not None or not self.owner.current(self.ticket):
            return
        with dialog_host(self.timeline):
            dialog = self.reader = ui.dialog()
            try:
                with journal_reader(dialog, '연결된 상담일지', point.when, *content):
                    pass
                await dialog
            finally:
                self.reader = None
                if not dialog.is_deleted:
                    dialog.delete()
