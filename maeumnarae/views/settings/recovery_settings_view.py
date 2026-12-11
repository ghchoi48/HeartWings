"""Recovery credential enrollment, export and password reset dialogs."""

from nicegui import run, ui

from maeumnarae.core import key_rotation, slot_management as service
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.key_manager import MAX_FILE_BYTES
from maeumnarae.core.secure_upload import SecureUpload


def _secret(label):
    return ui.input(label, password=True, password_toggle_button=True).props(
        'outlined autocomplete=off').classes('w-full')


def build_recovery_settings(db):
    action = ''
    candidate = saved = None
    busy = False

    def clear():
        nonlocal candidate, saved
        if isinstance(candidate, key_rotation.Rotation):
            candidate.close()
        candidate = saved = None
        accepted.value = False
        # A dialog unmount can restore the input's old client-side props.
        # Send the empty value even when the server value is already empty.
        for field in (password, confirm, new, repeat):
            field.value = ''
            field.update()
            field.enable()
        shown.set_text('')
        upload.reset()
        verification.set_visibility(False)

    def refresh():
        registered = db._binding[3] is not None
        status.set_text('복구 키가 등록되어 있습니다.' if registered else
                        '복구 키가 등록되어 있지 않습니다. 비밀번호를 잊었을 때를 대비해 만들어 두세요.')
        issue.set_text('복구 키 다시 만들기' if registered else '복구 키 만들기')
        management.set_visibility(registered)

    def show(kind):
        nonlocal action
        clear()
        action = kind
        rotation_fields.set_visibility(kind == 'rotate')
        accepted.set_visibility(kind == 'rotate')
        title.set_text({'rotate': '암호화 키 교체', 'issue': issue.text, 'export': '복구 파일 저장', 'remove': '복구 키 제거',
                        'verify': '보관한 복구 키 확인'}[kind])
        notice.set_text({
            'rotate': '데이터 전체를 다시 암호화하고 복구 키를 새로 발급합니다. 다른 창을 닫고 충분한 저장 공간을 확보하세요. '
                      '이미 복사된 데이터와 백업 파일은 보호할 수 없습니다. 최종 교체 전까지 취소할 수 있습니다.',
            'issue': '비밀번호를 잊었을 때 사용할 수 있습니다. 다른 사람에게 알려주지 마세요. '
                     '비밀번호와 복구 키를 모두 잃어버리면 데이터를 복구할 수 없습니다.',
            'export': '저장한 파일은 복구 키와 함께 상담 데이터 전체를 여는 데 사용할 수 있습니다. 두 자료를 따로 보관해 주세요.',
            'remove': '제거하면 현재 데이터의 비밀번호를 잊었을 때 복구할 수 없습니다.',
            'verify': '기록한 복구 키로 현재 데이터를 열 수 있는지 확인합니다.',
        }[kind])
        history.set_visibility(kind in ('remove', 'issue') and db._binding[3] is not None)
        password.set_label('보관한 복구 키' if kind == 'verify' else '현재 비밀번호')
        apply.set_text({'rotate': '새 복구 파일 받기', 'issue': '복구 파일 받기', 'export': '복구 파일 저장', 'remove': '복구 키 제거',
                        'verify': '확인'}[kind])
        dialog.open()

    async def read_saved(event):
        nonlocal saved
        saved = await event.file.read()
        shown.set_text('')
        upload.reset()

    async def submit():
        nonlocal candidate, busy
        if busy:
            return
        busy = True
        rotating = action == 'rotate'
        progress.set_text(('데이터를 확인하고 백업 파일을 만들고 있습니다.' if candidate is None else
                           '데이터 전체를 다시 암호화합니다. 파일 교체가 끝날 때까지 창을 닫지 마세요.')
                          if rotating else '보안 설정을 확인하고 있습니다. 저장을 마칠 때까지 창을 닫지 마세요.')
        progress.set_visibility(True)
        apply.disable()
        cancel.disable()
        try:
            if action == 'export':
                document = await run.io_bound(service.export_recovery, db, password.value)
                ui.download.content(document, '마음나래-복구.json')
            elif action == 'remove':
                await run.io_bound(service.remove_recovery, db, password.value)
            elif action == 'verify':
                await run.io_bound(service.verify_recovery, db, password.value)
            elif candidate is None:
                if rotating:
                    if not new.value or new.value != repeat.value:
                        raise ValueError('새 비밀번호와 확인 값을 동일하게 입력해 주세요.')
                    for field in (password, new, repeat):
                        field.disable()
                    candidate, document, code = await run.io_bound(
                        key_rotation.prepare_rotation, db, password.value, new.value)
                    repeat.value = ''
                    rotation_fields.set_visibility(False)
                else:
                    candidate, document, code = await run.io_bound(service.prepare_recovery, db, password.value)
                verification.set_visibility(True)
                shown.set_text(code)
                ui.download.content(document, '마음나래-복구.json')
                apply.set_text('확인 및 교체' if rotating else '보관 확인 및 등록')
                return
            else:
                if saved is None or not confirm.value:
                    raise ValueError('저장한 파일을 선택하고 기록한 복구 키를 입력해 주세요.')
                if rotating:
                    if not accepted.value:
                        raise ValueError('교체 내용을 확인하고 동의해 주세요.')
                    await run.io_bound(key_rotation.confirm_rotation, db, password.value, new.value,
                                       candidate, saved, confirm.value)
                    clear()
                    dialog.close()
                    ui.navigate.reload()
                    return
                await run.io_bound(service.confirm_recovery, db, password.value, candidate, saved, confirm.value)
            refresh()
            clear()
            dialog.close()
            ui.notify({'issue': '복구 키를 등록했습니다.', 'remove': '복구 키를 제거했습니다.',
                       'verify': '보관한 복구 키로 데이터를 열 수 있습니다.',
                       'export': '복구 파일 다운로드를 요청했습니다.'}[action], type='positive')
        except (ValueError, DatabaseError, OSError) as error:
            confirm.value = ''
            if rotating and db.is_locked:
                clear()
                dialog.close()
                ui.navigate.reload()
                return
            if rotating and candidate is None:
                clear()
            ui.notify(str(error) if not isinstance(error, OSError) else '파일을 확인해 주세요.', type='negative')
        finally:
            busy = False
            progress.set_visibility(False)
            apply.enable()
            cancel.enable()

    ui.label('복구 키 설정').classes('font-semibold')
    ui.label('키를 제거하면 자동 백업과 복원 전 안전 백업이 중단됩니다. '
             '이전 백업을 열려면 당시 복구 키를 보관하세요.').classes('text-sm')
    status = ui.label()
    issue = ui.button('복구 키 만들기', on_click=lambda: show('issue'))
    with ui.expansion('등록한 복구 키 관리').classes('w-full') as management:
        with ui.row().classes('flex-wrap gap-2'):
            ui.button('복구 파일 저장', on_click=lambda: show('export')).props('outline')
            ui.button('보관한 복구 키 확인', on_click=lambda: show('verify')).props('flat')
            ui.button('복구 키 제거', on_click=lambda: show('remove')).props('flat')
    refresh()
    with ui.expansion('상세 보안 설정', icon='security').classes('w-full'):
        ui.label('비밀번호나 복구 키 유출이 의심될 때 사용하세요. 일반 비밀번호 변경은 데이터 암호화 키를 그대로 유지합니다.')
        ui.label('교체 전 사본은 데이터 옆에 별도로 보관됩니다. 이전 비밀번호나 복구 키로 열 수 있는 '
                 '사본과 백업은 접근을 제한하고 당시 복구 키는 따로 보관하세요. 새 백업의 복원을 확인한 뒤 보존 규정에 따라 '
                 '불필요한 사본과 키를 정리하세요. SSD와 운영체제 특성상 삭제해도 완전한 소거는 보장되지 않습니다.')
        ui.button('암호화 키 교체(보안 강화)', on_click=lambda: show('rotate')).props('outline')
    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-md gap-3'):
        title = ui.label().classes('text-xl font-bold')
        notice = ui.label()
        history = ui.label('변경 후에는 이전 복구 키로 이 앱에서 잠금을 해제할 수 없습니다. 이전 백업용 자료는 따로 보관하세요. '
                           '이전 복구 파일과 키가 함께 유출됐다면 암호화 키 교체가 필요합니다.')
        password = _secret('현재 비밀번호')
        password.props('autofocus')
        with ui.column().classes('w-full') as rotation_fields:
            new = _secret('교체 후 비밀번호 (12글자 이상)')
            repeat = _secret('교체 후 비밀번호 확인')
        with ui.column().classes('w-full') as verification:
            ui.label('코드를 지금 기록하세요. 복구 파일과 키를 함께 가진 사람은 상담 데이터 전체를 열 수 있습니다. '
                     '코드를 파일로 저장하거나 인쇄하면 평문 사본이 남습니다. 서로 다른 안전한 장소에 보관하세요.')
            shown = ui.label().classes('break-all select-all')
            upload = SecureUpload(label='저장한 복구 파일 선택', max_file_size=MAX_FILE_BYTES,
                                  auto_upload=True, on_upload=read_saved).classes('w-full max-w-full')
            confirm = _secret('기록한 복구 키')
            accepted = ui.checkbox('새 복구 자료를 보관했습니다. 키를 교체하고 새 비밀번호로 다시 열겠습니다.')
        progress = ui.label('보안 설정을 확인하고 있습니다. 저장을 마칠 때까지 창을 닫지 마세요.').props('role=status')
        progress.set_visibility(False)
        with ui.row().classes('w-full justify-end'):
            def close():
                if busy:
                    return
                clear()
                dialog.close()
            cancel = ui.button('취소', on_click=close).props('flat')
            apply = ui.button('확인', on_click=submit)
    dialog.on('hide', clear)


