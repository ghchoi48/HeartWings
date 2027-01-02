"""기존 일정 추가·상세에서 명시적으로 선택한 구글 일정 한 건을 편집한다."""

from dataclasses import replace
from datetime import date, datetime, time, timedelta

from nicegui import run, ui

from maeumnarae.core.dates import KST
from maeumnarae.core.google_api_models import GoogleEventWrite
from maeumnarae.services.calendar.google_api import GoogleApiError
from maeumnarae.services.calendar.google_display import writable
from maeumnarae.services.calendar.google_recurrence import EDIT_SCOPES, WEB_URL
from maeumnarae.views.calendar.event_time_fields import EventTimeFields
from maeumnarae.views.calendar.google_accounts import WRAP, google_dialog, google_error, waiting
from maeumnarae.views.shared.confirm_dialog import confirm_discard
from maeumnarae.views.shared.time_inputs import parse_time

REPEAT = {'': '반복 안 함', 'DAILY': '매일', 'WEEKLY': '매주', 'MONTHLY': '매월', 'YEARLY': '매년'}


def as_local(value):
    return value.astimezone(KST) if isinstance(value, datetime) else datetime.combine(value, time.min, KST)


def event_values(event, first=None, last=None):
    return GoogleEventWrite(summary=event.summary, location=event.location, description=event.description,
                            start=first or event.start_value, end=last or event.end_value)


def draft_values(title, location, content, times, repeat='', *, original=None):
    if not title or not title.strip() or repeat not in REPEAT:
        raise ValueError
    start, end = date.fromisoformat(times.day.value), date.fromisoformat(times.end_day.value)
    if not 2 <= start.year <= end.year <= 9998:
        raise ValueError
    if times.all_day.value:
        end += timedelta(days=1)
    else:
        start = datetime.combine(start, parse_time(times.start.value), KST)
        end = datetime.combine(end, parse_time(times.end.value), KST)
    if original and type(start) is not type(original.start):
        raise ValueError
    zone = 'Asia/Seoul' if not original and not times.all_day.value else None
    if original and (start, end) == (original.start, original.end):
        start = end = None
    return GoogleEventWrite(summary=title, location=location or '', description=content or '',
                            start=start, end=end, start_zone=zone, end_zone=zone,
                            recurrence=(f'RRULE:FREQ={repeat}',) if repeat else None)


def show_values(value):
    ui.label(value.summary or '(제목 없음)').classes(WRAP + ' font-semibold')
    if type(value.start) is date:
        ui.label(f'{value.start:%Y.%m.%d} ~ {value.end - timedelta(days=1):%Y.%m.%d} · 종일')
    else:
        ui.label(f'{as_local(value.start):%Y.%m.%d %H:%M} ~ {as_local(value.end):%Y.%m.%d %H:%M} (한국 시간)')
    for text in (value.location, value.description):
        if text:
            ui.label(text).classes(WRAP + ' whitespace-pre-wrap')


async def details(calendar, values, read_only):
    with google_dialog('구글 일정') as dialog:
        ui.label(f'{calendar.account.label} · {calendar.name}').classes(WRAP)
        show_values(values)
        if read_only:
            ui.badge('읽기 전용').props('outline')
            if calendar.error_code:
                ui.label(str(GoogleApiError(calendar.error_code)))
            elif not calendar.sync_enabled:
                ui.label('동기화가 꺼져 있습니다.')
            ui.link('구글 캘린더 열기', WEB_URL, new_tab=True)
            ui.button('닫기', on_click=lambda: dialog.submit(None)).props('flat')
        else:
            scope = ui.radio(EDIT_SCOPES, value='one').props('dense')
            ui.label('전체를 선택하면 첫 일정의 날짜와 시간을 기준으로 수정합니다.').classes('text-sm')
            with ui.row().classes('w-full justify-end'):
                ui.button('취소', on_click=lambda: dialog.submit(None)).props('flat')
                ui.button('수정 또는 삭제', on_click=lambda: dialog.submit(scope.value))
        return await dialog


