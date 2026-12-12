"""전체·부분 복원의 공통 검사 → 미리보기 → 최종 확인 흐름."""

import os
import anyio
from nicegui import run, ui

from maeumnarae.core.key_manager import MIN_PASSWORD_LENGTH
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.core.upload_limits import MAX_CONTAINER_BYTES
from maeumnarae.services.data_management.backup_container import credential_hint
from maeumnarae.services.data_management.backup_io import BackupOperation, BackupWorkspace, copy_file, require_space
from maeumnarae.services.data_management.backup_files import (
    DESCRIPTIONS, prepare_restore, apply_restore, create_local_backup,
)
from maeumnarae.services.data_management.backup_catalog import backup_path, list_backups
from maeumnarae.views.reports.journal_print_view import invalidate_prints
from maeumnarae.views.data_management.backup_presentation import backup_button_progress, backup_time
from maeumnarae.services.data_management.recovery_check import check_recovery


class BackupRestoreView:
    def __init__(self, database, kind, is_busy, set_busy, on_change=None, *, initial=False, check_only=False, auto_detect=False):
        self.slot_types = ()
        self.auto_detect = auto_detect and not initial
        self.initial, self.check_only = initial, check_only
        self.database, self.kind = database, kind
        self.is_busy, self.set_busy = is_busy, set_busy
        self.on_change = on_change or (lambda: None)
        self.controls = []
        self.upload_workspace = self.uploaded = self.prepared = None
        self.source_created_at = None
        self.operation = None
        self.working = self.disposed = self.focus_password = False

    def apply_busy(self, busy):
        for control in self.controls:
            control.set_enabled(not busy)
        if hasattr(self, 'restore_button'):
            self.restore_button.set_enabled(not busy and self.prepared is not None)
            self.confirm.set_enabled(not busy and self.prepared is not None)

    def update_progress(self):
        if not self.disposed:
            text = self.operation.phase if self.working and self.operation else ''
            self.dialog_progress.set_text(text)
            self.dialog_cancel_job.set_visibility(self.working)
            self.dialog_cancel_job.set_enabled(bool(self.operation and self.operation.cancelable))

    def cancel_operation(self):
        if self.operation:
            self.operation.cancel()

    def start(self):
        self.working = True
        self.operation = BackupOperation()
        self.set_busy(True)
        self.update_progress()

    def finish(self):
        self.working = False
        if self.disposed:
            self.clear()
            return
        self.set_busy(False)
        if self.focus_password:
            self.focus_password = False
            self.password.run_method('focus')
        self.update_progress()
        self.on_change()

    def clear_preview(self):
        if self.prepared:
            self.prepared.close()
        self.prepared = None
        if hasattr(self, 'preview') and not self.disposed:
            self.preview.clear()
            self.approval.set_visibility(False)
            self.restore_button.set_visibility(False)
            self.confirm.value = False
            self.apply_busy(self.is_busy())

    def clear_secrets(self):
        for field in (self.password, self.target_password, self.repeat):
            field.value = ''
            field.update()

    def change_method(self):
        self.clear_secrets()
        if self.slot_types == ('backup-root',):
            label = '마음나래 복구 키'
            hint = '자동 백업과 복원 전 백업은 백업 당시의 마음나래 복구 키로 열 수 있습니다.'
        elif self.slot_types == ('legacy-backup',):
            label = '백업 당시 마음나래 비밀번호'
            hint = '이 백업을 만들 때 마음나래에서 사용하던 비밀번호를 입력하세요.'
        elif self.use_code.value:
            label = '백업 복구 키'
            hint = '이 파일을 만들 때 따로 기록한 백업 전용 복구 키를 입력하세요.'
        else:
            label = '백업 비밀번호'
            hint = '백업을 만들 때 사용한 비밀번호를 입력하세요.'
        self.password.set_label(label)
        self.hint.set_text(hint)

    async def show_credentials(self, name):
        slots = await run.io_bound(credential_hint, self.uploaded)
        if self.disposed:
            return
        self.selected.set_text(name)
        self.slot_types = slots or ()
        self.use_code.set_visibility(len(self.slot_types) != 1)
        self.use_code.value = self.slot_types == ('backup-root',)
        self.change_method()
        self.ready()

    def ready(self):
        self.steps.set_text(self.file_steps)
        self.credentials.set_visibility(True)
        self.focus_password = True

    def clear(self):
        self.clear_secrets()
        if self.working:
            return
        self.clear_preview()
        if self.upload_workspace:
            self.upload_workspace.close()
        self.upload_workspace = self.uploaded = None
        self.source_created_at = None
        if not self.disposed:
            self.slot_types = ()
            self.use_code.value = False
            self.change_method()
            self.credentials.set_visibility(False)
            self.selected.set_text('파일을 선택해 주세요.')
            self.upload.reset()

    def dispose(self):
        self.disposed = True
        self.cancel_operation()
        self.clear()

    def remove_file(self):
        if not self.is_busy():
            self.clear()

    def close(self):
        if not self.is_busy():
            self.dialog.close()

    def open_file_restore(self):
        if self.is_busy():
            return
        self.clear()
        self.upload.set_visibility(True)
        self.steps.set_text(self.file_steps)
        self.dialog.open()

    async def receive(self, event):
        if self.is_busy():
            return
        self.clear()
        self.start()
        try:
            if not 0 < event.file.size() <= MAX_CONTAINER_BYTES:
                raise DatabaseError('비어 있지 않은 512MB 이하의 백업을 선택해 주세요.')
            self.upload_workspace = BackupWorkspace(self.database)
            self.uploaded = self.upload_workspace.path / 'uploaded.db'
            require_space(self.upload_workspace.path, event.file.size())
            self.operation.step('업로드 파일 저장 중')
            size = 0
            async with await anyio.open_file(self.uploaded, 'xb') as stream:
                os.chmod(self.uploaded, 0o600)
                async for chunk in event.file.iterate():
                    self.operation.check()
                    size += len(chunk)
                    if size > MAX_CONTAINER_BYTES:
                        raise DatabaseError('백업 파일이 지원 크기를 초과합니다.')
                    await stream.write(chunk)
            if size != event.file.size():
                raise DatabaseError('업로드 크기를 확인하지 못했습니다. 다시 선택해 주세요.')
            self.operation.check()
            if not self.disposed:
                await self.show_credentials(event.file.name)
        except (DatabaseError, OSError, ValueError) as error:
            if not self.disposed:
                ui.notify(str(error) if isinstance(error, DatabaseError) else '파일을 읽지 못했습니다. 파일과 저장 공간을 확인해 주세요.', type='negative')
            if self.upload_workspace:
                self.upload_workspace.close()
            self.upload_workspace = self.uploaded = None
        finally:
            self.finish()

    async def select_backup(self, name):
        if self.is_busy():
            return
        self.clear()
        self.upload.set_visibility(False)
        self.selected.set_text(name)
        self.steps.set_text(self.file_steps)
        self.dialog.open()
        self.start()
        try:
            self.upload_workspace = BackupWorkspace(self.database)
            self.uploaded = self.upload_workspace.path / 'uploaded.db'
            def copy():
                with self.database._session_lock:
                    item = next((item for item in list_backups(self.database) if item['name'] == name), None)
                    self.source_created_at = item['created_at'] if item and item['managed'] else None
                    copy_file(backup_path(self.database, name), self.uploaded,
                              limit=MAX_CONTAINER_BYTES, operation=self.operation)
            await run.io_bound(copy)
            if not self.disposed:
                await self.show_credentials(name)
        except (DatabaseError, OSError) as error:
            if not self.disposed:
                ui.notify(str(error) if isinstance(error, DatabaseError) else '파일을 읽지 못했습니다. 파일과 저장 공간을 확인해 주세요.', type='negative')
            if self.upload_workspace:
                self.upload_workspace.close()
            self.upload_workspace = self.uploaded = None
        finally:
            self.finish()

    async def inspect(self):
        if self.is_busy():
            return
        if self.prepared or not self.credentials.visible:
            return
        if not self.uploaded or not self.password.value:
            ui.notify('백업 파일을 선택하고 비밀번호 또는 복구 키를 입력해 주세요.', type='warning')
            return
        self.clear_preview()
        self.focus_password = True
        self.start()
        secret = self.password.value
        self.clear_secrets()
        try:
            if self.check_only:
                result = await run.io_bound(check_recovery, self.database, self.uploaded, secret,
                                            file_label=self.selected.text, operation=self.operation, recovery=self.use_code.value)
                if self.disposed:
                    return
                if result is None:
                    raise DatabaseError('점검이 중단되었습니다. 다시 시도해 주세요.')
                if result.get('record_error'):
                    ui.notify(result['record_error'], type='warning')
                if not result['success']:
                    ui.notify(result['error'], type='negative')
                    return
                summary = result['summary']
            else:
                self.prepared = await run.io_bound(prepare_restore, self.database, self.uploaded, secret,
                                                   expected_kind=None if self.auto_detect else self.kind, operation=self.operation,
                                                   allow_missing=self.initial, initial=self.initial, recovery=self.use_code.value)
                if self.disposed:
                    return
                if self.prepared is None:
                    raise DatabaseError('확인이 중단되었습니다. 다시 시도해 주세요.')
                self.credentials.set_visibility(False)
                self.approval.set_visibility(True)
                self.steps.set_text('복원 범위를 확인하고 새 비밀번호를 설정해 주세요.' if self.initial
                                    else '복원 범위를 확인하고 교체를 승인해 주세요.')
                self.restore_button.set_visibility(True)
                summary = self.prepared.summary
            self.focus_password = False
            if self.source_created_at and summary['created_at'] == '확인 불가':
                summary['created_at'] = self.source_created_at
            with self.preview, ui.column().classes('w-full app-primary-soft rounded-xl p-4 gap-2'):
                ui.label('복구 점검 완료 · 현재 DB는 변경하지 않았습니다.' if self.check_only else '검증 완료 · 복원 미리보기').classes('font-bold text-base')
                if self.auto_detect:
                    kind_label = {'full': '전체 DB', 'personal': '개인 데이터', 'counseling_school': '상담·학교 데이터'}[summary['kind']]
                    ui.label(f'백업 종류: {kind_label}').classes('font-semibold')
                ui.label(('복원 시 적용 범위: ' if self.check_only else '') + summary['description']).classes('text-sm')
                ui.label(summary['password']).classes('text-sm font-semibold')
                ui.label(f"생성 시각: {backup_time(summary['created_at'])}").classes('text-sm')
                for label, count in summary['counts'].items():
                    ui.label(f'{label}: {count}').classes('text-sm')
                if not self.check_only:
                    ui.label('위 내용으로 새 DB를 만듭니다.' if self.initial else '교체 전에 현재 자료를 백업합니다. 확인 후 자료가 바뀌면 다시 검사해 주세요.').classes('text-sm font-medium')
        except (DatabaseError, ValueError) as error:
            if not self.disposed:
                ui.notify(str(error), type='negative')
        finally:
            secret = ''
            self.finish()

    async def restore(self):
        if self.is_busy():
            return
        if not self.prepared or not self.confirm.value:
            ui.notify('파일을 검사하고 복원 미리보기를 확인한 뒤 교체 확인에 체크해 주세요.', type='warning')
            return
        secret = self.target_password.value or ''
        if self.initial and (len(secret) < MIN_PASSWORD_LENGTH or secret != self.repeat.value):
            ui.notify(f'새 비밀번호를 {MIN_PASSWORD_LENGTH}글자 이상으로 두 번 똑같이 입력해 주세요.', type='warning')
            return
        if not self.initial and self.database.uses_keyslots and not secret:
            ui.notify('복원 전 백업을 위해 현재 마음나래 비밀번호를 입력해 주세요.', type='warning')
            return
        self.clear_secrets()
        self.start()
        try:
            def apply(plan, credential):
                path = apply_restore(self.database, plan, operation=self.operation,
                                     current_password=None if self.initial else credential,
                                     new_password=credential if self.initial else None)
                return (path,)  # Distinguish successful first install from an interrupted worker.

            result = await run.io_bound(apply, self.prepared, secret)
            secret = ''
            if result is None:
                self.cancel_operation()
                raise DatabaseError('복원 결과를 확인할 수 없습니다. 마음나래를 다시 열어 주세요.')
            recovery, = result
            self.prepared = None
            if self.disposed:
                return
            self.working = False
            self.clear()
            self.dialog.close()
            invalidate_prints()
            with ui.dialog().props('persistent') as completed, ui.card().classes('w-full max-w-xl p-6 gap-4'):
                ui.label('DB 복원이 완료되었습니다.').classes('text-xl font-bold')
                ui.label('새 비밀번호로 다시 열고 설정에서 복구 키를 만들어 주세요. 자동 백업과 다음 복원에 필요합니다.' if self.initial else
                         '현재 마음나래 비밀번호로 다시 열어 주세요. 비밀번호와 복구 키는 그대로 유지됩니다.')
                if recovery:
                    ui.label(f'복원 전 전체 DB 자동 백업: {recovery}').classes('break-all text-sm')
                ui.button('DB 다시 열기', icon='lock_open', on_click=lambda: ui.navigate.to('/'))
            completed.open()
        except (DatabaseError, ValueError) as error:
            self.clear_preview()
            if not self.disposed:
                self.ready()
                ui.notify(str(error), type='negative')
        finally:
            secret = ''
            self.finish()

    async def save_backup(self, kind, button):
        if self.is_busy():
            return
        from maeumnarae.services.data_management import independent_backup
        if hasattr(self, 'independent_export'):
            self.independent_export.open(kind)
            return
        self.start()
        try:
            with backup_button_progress(button, self.operation):
                await run.io_bound(create_local_backup, self.database, kind=kind, operation=self.operation)
            if not self.disposed:
                ui.notify('백업을 이 컴퓨터에 보관했습니다. 목록에서 내보내거나 복원할 수 있습니다.')
        except (DatabaseError, ValueError) as error:
            if not self.disposed:
                ui.notify(str(error), type='negative')
        finally:
            self.finish()

    def build(self, *, featured=False, show_backup=True, show_intro=True):
        from maeumnarae.services.data_management import independent_backup
        if independent_backup.manual_enabled(self.database) and not self.initial and not self.check_only:
            from maeumnarae.views.data_management.independent_backup_view import IndependentBackupView
            self.independent_export = IndependentBackupView(self.database, kind=self.kind, is_busy=self.is_busy,
                set_busy=self.set_busy, on_change=self.on_change)
        title = {'full': '전체 DB', 'personal': '개인 데이터', 'counseling_school': '상담·학교 데이터'}[self.kind]
        if show_intro:
            heading = ('상담 기록을 한 번에 보관하세요' if featured else
                       ('백업 복구 점검' if self.check_only else
                        ('백업으로 시작' if self.initial else f'{title} 백업·복원')))
            if self.auto_detect:
                heading = '파일로 복원'
            ui.label(heading).classes('text-xl font-semibold' if featured else 'font-semibold text-slate-700')
            description = ('학생 명부, 상담 기록, 첨부파일과 개인 설정을 모두 백업합니다.' if featured else
                           ('백업 파일이 복원 가능한지 확인합니다. 현재 데이터는 변경하지 않습니다.' if self.check_only else
                            ('전체 DB 백업 파일을 열고 새 마음나래 비밀번호를 설정합니다.' if self.initial else DESCRIPTIONS[self.kind])))
            if self.auto_detect:
                description = '백업 파일을 선택하면 종류를 자동으로 확인합니다. 검사 후 복원 범위를 확인해 주세요.'
            ui.label(description).classes('text-sm text-slate-500 max-w-2xl leading-relaxed')
            if not self.check_only and not self.initial:
                ui.label('백업할 때 설정한 비밀번호가 나중에 백업 파일을 열 때 필요합니다.' if independent_backup.manual_enabled(self.database) else
                         '백업 파일은 현재 비밀번호로 잠깁니다. 나중에 복원할 때 이 비밀번호가 필요합니다.').classes('text-sm text-slate-500 max-w-2xl')
        actions = ui.row().classes('w-full items-center gap-3')
        actions.set_visibility(show_intro or show_backup)
        download = None
        if show_backup and not self.initial and not self.check_only:
            with actions:
                download = ui.button(f'{title} 백업', icon='save',
                                     on_click=lambda e: self.save_backup(self.kind, e.sender)).props('unelevated')
        with ui.dialog().props('persistent') as self.dialog, ui.card().classes('w-full max-w-xl rounded-2xl p-5 sm:p-6 gap-4 max-h-[90vh] overflow-auto').style('word-break: keep-all; overflow-wrap: anywhere'):
            with ui.row().classes('items-center gap-2'):
                ui.icon('fact_check' if self.check_only else 'restore', color='primary', size='25px')
                ui.label('백업 복구 점검' if self.check_only else ('파일로 복원' if self.auto_detect else f'{title} 복원')).classes('text-xl font-bold')
            ui.separator()
            self.file_steps = '파일 선택 → 비밀번호 또는 복구 키 입력 → 복구 점검' if self.check_only else '파일 선택 → 비밀번호 또는 복구 키 입력 → 데이터 확인 → 복원'
            self.steps = ui.label(self.file_steps).classes('text-sm text-slate-500')
            self.upload = SecureUpload(label='점검할 백업 파일 (512MB 이하)' if self.check_only else '복원할 백업 파일 (512MB 이하)', auto_upload=True, max_files=1,
                                       max_file_size=MAX_CONTAINER_BYTES, file_backed=True, on_upload=self.receive).props('accept=.mnbak,.db,.sqlite,.sqlite3').classes('w-full')
            self.upload.on('removed', self.remove_file)
            self.selected = ui.label('파일을 선택해 주세요.').classes('text-sm break-all')
            with ui.column().classes('w-full gap-2') as self.credentials:
                ui.separator()
                ui.label('백업 파일 열기').classes('font-semibold')
                self.use_code = ui.radio({False: '백업 비밀번호', True: '복구 키'}, value=False,
                                         on_change=self.change_method).props('inline dense')
                self.hint = ui.label().classes('text-sm leading-relaxed')
                self.password = ui.input('백업 비밀번호', password=True, password_toggle_button=True).props(
                    'outlined rounded autocomplete=off').classes('w-full')
                self.inspect_button = ui.button('복구 가능 여부 점검' if self.check_only else '백업 내용 확인',
                                                icon='fact_check', on_click=self.inspect).props('unelevated rounded').classes('w-full')
            self.credentials.set_visibility(False)
            self.password.on('keydown.enter', self.inspect)
            self.preview = ui.column().classes('w-full gap-1')
            with ui.column().classes('w-full gap-2') as self.approval:
                if self.database.uses_keyslots and not self.initial:
                    ui.label('현재 비밀번호로 복원을 승인합니다. 복원 전 안전 백업을 열려면 현재 마음나래 복구 키가 필요합니다.').classes('text-sm')
                self.target_password = ui.input(f'새 마음나래 비밀번호 ({MIN_PASSWORD_LENGTH}글자 이상)' if self.initial else '현재 마음나래 비밀번호',
                                                password=True, password_toggle_button=True).props('outlined rounded autocomplete=off').classes('w-full')
                self.target_password.set_visibility(self.initial or self.database.uses_keyslots)
                self.repeat = ui.input('새 마음나래 비밀번호 확인', password=True).props('outlined rounded autocomplete=off').classes('w-full')
                self.repeat.set_visibility(self.initial)
                self.confirm = ui.checkbox('확인한 자료로 마음나래를 시작합니다.' if self.initial else '확인한 범위의 기존 데이터를 교체합니다.')
            self.approval.set_visibility(False)
            self.dialog_progress = ui.label('').props('role=status').classes('text-sm text-primary')
            self.dialog_cancel_job = ui.button('작업 취소', on_click=self.cancel_operation).props('flat')
            self.dialog_cancel_job.set_visibility(False)
            with ui.row().classes('w-full justify-end gap-2'):
                cancel = ui.button('닫기', on_click=self.close).props('flat')
                self.restore_button = ui.button('복원', icon='restore', on_click=self.restore).props('unelevated rounded')
                self.restore_button.set_visibility(False)
        self.dialog.on('hide', self.clear)
        with actions:
            open_restore = ui.button('백업 점검' if self.check_only else ('백업으로 복원하기' if self.initial else ('파일로 복원' if featured or self.auto_detect else f'{title} 복원')), icon='fact_check' if self.check_only else 'restore', on_click=self.open_file_restore).props('outline')
        self.open_restore_button = open_restore
        self.controls = [open_restore, self.upload, self.password, self.use_code, self.target_password, self.repeat, self.inspect_button,
                         self.confirm, self.restore_button, cancel]
        if download is not None:
            self.controls.append(download)
        self.apply_busy(self.is_busy())
        ui.timer(.25, self.update_progress)
        ui.context.client.on_delete(self.dispose)
