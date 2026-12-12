"""현재 DB의 비밀번호 변경 다이얼로그."""

from nicegui import run, ui

from maeumnarae.core.key_manager import MIN_PASSWORD_LENGTH
from maeumnarae.core.database import Database, DatabaseError, validate_new_password
from maeumnarae.views.settings.recovery_settings_view import build_recovery_settings


def build_password_settings(database: Database) -> None:
    uses_slots = database.uses_keyslots
    busy = False

    def clear():
        current.value = new.value = confirmation.value = ''
        for field in (current, new, confirmation):
            field.update()

    def close():
        if busy:
            return
        clear()
        dialog.close()

    async def change():
        nonlocal busy
        if busy:
            return
        old_secret, new_secret = current.value or '', new.value or ''
        if not old_secret or not new_secret or not confirmation.value:
            ui.notify('현재 비밀번호와 새 비밀번호, 확인란을 모두 입력해 주세요.', type='negative')
            return
        try:
            if len(new_secret) < MIN_PASSWORD_LENGTH:
                raise ValueError(f'새 비밀번호를 {MIN_PASSWORD_LENGTH}글자 이상 입력해 주세요.')
            validate_new_password(new_secret)
        except ValueError as error:
            ui.notify(str(error), type='negative')
            return
        if new_secret != confirmation.value:
            ui.notify('새 비밀번호와 확인 값이 일치하지 않습니다.', type='negative')
            return
        if old_secret == new_secret:
            ui.notify('새 비밀번호는 현재 비밀번호와 다르게 입력해 주세요.', type='negative')
            return
        busy = True
        progress.set_visibility(True)
        for element in (current, new, confirmation, button, cancel):
            element.disable()
        button.props('loading')
        try:
            await run.io_bound(database.change_password, old_secret, new_secret)
            ui.notify('비밀번호를 변경했습니다. 다음 DB 열기부터 새 비밀번호를 사용하세요.', type='positive')
            dialog.close()
        except (DatabaseError, ValueError) as error:
            ui.notify(str(error), type='negative')
        finally:
            clear()
            old_secret = new_secret = ''
            for element in (current, new, confirmation, button, cancel):
                element.enable()
            button.props(remove='loading')
            busy = False
            progress.set_visibility(False)

    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-md p-6 gap-4'):
        ui.label('비밀번호 변경').classes('text-xl font-bold')
        ui.label(f'새 비밀번호를 {MIN_PASSWORD_LENGTH}글자 이상 입력해 주세요.')
        if uses_slots:
            ui.label('이전 보안 설정 파일과 당시 비밀번호를 함께 가진 사람은 변경 후에도 데이터에 접근할 수 있습니다. '
                     '유출이 의심되면 상세 보안 설정에서 암호화 키를 교체하세요.')
        else:
            ui.label('이 DB는 이전 형식입니다. 비밀번호를 변경하면 전체 DB를 다시 암호화합니다.')
        current = ui.input('현재 비밀번호', password=True, password_toggle_button=True).props(
            'outlined autofocus autocomplete=current-password').classes('w-full')
        new = ui.input('새 비밀번호', password=True, password_toggle_button=True).props(
            'outlined autocomplete=new-password').classes('w-full')
        confirmation = ui.input('새 비밀번호 확인', password=True, password_toggle_button=True).props(
            'outlined autocomplete=new-password').classes('w-full')
        progress = ui.label('비밀번호를 변경하고 있습니다. 저장을 마칠 때까지 창을 닫지 마세요.').props('role=status')
        progress.set_visibility(False)
        with ui.row().classes('w-full justify-end gap-2'):
            cancel = ui.button('취소', on_click=close).props('flat')
            button = ui.button('변경', icon='lock_reset', on_click=change)
    dialog.on('hide', clear)
    ui.button('비밀번호 변경', icon='lock_reset', on_click=dialog.open)
    if uses_slots:
        build_recovery_settings(database)
