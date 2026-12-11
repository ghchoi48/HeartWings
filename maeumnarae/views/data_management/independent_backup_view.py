"""Full and partial encrypted backups with verified credentials."""

from uuid import uuid4

from nicegui import run, ui

from maeumnarae.core import key_manager as km
from maeumnarae.core.database import DatabaseError
from maeumnarae.services.data_management import independent_backup as service
from maeumnarae.services.data_management.backup_container import MAX_CONTAINER_BYTES
from maeumnarae.services.data_management.backup_io import BackupOperation, BackupWorkspace, copy_file
from maeumnarae.views.data_management.backup_download import deliver_backup

PARTIAL = {'personal': '사용자 개인 데이터', 'counseling_school': '상담·학교 데이터'}
LABELS = {'full': '전체 데이터', **PARTIAL}
SCOPE = {
    'full': '개인 설정과 상담 자료, 첨부파일, 녹음을 모두 포함합니다.',
    'personal': '개인 일정, 할 일, 상담교사 이름과 연동 정보를 포함합니다.',
    'counseling_school': '명부, 상담 기록, 첨부파일, 녹음과 학교 정보를 포함합니다. 개인 설정과 할 일은 제외됩니다.',
}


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
        self.default_kind = kind
        with ui.dialog().props('persistent') as self.dialog, ui.card().classes(
                'w-full max-w-xl rounded-2xl p-5 sm:p-6 gap-3 max-h-[90vh] overflow-auto'):
            with ui.row().classes('items-center gap-2'):
                ui.icon('inventory_2', color='primary', size='25px')
                self.heading = ui.label().classes('text-xl font-bold')
            ui.separator()
            with ui.column().classes('w-full gap-1') as self.scope:
                ui.label('백업할 데이터').classes('font-semibold')
                self.kind = ui.radio(LABELS, value=kind).props('dense').classes('gap-2')
                ui.separator().classes('mt-2')
            ui.label('백업 파일 보호 방식').classes('font-semibold')
            self.reuse = ui.radio({False: '별도의 백업 비밀번호 설정', True: '현재 마음나래 비밀번호 사용'},
                                  value=False).props('dense').classes('gap-2')
            self.warning = ui.label('현재 비밀번호를 입력하세요. 같은 비밀번호가 유출되면 현재 자료와 백업이 함께 위험해집니다.').classes('text-sm')
            self.password = ui.input('백업 비밀번호 (12글자 이상)', password=True, password_toggle_button=True).props(
                'outlined rounded autofocus autocomplete=off').classes('w-full')
            self.repeat = ui.input('백업 비밀번호 확인', password=True, password_toggle_button=True).props(
                'outlined rounded autocomplete=off').classes('w-full')
            ui.separator()
            self.recovery = ui.checkbox('이 백업 전용 복구 키 만들기').props('dense')
            ui.label('비밀번호를 잊었을 때 이 파일을 열 수 있습니다. 키는 백업 파일과 따로 보관하세요.').classes('text-sm')
            with ui.column().classes('w-full gap-2') as self.recovery_area:
                ui.label('아래 키를 기록한 뒤 다시 입력해 주세요. 창을 닫으면 다시 볼 수 없습니다.').classes('text-sm')
                self.shown = ui.label().classes('w-full break-all select-all font-mono')
                self.confirm = ui.input('기록한 백업 복구 키', password=True, password_toggle_button=True).props(
                    'outlined rounded autocomplete=off').classes('w-full')
            with ui.column().classes('w-full app-primary-soft rounded-xl p-3 gap-1 text-sm'):
                self.summary = ui.label().classes('font-semibold')
                self.details = ui.label()
                self.protection = ui.label()
            self.progress = ui.label().props('role=status').classes('text-sm')
            self.cancel_job = ui.button('작업 취소', on_click=self.cancel_operation).props('flat')
            self.cancel_job.set_visibility(False)
            self.save_button = ui.button('백업 파일 저장', icon='download', on_click=self.save).props(
                'unelevated rounded').classes('w-full')
            self.close_button = ui.button('닫기', on_click=self.close).props('flat rounded').classes('w-full')
        self.kind.on_value_change(self.refresh)
        self.reuse.on_value_change(self.reuse_changed)
        self.recovery.on_value_change(self.recovery_changed)
        for field in (self.password, self.repeat, self.confirm):
            field.on_value_change(self.refresh)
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

    def refresh(self):
        kind = self.kind.value
        if kind not in LABELS:
            return
        self.summary.set_text('백업 설정 요약 · ' + LABELS[kind])
        self.details.set_text(SCOPE[kind])
        protection = '현재 비밀번호' if self.reuse.value else '별도 비밀번호'
        if self.recovery.value:
            protection += ' + 백업 전용 복구 키'
        self.protection.set_text('독립적인 256비트 암호화 키 · ' + protection)
        self.warning.set_visibility(self.reuse.value)
        self.repeat.set_visibility(not self.reuse.value)
        password = self.password.value or ''
        self.save_button.set_enabled(not self.working and len(password) >= 12
                                     and (self.reuse.value or password == self.repeat.value)
                                     and (not self.recovery.value or bool(self.confirm.value)))

    def reuse_changed(self):
        self.password.set_label('현재 마음나래 비밀번호 (12글자 이상)' if self.reuse.value else '백업 비밀번호 (12글자 이상)')
        self.password.value = self.repeat.value = ''
        self.password.update()
        self.repeat.update()
        self.refresh()

    def recovery_changed(self):
        self.recovery_code = km.generate_recovery_key() if self.recovery.value else None
        self.shown.set_text(self.recovery_code or '')
        self.confirm.value = ''
        self.confirm.update()
        self.recovery_area.set_visibility(bool(self.recovery.value))
        self.refresh()

    def open(self, kind=None):
        if not self.working and not self.is_busy():
            self.clear()
            kind = kind or self.default_kind
            partial = kind != 'full'
            self.kind.set_options(PARTIAL if partial else {'full': LABELS['full']}, value=kind)
            self.scope.set_visibility(partial)
            self.heading.set_text('부분 백업 생성' if partial else '전체 백업 생성')
            self.save_button.set_text('부분 백업 생성' if partial else '백업 파일 저장')
            self.refresh()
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
            if not self.reuse.value and password != self.repeat.value:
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
                self.refresh()
                self.set_busy(False)
                self.update_progress()
                self.on_change()
