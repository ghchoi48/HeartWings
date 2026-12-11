"""Independent backup dialog, hidden from product routes until restore is ready."""

from uuid import uuid4

from nicegui import run, ui

from maeumnarae.core import key_manager as km
from maeumnarae.core.database import DatabaseError
from maeumnarae.services.data_management import independent_backup as service
from maeumnarae.services.data_management.backup_container import MAX_CONTAINER_BYTES
from maeumnarae.services.data_management.backup_io import BackupOperation, BackupWorkspace, copy_file
from maeumnarae.views.data_management.backup_download import deliver_backup

LABELS = {'full': '전체 DB', 'personal': '개인 데이터', 'counseling_school': '상담 데이터'}


def _prepare_download(path, download):
    # NiceGUI returns None when the worker is interrupted.
    copy_file(path, download, limit=MAX_CONTAINER_BYTES)
    return download


class IndependentBackupView:
    def __init__(self, database, *, kind='full', preview=False, is_busy=lambda: False,
                 set_busy=lambda value: None, on_change=lambda: None):
        if not (service.manual_enabled(database) or preview):
            raise DatabaseError('새 백업 기능은 복원 검증을 마친 뒤 제공됩니다.')
        self.database = database
        self.is_busy, self.set_busy, self.on_change = is_busy, set_busy, on_change
        self.working = self.disposed = False
        self.operation = None
        self.recovery_code = None
        with ui.dialog().props('persistent') as self.dialog, ui.card().classes('w-full max-w-md gap-3 max-h-[90vh] overflow-auto'):
            ui.label('백업 파일 저장').classes('text-xl font-bold')
            self.kind = ui.select(LABELS, value=kind, label='백업할 데이터').props('outlined').classes('w-full')
            ui.label('나중에 백업 파일을 열 때 필요한 비밀번호입니다. 별도의 백업 비밀번호를 권장합니다.')
            self.password = ui.input('백업 비밀번호 (12글자 이상)', password=True, password_toggle_button=True).props(
                'outlined autofocus autocomplete=off').classes('w-full')
            self.repeat = ui.input('백업 비밀번호 확인', password=True, password_toggle_button=True).props(
                'outlined autocomplete=off').classes('w-full')
            with ui.expansion('추가 보호 설정').classes('w-full') as self.options:
                self.reuse = ui.checkbox('현재 마음나래 비밀번호 사용', on_change=self.reuse_changed)
                ui.label('이 옵션을 선택하면 현재 비밀번호를 다시 입력해 주세요. 같은 비밀번호가 유출되면 현재 데이터와 백업이 함께 위험해질 수 있습니다.').classes('text-sm')
                self.recovery = ui.checkbox('이 백업 전용 복구 키 만들기', on_change=self.recovery_changed)
                with ui.column().classes('w-full') as self.recovery_area:
                    ui.label('이 복구 키는 이번 백업에만 사용할 수 있습니다. 이전 백업의 복구 키도 보관해 주세요. 새 키를 따로 기록하고 다시 입력해 주세요.')
                    self.shown = ui.label().classes('break-all select-all')
                    self.confirm = ui.input('기록한 백업 복구 키', password=True, password_toggle_button=True).props(
                        'outlined autocomplete=off').classes('w-full')
                self.recovery_area.set_visibility(False)
            ui.label('비밀번호와 복구 키를 모두 잃으면 백업을 열 수 없습니다. 백업 파일과 따로 보관해 주세요.').classes('text-sm')
            self.progress = ui.label().props('role=status').classes('text-sm')
            with ui.row().classes('w-full justify-end gap-2'):
                self.cancel_job = ui.button('작업 취소', on_click=self.cancel_operation).props('flat')
                self.cancel_job.set_visibility(False)
                self.close_button = ui.button('닫기', on_click=self.close).props('flat')
                self.save_button = ui.button('백업 파일 저장', icon='save', on_click=self.save)
        self.controls = [self.kind, self.password, self.repeat, self.reuse, self.recovery, self.confirm,
                         self.close_button, self.save_button]
        self.dialog.on('hide', self.clear)
        ui.context.client.on_delete(self.dispose)
        ui.timer(.25, self.update_progress)

    def clear(self):
        self.recovery_code = None
        for field in (self.password, self.repeat, self.confirm):
            field.value = ''
            field.update()
        self.shown.set_text('')
        self.recovery.value = self.reuse.value = False
        self.recovery_area.set_visibility(False)

    def reuse_changed(self):
        self.password.set_label('현재 마음나래 비밀번호 (12글자 이상)' if self.reuse.value else '백업 비밀번호 (12글자 이상)')
        self.password.value = self.repeat.value = ''
        self.password.update()
        self.repeat.update()

    def recovery_changed(self):
        self.recovery_code = km.generate_recovery_key() if self.recovery.value else None
        self.shown.set_text(self.recovery_code or '')
        self.confirm.value = ''
        self.confirm.update()
        self.recovery_area.set_visibility(bool(self.recovery.value))

    def open(self):
        if not self.working and not self.is_busy():
            self.clear()
            self.options.close()
            self.progress.set_text('')
            self.dialog.open()

    def close(self):
        if not self.working:
            self.clear()
            self.dialog.close()

    def cancel_operation(self):
        if self.operation:
            self.operation.cancel()

    def dispose(self):
        self.disposed = True
        self.cancel_operation()
        self.clear()

    def update_progress(self):
        if not self.disposed:
            self.progress.set_text(self.operation.phase if self.working else '')
            self.cancel_job.set_visibility(self.working)
            self.cancel_job.set_enabled(bool(self.operation and self.operation.cancelable))

    async def save(self):
        if self.working or self.is_busy():
            return
        password, code = self.password.value or '', self.recovery_code
        try:
            km._password_bytes(password, new=True)
            if password != self.repeat.value:
                raise ValueError('백업 비밀번호와 확인 값이 일치하는지 확인해 주세요.')
            if self.recovery.value and (not code or km._recovery_bytes(code) != km._recovery_bytes(self.confirm.value)):
                raise ValueError('기록한 백업 복구 키를 다시 확인해 주세요.')
        except ValueError as error:
            ui.notify(str(error), type='warning')
            return
        kind, reuse = self.kind.value, bool(self.reuse.value)
        self.working = True
        self.operation = BackupOperation()
        self.set_busy(True)
        for control in self.controls:
            control.disable()
        self.clear()
        self.update_progress()
        workspace = None
        saved = False
        try:
            destination = self.database.path.parent / 'backups' / f'manual-{kind}-{uuid4().hex}.mnbak'
            path = await run.io_bound(service.create, self.database, destination, password, kind=kind,
                                      recovery_key=code, reuse_current=reuse, operation=self.operation)
            if path is None:
                self.cancel_operation()
                if not self.disposed:
                    ui.notify('저장 결과를 확인하지 못했습니다. 백업 폴더를 확인해 주세요.', type='warning')
                return
            saved = True
            password = code = None
            if self.disposed:
                return
            # Keep a verified local file even if the browser never accepts its download.
            ui.notify('백업 파일을 이 컴퓨터에 저장했습니다.', type='positive')
            workspace = BackupWorkspace(self.database)
            download = workspace.path / 'export.mnbak'
            if await run.io_bound(_prepare_download, path, download) is None:
                raise DatabaseError('다운로드 준비가 중단되었습니다.')
            if self.disposed:
                return
            deliver_backup(workspace, download, f'마음나래-{LABELS[kind]}.mnbak')
            workspace = None  # one-use download route owns cleanup
            self.dialog.close()
            ui.notify('다운로드를 요청했습니다. 선택한 폴더에 파일이 저장됐는지 확인해 주세요.')
        except (DatabaseError, ValueError, OSError):
            if not self.disposed:
                message = ('이 컴퓨터에 백업은 저장했지만 다운로드를 시작하지 못했습니다. 백업 폴더의 파일을 확인해 주세요.' if saved else
                           '작업을 취소했습니다.' if self.operation.event.is_set() else
                           '백업을 완료하지 못했습니다. 비밀번호와 저장 공간을 확인한 뒤 다시 시도해 주세요.')
                ui.notify(message, type='negative')
        finally:
            password = code = None
            if workspace:
                workspace.close()
            self.working = False
            if not self.disposed:
                self.clear()
                for control in self.controls:
                    control.enable()
                self.set_busy(False)
                self.update_progress()
                self.on_change()
