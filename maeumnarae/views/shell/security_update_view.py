"""Authenticated legacy upgrade and recovery enrollment before entering the app."""

from nicegui import run, ui

from maeumnarae.core import key_migration
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.key_manager import MAX_FILE_BYTES
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.core.settings_store import SettingsStore
from maeumnarae.views.shell.auto_lock import AutoLock


def show_security_update(database, enter):
    plan = saved = None
    busy = disposed = False

    def discard():
        nonlocal plan, saved
        if plan:
            plan.close()
        plan = saved = None

    def dispose():
        nonlocal disposed
        disposed = True
        if not busy:
            discard()

    async def lock():
        dispose()
        await run.io_bound(database.lock)
        ui.navigate.reload()

    auto_lock = AutoLock(SettingsStore(database.path.parent / 'display-settings.json'), lock)

    def finish(opened):
        auto_lock.locked = True
        auto_lock.timer.deactivate()
        enter(opened)

    def later():
        if busy or disposed:
            return
        discard()
        code.value = ''
        shown.set_text('')
        finish(database)

    async def read_saved(event):
        nonlocal saved
        saved = await event.file.read()
        shown.set_text('')
        upload.reset()
        code.run_method('focus')

    async def proceed():
        nonlocal plan, busy
        if busy or disposed:
            return
        if plan and (not saved or not code.value):
            ui.notify('저장한 복구 파일을 선택하고 기록한 복구 키를 입력해 주세요.', type='warning')
            return
        busy = True
        for control in (submit, defer, upload, code):
            control.disable()
        progress.set_text('복구 자료를 확인하고 업데이트를 적용합니다. 창을 닫지 마세요.' if plan else
                          '기존 자료를 백업하고 새 방식으로 암호화한 자료를 확인하고 있습니다.')
        progress_row.set_visibility(True)
        result = None
        try:
            if not plan:
                plan, document, recovery = await run.io_bound(key_migration.prepare, database)
                if disposed:
                    return
                intro.set_visibility(False)
                subtitle.set_text('백업과 데이터 검사를 마쳤습니다.')
                shown.set_text(recovery)
                enrollment.set_visibility(True)
                submit.set_text('복구 키 확인 및 업데이트 완료')
                ui.download.content(document, '마음나래-복구.json')
            else:
                secret = code.value
                code.value = ''
                result = await run.io_bound(key_migration.apply, database, plan, saved, secret)
                if result is None:
                    raise DatabaseError('마음나래를 다시 열어 업데이트 상태를 확인해 주세요.')
                discard()
                if disposed:
                    result.lock()
                    return
                ui.context.client.on_delete(result.lock)
        except (DatabaseError, ValueError, OSError) as error:
            if not disposed:
                if database.is_locked:
                    discard()
                    ui.navigate.reload()
                    return
                ui.notify('저장 공간과 폴더 권한을 확인해 주세요.' if isinstance(error, OSError) else str(error),
                          type='negative')
        finally:
            busy = False
            if disposed:
                discard()
            else:
                progress_row.set_visibility(False)
                for control in (submit, defer, upload, code):
                    control.enable()
        if result:
            ui.notify('보안 시스템 업데이트를 마쳤습니다. 다음에도 현재 비밀번호로 열 수 있습니다.', type='positive')
            finish(result)

    ui.context.client.on_delete(dispose)
    with ui.card().classes('w-full max-w-2xl m-auto shrink-0 rounded-2xl p-5 sm:p-7 gap-4'):
        with ui.row().classes('items-center flex-nowrap gap-3'):
            ui.icon('verified_user', size='32px', color='primary')
            with ui.column().classes('gap-1 grow min-w-0'):
                ui.label('마음나래 보안 시스템 업데이트').classes('text-xl font-bold leading-snug')
                subtitle = ui.label('데이터 보호 기능 개선').classes('text-sm opacity-80')
            lock_button = ui.button(icon='lock_outline', on_click=auto_lock.lock).props(
                'flat dense aria-label="잠금"').tooltip('자동 잠금까지 남은 시간')
            auto_lock.install(lock_button)
        with ui.column().classes('w-full gap-4') as intro:
            ui.label('상담 자료를 보호하는 방식이 새로워졌습니다. 기존 자료와 비밀번호를 그대로 사용하면서 '
                     '비밀번호를 잊었을 때 복구할 수 있도록 준비합니다.').classes('leading-relaxed')
            ui.separator()
            for text in ('상담 기록과 첨부파일, 개인 설정 유지', '현재 비밀번호 그대로 사용',
                         '비밀번호 분실에 대비한 복구 키 발급', '업데이트 전 암호화된 백업 자동 생성'):
                with ui.row().classes('items-center flex-nowrap gap-2'):
                    ui.icon('check_circle_outline', color='primary', size='19px')
                    ui.label(text)
            ui.label('자료가 많으면 시간이 걸릴 수 있습니다. 저장 공간을 충분히 확보하고 작업 중에는 '
                     '프로그램을 종료하지 마세요. 업데이트한 자료는 이전 버전에서 열 수 없습니다.').classes(
                         'app-primary-soft rounded-lg p-3 text-sm leading-relaxed')
        with ui.column().classes('w-full gap-3') as enrollment:
            ui.label('복구 키를 지금 기록해 주세요').classes('font-semibold text-lg')
            ui.label('내려받은 복구 파일과 아래 키를 서로 다른 안전한 장소에 보관하세요. '
                     '파일을 선택하면 화면에서 키가 사라집니다. 비밀번호와 복구 키를 모두 잃으면 자료를 열 수 없습니다.')
            shown = ui.label().classes('w-full app-primary-soft rounded-lg p-3 select-all break-all font-mono')
            upload = SecureUpload(label='저장한 복구 파일 확인', auto_upload=True, max_file_size=MAX_FILE_BYTES,
                                  on_upload=read_saved).classes('w-full max-w-full')
            code = ui.input('기록한 복구 키', password=True, password_toggle_button=True).props(
                'outlined autocomplete=off').classes('w-full')
            ui.label('나중에 진행하면 원본을 계속 사용합니다. 방금 받은 파일과 키는 등록되지 않습니다.').classes('text-sm')
        enrollment.set_visibility(False)
        with ui.row().classes('items-center gap-2 flex-nowrap').props('role=status') as progress_row:
            ui.spinner(size='20px')
            progress = ui.label().classes('text-sm')
        progress_row.set_visibility(False)
        with ui.column().classes('w-full gap-2'):
            submit = ui.button('보안 시스템 업데이트', on_click=proceed).props('unelevated rounded').classes('w-full')
            defer = ui.button('나중에 진행', on_click=later).props('outline rounded').classes('w-full')