async def compare_changes(latest, mine, deleting):
    with google_dialog('다른 기기에서 이 일정이 변경되었습니다.', 'max-w-3xl') as dialog:
        with ui.row().classes('w-full items-start'):
            for label, value in [('구글 일정', latest), ('삭제하려던 일정' if deleting else '내가 수정한 내용', mine)]:
                with ui.column().classes('flex-1 min-w-56 max-w-full gap-2'):
                    ui.label(label).classes('text-primary font-semibold')
                    show_values(value)
        ui.label('내용을 확인한 뒤 다시 저장하거나 삭제할 수 있습니다.').classes('text-sm')
        with ui.row().classes('w-full justify-end'):
            ui.button('취소', on_click=lambda: dialog.submit('cancel')).props('flat')
            ui.button('구글 일정 확인', on_click=lambda: dialog.submit('latest')).props('outline')
            ui.button('삭제 다시 검토' if deleting else '내 수정 내용 검토', on_click=lambda: dialog.submit('review'))
        return await dialog or 'cancel'


async def edit_form(editor, calendar, original, initial, scope, *, review=False):
    with google_dialog('구글 일정 수정' if original else '구글 일정 추가', 'max-w-4xl') as dialog:
        ui.label(f'구글에 저장 · {calendar.account.label} · {calendar.name}').classes(WRAP + ' text-primary font-semibold')
        if scope:
            ui.badge(EDIT_SCOPES[scope]).props('outline')
        ui.label('입력한 내용은 구글로 전송됩니다. 학생 정보나 상담 기록을 입력하지 마세요.').classes('text-sm')
        title = ui.input('* 일정 제목', value=initial.summary).props('outlined').classes('w-full')
        times = EventTimeFields(as_local(initial.start), as_local(initial.end), type(initial.start) is date)
        if original:
            times.all_day.disable()

        def update_time():
            for field in (times.start, times.separator, times.end):
                field.set_visibility(not times.all_day.value)
            times.hint.set_visibility(times.all_day.value)

        times.all_day.on_value_change(update_time)
        update_time()
        repeat = None if original else ui.select(REPEAT, value='', label='반복').props('outlined').classes('w-full')
        location = ui.input('장소', value=initial.location).props('outlined').classes('w-full')
        content = ui.textarea('내용', value=initial.description).props('outlined rows=3').classes('w-full')
        message = ui.label().classes('text-sm text-negative').props('role=status')
        fields = [title, times.day, times.end_day, times.start, times.end, location, content, times.all_day]
        if repeat is not None:
            fields.append(repeat)
        before = [field.value for field in fields]
        busy = False

        async def close():
            if not busy and (before == [field.value for field in fields] or await confirm_discard()):
                dialog.submit(None)

        async def submit(deleting=False):
            nonlocal busy
            if busy:
                return
            busy = True
            draft = None
            try:
                if deleting:
                    extent = f'({EDIT_SCOPES[scope]})' if scope else ''
                    if not await confirm_discard(f'구글 캘린더에서 이 일정{extent}을 삭제할까요?',
                                                 confirm_text='구글에서 삭제', cancel_text='취소'):
                        return
                else:
                    try:
                        draft = draft_values(title.value, location.value, content.value, times,
                                             repeat.value if repeat is not None else '', original=original)
                    except (ValueError, TypeError, OverflowError):
                        message.text = '제목과 날짜를 확인해 주세요. 종료 시간은 시작 시간보다 늦어야 합니다.'
                        return
                for control in [*fields, *buttons]:
                    control.disable()
                message.text = '구글에서 삭제 중…' if deleting else '구글에 저장 중…'
                result = await editor.delete(confirmed=True) if deleting else await editor.save(draft)
                dialog.submit((result, draft))
            except Exception as error:
                # 편집기는 한 번만 제출한다. 결과가 불확실할 때도 새 쓰기를 만들지 않는다.
                if scope and isinstance(error, GoogleApiError) and error.code == 'conflict':
                    dialog.submit((None, draft))
                    return
                message.text = google_error(error)
                cancel.enable()
                cancel.text = '닫기'
            finally:
                busy = False

        with ui.row().classes('w-full justify-end sticky pt-2').style(
                'background:inherit; bottom:-1.5rem; padding-bottom:1.5rem; margin-bottom:-1.5rem'):
            cancel = ui.button('취소', on_click=close).props('flat')
            buttons = [cancel]
            if original:
                buttons.append(ui.button('구글에서 삭제', on_click=lambda: submit(True)).props('flat color=negative'))
            buttons.append(ui.button('다시 저장' if review else '구글에 저장', icon='save', on_click=lambda: submit()))
        return await dialog


