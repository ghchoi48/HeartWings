"""캘린더 목록의 계정별 표시와 선택. 구독 주소와 원격 식별자는 화면으로 보내지 않는다."""

import asyncio
from contextlib import contextmanager

from nicegui import run, ui

from maeumnarae.core.dates import KST
from maeumnarae.services.calendar.google_api import GoogleApiError
from maeumnarae.services.calendar.google_api_events import WRITE_ROLES
from maeumnarae.services.calendar.google_auth import GoogleAuthError
from maeumnarae.services.calendar.google_recurrence import WEB_URL
from maeumnarae.views.shared.confirm_dialog import confirm_discard

WRAP = 'w-full min-w-0 break-all'
DUPLICATE = '이미 주소로 구독 중입니다. 두 곳에 같은 일정이 표시될 수 있습니다.'


@contextmanager
def google_dialog(title, width='max-w-lg'):
    with ui.context.client.content:
        dialog = ui.dialog().props('persistent')
    try:
        with dialog, ui.card().classes(f'w-full {width} max-h-[90vh] overflow-y-auto p-6'):
            ui.label(title).classes('text-xl font-bold')
            yield dialog
    finally:
        if not dialog.is_deleted:
            dialog.delete()


def google_error(error):
    if isinstance(error, (GoogleApiError, GoogleAuthError)):
        return str(error)
    return '구글 캘린더를 확인하지 못했습니다. 새로고침 후 다시 시도해 주세요.'


def icon_button(icon, label, action):
    return ui.button(icon=icon, on_click=action).props(
        f'flat round dense aria-label="{label}"').tooltip(label)


def render_accounts(display, manage):
    for account in display.accounts:
        with ui.row().classes('w-full items-center flex-nowrap gap-1'):
            ui.label(account.label).classes('flex-1 min-w-0 break-all font-semibold')
            if account.state == 'connected':
                icon_button('add', '구글 캘린더 선택', lambda a=account: manage('choose', a))
            icon_button('sync_lock', '계정 다시 연결', lambda a=account: manage('connect', a))
            icon_button('link_off', '계정 연결 해제', lambda a=account: manage('disconnect', a))
        if account.state == 'reconnect':
            ui.label('구글 계정을 다시 연결해 주세요.').classes('text-sm text-negative')
        for item in display.calendars:
            if item.account != account:
                continue
            with ui.column().classes('w-full gap-1'):
                with ui.row().classes('w-full items-center flex-nowrap gap-2'):
                    ui.element('span').classes('w-3 h-3 rounded-full shrink-0').style(f'background:{item.color}')
                    ui.checkbox(item.name, value=item.visible,
                                on_change=lambda e, c=item: manage('visible', c, e.value)).classes(
                                    'flex-1 min-w-0 break-all')
                    icon_button('tune', '동기화 및 색상 설정', lambda c=item: manage('settings', c))
                hints = []
                if item.access_role not in WRITE_ROLES:
                    hints.append('읽기 전용')
                if not item.sync_enabled or not item.visible:
                    hints.append('동기화 중지됨')
                elif item.error_code:
                    hints.append(str(GoogleApiError(item.error_code)))
                    if item.last_success_at:
                        hints.append(f'마지막 동기화 {item.last_success_at.astimezone(KST):%m월 %d일 %H:%M}')
                if item.remote_id in display.subscriptions:
                    hints.append(DUPLICATE)
                if hints:
                    ui.label(' · '.join(hints)).classes('text-xs pl-5')
                if item.id in display.splits and item.sync_enabled:
                    ui.button('나눈 일정 확인', on_click=lambda c=item: manage('split', c)).props('flat dense')


async def waiting(message, operation):
    task = asyncio.create_task(operation)
    with google_dialog(message) as dialog:
        ui.spinner()
        ui.button('취소', on_click=lambda: task.cancel()).props('flat')
        dialog.open()
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return None


async def connect(service, previous):
    with google_dialog('구글 계정 다시 연결' if previous else '구글 계정 연결') as dialog:
        ui.label('브라우저에서 구글 일정 조회와 변경을 허용해 주세요. 마음나래는 선택한 캘린더만 동기화합니다.')
        ui.label('오프라인 일정과 상담 기록은 전송하지 않습니다.').classes('text-sm')
        label = ui.input('* 계정 별명', value=previous.label if previous else '', placeholder='예: 학교 업무').props(
            'outlined maxlength=80').classes('w-full')
        with ui.row().classes('w-full justify-end'):
            ui.button('취소', on_click=lambda: dialog.submit(None)).props('flat')
            ui.button('브라우저에서 연결', on_click=lambda: dialog.submit(label.value.strip())).bind_enabled_from(
                label, 'value', backward=lambda value: bool(value and value.strip()))
        name = await dialog
    if name:
        return await waiting('브라우저에서 로그인을 마쳐 주세요.', service.auth.connect(name, previous=previous))