def build_forgot_password(path):
    saved = None
    busy = False

    def clear():
        nonlocal saved
        saved = None
        code.value = password.value = repeat.value = ''
        for field in (code, password, repeat):
            field.update()
        upload.reset()

    async def read_file(event):
        nonlocal saved
        saved = await event.file.read()
        upload.reset()

    async def reset():
        nonlocal busy
        if busy:
            return
        if len(password.value or '') < 12 or password.value != repeat.value:
            ui.notify('12글자 이상의 새 비밀번호와 확인 값이 일치하는지 확인해 주세요.', type='warning')
            return
        busy = True
        progress.set_visibility(True)
        cancel.disable()
        apply.disable()
        try:
            await run.io_bound(service.reset_password, path, code.value, password.value, saved)
            clear()
            dialog.close()
            ui.notify('새 비밀번호를 설정했습니다. 새 비밀번호로 DB를 열어 주세요.', type='positive')
        except (ValueError, DatabaseError, OSError) as error:
            clear()
            ui.notify(str(error) if not isinstance(error, OSError) else '복구 파일을 확인해 주세요.', type='negative')
        finally:
            busy = False
            progress.set_visibility(False)
            apply.enable()
            cancel.enable()

    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-md gap-3'):
        ui.label('새 비밀번호 설정').classes('text-xl font-bold')
        ui.label('기록한 복구 키로 본인 확인 후 새 비밀번호를 설정합니다.')
        code = _secret('보관한 복구 키')
        code.props('autofocus')
        with ui.expansion('보안 설정 파일을 잃어버렸나요?').classes('w-full'):
            ui.label('별도로 보관한 복구 파일도 선택해 주세요.')
            upload = SecureUpload(label='복구 파일 선택', max_file_size=MAX_FILE_BYTES,
                                  auto_upload=True, on_upload=read_file).classes('w-full max-w-full')
        password = _secret('새 비밀번호 (12글자 이상)')
        repeat = _secret('새 비밀번호 확인')
        progress = ui.label('새 비밀번호를 저장하고 있습니다. 저장을 마칠 때까지 창을 닫지 마세요.').props('role=status')
        progress.set_visibility(False)
        with ui.row().classes('w-full justify-end'):
            def close():
                if busy:
                    return
                clear()
                dialog.close()
            cancel = ui.button('취소', on_click=close).props('flat')
            apply = ui.button('새 비밀번호 설정', on_click=reset)
    dialog.on('hide', clear)
    ui.button('비밀번호를 잊으셨나요?', on_click=dialog.open).props('flat')
