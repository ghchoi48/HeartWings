"""캘린더 목록과 FullCalendar 일정 화면."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, timedelta

from nicegui import run, ui

from maeumnarae.core.dates import KST, today_kst
from maeumnarae.views.calendar.calendar_event_editor import open_event_editor
from maeumnarae.views.calendar.calendar_loading import calendar_refresh_button, set_calendar_refreshing, google_status
from maeumnarae.services.calendar.google_display import GoogleDisplay
from maeumnarae.views.calendar.fullcalendar import FullCalendar
from maeumnarae.views.calendar.month_picker import month_picker
from maeumnarae.services.calendar.calendar_dates import visible_days
from maeumnarae.services.calendar.calendar_window import CalendarWindow
from maeumnarae.services.calendar.fullcalendar_events import (
    calendar_event, calendar_moment, event_icons, event_key, event_name, inclusive_days,
)

from pydantic import ValidationError

from maeumnarae.core.database import DatabaseError
from maeumnarae.services.calendar.calendar_holidays import HOLIDAY_COLOR
from maeumnarae.core.models import CalendarInput, CalendarEvent
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.services.calendar.school_calendar import SOURCE_URL
from maeumnarae.services.calendar.google_calendar import REFRESH_SECONDS
from maeumnarae.repositories.calendar.google_calendar_repo import GoogleCalendarRepository
from maeumnarae.views.calendar.google_accounts import google_error, manage_account, render_accounts
from maeumnarae.views.calendar.google_calendar_editor import edit_google_calendar, show_google_event


def event_caption(entry: CalendarEvent, *, hide_names: bool = False) -> str:
    name = event_name(entry, hide_names=hide_names)
    if entry.all_day:
        return name
    return f'{entry.starts_at.astimezone(KST):%H:%M} {name}'.strip()


def render_event_icons(entry: CalendarEvent) -> None:
    """상태와 일지 종류를 나란히 표시한다."""
    for icon, label in event_icons(entry):
        ui.icon(icon, size='16px').classes('shrink-0 ml-1').props(
            f'role=img aria-label="{label}"').tooltip(label)


def show_school_event(entry):
    with ui.dialog() as dialog, ui.card().classes('w-full max-w-lg p-6'):
        ui.label(entry.title).classes('text-xl font-bold')
        ui.label(f'{entry.starts_at.astimezone(KST):%Y.%m.%d} · 학사일정 (NEIS)')
        ui.label(entry.content).classes('whitespace-pre-wrap break-words')
        ui.label('나이스에서 제공하는 읽기 전용 일정입니다. 학교 사정에 따라 변경될 수 있습니다.').classes('text-sm text-slate-500')
        ui.link('출처: 나이스 교육정보 개방 포털', SOURCE_URL, new_tab=True)
        ui.button('닫기', on_click=dialog.close).props('flat')
    dialog.open()


class CalendarView:
    def __init__(self, calendar_repository: CalendarRepository, on_open: Callable[[int], Awaitable[None]],
                 on_open_linked: Callable[[CalendarEvent], Awaitable[None]] | None = None, *, window=None, is_active=None,
                 show_google_connect: bool = False):
        self.repository = calendar_repository
        self.window = window or CalendarWindow(calendar_repository)
        self.show_google_connect = show_google_connect
        self.on_open = on_open
        self.on_open_linked = on_open_linked
        self.is_active = is_active or (lambda: True)
        self.anchor = today_kst()
        self.selected = self.anchor
        self.count_request = 0
        self.navigation_epoch = 0
        self.navigation_sequence = 0
        self.calendars = []
        self.google = GoogleDisplay()
        self.entries = {}
        self.visible_range = None
        self.loaded_range = None
        self.pending_load = None
        self.local_read_lock = asyncio.Lock()
        self.holiday_days = {}
        self.editor_open = False
        self.loaded_revision = None
        self.refreshing = False
        self.refresh_button = None
        self.moving_event = False

    def build(self) -> None:
        with ui.column().classes('w-full gap-5 p-4 md:p-8'):
            with ui.card().classes('w-full min-w-0 rounded-2xl p-5'):
                with ui.row().classes('calendar-tools w-full items-center gap-2'):
                    self.previous_button = ui.button(icon='chevron_left').props('flat round dense aria-label="이전 달"')
                    self.heading = month_picker(lambda: self.anchor, self.go_to_month, heading_classes='text-xl font-bold')
                    self.next_button = ui.button(icon='chevron_right').props('flat round dense aria-label="다음 달"')
                    ui.button('오늘', on_click=self.today).props('outline')
                    self.refresh_button = calendar_refresh_button(on_click=self.force_reload)
                    self.update_status = google_status(self.window, lambda: self.google)
                    ui.space()
                    self.hide_names = ui.switch(
                        '이름 감추기', value=False, on_change=lambda: self.render_grid(),
                    ).props('dense left-label').classes(
                        'border app-primary-border rounded px-3 py-1 min-h-9 shrink-0 text-primary text-sm font-medium')
                    with ui.button('캘린더 목록', icon='calendar_month').props('outline icon-right=expand_more'):
                        self.calendar_menu = ui.menu().props('anchor="bottom right" self="top right"').classes('rounded-xl shadow-lg')
                        with self.calendar_menu:
                            with ui.column().classes('w-96 max-w-[90vw] gap-3 p-4'):
                                ui.label('표시할 캘린더').classes('text-base font-semibold')
                                self.calendar_list = ui.column().classes('w-full gap-2')
                                self.list_message = ui.label().classes('text-sm text-slate-500')
                                ui.separator()
                                with ui.row().classes('w-full gap-1'):
                                    self.hide_saturday = ui.checkbox('토요일 감추기', on_change=self.weekend_changed)
                                    ui.space()
                                    self.hide_sunday = ui.checkbox('일요일 감추기', on_change=self.weekend_changed)
                                ui.separator()
                                ui.button('오프라인 캘린더 추가', icon='add', on_click=lambda: self.open_calendar_editor()).props('outline').classes('w-full')
                                if self.show_google_connect:
                                    ui.button('구글 계정 연결', icon='account_circle',
                                              on_click=lambda: self.manage_google('connect')).props('outline').classes('w-full')
                                ui.button('주소로 구독하기 · 읽기 전용', icon='link', on_click=lambda: self.open_google_editor()).props('outline').classes('w-full')
                    self.mode = ui.toggle({'month': '월간', 'week': '주간', 'day': '일간', 'list': '목록'}, value='month', on_change=self.change_mode)
                    self.add_event = ui.button('일정 추가', icon='add', on_click=lambda: self.open_event_editor())
                    self.add_event.disable()
                self.grid = FullCalendar(self.anchor)
                self.grid.props.update(headingId=self.heading.id, epoch=0, sequence=0)
                for button, step in ((self.previous_button, -1), (self.next_button, 1)):
                    button.on('click', js_handler=f'() => runMethod({self.grid.id}, "shift", [{step}])')
                self.grid.on('limit', lambda: ui.notify('이동 가능한 날짜 범위를 벗어났습니다.', type='warning'))
                self.grid.on('period', self.period_changed)
                self.grid.on('pick', lambda event: self.select_day(date.fromisoformat(event.args)))
                self.grid.on('create', self.create)
                self.grid.on('open', self.open_from_calendar)
                self.grid.on('reschedule', self.reschedule)
        month = visible_days(self.anchor, 'month')
        self.visible_range = (month[0], month[-1])
        revision = self.repository.database.calendar_revision
        snapshot = self.window.get(self.visible_range)
        if snapshot:
            calendars, local, holidays, remote, google = snapshot
            prepared = calendars, local + remote, holidays, google
        else:
            prepared = self.repository.prepared_period(*self.visible_range)
        if prepared is not None:
            self.display_period(*prepared)
            if (snapshot or not self.window.google_sync) and not any(c.visible and c.source in ('google_ics', 'neis') for c in self.calendars):
                self.loaded_range = self.visible_range
                self.loaded_revision = revision
        ui.timer(0, self.load_visible_range, once=True)
        ui.timer(0.5, self.refresh_if_changed)
        ui.timer(REFRESH_SECONDS, self.refresh_google)

    async def force_reload(self):
        if self.window.google_sync:
            await self.window.google_sync.request_refresh()
        await self.reload(force=True)

    async def refresh_google(self):
        if (not self.is_active() or self.grid.is_deleted or self.repository.database.is_locked or self.editor_open
                or self.refreshing or not any(c.source == 'google_ics' and c.visible for c in self.calendars)):
            return
        await self.reload(force=True)

    async def open_google_editor(self, item=None):
        if self.editor_open:
            return
        self.calendar_menu.close()
        self.editor_open = True
        try:
            if await edit_google_calendar(self.repository.database, item):
                await self.reload()
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
        finally:
            self.editor_open = False

    async def manage_google(self, action, item=None, value=None):
        if self.editor_open:
            return
        self.editor_open = True
        self.calendar_menu.close()
        service = self.window.google_sync
        try:
            await manage_account(service, self.google, action, item, value)
        except Exception as error:
            ui.notify(google_error(error), type='warning')
        finally:
            self.editor_open = False
            if service:
                service.selection_changed()
            if action == 'visible' and not self.calendar_list.is_deleted:
                self.render_calendars()
            await self.reload()

    def render_calendars(self):
        self.calendar_list.clear()
        with self.calendar_list:
            groups = {'custom': '오프라인 캘린더', 'counseling': '오프라인 캘린더',
                      'google_ics': '구독 캘린더', 'holidays': '공휴일과 학사일정', 'neis': '공휴일과 학사일정'}
            heading = None
            for item in self.calendars:
                if groups[item.source] != heading:
                    heading = groups[item.source]
                    ui.label(heading).classes('text-sm font-semibold text-primary')
                with ui.row().classes('w-full items-center flex-nowrap gap-2'):
                    ui.element('span').classes('w-3 h-3 rounded-full shrink-0').style(f'background-color:{item.color}')
                    checkbox = ui.checkbox(item.name, value=item.visible,
                        on_change=lambda event, calendar_id=item.id: self.toggle_calendar(calendar_id, event.value))
                    checkbox.classes('flex-1 min-w-0 break-words')
                    if item.source == 'custom':
                        ui.button(icon='edit', on_click=lambda item=item: self.open_calendar_editor(item)).props(
                            'flat round dense aria-label="캘린더 수정"').tooltip('캘린더 수정')
                        ui.button(icon='delete_outline', on_click=lambda item=item: self.delete_calendar(item)).props(
                            'flat round dense color=negative aria-label="캘린더 삭제"').tooltip('캘린더 삭제')
                    if item.source == 'google_ics':
                        ui.button(icon='edit', on_click=lambda item=item: self.open_google_editor(item)).props(
                            'flat round dense aria-label="구독 수정"').tooltip('연결 수정')
                        ui.button(icon='link_off', on_click=lambda item=item: self.delete_calendar(item)).props(
                            'flat round dense color=negative aria-label="구독 캘린더 연결 해제"').tooltip('연결 해제')
                    if item.source in ('counseling', 'holidays', 'neis', 'google_ics'):
                        ui.badge('읽기 전용' if item.source == 'google_ics' else '연동').props('outline').classes('shrink-0')
            if self.google.accounts:
                ui.label('구글 캘린더').classes('text-sm font-semibold text-primary')
                render_accounts(self.google, self.manage_google)
        self.list_message.text = '체크한 캘린더의 일정만 표시합니다.'
        self.add_event.set_enabled(any(item.source in ('custom', 'counseling') for item in self.calendars))

    async def toggle_calendar(self, calendar_id, visible):
        # 저장 중에는 체크박스를 잠가 빠른 연속 변경이 역순으로 저장되지 않게 한다.
        self.count_request += 1
        for element in self.calendar_list.descendants():
            if isinstance(element, ui.checkbox):
                element.disable()
        try:
            await run.io_bound(self.repository.set_visible, calendar_id, visible)
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
        await self.reload()

    async def change_mode(self) -> None:
        """선택 날짜를 기준으로 월간/주간 범위를 전환한다."""
        self.anchor = self.selected = self.visible_day(self.selected)
        self.navigate()

    async def refresh_if_changed(self) -> None:
        """다른 화면에서 커밋한 변경을 반영하고 편집 중에는 갱신을 미룬다."""
        if not self.is_active() or self.grid.is_deleted or self.repository.database.is_locked or self.refreshing or self.editor_open or self.moving_event or self.loaded_revision == self.repository.database.calendar_revision:
            return
        await self.reload()

    async def today(self) -> None:
        self.anchor = self.selected = self.visible_day(today_kst())
        self.navigate()

    def go_to_month(self, day: date) -> None:
        self.anchor = self.selected = self.visible_day(day)
        self.navigate()

    def visible_day(self, day):
        if self.mode.value == 'day':
            while ((day.weekday() == 5 and self.hide_saturday.value)
                   or (day.weekday() == 6 and self.hide_sunday.value)):
                day += timedelta(days=1)
        return day

    def weekend_changed(self):
        controls = ((6, self.hide_saturday), (0, self.hide_sunday))
        hidden = [day for day, control in controls if control.value]
        day = self.visible_day(self.anchor)
        if day == self.anchor:
            self.grid.props['hidden'] = hidden
        else:
            self.anchor = self.selected = day
            self.navigate(hidden=hidden)

    def navigate(self, **options):
        self.navigation_epoch += 1
        self.navigation_sequence = 0
        if (self.grid.props.get('anchor') != str(self.anchor)
                or self.grid.props.get('view') != self.grid.views[self.mode.value]):
            self.visible_range = None
        self.grid.navigate(self.anchor, self.selected, self.mode.value, epoch=self.navigation_epoch, sequence=0, **options)

    async def period_changed(self, event):
        args = event.args
        if (args['epoch'] != self.navigation_epoch or args['sequence'] < self.navigation_sequence
                or args['view'] != self.grid.views[self.mode.value]):
            return
        anchor = date.fromisoformat(args['anchor'])
        if not 2 <= anchor.year <= 9998:
            return
        period = inclusive_days(args['start'], args['end'])
        if args['sequence'] > self.navigation_sequence:
            self.navigation_sequence = args['sequence']
            self.anchor = self.selected = anchor
            self.grid.navigate(anchor, anchor, self.mode.value, sequence=self.navigation_sequence)
        self.visible_range = period
        unit = {'month': '달', 'day': '날'}.get(self.mode.value, '주')
        self.previous_button.props(f'aria-label="이전 {unit}"')
        self.next_button.props(f'aria-label="다음 {unit}"')
        await self.load_visible_range()

    async def load_visible_range(self):
        if self.visible_range is None:
            return
        self.window.prepare(self.anchor)
        first, last = self.visible_range
        revision = self.repository.database.calendar_revision
        if self.pending_load:
            start, end, pending_revision, request = self.pending_load
            if request == self.count_request and pending_revision == revision and start <= first and last <= end:
                return
        if (self.loaded_range and self.loaded_revision == revision
                and self.loaded_range[0] <= first and last <= self.loaded_range[1]):
            return
        await self.reload()

    async def reload(self, *, force=False) -> None:
        if not self.is_active() or self.grid.is_deleted or self.repository.database.is_locked:
            return
        if self.visible_range is None:
            return
        self.count_request += 1
        request = self.count_request
        self.refreshing = True
        set_calendar_refreshing(self.refresh_button, True)
        month = visible_days(self.anchor, 'month')
        first = min(month[0], self.visible_range[0])
        last = max(month[-1], self.visible_range[1])
        period = first, last
        revision = self.repository.database.calendar_revision
        self.pending_load = (first, last, revision, request)
        self.window.prepare(self.anchor)

        def current():
            return (request == self.count_request and self.is_active()
                    and self.visible_range is not None and first <= self.visible_range[0]
                    and self.visible_range[1] <= last
                    and not self.grid.is_deleted and not self.repository.database.is_locked)

        try:
            # Skip superseded periods before opening another encrypted connection.
            async with self.local_read_lock:
                if not current():
                    return
                loaded = await self.window.load(period, force=force)
            if loaded is None or not current():
                return
            self.loaded_revision, snapshot = loaded
            calendars, local, holiday_days, cached_remote, google = snapshot
            self.display_period(calendars, local + cached_remote, holiday_days, google)
            self.loaded_range = period
            self.grid.props('aria-busy=false')

            result = await self.window.refresh(period, loaded, force=force)
            if result is None or not current():
                return
            self.loaded_revision, updated, message = result
            if updated != snapshot:
                calendars, local, holiday_days, remote, google = updated
                self.display_period(calendars, local + remote, holiday_days, google)
            if message:
                ui.notify(message, type='warning')
        except DatabaseError as error:
            if current():
                ui.notify(str(error), type='negative')
        finally:
            if request == self.count_request:
                self.pending_load = None
                self.refreshing = False
                set_calendar_refreshing(self.refresh_button, False)

    def display_period(self, calendars, events, holidays, google=GoogleDisplay()):
        changed = self.google != google
        self.google = google
        self.update_status()
        if changed or self.calendars != calendars or not self.calendar_list.default_slot.children:
            self.calendars = calendars
            self.render_calendars()
        else:
            # Saving visibility temporarily disables the calendar checkboxes.
            for element in self.calendar_list.descendants():
                if isinstance(element, ui.checkbox):
                    element.enable()
        self.holiday_days = holidays
        self.entries = {event_key(event): event for event in events}
        self.render_grid()

    def render_grid(self):
        holidays = self.holiday_days if any(c.visible and c.source == 'holidays' for c in self.calendars) else {}
        events = [calendar_event(e, self.hide_names.value) for e in self.entries.values()]
        for day, title in holidays.items():
            events.append(dict(id=f'holiday:{day}', title=title, start=str(day), allDay=True,
                               color=HOLIDAY_COLOR, editable=False, interactive=False))
        markers = {str(day): {'holiday': True} for day in holidays}
        self.grid.navigate(self.anchor, self.selected, self.mode.value, events=events, markers=markers)

    def select_day(self, day):
        self.selected = day
        self.grid.navigate(self.anchor, self.selected, self.mode.value)

    async def create(self, event):
        if self.editor_open or self.moving_event:
            return
        args = event.args
        start = calendar_moment(args['start'], args['allDay'])
        end = calendar_moment(args['end'], args['allDay']) if args.get('end') else None
        self.select_day(start.date())
        await self.open_event_editor(initial_range=(start, end, args['allDay']) if end else None)

    async def open_from_calendar(self, event):
        entry = self.entries.get(event.args)
        if entry is not None:
            await self.open_event(entry)

    async def reschedule(self, event):
        args = event.args
        try:
            entry = self.entries.get(args['id'])
            if entry is None or entry.source == 'google_api' or self.editor_open or self.repository.database.is_locked:
                raise ValueError('일정을 다시 확인해 주세요.')
            old_start = calendar_moment(args['oldStart'], entry.all_day)
            old_end = calendar_moment(args['oldEnd'], entry.all_day)
            if (entry.starts_at != old_start or old_end - old_start != timedelta(minutes=entry.duration_minutes)
                    or args['allDay'] != entry.all_day):
                raise ValueError('다른 화면에서 일정이 변경되었습니다.')
            start = calendar_moment(args['start'], entry.all_day)
            end = calendar_moment(args['end'], entry.all_day)
            self.moving_event = True
            await run.io_bound(self.repository.reschedule, entry, start, end)
        except (KeyError, TypeError, ValueError, OverflowError, DatabaseError) as error:
            ui.notify(str(error), type='negative')
            self.grid.run_method('finishMove', False)
        else:
            self.grid.run_method('finishMove', True)
            ui.notify('일정을 변경했습니다.', type='positive')
        finally:
            self.moving_event = False
            await self.reload()

    async def open_event(self, entry):
        if entry.source in ('custom', 'google_ics', 'neis'):
            key = event_key(entry)
            try:
                entry = await run.io_bound(self.window.event_detail, entry)
            except DatabaseError as error:
                ui.notify(str(error), type='negative')
                return
            if self.grid.is_deleted or not self.is_active() or self.repository.database.is_locked:
                return
            if entry is None or key not in self.entries:
                ui.notify('일정이 변경되었거나 삭제되었습니다.', type='warning')
                await self.reload()
                return
        if entry.source == 'google_ics':
            show_google_event(entry)
        elif entry.source == 'neis':
            show_school_event(entry)
        elif entry.source == 'counseling':
            await self.on_open(entry.id)
        elif entry.source in ('group', 'consultation', 'special_education', 'education_event'):
            if self.on_open_linked is not None:
                await self.on_open_linked(entry)
        else:
            await self.open_event_editor(entry)

    async def open_calendar_editor(self, item=None):
        if self.editor_open or (item is not None and item.source != 'custom'):
            return
        self.calendar_menu.close()
        self.editor_open = True
        dialog = None
        try:
            with ui.context.client.content:
                with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-md p-6'):
                    ui.label('캘린더 수정' if item else '캘린더 추가').classes('text-xl font-bold')
                    name = ui.input('캘린더 이름', value=item.name if item else '', placeholder='예: 학교 일정, 상담실 운영').props('outlined maxlength=100').classes('w-full')
                    color = ui.color_input('색상', value=item.color if item else '#2563eb',
                                           preview=True).props('outlined').classes('w-full')
                    color.picker.q_color.props('format-model=hex')
                    message = ui.label().classes('text-sm text-red-700')
                    with ui.row().classes('w-full justify-end'):
                        cancel = ui.button('취소', on_click=lambda: dialog.submit(False)).props('flat')
                        save = ui.button('저장' if item else '추가', icon='save' if item else 'add')

            saving = False

            async def create():
                nonlocal saving
                if saving:
                    return
                try:
                    value = CalendarInput(name=name.value, color=color.value)
                except ValidationError:
                    message.text = '캘린더 이름(1~100자)과 색상(#RRGGBB 형식)을 확인해 주세요.'
                    return
                saving = True
                for control in (name, color, save, cancel):
                    control.disable()
                try:
                    if item:
                        await run.io_bound(self.repository.update, item.id, value)
                    else:
                        await run.io_bound(self.repository.create, value)
                    dialog.submit(True)
                except DatabaseError as error:
                    message.text = str(error)
                finally:
                    saving = False
                    for control in (name, color, save, cancel):
                        control.enable()
            save.on_click(create)
            if await dialog:
                await self.reload()
                ui.notify('캘린더를 수정했습니다.' if item else '캘린더를 추가했습니다.', type='positive')
        finally:
            self.editor_open = False
            if dialog is not None and not dialog.is_deleted:
                dialog.delete()

    async def delete_calendar(self, item):
        if self.editor_open or item.source not in ('custom', 'google_ics'):
            return
        self.calendar_menu.close()
        self.editor_open = True
        dialog = None
        try:
            with ui.context.client.content:
                with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-md p-6'):
                    google = item.source == 'google_ics'
                    ui.label('구독 캘린더 연결 해제' if google else '캘린더 삭제').classes('text-xl font-bold')
                    ui.label(f'“{item.name}” 캘린더를 {"연결 해제" if google else "삭제"}할까요?').classes('break-words')
                    ui.label('앱의 연결 정보와 캐시만 삭제합니다. 구글의 일정은 유지됩니다.' if google else
                             '이 캘린더에 등록된 일정도 모두 삭제되며 되돌릴 수 없습니다.').classes('text-red-700')
                    message = ui.label().classes('text-sm text-red-700')
                    with ui.row().classes('w-full justify-end'):
                        cancel = ui.button('취소', on_click=lambda: dialog.submit(False)).props('flat')
                        confirm = ui.button('연결 해제' if google else '삭제', icon='link_off' if google else 'delete_outline').props('color=negative')
            deleting = False

            async def remove():
                nonlocal deleting
                if deleting:
                    return
                deleting = True
                cancel.disable()
                confirm.disable()
                try:
                    if item.source == 'google_ics':
                        await run.io_bound(GoogleCalendarRepository(self.repository.database).delete, -item.id - 2)
                    else:
                        await run.io_bound(self.repository.delete, item.id)
                    dialog.submit(True)
                except DatabaseError as error:
                    message.text = str(error)
                finally:
                    deleting = False
                    cancel.enable()
                    confirm.enable()

            confirm.on_click(remove)
            if await dialog:
                await self.reload()
                ui.notify('구독 캘린더 연결을 해제했습니다.' if item.source == 'google_ics' else '캘린더를 삭제했습니다.', type='positive')
        finally:
            self.editor_open = False
            if dialog is not None and not dialog.is_deleted:
                dialog.delete()

    async def open_event_editor(self, entry=None, *, initial_range=None):
        if self.editor_open:
            return
        self.editor_open = True

        async def changed(day):
            if day is not None:
                self.selected = day
                if day != self.anchor:
                    self.anchor = day
                    self.navigate()
                    return
            await self.reload()

        try:
            await open_event_editor(self.repository, self.calendars, self.selected, changed, entry,
                                    initial_range=initial_range, google=self.google, service=self.window.google_sync)
        finally:
            self.editor_open = False