async def choose_calendar(service, account, display):
    choices = await waiting('캘린더를 불러오는 중입니다.', service.calendar_choices(account))
    if choices is None:
        return
    existing = {c.remote_id for c in display.calendars if c.account == account}
    with google_dialog('구글 캘린더 선택') as dialog:
        ui.label(account.label).classes(WRAP + ' font-semibold')
        ui.label('추가할 캘린더를 선택하세요. 이미 추가한 항목을 선택하면 정보를 갱신합니다.').classes('text-sm')
        checks = []

        def selected():
            return [item for item, check in checks if check.value]

        def update_action():
            items = selected()
            refresh = sum(item.remote_id in existing for item in items)
            add = len(items) - refresh
            actions = []
            if add:
                actions.append(f'{add}개 추가')
            if refresh:
                actions.append(f'{refresh}개 정보 갱신')
            apply.set_text(' · '.join(actions) or '선택한 캘린더 추가')
            apply.set_enabled(bool(items))

        if not choices:
            ui.label('사용할 수 있는 캘린더가 없습니다.')
        with ui.column().classes('w-full min-h-0 overflow-y-auto flex-nowrap gap-2'):
            for item in choices:
                with ui.row().classes('w-full items-center flex-nowrap gap-2'):
                    ui.element('span').classes('w-3 h-3 rounded-full shrink-0').style(f'background:{item.color}')
                    with ui.column().classes('flex-1 min-w-0 gap-1'):
                        check = ui.checkbox(item.name, on_change=update_action).classes(WRAP)
                        checks.append((item, check))
                        if item.remote_id in existing:
                            ui.label('이미 추가됨 · 선택 시 정보 갱신').classes('text-xs pl-10')
                        if item.access_role not in WRITE_ROLES:
                            ui.label('읽기 전용').classes('text-xs pl-10')
                        if item.remote_id in display.subscriptions:
                            ui.label(DUPLICATE).classes('text-xs pl-10')
        with ui.row().classes('w-full justify-end items-center shrink-0'):
            ui.button('닫기', on_click=lambda: dialog.submit(None)).props('flat')
            apply = ui.button('선택한 캘린더 추가', on_click=lambda: dialog.submit(selected()))
            apply.disable()
        selection = await dialog
    if selection:
        await run.io_bound(service.repo.save_calendars, account, selection)


async def settings(repo, item):
    with google_dialog('구글 캘린더 설정') as dialog:
        ui.label(f'{item.account.label} · {item.name}').classes(WRAP)
        enabled = ui.switch('동기화 사용', value=item.sync_enabled)
        ui.label('동기화를 끄면 저장된 일정만 볼 수 있습니다. 숨긴 캘린더는 동기화하지 않습니다.').classes('text-sm')
        color = ui.color_input('마음나래 표시 색상', value=item.color, preview=True).props('outlined').classes('w-full')
        color.picker.q_color.props('format-model=hex')
        with ui.row().classes('w-full items-center'):
            ui.button('목록에서 제거', on_click=lambda: dialog.submit('remove')).props('flat color=negative')
            ui.space()
            ui.button('취소', on_click=lambda: dialog.submit(None)).props('flat')
            ui.button('저장', on_click=lambda: dialog.submit('save'))
        action = await dialog
        if action == 'save':
            await run.io_bound(repo.set_preferences, item, visible=item.visible, sync_enabled=enabled.value,
                               color=color.value)
        if action == 'remove' and await confirm_discard(
                '마음나래에서 이 캘린더의 연결과 저장된 일정을 지울까요? 구글 일정은 유지됩니다.',
                confirm_text='제거', cancel_text='취소'):
            await run.io_bound(repo.disconnect_calendar, item)


async def review_split(service, item):
    result = await service.check_split(item)
    if result.status == 'unknown':
        with google_dialog('나눈 일정 확인') as dialog:
            ui.label('구글에서 나눈 일정을 확인해 주세요. 남은 작업을 마치면 두 일정의 기간을 조정하거나 중복 일정을 정리합니다.')
            ui.link('구글 캘린더 열기', WEB_URL, new_tab=True)
            ui.button('남은 작업 마치기', on_click=lambda: dialog.submit('finish'))
            ui.button('웹에서 직접 정리한 내용 불러오기', on_click=lambda: dialog.submit('web')).props('outline')
            ui.button('취소', on_click=lambda: dialog.submit(None)).props('flat')
            choice = await dialog
        if not choice:
            return
        if choice == 'web':
            await service.accept_web_changes(item, confirmed=True)
            return
        result = await service.check_split(item, finish=True)
    if result.status == 'unknown':
        ui.notify('구글 캘린더에서 나눈 일정을 확인해 주세요.', type='warning')
    else:
        ui.notify('일정 확인을 마쳤습니다.', type='positive')


async def manage_account(service, display, action, item, value):
    if service is None:
        ui.notify('이 앱에는 구글 계정 연결 설정이 없습니다. 관리자에게 문의해 주세요.', type='info')
        return
    if action == 'connect':
        item = await connect(service, item)
        if item:
            await choose_calendar(service, item, display)
    elif action == 'choose':
        await choose_calendar(service, item, display)
    elif action == 'visible':
        await run.io_bound(service.repo.set_preferences, item, visible=value, sync_enabled=item.sync_enabled)
    elif action == 'settings':
        await settings(service.repo, item)
    elif action == 'split':
        await review_split(service, item)
    elif action == 'disconnect' and await confirm_discard(
            '이 계정의 연결과 이곳에 저장된 구글 일정을 지울까요? 구글 원본과 주소로 구독한 캘린더는 유지됩니다.',
            title=f'{item.label} 연결 해제', confirm_text='연결 해제', cancel_text='취소'):
        await service.auth.disconnect(item)
