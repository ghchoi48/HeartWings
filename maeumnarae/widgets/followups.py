"""로컬 추수 상담 중 아직 완료하지 않은 일지로 바로 이동한다."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import today_kst
from maeumnarae.widgets.base import BuiltinWidget


class Followups(BuiltinWidget):
    kind = 'followups'
    title = '추수 상담'
    icon = 'event_repeat'
    size = (8, 9)
    topics = ('journal',)
    initial_load = 'reload'
    refresh_seconds = 60

    def build(self):
        self.body = ui.column().classes('w-full gap-3')

    async def reload(self):
        home = self.context.home
        if home.database.is_locked:
            return
        try:
            entries = await run.io_bound(home.pending_followups)
        except DatabaseError:
            entries = None
        if self.body.is_deleted or not self.context.is_active() or home.database.is_locked:
            return
        self.body.clear()
        with self.body:
            if entries is None:
                ui.label('추수 상담을 불러오지 못했습니다.')
                return
            today = today_kst()
            if not entries:
                ui.label('예정된 추수 상담이 없습니다.').classes('text-sm text-slate-500')
                return
            self.group('기한 지남', [e for e in entries if e.starts_at.date() < today], overdue=True)
            ui.separator()
            self.group('다가오는 추수 상담', [e for e in entries if e.starts_at.date() >= today])

    def group(self, title, entries, *, overdue=False):
        with ui.row().classes('w-full items-center gap-2'):
            ui.label(title).classes('font-semibold')
            ui.badge(f'{len(entries)}건', color='negative' if overdue and entries else 'primary')
        if not entries:
            ui.label('해당 일정이 없습니다.').classes('text-sm text-slate-500')
            return
        rows = ui.column().classes('w-full gap-1')

        def more(offset=0):
            with rows:
                for entry in entries[offset:offset + 5]:
                    when = entry.starts_at.strftime('%Y.%m.%d %H:%M')
                    label = '연기' if entry.postponed else '예정'
                    with ui.button(f'{when} · {label}',
                                   on_click=lambda e=entry: self.context.on_open(e.journal_id)).props(
                            'flat dense align=left').classes('home-record w-full text-left'):
                        self.name_label(entry.name).classes('truncate')
                        ui.icon('description')
                        ui.tooltip('상담 일지 열기')
                if offset + 5 < len(entries):
                    def expand():
                        button.delete()
                        more(offset + 5)
                    button = ui.button('더 보기', on_click=expand).props('flat dense')
        more()
