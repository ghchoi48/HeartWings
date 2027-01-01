"""오늘의 상담 일정을 확인하고 연결된 일지를 여는 홈 위젯."""

from datetime import datetime, timedelta

from nicegui import ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST, today_kst
from maeumnarae.repositories.home.home_repo import SCHEDULED_JOURNAL_LABELS
from maeumnarae.widgets.base import BuiltinWidget


def schedule_status(entry, now):
    if entry.status == 'scheduled':
        return ('미작성', 'caution') if entry.starts_at <= now else ('예약', 'info')
    return ('완료', 'done') if entry.status == 'completed' else ('취소', 'muted')


class Today(BuiltinWidget):
    kind = 'today'
    title = '오늘 일정'
    icon = 'today'
    size = (16, 8)
    topics = ('calendar', 'journal')
    initial_load = 'reload'
    refresh_seconds = 60

    def build_header_actions(self):
        self.count = ui.label().classes('text-primary font-semibold')
        ui.button('캘린더 열기', icon='calendar_month', on_click=self.context.on_calendar).props(
            'flat dense aria-label="캘린더 열기"')

    def build(self):
        self.body = ui.column().classes('w-full gap-0')
        self.detail = ui.row().classes('schedule-detail w-full items-center gap-2')
        self.detail.set_visibility(False)
        self.rows = {}
        self.selected = None
        self.snapshot = None

    async def reload(self):
        try:
            entries = await self.context.fetch(self.context.home.daily_schedule, today_kst())
        except DatabaseError:
            if not self.body.is_deleted:
                self.snapshot = None
                self.count.text = ''
                self.body.clear()
                self.detail.clear()
                self.detail.set_visibility(False)
                with self.body:
                    ui.label('오늘 일정을 불러오지 못했습니다.')
                    ui.button('다시 시도', on_click=self.reload).props('flat')
            return
        if self.body.is_deleted or not self.context.is_active() or self.context.home.database.is_locked:
            return
        now = datetime.now(KST)
        snapshot = [(entry, group, schedule_status(entry, now)) for entry, group in entries]
        if self.snapshot == snapshot:
            return
        self.snapshot = snapshot
        self.count.text = f'{len(entries)}건'
        self.rows.clear()
        self.body.clear()
        self.detail.clear()
        self.detail.set_visibility(False)
        with self.body:
            if not entries:
                with ui.column().classes('schedule-empty w-full items-center gap-2'):
                    ui.icon('event_available').classes('text-primary')
                    ui.label('오늘은 예정된 상담이 없습니다.').classes('font-semibold')
                    ui.label('상담 예약에서 새 일정을 등록하세요.').classes('text-sm text-slate-500')
            for entry, group, (status, tone) in snapshot:
                start = entry.starts_at.astimezone(KST)
                end = start + timedelta(minutes=entry.duration_minutes)
                with ui.button(color=None, on_click=lambda e=entry: self.select(e)).props(
                        'flat no-caps aria-pressed=false').classes('schedule-row w-full') as row:
                    self.rows[entry.source, entry.id] = row, group
                    with ui.column().classes('gap-0 tabular-nums'):
                        ui.label(f'{start:%H:%M}')
                        ui.label(f'{end:%H:%M}').classes('text-sm text-slate-500 font-normal')
                    ui.element('span').classes(f'schedule-dot tone-{tone}')
                    self.name(entry).classes('truncate')
                    ui.label(group).classes('schedule-class text-sm text-slate-500')
                    ui.label(self.kind_label(entry)).classes('schedule-kind text-slate-600')
                    ui.label(status).classes(f'tone-{tone}')
                    ui.icon('chevron_right').classes('text-slate-500')
                if self.selected == (entry.source, entry.id):
                    self.select(entry)
        if self.selected not in self.rows:
            self.selected = None

    def name(self, entry):
        if entry.source == 'group':
            return ui.label(entry.display_name)
        return self.name_label(entry.student_name or entry.display_name)

    @staticmethod
    def kind_label(entry):
        if entry.source == 'counseling' and entry.display_name.startswith('추수 상담 · '):
            return '추수 상담'
        return SCHEDULED_JOURNAL_LABELS[entry.source]

    def select(self, entry):
        if self.selected in self.rows:
            self.rows[self.selected][0].props('aria-pressed=false')
        self.selected = entry.source, entry.id
        row, group = self.rows[self.selected]
        row.props('aria-pressed=true')
        self.detail.clear()
        self.detail.set_visibility(True)
        start = entry.starts_at.astimezone(KST)
        end = start + timedelta(minutes=entry.duration_minutes)
        with self.detail:
            with ui.column().classes('gap-0 flex-1 min-w-0'):
                ui.label(f'선택한 일정  ·  {start:%H:%M} – {end:%H:%M}').classes('text-sm text-slate-600')
                with ui.row().classes('items-center gap-2 font-semibold'):
                    self.name(entry)
                    if group:
                        ui.label(group)
                    ui.label(self.kind_label(entry))
            ui.button('상담 일지 열기', on_click=lambda: self.open_entry(entry))

    async def open_entry(self, entry):
        if entry.source == 'counseling':
            await self.context.on_open(entry.id)
        else:
            await self.context.on_open_linked(entry)