async def latest_occurrence(service, item):
    """반복 변경의 사전 검사에서 충돌하면 같은 원본과 원래 시작 시각만 다시 고른다."""
    current = await run.io_bound(service.repo.current_calendar, item.calendar)
    refreshed = await service.sync(current)
    if not refreshed or not writable(refreshed):
        raise GoogleApiError(refreshed.error_code if refreshed and refreshed.error_code else 'conflict')
    day = as_local(item.start).date()
    period = await service.occurrences(refreshed, start=day, end=day + timedelta(days=1))
    matches = [row for row in period.items if row.master and row.master.remote_event_id == item.master.remote_event_id
               and row.original_start == item.original_start]
    if period.warning or len(matches) != 1:
        raise GoogleApiError('series')
    return matches[0]


async def open_google_event(service, calendar, selected, on_change, *, entry=None, initial_range=None):
    if service is None:
        return
    scope = original = None
    changed_day = None
    try:
        if entry:
            item = entry.occurrence
            # 캐시가 표시된 뒤 계정 해제·숨김·다른 창의 수정이 있으면 상세를 열지 않는다.
            calendar, event = await run.io_bound(service.repo.display_event, calendar, item.event.id)
            if event != item.event:
                raise GoogleApiError('conflict')
            item = replace(item, calendar=calendar)
            original = event_values(item.event, item.start, item.end)
            if entry.read_only or item.master:
                scope = await details(calendar, original, entry.read_only)
                if not scope or entry.read_only:
                    return
                editor = await waiting('반복 일정을 확인하고 있습니다.',
                                       service.edit_occurrence(calendar, item, scope=scope))
                if editor is None:
                    return
                if scope == 'all':
                    original = event_values(item.master)
            else:
                editor = await service.edit(calendar, item.event)
            initial = original
        else:
            if not writable(calendar):
                raise GoogleApiError('permission')
            editor = await service.edit(calendar)
            first = datetime.combine(selected, time(9), KST)
            first, last, all_day = initial_range or (first, first + timedelta(hours=1), False)
            initial = GoogleEventWrite(summary='', location='', description='', start=first.date() if all_day else first,
                                       end=last.date() if all_day else last)
        review = False
        while True:
            answer = await edit_form(editor, calendar, original, initial, scope, review=review)
            if not answer:
                return
            result, draft = answer
            while result and result.status in ('unknown', 'cache_pending'):
                with google_dialog('구글 일정 확인') as dialog:
                    ui.label('구글에 반영했지만 목록을 갱신하지 못했습니다.' if result.status == 'cache_pending'
                             else '변경 결과를 확인하지 못했습니다. 다시 등록하기 전에 결과를 확인해 주세요.')
                    ui.button('결과 확인', on_click=lambda: dialog.submit(True))
                    ui.button('닫기', on_click=lambda: dialog.submit(False)).props('flat')
                    if not await dialog:
                        return
                result = await editor.check_result()
            if result and result.status != 'conflict':
                messages = {'saved': '구글에 저장했습니다.', 'deleted': '구글에서 삭제했습니다.',
                            'already_deleted': '이미 삭제된 구글 일정입니다.', 'rolled_back': '변경 전 상태로 돌아갔습니다.'}
                if result.status in messages:
                    ui.notify(messages[result.status], type='positive' if result.status in ('saved', 'deleted') else 'info')
                if result.status == 'saved' and draft and draft.start:
                    changed_day = as_local(draft.start).date()
                return
            mine = draft or original
            if mine.start is None:
                mine = mine.model_copy(update={'start': original.start, 'end': original.end})
            if result is None:
                item = await latest_occurrence(service, item)
                calendar = item.calendar
                latest = (event_values(item.master) if scope == 'all'
                          else event_values(item.event, item.start, item.end))
            else:
                calendar = result.calendar
                latest = event_values(result.event)
            choice = await compare_changes(latest, mine, draft is None)
            if result:
                resolved = await editor.resolve(choice)
            if choice == 'latest':
                await details(calendar, event_values(resolved) if result else latest, True)
            if choice != 'review':
                return
            editor = resolved if result else await service.edit_occurrence(calendar, item, scope=scope)
            original = latest
            initial = mine if draft else latest
            review = True
    except Exception as error:
        ui.notify(google_error(error), type='warning')
    finally:
        await on_change(changed_day)
