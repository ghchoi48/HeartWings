"""Authenticated legacy upgrade and recovery enrollment before entering the app."""

import asyncio

from nicegui import run, ui

from maeumnarae.core import key_migration, recovery_pdf
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.key_manager import MIN_PASSWORD_LENGTH
from maeumnarae.core.settings_store import SettingsStore
from maeumnarae.views.shell.auto_lock import AutoLock


def show_security_update(database, enter):
    plan = recovery = document = None
    busy = disposed = False

    def discard():
        nonlocal plan, recovery, document
        if plan:
            plan.close()
        plan = recovery = document = None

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

    def download():
        if document and not disposed:
            ui.download.content(document, recovery_pdf.FILENAME, media_type='application/pdf')

    def phase(name):
        if disposed:
            return
        index = phases.index(name) if name else -1
        for i, icon in enumerate(markers):
            icon.set_name('check_circle' if i < index else
                          'radio_button_checked' if i == index else 'radio_button_unchecked')
            icon.classes('text-primary' if i <= index else 'opacity-50',
                         remove='opacity-50' if i <= index else 'text-primary')
        if name:
            progress.set_text(messages[name])

    async def proceed():
        nonlocal plan, busy, document, recovery
        if busy or disposed:
            return
        if not plan:
            if len(password.value or '') < MIN_PASSWORD_LENGTH:
                ui.notify(f'새 비밀번호를 {MIN_PASSWORD_LENGTH}글자 이상 입력해 주세요.', type='warning')
                password.run_method('focus')
                return
            if password.value != repeat.value:
                ui.notify('새 비밀번호가 일치하지 않습니다. 다시 확인해 주세요.', type='warning')
                repeat.value = ''
                repeat.run_method('focus')
                return
        busy = True
        for control in (submit, retry, password, repeat):
            control.disable()
        phase('recovery' if plan else 'backup')
        progress_row.set_visibility(True)
        result = None
        try:
            if not plan:
                loop = asyncio.get_running_loop()
                prepared = await run.io_bound(key_migration.prepare, database, password.value,
                                              on_phase=lambda name: loop.call_soon_threadsafe(phase, name))
                if prepared is None:
                    raise DatabaseError('업데이트 준비가 중단되었습니다. 다시 시도해 주세요.')
                plan, recovery = prepared
                if disposed:
                    return
                password.value = repeat.value = ''
                try:
                    document = await run.io_bound(recovery_pdf.create, recovery)
                    if not document:
                        raise ValueError('복구 키 PDF 생성을 다시 시도해 주세요.')
                except ValueError:
                    discard()
                    raise
                if disposed:
                    return
                intro.set_visibility(False)
                phase('recovery')
                subtitle.set_text('백업과 무결성 검사를 마쳤습니다.')
                shown.set_text(recovery)
                enrollment.set_visibility(True)
                submit.set_text('업데이트 완료')
                download()
            else:
                result = await run.io_bound(key_migration.apply, database, plan, recovery)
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
                if not plan:
                    phase(None)
                ui.notify('저장 공간과 폴더 권한을 확인해 주세요.' if isinstance(error, OSError) else str(error),
                          type='negative')
        finally:
            busy = False
            if disposed:
                discard()
            else:
                progress_row.set_visibility(False)
                for control in (submit, retry, password, repeat):
                    control.enable()
        if result:
            shown.set_text('')
            ui.notify('보안 시스템 업데이트를 마쳤습니다. 다음부터 새 비밀번호로 열어 주세요.', type='positive')
            finish(result)

    ui.context.client.on_delete(dispose)
    with ui.card().classes('w-full max-w-2xl m-auto shrink-0 rounded-2xl p-5 sm:p-7 gap-3 sm:gap-4').style('word-break: keep-all'):
        with ui.row().classes('items-center flex-nowrap gap-3'):
            ui.icon('verified_user', size='32px', color='primary')
            with ui.column().classes('gap-1 grow min-w-0'):
                ui.label('마음나래 보안 시스템 업데이트').classes('text-xl font-bold leading-snug')
                subtitle = ui.label('비밀번호 변경 · 최초 1회').classes('text-sm opacity-80')
            lock_button = ui.button(icon='lock_outline', on_click=auto_lock.lock).props(
                'flat dense aria-label="잠금"').tooltip('자동 잠금까지 남은 시간')
            auto_lock.install(lock_button)
        with ui.column().classes('w-full gap-3') as intro:
            ui.label('기존과 다른 비밀번호를 설정해 주세요. 상담 기록과 첨부파일, 설정은 유지됩니다.').classes('leading-relaxed')
            with ui.grid(columns=None).classes('w-full grid-cols-1 sm:grid-cols-2 gap-3'):
                password = ui.input(f'새 비밀번호 ({MIN_PASSWORD_LENGTH}글자 이상)', password=True,
                                    password_toggle_button=True).props('outlined autocomplete=new-password').classes('w-full')
                repeat = ui.input('새 비밀번호 확인', password=True, password_toggle_button=True).props(
                    'outlined autocomplete=new-password').classes('w-full')
                password.on('keydown.enter', lambda: repeat.run_method('focus'))
                repeat.on('keydown.enter', proceed)
        messages = {
            'backup': '기존 자료를 검사하고 암호화된 백업을 만들고 있습니다.',
            'convert': '백업 사본을 키 슬롯 방식으로 전환하고 있습니다.',
            'verify': '원본과 전환한 자료를 대조하고 무결성을 검사하고 있습니다.',
            'recovery': '복구 키를 확인하고 업데이트를 적용하고 있습니다.',
        }
        phases = list(messages)
        markers = []
        with ui.grid(columns=2).classes('w-full gap-3 text-sm'):
            for title in ('암호화 백업', '키 슬롯 전환', '무결성 검사', '복구 키 등록'):
                with ui.row().classes('items-center flex-nowrap gap-2'):
                    markers.append(ui.icon('radio_button_unchecked', size='18px').classes('opacity-50'))
                    ui.label(title)
        with intro:
            ui.label('복구 키 PDF가 자동으로 저장됩니다. 작업 중에는 창을 닫지 마세요. '
                     '업데이트한 자료는 이전 버전에서 열 수 없습니다.').classes(
                         'app-primary-soft rounded-lg p-3 text-sm leading-relaxed')
        with ui.column().classes('w-full gap-3') as enrollment:
            ui.label('복구 키 PDF를 안전하게 보관해 주세요').classes('font-semibold text-lg')
            ui.label('PDF에 아래 복구 키가 그대로 적혀 있습니다. 비밀번호를 잊으면 이 키를 입력하세요. '
                     'PDF를 다른 사람과 공유하지 말고 상담 자료와 분리해 보관하세요.').classes('leading-relaxed')
            shown = ui.label().classes('w-full app-primary-soft rounded-lg p-3 select-all break-all font-mono')
            retry = ui.button('복구 키 PDF 다시 받기', icon='download', on_click=download).props('flat dense')
            ui.label('업데이트를 완료하면 새 비밀번호와 복구 키가 적용됩니다.').classes('text-sm')
        enrollment.set_visibility(False)
        with ui.row().classes('items-center gap-2 flex-nowrap').props('role=status') as progress_row:
            ui.spinner(size='20px')
            progress = ui.label().classes('text-sm')
        progress_row.set_visibility(False)
        with ui.column().classes('w-full gap-2'):
            submit = ui.button('보안 시스템 업데이트', on_click=proceed).props('unelevated rounded').classes('w-full')
