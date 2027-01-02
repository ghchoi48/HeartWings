"""Recovery credential enrollment, export and password reset dialogs."""

from nicegui import app, run, ui

from maeumnarae.views.shared.form_inputs import password_input
from maeumnarae.core.key_manager import MIN_PASSWORD_LENGTH
from maeumnarae.core import key_rotation, slot_management as service
from maeumnarae.core.database import DatabaseError
from maeumnarae.views.shared.recovery_download import PdfDelivery, create_recovery_pdf, deliver_recovery_pdf


def _secret(label):
    return password_input(f'* {label}').props(
        'outlined autocomplete=off').classes('w-full')


def build_recovery_settings(db):
    action = ''
    candidate = None
    window = app.native.main_window
    revision = 0
    busy = False

    def clear():
        nonlocal candidate, revision
        revision += 1
        if isinstance(candidate, key_rotation.Rotation):
            candidate.close()
        candidate = None
        accepted.value = False
        # A dialog unmount can restore the input's old client-side props.
        # Send the empty value even when the server value is already empty.
        for field in (password, confirm, new, repeat):
            field.value = ''
            field.update()
            field.enable()
        shown.set_text('')
        verification.set_visibility(False)

    def refresh():
        registered = db.has_recovery_key
        status.set_text('복구 키가 등록되어 있습니다.' if registered else
                        '복구 키가 등록되어 있지 않습니다. 비밀번호를 잊었을 때를 대비해 만들어 두세요.')
        issue.set_text('복구 키 다시 만들기' if registered else '복구 키 만들기')
        management.set_visibility(registered)

    def show(kind):
        nonlocal action
        if busy:
            return
        clear()
        action = kind
        rotation_fields.set_visibility(kind == 'rotate')
        accepted.set_visibility(kind == 'rotate')
        title.set_text({'rotate': '암호화 키 교체', 'issue': issue.text, 'export': '복구 키 PDF 저장', 'remove': '복구 키 제거',
                        'verify': '보관한 복구 키 확인'}[kind])
        notice.set_text({
            'rotate': '데이터 전체를 다시 암호화하고 복구 키를 새로 발급합니다. 다른 창을 닫고 충분한 저장 공간을 확보하세요. '
                      '이미 복사된 데이터와 백업 파일은 보호할 수 없습니다. 최종 교체 전까지 취소할 수 있습니다.',
            'issue': '비밀번호를 잊었을 때 사용할 수 있습니다. 다른 사람에게 알려주지 마세요. '
                     '비밀번호와 복구 키를 모두 잃어버리면 데이터를 복구할 수 없습니다.',
            'export': '보관한 복구 키를 입력하면 확인 후 해당 키가 적힌 PDF를 다시 만듭니다. 다른 사람과 공유하지 마세요.',
            'remove': '제거하면 현재 데이터의 비밀번호를 잊었을 때 복구할 수 없습니다.',
            'verify': '기록한 복구 키가 현재 등록된 키와 일치하는지 확인합니다.',
        }[kind])
        history.set_visibility(kind in ('remove', 'issue') and db.has_recovery_key)
        password.set_label('* 보관한 복구 키' if kind in ('verify', 'export') else '* 현재 비밀번호')
        apply.set_text({'rotate': '새 복구 키 PDF 받기', 'issue': '복구 키 PDF 받기', 'export': '복구 키 PDF 저장', 'remove': '복구 키 제거',
                        'verify': '확인'}[kind])
        dialog.open()

    async def submit():
        nonlocal candidate, busy
        if busy or dialog.is_deleted or not dialog.value:
            return
        busy = True
        rotating = action == 'rotate'
        current = revision

        def is_current():
            return revision == current and not dialog.is_deleted and dialog.value

        async def save_pdf(code):
            if not is_current():
                return None
            document = await create_recovery_pdf(code)
            return await deliver_recovery_pdf(document, db.path, window, is_current=is_current)

        progress.set_text(('데이터를 확인하고 백업 파일을 만들고 있습니다.' if candidate is None else
                           '데이터 전체를 다시 암호화합니다. 파일 교체가 끝날 때까지 창을 닫지 마세요.')
                          if rotating else '보안 설정을 확인하고 있습니다. 저장을 마칠 때까지 창을 닫지 마세요.')
        progress.set_visibility(True)
        apply.disable()
        cancel.disable()
        try:
            if action == 'export':
                code = password.value

                def verify():
                    service.verify_recovery(db, code)
                    return True  # 중단된 작업의 None과 검증 성공을 구분한다.

                if not await run.io_bound(verify):
                    raise ValueError('복구 키 확인을 다시 시도해 주세요.')
                delivery = await save_pdf(code)
                if delivery is None:
                    return
                clear()
                dialog.close()
                if delivery is PdfDelivery.REQUESTED:
                    ui.notify('복구 키 PDF 다운로드를 요청했습니다.', type='positive')
                return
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
                    prepared, code = await run.io_bound(
                        key_rotation.prepare_rotation, db, password.value, new.value)
                else:
                    prepared, code = await run.io_bound(service.prepare_recovery, db, password.value)
                try:
                    if await save_pdf(code) is None:
                        return
                    candidate = prepared
                finally:
                    if rotating and candidate is None:
                        prepared.close()
                        if is_current():
                            for field in (password, new, repeat):
                                field.enable()
                if rotating:
                    repeat.value = ''
                    rotation_fields.set_visibility(False)
                verification.set_visibility(True)
                shown.set_text(code)
                apply.set_text('확인 및 교체' if rotating else '보관 확인 및 등록')
                return
            else:
                if not confirm.value:
                    raise ValueError('PDF에 표시된 복구 키를 입력해 주세요.')
                if rotating:
                    if not accepted.value:
                        raise ValueError('교체 내용을 확인하고 동의해 주세요.')
                    await run.io_bound(key_rotation.confirm_rotation, db, password.value, new.value,
                                       candidate, confirm.value)
                    clear()
                    dialog.close()
                    ui.navigate.reload()
                    return
                await run.io_bound(service.confirm_recovery, db, password.value, candidate, confirm.value)
            refresh()
            clear()
            dialog.close()
            ui.notify({'issue': '복구 키를 등록했습니다.', 'remove': '복구 키를 제거했습니다.',
                       'verify': '등록된 복구 키와 일치합니다.'}[action], type='positive')
        except (ValueError, DatabaseError, OSError) as error:
            if not is_current():
                return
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
            if not dialog.is_deleted:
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
            ui.button('복구 키 PDF 저장', on_click=lambda: show('export')).props('outline')
            ui.button('보관한 복구 키 확인', on_click=lambda: show('verify')).props('flat')
            ui.button('복구 키 제거', on_click=lambda: show('remove')).props('flat')
    refresh()
    with ui.expansion('상세 보안 설정', icon='security').classes('w-full'):
        ui.label('비밀번호나 복구 키 유출이 의심될 때 사용하세요. 일반 비밀번호 변경은 데이터 암호화 키를 그대로 유지합니다.')
        ui.label('교체 전 사본은 데이터 옆에 별도로 보관됩니다. 이전 비밀번호와 복구 키가 유효한 '
                 '사본과 백업은 접근을 제한하고 당시 복구 키는 따로 보관하세요. 새 백업의 복원을 확인한 뒤 보존 규정에 따라 '
                 '불필요한 사본과 키를 정리하세요. SSD와 운영체제 특성상 삭제해도 완전한 소거는 보장되지 않습니다.')
        ui.button('암호화 키 교체(보안 강화)', on_click=lambda: show('rotate')).props('outline')
    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-md gap-3'):
        title = ui.label().classes('text-xl font-bold')
        notice = ui.label()
        history = ui.label('변경 후에는 이전 복구 키로 비밀번호를 재설정할 수 없습니다. 이전 백업용 자료는 따로 보관하세요. '
                           '이전 복구 키가 유출됐다면 암호화 키 교체가 필요합니다.')
        password = _secret('현재 비밀번호')
        password.props('autofocus')
        with ui.column().classes('w-full') as rotation_fields:
            new = _secret(f'교체 후 비밀번호 ({MIN_PASSWORD_LENGTH}글자 이상)')
            repeat = _secret('교체 후 비밀번호 확인')
        with ui.column().classes('w-full') as verification:
            ui.label('PDF에 복구 키가 그대로 표시됩니다. 상담 자료와 분리해 보관하고 누구와도 공유하지 마세요.')
            shown = ui.label().classes('break-all select-all font-mono')
            confirm = _secret('기록한 복구 키')
            accepted = ui.checkbox('새 복구 키를 보관했습니다. 키를 교체하고 새 비밀번호로 다시 열겠습니다.')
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
    busy = False

    def clear():
        code.value = password.value = repeat.value = ''
        for field in (code, password, repeat):
            field.update()

    async def reset():
        nonlocal busy
        if busy:
            return
        if len(password.value or '') < MIN_PASSWORD_LENGTH or password.value != repeat.value:
            ui.notify(f'{MIN_PASSWORD_LENGTH}글자 이상의 새 비밀번호와 확인 값이 일치하는지 확인해 주세요.', type='warning')
            return
        busy = True
        progress.set_visibility(True)
        cancel.disable()
        apply.disable()
        try:
            await run.io_bound(service.reset_password, path, code.value, password.value)
            clear()
            dialog.close()
            ui.notify('새 비밀번호를 설정했습니다. 새 비밀번호로 DB를 열어 주세요.', type='positive')
        except (ValueError, DatabaseError, OSError) as error:
            clear()
            ui.notify(str(error) if not isinstance(error, OSError) else '저장 공간과 파일 권한을 확인해 주세요.', type='negative')
        finally:
            busy = False
            progress.set_visibility(False)
            apply.enable()
            cancel.enable()

    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-md gap-3'):
        ui.label('새 비밀번호 설정').classes('text-xl font-bold')
        ui.label('PDF에 적힌 복구 키를 입력하고 새 비밀번호를 설정하세요.')
        code = _secret('보관한 복구 키')
        code.props('autofocus')
        password = _secret(f'새 비밀번호 ({MIN_PASSWORD_LENGTH}글자 이상)')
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
