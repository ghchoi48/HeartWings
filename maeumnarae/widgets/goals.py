"""홈에는 상담 목표의 건수만 표시한다."""

from nicegui import ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import today_kst
from maeumnarae.repositories.home.goal_summary import METRICS
from maeumnarae.views.shared.confirm_dialog import dialog_host
from maeumnarae.widgets.base import BuiltinWidget


def labels(ahead, gap):
    return {'active': '진행 중', 'upcoming': f'오늘부터 {ahead}일 후까지 검토 예정',
            'past': '검토일 지남', 'achieved': '최근 30일 달성', 'unrated': f'{gap}일 이상 평가 기록 없음'}


class Goals(BuiltinWidget):
    kind = 'goals'
    title = '상담 목표'
    icon = 'flag'
    size = (8, 9)
    topics = ('goals', 'journal')
    initial_load = 'reload'

    def __init__(self, context):
        super().__init__(context)
        self.configure(None)
        self.settings = None

    def configure(self, options):
        self.options = options or dict(items=list(METRICS), ahead=7, gap=30, hidden=False)

    @property
    def refresh_key(self):
        return today_kst(), self.options

    def build(self):
        self.body = ui.column().classes('w-full gap-1')

    async def reload(self):
        ctx = self.context
        db = ctx.home.database
        generation = db.session_generation
        day, opts = self.refresh_key
        if db.is_locked or not ctx.is_active():
            return
        args = day, opts['ahead'], opts['gap']
        try:
            counts = None if opts['hidden'] else await ctx.fetch(ctx.home.goal_summary, *args)
        except DatabaseError:
            counts = None
        if (self.body.is_deleted or not ctx.is_active() or db.is_locked
                or generation != db.session_generation or (day, opts) != self.refresh_key):
            return
        self.body.clear()
        with self.body:
            if opts['hidden']:
                ui.label('홈에서 숨김 · 설정에서 다시 표시할 수 있습니다.')
            elif counts is None:
                ui.button('다시 불러오기', icon='refresh', on_click=self.reload).props('flat')
            else:
                for key, title in labels(*args[1:]).items():
                    if key not in opts['items']:
                        continue
                    with ui.button(on_click=lambda k=key: ctx.on_goals(k, *args)).props(
                            'flat no-caps align=left').classes('w-full text-left'):
                        ui.label(title).classes('flex-1')
                        ui.label(f'{counts[key]}개').classes('font-bold tabular-nums ml-2')
                        ui.icon('chevron_right')

    async def open_settings(self):
        if self.settings is not None or not self.context.is_active() or self.context.home.database.is_locked:
            return
        with dialog_host(ui.context.client.content):
            self.settings = dialog = ui.dialog()
            try:
                self.settings_form(dialog)
                await dialog
            finally:
                self.settings = None
                if not dialog.is_deleted:
                    dialog.delete()

    def settings_form(self, dialog):
        opts = self.options
        with dialog, ui.card().classes('w-[440px] max-w-full gap-2'):
            ui.label('상담 목표 설정').classes('text-xl font-bold')
            show = ui.switch('홈에 표시', value=not opts['hidden'])
            ui.separator()
            items = {key: ui.checkbox(title, value=key in opts['items']) for key, title in
                     zip(METRICS, ('진행 중', '검토 예정', '검토일 지남', '최근 30일 달성', '장기간 평가 기록 없음'))}
            ahead = ui.number('검토 예정 · 오늘부터 며칠 후까지', value=opts['ahead'], min=1, max=365, step=1)
            gap = ui.number('평가 기록이 없는 기간 (일)', value=opts['gap'], min=1, max=365, step=1)
            for field in (ahead, gap):
                field.props('outlined dense').classes('w-full')
            ui.label('평가가 없는 진행 중 목표는 설정일 또는 등록일부터 계산합니다.').classes('text-sm')
            error = ui.label().props('role=alert').classes('empty:hidden')

            async def save():
                selected = [key for key, field in items.items() if field.value]
                if not selected or any(v is None or not 1 <= v <= 365 or int(v) != v
                                       for v in (ahead.value, gap.value)):
                    error.text = '항목을 하나 이상 선택하고 기간을 1~365일 사이의 정수로 입력하세요.'
                    return
                if await self.context.save_options(dict(items=selected, ahead=int(ahead.value),
                                                        gap=int(gap.value), hidden=not show.value)):
                    dialog.close()

            with ui.row().classes('self-end'):
                ui.button('취소', on_click=dialog.close).props('flat')
                ui.button('저장', on_click=save)
