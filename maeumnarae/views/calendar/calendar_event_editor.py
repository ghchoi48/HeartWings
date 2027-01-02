"""사용자 일정과 예약 상담 일지 추가 화면."""
from datetime import date, datetime, time, timedelta
from nicegui import run, ui
from pydantic import ValidationError
from maeumnarae.core.dates import KST
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.models import CalendarEventInput
from maeumnarae.services.calendar.calendar_reservations import KINDS, reservation_options, save_reservation
from maeumnarae.views.calendar.calendar_reservation_fields import ReservationFields
from maeumnarae.views.journals.journal_defaults import default_duration_minutes
from maeumnarae.views.shared.confirm_dialog import confirm_discard
from maeumnarae.views.shared.delete_action import delete_button
from maeumnarae.views.shared.time_inputs import parse_time
from maeumnarae.views.calendar.event_time_fields import EventTimeFields
from maeumnarae.views.calendar.google_api_editor import open_google_event
from maeumnarae.services.calendar.google_display import GoogleDisplay, writable


async def open_event_editor(repository, calendars, selected, on_change, entry=None, *, initial_range=None,
                            google=GoogleDisplay(), service=None):
    if entry is not None and entry.source == 'google_api':
        await open_google_event(service, entry.occurrence.calendar, selected, on_change, entry=entry)
        return
    calendars = [item for item in calendars if item.source in ('custom', 'counseling')]
    if entry is not None and entry.source != 'custom':
        return
    opened_at = datetime.now(KST).replace(second=0, microsecond=0)
    sources = {item.id: item.source for item in calendars}
    options = {item.id: item.name for item in calendars
               if item.source == 'custom' or (entry is None and item.source == 'counseling')}
    if entry is not None:
        options[entry.calendar_id] = entry.calendar_name
    if not options:
        ui.notify('먼저 일정 등록용 캘린더를 추가해 주세요.', type='info')
        return
    targets = {}
    if entry is None and service:
        targets = {f'google:{c.id}': c for c in google.calendars if writable(c)}
        if targets:
            options = {key: f'오프라인 · {name}' for key, name in options.items()}
            options.update({key: f'구글 · {c.account.label} · {c.name}' for key, c in targets.items()})
    dialog = None
    try:
        local = entry.starts_at.astimezone(KST) if entry else datetime.combine(selected, time(9), KST)
        if initial_range:
            local, selected_end, selected_all_day = initial_range
        custom = [item for item in calendars if item.source == 'custom']
        default_calendar = next((item.id for item in custom if item.visible),
                                custom[0].id if custom else next(iter(options)))
        reservation_data = await run.io_bound(reservation_options, repository.database) if entry is None else ({}, {}, {})
        duration = await run.io_bound(default_duration_minutes, repository.database, fallback=50) if entry is None else 50
        with ui.context.client.content:
            with ui.dialog().props('persistent') as dialog, ui.card().classes('event-dialog w-full max-w-4xl p-6 max-h-[90vh] overflow-y-auto'):
                heading = ui.label('일정 수정' if entry else '일정 추가').classes('text-xl font-bold')
                target = ui.select(options, label='* 캘린더', value=entry.calendar_id if entry else default_calendar).props('outlined').classes('w-full')
                if entry:
                    target.disable()
                title = ui.input('* 일정 제목', value=entry.title if entry else '').props('outlined maxlength=200').classes('w-full')
                end_time = selected_end if initial_range else local + timedelta(minutes=entry.duration_minutes if entry else 60)
                times = EventTimeFields(local, end_time, entry.all_day if entry else bool(initial_range and selected_all_day))
                day, start, end, end_day = times.day, times.start, times.end, times.end_day
                time_row, all_day, separator, all_day_hint = times.row, times.all_day, times.separator, times.hint
                location = ui.input('장소', value=entry.location if entry else '').props('outlined maxlength=200').classes('w-full')
                if initial_range and not selected_all_day:
                    opened_at = local
                    duration = int((selected_end - local).total_seconds() // 60)
                reservation = ReservationFields(repository.database, reservation_data, opened_at, duration, time_row)
                content = ui.textarea('내용', value=entry.content if entry else '').props('outlined maxlength=20000').classes('w-full')
                message = ui.label().classes('text-sm text-red-700')
                with ui.row().classes('w-full justify-end'):
                    cancel = ui.button('취소').props('flat')
                    if entry:
                        async def after_deleted():
                            dialog.submit(False)
                            await on_change(None)
                        delete = delete_button(repository.database, 'event', lambda: entry, after_deleted, blocked=lambda: saving)
                    save = ui.button('일정 저장', icon='save')
        fields = (target, title, day, start, end, end_day, all_day, location, content, *reservation.fields)
        original = tuple(field.value for field in fields)
        saving = False

        def is_reservation():
            return entry is None and sources.get(target.value) == 'counseling'

        def update_time_fields():
            counseling = is_reservation()
            if not entry:
                heading.text = '상담 예약' if counseling else '일정 추가'
                save.text = '예약 저장' if counseling else '일정 저장'
            reservation.panel.set_visibility(counseling)
            reservation.start.set_visibility(counseling)
            reservation.duration.set_visibility(counseling)
            title.set_visibility(not counseling)
            content.set_visibility(not counseling)
            for element in (all_day, location, all_day_hint):
                element.set_visibility(not counseling)
            end_day.set_visibility(not counseling)
            for element in (start, end, separator):
                element.set_visibility(not counseling and not all_day.value)
            start.set_enabled(not saving and not all_day.value)
            end.set_enabled(not saving and not all_day.value)
            reservation.saving = saving
            reservation.update_visibility()

        all_day.on_value_change(update_time_fields)

        # NiceGUI의 이전 표시 값은 선택 항목 객체일 수 있으므로 로컬 번호를 직접 보존한다.
        local_target = target.value

        async def select_calendar(event):
            nonlocal local_target
            if saving or event.value != target.value:
                return
            if type(event.value) is int and event.value in sources:
                local_target = event.value
                update_time_fields()
                return
            if not isinstance(event.value, str) or event.value not in targets:
                target.value = local_target
                return
            target.disable()
            save.disable()
            if (original[1:] != tuple(field.value for field in fields[1:])
                    and not await confirm_discard('작성 중인 내용을 버리고 빈 구글 일정으로 시작할까요?')):
                target.value = local_target
                target.enable()
                save.enable()
                return
            dialog.submit(event.value)

        target.on_value_change(select_calendar)
        update_time_fields()

        async def close():
            if saving:
                return
            if original != tuple(field.value for field in fields):
                if not await confirm_discard():
                    return
            dialog.submit(False)

        async def store():
            nonlocal saving
            if saving or type(target.value) is not int or target.value not in sources or (entry and target.value != entry.calendar_id):
                return
            try:
                counseling = is_reservation()
                if counseling:
                    moment = datetime.combine(date.fromisoformat(day.value), parse_time(reservation.start.value), KST)
                    value = dict(**reservation.values(), title=KINDS[reservation.kind.value], starts_at=moment)
                else:
                    moment = datetime.combine(date.fromisoformat(day.value), time.min if all_day.value else parse_time(start.value), KST)
                    if not 2 <= moment.year <= 9998:
                        raise ValueError
                    final_day = date.fromisoformat(end_day.value)
                    if not 2 <= final_day.year <= 9998 or final_day < moment.date():
                        message.text = '종료 날짜는 시작 날짜 이후여야 합니다.'
                        return
                    ends_at = datetime.combine(final_day, time.min if all_day.value else parse_time(end.value), KST)
                    if not all_day.value and ends_at < moment:
                        message.text = '종료 시간은 시작 시간보다 이를 수 없습니다.'
                        return
                    if all_day.value or ends_at == moment:
                        ends_at += timedelta(days=1)
                    if ends_at <= moment:
                        message.text = '종료 날짜와 시간은 시작 날짜와 시간보다 이후여야 합니다.'
                        return
                    duration_minutes = (ends_at - moment).total_seconds() / 60
                    value = CalendarEventInput(calendar_id=target.value, title=title.value, starts_at=moment,
                                               duration_minutes=duration_minutes,
                                               all_day=all_day.value,
                                               location=location.value or '', content=content.value or '')
            except (ValueError, TypeError):
                message.text = ('학생·사례 등 연결 대상, 날짜·시작 시각, 시간(1~1,440분)을 확인해 주세요.' if is_reservation() else '캘린더, 제목(1~200자), 날짜·시작 시간·종료 시간, 장소(200자 이내), 내용(20,000자 이내)을 확인해 주세요.')
                return
            saving = True
            for field in (*fields, save, cancel):
                field.disable()
            if entry:
                delete.disable()
            try:
                if counseling:
                    await run.io_bound(save_reservation, repository.database, **value)
                else:
                    await run.io_bound(repository.save_event, value, entry.id if entry else None)
                dialog.submit(True)
            except ValidationError:
                message.text = '날짜·시작 시각, 시간(1~1,440분의 정수)을 확인해 주세요.'
            except (DatabaseError, ValueError, TypeError) as error:
                message.text = str(error)
            finally:
                saving = False
                for field in (*fields, save, cancel):
                    field.enable()
                if entry:
                    delete.enable()
                update_time_fields()
                if entry:
                    target.disable()

        cancel.on_click(close)
        save.on_click(store)
        result = await dialog
        if result in targets:
            dialog.delete()
            await open_google_event(service, targets[result], selected, on_change, initial_range=initial_range)
        elif result:
            await on_change(date.fromisoformat(day.value))
            ui.notify('예약 일지를 저장했습니다.' if is_reservation() else '일정을 저장했습니다.', type='positive')
    except DatabaseError as error:
        ui.notify(str(error), type='negative')
    finally:
        if dialog is not None and not dialog.is_deleted:
            dialog.delete()
