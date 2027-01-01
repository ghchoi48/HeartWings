"""홈 월 달력과 선택일 일정."""
from datetime import date, datetime, timedelta

from nicegui import run, ui

from maeumnarae.core.dates import KST, today_kst
from maeumnarae.widgets.base import BuiltinWidget
from maeumnarae.views.calendar.fullcalendar import FullCalendar
from maeumnarae.views.calendar.month_picker import month_picker
from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.services.calendar.calendar_dates import visible_days, event_dates, events_by_date, shift_month
from maeumnarae.services.calendar.calendar_window import CalendarWindow
from maeumnarae.views.calendar.google_calendar_editor import show_google_event
from maeumnarae.views.calendar.calendar_event_editor import open_event_editor
from maeumnarae.views.calendar.calendar_loading import calendar_refresh_button, set_calendar_refreshing, google_status
from maeumnarae.services.calendar.google_display import GoogleDisplay, writable
from maeumnarae.views.calendar.calendar_view import event_caption, event_name, render_event_icons, show_school_event

REFRESH_SECONDS = 15 * 60


class CalendarWidget(BuiltinWidget):
    kind = 'calendar'
    title = '캘린더'
    icon = 'calendar_month'

    size = (8, 13)
    topics = ('calendar', 'journal', 'school')
    initial_load = 'reload'
    refresh_seconds = REFRESH_SECONDS

    def __init__(self, context):
        super().__init__(context)
        self.window = getattr(context, 'calendar_window', None) or CalendarWindow(CalendarRepository(context.home.database))
        self.repository = self.window.repository
        self.local_revision = None
        self.on_calendar = context.on_calendar
        self.on_open = context.on_open
        self.on_open_linked = context.on_open_linked
        self.is_active = context.is_active or (lambda: True)
        self.anchor = self.selected = self.today_date = today_kst()
        self.calendars = []
        self.google = GoogleDisplay()
        self.events = {}
        self.holidays = {}
        self.request = 0
        self.loading = False
        self.refresh_button = None
        self.editor_open = False

    def build_header_actions(self):
        ui.button('전체 캘린더', icon='open_in_new', on_click=self.on_calendar).props(
            'flat dense aria-label="전체 캘린더"').classes('shrink-0').set_enabled(self.on_calendar is not None)
        self.refresh_button = calendar_refresh_button(on_click=self.force_reload, compact=True).classes('shrink-0')
        set_calendar_refreshing(self.refresh_button, self.loading)

    def build(self):
        with ui.row().classes('month-controls w-full items-center gap-1'):
            ui.button(icon='chevron_left', on_click=lambda: self.shift(-1)).props('flat round dense aria-label="이전 달"')
            self.heading = month_picker(lambda: self.anchor, self.choose)
            ui.button(icon='chevron_right', on_click=lambda: self.shift(1)).props('flat round dense aria-label="다음 달"')
            ui.button('오늘', on_click=self.today).props('flat dense')
            self.update_status = google_status(self.window, lambda: self.google)
            ui.space()
            self.add = ui.button(icon='add', on_click=lambda: self.edit()).props(
                'flat round dense aria-label="일정 추가"').tooltip('일정 추가')
            self.update_add_state()
        self.body = ui.column().classes('month-body w-full gap-2')
        with self.body:
            self.month = FullCalendar(self.anchor, compact=True)
            self.month.on('previous', lambda: self.shift(-1))
            self.month.on('next', lambda: self.shift(1))
            self.month.on('pick', lambda event: self.choose(date.fromisoformat(event.args)))
            self._agenda_region = ui.column().classes('calendar-agenda w-full gap-2')
        self._agenda_snapshot = None

    def has_target(self):
        return any(c.source in ('custom', 'counseling') for c in self.calendars) or any(writable(c) for c in self.google.calendars)

    def update_add_state(self):
        unavailable = not self.has_target()
        # 캘린더가 없을 때도 안내를 열 수 있도록 클릭은 허용한다.
        self.add.set_enabled(not self.loading)
        self.add.props(f'aria-disabled={str(unavailable).lower()}')
        self.add.classes(add='opacity-50' if unavailable else '',
                         remove='' if unavailable else 'opacity-50')

    async def force_reload(self):
        if self.window.google_sync:
            await self.window.google_sync.request_refresh()
        if not self.loading:
            await self.reload(force=True)

    def can_display(self):
        return self.is_active() and not self.body.is_deleted and not self.repository.database.is_locked

    async def refresh_periodically(self):
        if not self.can_display() or self.loading or self.editor_open:
            return
        await self.reload(force=True)

    async def today(self):
        await self.choose(today_kst())

    async def shift(self, direction):
        self.anchor = self.selected = shift_month(self.selected, direction)
        await self.reload()

    async def choose(self, day):
        self.selected = day
        if (day.year, day.month) != (self.anchor.year, self.anchor.month):
            self.anchor = day
            await self.reload()
        else:
            self.render()

    async def reload(self, *, force=False):
        if not self.can_display():
            return
        self.request += 1
        request = self.request
        self.loading = True
        set_calendar_refreshing(self.refresh_button, True)
        days = visible_days(self.anchor, 'month')
        period = days[0], days[-1]
        self.add.disable()

        def current():
            return request == self.request and self.can_display()

        def display(snapshot):
            self.calendars, local, self.holidays, remote, self.google = snapshot
            self.update_status()
            self.events = events_by_date(local + remote, days)
            self.render()

        try:
            loaded = await self.window.load(period, force=force)
            if loaded is None or not current():
                return
            self.local_revision, snapshot = loaded
            display(snapshot)
            self.body.props('aria-busy=false')

            result = await self.window.refresh(period, loaded, force=force)
            if result is None or not current():
                return
            self.local_revision, updated, message = result
            if updated != snapshot:
                display(updated)
            if message:
                ui.notify(message, type='warning')
        except DatabaseError as error:
            if current():
                ui.notify(f'{error} · 새로고침을 눌러 다시 시도해 주세요.', type='negative')
        finally:
            if request == self.request:
                self.loading = False
                set_calendar_refreshing(self.refresh_button, False)
                if not self.body.is_deleted:
                    self.update_add_state()

    def render(self):
        if self.body.is_deleted:
            return
        now = datetime.now(KST)
        self.today_date = now.date()
        self.heading.text = f'{self.anchor:%Y년 %m월}'
        markers = {}
        for day in set(self.events) | set(self.holidays):
            dots = dict.fromkeys((e.color, event_dates(e)[1] < self.today_date)
                                 for e in self.events.get(day, []))
            markers[str(day)] = {'dots': list(dots)[:3], 'holiday': day in self.holidays}
        self.month.configure(self.anchor, self.selected, markers=markers)
        entries = sorted(self.events.get(self.selected, []), key=lambda e: (not e.all_day, e.starts_at, e.source, e.id))
        agenda = [(e, e.starts_at + timedelta(minutes=e.duration_minutes) <= now) for e in entries]
        snapshot = (self.selected, self.today_date, self.holidays.get(self.selected), agenda)
        if self._agenda_snapshot != snapshot:
            self._agenda_region.clear()
            with self._agenda_region:
                self.render_agenda(agenda)
            self._agenda_snapshot = snapshot

    def render_agenda(self, agenda):
        ui.label(f'{self.selected:%m월 %d일}').classes('font-semibold')
        if self.selected in self.holidays:
            ui.label(self.holidays[self.selected]).classes('text-sm text-red-600 dark:text-red-400')
        if not agenda:
            ui.label('일정이 없습니다').classes('text-sm')
        for entry, ended in agenda:
            with ui.button(on_click=lambda entry=entry: self.open_event(entry)).props('flat no-caps align=left').classes(
                    'w-full min-w-0'
            ).style('color:var(--app-calendar-timed-text, #000000) !important'):
                with ui.row().classes('w-full items-center gap-1 flex-nowrap' +
                                      (' app-calendar-past-text' if ended else '')):
                    ui.element('span').classes('w-2 h-2 rounded-full shrink-0').style(f'background:{entry.color}')
                    if entry.source in ('counseling', 'special_education', 'consultation'):
                        prefix = f'{entry.starts_at.astimezone(KST):%H:%M} '
                        name = event_name(entry)
                        if name.startswith('추수 상담 · '):
                            prefix += '추수 상담 · '
                            name = name.removeprefix('추수 상담 · ')
                        self.name_label(name, prefix=prefix).classes('truncate min-w-0')
                    else:
                        ui.label(event_caption(entry)).classes('truncate min-w-0')
                    render_event_icons(entry)

    async def open_event(self, entry):
        day, request = self.selected, self.request

        def current():
            return (self.can_display() and request == self.request and day == self.selected
                    and entry in self.events.get(day, ()))

        if not current():
            return
        if entry.source == 'google_api':
            await self.edit(entry)
            return
        revision = self.repository.database.calendar_revision
        target = entry
        try:
            if entry.source in ('custom', 'google_ics', 'neis'):
                target = await run.io_bound(self.window.event_detail, entry)
            elif revision != self.local_revision:
                # 일지는 기존 편집기가 읽는다. DB가 바뀌었을 때만 선택일 요약을 재확인한다.
                _, summaries, _ = await run.io_bound(self.repository.local_period, day, day)
                if entry not in summaries:
                    target = None
        except DatabaseError as error:
            if current():
                ui.notify(str(error), type='negative')
            return
        if not current():
            return
        if target is None or revision != self.repository.database.calendar_revision:
            ui.notify('일정이 변경되었거나 삭제되었습니다.', type='warning')
            await self.reload()
            return
        if target.source == 'google_ics':
            show_google_event(target)
        elif target.source == 'neis':
            show_school_event(target)
        elif target.source == 'custom':
            await self.edit(target)
        elif target.source == 'counseling' and self.on_open:
            await self.on_open(target.id)
        elif self.on_open_linked:
            await self.on_open_linked(target)

    async def edit(self, entry=None):
        if self.editor_open or self.loading or self.body.is_deleted:
            return
        if entry is None and not self.has_target():
            ui.notify('일정 추가를 위한 캘린더를 추가해주세요.', type='info')
            return
        self.editor_open = True

        async def changed(day):
            await self.reload()

        try:
            await open_event_editor(self.repository, self.calendars, self.selected, changed, entry,
                                    google=self.google, service=self.window.google_sync)
        finally:
            self.editor_open = False
