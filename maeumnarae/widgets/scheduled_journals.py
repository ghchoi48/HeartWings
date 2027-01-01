"""현재 시각까지의 미작성 일지 집계와 바로가기 목록."""
from nicegui import run, ui

from maeumnarae.core.dates import KST
from maeumnarae.widgets.base import BuiltinWidget

from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.home.home_repo import SCHEDULED_JOURNAL_LABELS

REFRESH_SECONDS = 60 * 60


class ScheduledJournals(BuiltinWidget):
    kind = 'scheduled_journals'
    title = '미작성 일지'
    icon = 'pending_actions'

    size = (8, 9)
    topics = ('journal',)
    initial_load = 'reload'
    refresh_seconds = REFRESH_SECONDS

    def __init__(self, context):
        super().__init__(context)
        self.home = context.home
        self.busy = False
        self.on_open = context.on_open
        self.on_open_linked = context.on_open_linked
        self.is_active = context.is_active or (lambda: True)

    def build_header_actions(self):
        self.count = ui.label().classes('pending-count')
        with self.count:
            self.summary = ui.tooltip()
        self.refresh = ui.button(icon='refresh', on_click=self.reload).props(
            'flat round dense aria-label="미작성 일지 새로고침"').classes('shrink-0').tooltip('새로고침')

    def build(self):
        self.body = ui.column().classes('w-full gap-0')

    async def reload(self):
        if self.busy or self.body.is_deleted or not self.is_active() or self.home.database.is_locked:
            return
        self.busy = True
        self.refresh.disable()
        try:
            entries = await run.io_bound(self.home.scheduled_journals)
            if self.body.is_deleted or not self.is_active() or self.home.database.is_locked:
                return
            counts = dict.fromkeys(SCHEDULED_JOURNAL_LABELS, 0)
            for entry in entries:
                counts[entry.source] += 1
            self.summary.text = '현재 시각까지 시작한 예약 일지 · 오래된 순\n' + ' · '.join(
                f'{SCHEDULED_JOURNAL_LABELS[kind]} {count}건' for kind, count in counts.items())
            self.count.text = f'{len(entries):,}건'
            self.body.clear()
            with self.body:
                if not entries:
                    ui.label('미작성 일지가 없습니다.').classes('text-sm text-slate-500')
                for entry in entries:
                    with ui.button(on_click=lambda entry=entry: self.open_journal(entry)).props(
                            'flat no-caps align=left').classes('home-record w-full min-w-0'):
                        with ui.column().classes('gap-0 min-w-0 flex-1'):
                            if entry.source == 'group':
                                ui.label(entry.display_name).classes('truncate w-full')
                            else:
                                self.name_label(entry.display_name).classes('truncate w-full')
                            if entry.title and entry.title not in (entry.display_name, SCHEDULED_JOURNAL_LABELS[entry.source]):
                                with ui.tooltip().bind_visibility_from(self.context, 'hide_names', value=False):
                                    ui.label().bind_text_from(self.context, 'hide_names',
                                                              backward=lambda hidden, e=entry: '' if hidden else e.title)
                            ui.label(f'{entry.starts_at.astimezone(KST):%m.%d  %H:%M}').classes('text-sm text-slate-500')
                        ui.label(SCHEDULED_JOURNAL_LABELS[entry.source]).classes('text-sm text-slate-600')
                        ui.icon('edit')
        except DatabaseError as error:
            if not self.body.is_deleted:
                self.count.text = ''
                self.body.clear()
                with self.body:
                    ui.label(str(error)).classes('text-sm text-red-700')
        finally:
            self.busy = False
            if not self.refresh.is_deleted:
                self.refresh.enable()

    async def open_journal(self, entry):
        if entry.source == 'counseling' and self.on_open:
            await self.on_open(entry.id)
        elif self.on_open_linked:
            await self.on_open_linked(entry)
