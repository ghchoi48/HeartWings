"""로컬 전체 DB 백업 목록과 명시적인 내보내기·삭제."""

from dataclasses import dataclass
from subprocess import SubprocessError

from nicegui import background_tasks, run, ui

from maeumnarae.core.desktop import open_folder

from maeumnarae.views.data_management.backup_presentation import BackupProgress, backup_time

from maeumnarae.core.database import DatabaseError
from maeumnarae.services.data_management.backup_files import prepare_download
from maeumnarae.services.data_management.backup_names import export_filename
from maeumnarae.views.data_management.backup_download import deliver_backup
from maeumnarae.services.data_management.backup_catalog import (
    backup_status, list_backups, delete_backup, BACKUP_KINDS,
)

from maeumnarae.services.data_management.automatic_backup import (
    automatic_backup_state, save_automatic_backup_settings, run_automatic_backup,
    DEFAULT_RETAIN, MAX_RETAIN,
)


@dataclass
class _History:
    automatic: dict | None
    automatic_error: str
    failure: dict | None
    items: list[dict] | None
    list_error: str


def _read_history(database, generation, blocking):
    with database.session_guard(blocking=blocking) as acquired:
        if not acquired or database.is_locked or database.session_generation != generation:
            return None
        try:
            automatic = automatic_backup_state(database)
            automatic_error = automatic.get('last_error') or getattr(database._state, 'automatic_backup_error', '')
        except DatabaseError as error:
            automatic, automatic_error = None, str(error)
        attempt = backup_status(database).get('last_attempt')
        failure = attempt if isinstance(attempt, dict) and attempt.get('success') is False else None
        try:
            items, list_error = list_backups(database), ''
        except DatabaseError as error:
            items, list_error = None, str(error)
        return _History(automatic, automatic_error, failure, items, list_error)


class BackupHistoryView:
    def __init__(self, database, is_busy, set_busy, on_restore=None, on_backup=None, *, active_visit=lambda: 0):
        self.active_visit = active_visit
        self._request = None
        self._refresh_pending = False
        self._history = None
        self.on_backup = on_backup
        self.on_restore = on_restore
        self.database = database
        self.is_busy = is_busy
        self.set_busy = set_busy
        self.controls = []
        self.expanded_backups = set()
        self.unknown_expanded = False
        self.syncing_settings = False
        self.saving_settings = False
        self.pending_settings = None

    def apply_busy(self, value):
        if value and self._request is not None:
            self._refresh_pending = True
            self._request = None
        elif not value and self._refresh_pending:
            self._refresh_pending = False
            self.render()
        for control in self.controls:
            control.set_enabled(not value)
        if hasattr(self, 'retry_automatic'):
            enabled = not value and self.automatic_enabled.value
            self.automatic_retain.set_enabled(enabled)
            self.retry_automatic.set_enabled(enabled)

    def build(self, *, framed=True):
        container = ui.card() if framed else ui.column()
        with container.classes('w-full gap-4').classes(
            'p-5 md:p-6 rounded-xl border border-slate-200 shadow-none' if framed else ''
        ):
            with ui.row().classes('w-full items-center justify-between gap-2'):
                ui.label('이 컴퓨터에 보관된 백업').classes('text-lg font-semibold')
                with ui.row().classes('items-center gap-2') as self.header_actions:
                    self.refresh_button = ui.button('목록 새로고침', icon='refresh', on_click=self.refresh).props('flat dense')
                    self.open_folder_button = ui.button('백업 폴더 열기', icon='folder_open',
                                                       on_click=self.open_backup_folder).props('flat dense')
            ui.label('백업을 골라 내보내세요. 다운로드한 파일을 USB나 외장 장치에 옮겨 보관할 수 있습니다.').classes('text-sm text-slate-500')
            self.saved_automatic_enabled = True
            self.saved_automatic_retain = DEFAULT_RETAIN
            with ui.expansion('자동 백업 설정').classes('w-full border border-slate-200 rounded-lg') as self.automatic_settings:
                with self.automatic_settings.add_slot('header'):
                    with ui.item_section().props('avatar'):
                        ui.icon('schedule')
                    with ui.item_section():
                        with ui.row().classes('items-center gap-2'):
                            ui.label('자동 백업 설정')
                            self.automatic_status = ui.badge().props('rounded')
                        self.automatic_last_success = ui.label().classes('text-sm text-slate-500')
                if self.database.uses_keyslots:
                    ui.label('자동·복원 전 백업은 생성 당시 마음나래 복구 키로 열 수 있습니다. '
                             '키를 백업과 따로 보관하고 재발급 전의 키도 보존하세요. '
                             '복구 키를 등록하지 않으면 자동 백업과 기존 자료 복원이 중단됩니다.').classes('text-sm')
                else:
                    ui.label('자동·복원 전 백업을 열려면 백업 당시 마음나래 비밀번호가 필요합니다.').classes('text-sm')
                self.automatic_enabled = ui.switch('자동 백업 사용', value=self.saved_automatic_enabled)
                self.automatic_retain = ui.select(list(range(1, MAX_RETAIN + 1)),
                                                  value=self.saved_automatic_retain, label='보관할 자동 백업 개수').props('outlined').classes('w-full max-w-sm')
                ui.label('설정은 변경 즉시 저장됩니다. DB를 연 동안 변경이 있으면 하루 한 번 백업합니다. 실패 시 15분 후 재시도합니다. '
                         '새 백업 저장·검증 후 자동 백업만 정리하며, 수동·업데이트 전·복원 전 백업은 보존합니다.').classes('text-sm text-slate-500')
                with ui.row().classes('gap-2'):
                    self.retry_automatic = ui.button('자동 백업 확인·재시도', icon='refresh', on_click=self.retry).props('outline')
            self.automatic_settings.set_visibility(False)
            self.setting_controls = [self.automatic_enabled, self.automatic_retain,
                                     self.retry_automatic]
            self.automatic_enabled.on_value_change(self.settings_changed)
            self.automatic_retain.on_value_change(self.settings_changed)
            self.progress = BackupProgress(self.is_busy, self.set_busy, cancel_text='내보내기 취소', hide_idle=True)
            self.messages = ui.column().classes('w-full gap-3')
            self.body = ui.column().classes('w-full gap-3')
        self.controls = [self.refresh_button, self.open_folder_button, *self.setting_controls]
        self.render()
        ui.timer(60, self.poll, immediate=False)

    @property
    def disposed(self):
        return self.progress.disposed

    def update_automatic_status(self):
        enabled = self.automatic_enabled.value
        text = '사용 중' if enabled else '꺼짐'
        self.automatic_status.set_text(text)
        self.automatic_status.props('color=primary' if enabled else 'color=grey')

    def render(self):
        """동기식 작업 완료 콜백에서도 이전 조회를 무효화하고 바로 갱신한다."""
        self._request = None
        if self.disposed or self.active_visit() is None or self.database.is_locked:
            return
        if self.is_busy():
            self._refresh_pending = True
            return
        background_tasks.create(self.refresh(), context=self.body)

    async def poll(self):
        # 주기 조회는 진행 중인 조회나 DB 쓰기 작업 뒤에 쌓이지 않게 한다.
        if self._request is None and not self.is_busy():
            await self.refresh(blocking=False)

    def refresh(self, *, blocking=True):
        self._request = object()
        return self._load(self._request, blocking=blocking)

    async def _load(self, request, *, blocking):
        if request is not self._request:
            return
        visit = self.active_visit()
        generation = self.database.session_generation
        try:
            if visit is None or self.disposed or self.is_busy() or self.database.is_locked:
                return
            history = await run.io_bound(_read_history, self.database, generation, blocking)
            if (history is None or request is not self._request or self.disposed or self.is_busy()
                    or self.database.is_locked or self.database.session_generation != generation
                    or self.active_visit() != visit or history == self._history):
                return
            self._render_status(history)
            if self._history is None or history.items != self._history.items:
                self._render(history.items)
            self._history = history
        finally:
            if request is self._request:
                self._request = None

    def _render_status(self, history):
        self.messages.clear()
        with self.messages:
            automatic = history.automatic
            if automatic is None:
                self.automatic_status.set_text('확인 필요')
                self.automatic_status.props('color=negative')
                self.automatic_last_success.set_text('최근 자동 백업: 확인 불가')
                ui.label(history.automatic_error).classes('text-sm text-red-700')
            else:
                self.saved_automatic_enabled = automatic['enabled']
                self.saved_automatic_retain = automatic['retain']
                self.restore_saved_settings()
                self.automatic_last_success.set_text(f"최근 자동 백업: {backup_time(automatic.get('last_success'))}")
                if history.automatic_error:
                    ui.label(f'자동 백업 확인 필요: {history.automatic_error}').classes('text-sm text-red-700')
                    if automatic.get('retry_after'):
                        ui.label(f"다음 재시도 가능 시각: {backup_time(automatic['retry_after'])}").classes('text-sm text-slate-500')
            attempt = history.failure
            if attempt:
                ui.label(f"최근 실패 ({backup_time(attempt.get('at'))}): {attempt.get('error', '백업 실패')}").classes('text-sm text-red-700')
            if history.list_error:
                ui.label(history.list_error).classes('text-red-700')
        self.automatic_settings.set_visibility(True)

    def _render(self, items):
        self.body.clear()
        self.controls = [self.refresh_button, self.open_folder_button, *self.setting_controls]
        if items is None:
            return
        with self.body:
            if not items:
                ui.label('보관 중인 백업이 없습니다.').classes('font-medium')
                ui.label('아래 각 열의 백업 버튼으로 첫 백업을 만들어 주세요.').classes('text-sm text-slate-500')
            with ui.element('div').classes('grid grid-cols-1 lg:grid-cols-3 gap-6 w-full'):
                for index, (kind, title) in enumerate(BACKUP_KINDS.items()):
                    with ui.column().classes('w-full min-w-0 gap-3').classes(
                        'lg:border-l border-slate-200 lg:pl-6' if index else ''
                    ):
                        selected = [item for item in items if item['kind_code'] == kind]
                        with ui.row().classes('items-center gap-2'):
                            ui.label(title).classes('font-semibold')
                            ui.label(f'{len(selected)}개').classes('text-sm text-slate-500')
                        if self.on_backup:
                            self.controls.append(ui.button(f'{title} 백업', icon='save',
                                on_click=lambda e, kind=kind: self.on_backup(kind, e.sender)).props('unelevated'))
                        if not selected:
                            ui.label('아직 보관된 백업이 없습니다.').classes('text-sm text-slate-500')
                        with ui.column().classes('w-full min-w-0 gap-0') as backup_list:
                            if len(selected) > 5:
                                backup_list.classes('max-h-[30rem] overflow-y-auto overscroll-contain')
                                backup_list.props(f'tabindex=0 role=region aria-label="{title} 백업 목록"')
                            for item in selected:
                                self._render_item(item)
            unknown = [item for item in items if item['kind_code'] is None]
            if unknown:
                with ui.expansion('종류 확인이 필요한 기존 백업', value=self.unknown_expanded,
                                  on_value_change=lambda e: setattr(self, 'unknown_expanded', e.value)).classes('w-full'):
                    ui.label('파일 정보가 없어 분류하지 않았습니다. 복원 전 파일 내용을 확인하세요.').classes('text-sm text-slate-500')
                    for item in unknown:
                        self._render_item(item)
        self.apply_busy(self.is_busy())

    async def open_backup_folder(self):
        if self.is_busy():
            return
        self.set_busy(True)
        def open_backups():
            folder = self.database.path.parent / 'backups'
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            open_folder(folder)
        try:
            await run.io_bound(open_backups)
        except (OSError, SubprocessError):
            if not self.disposed:
                ui.notify('백업 폴더를 열지 못했습니다. 폴더 접근 권한을 확인해 주세요.', type='negative')
        finally:
            if not self.disposed:
                self.set_busy(False)

    def _render_item(self, item):
        def remember_expansion(event):
            if event.value:
                self.expanded_backups.add(item['name'])
            else:
                self.expanded_backups.discard(item['name'])

        with ui.column().classes('w-full min-h-[6rem] shrink-0 gap-2 border-t border-slate-200 py-3'):
            with ui.expansion(backup_time(item['created_at']), caption=item['reason'],
                              value=item['name'] in self.expanded_backups,
                              on_value_change=remember_expansion).classes('w-full min-w-0').props(
                                  'header-class="px-0 font-semibold"') as entry:
                with entry.add_slot('header'):
                    with ui.row().classes('flex-1 min-w-0 items-center gap-x-1 gap-y-1'):
                        with ui.column().classes('gap-0'):
                            ui.label(backup_time(item['created_at'])).classes('font-semibold whitespace-nowrap')
                            with ui.row().classes('items-center gap-2 text-sm font-normal text-slate-500'):
                                ui.label(item['reason'])
                                ui.label(f"{item['size'] / 1024 / 1024:.1f} MB").classes('whitespace-nowrap')
                        with ui.row().classes('ml-auto items-center gap-0 flex-nowrap').on('click.stop', lambda: None).on('keydown.stop', lambda: None):
                            if self.on_restore and item['supported']:
                                self.controls.append(ui.button(icon='restore', on_click=lambda name=item['name'], kind=item['kind_code']: self.on_restore(name, kind or 'full'))
                                                     .props('flat round dense aria-label="복원"').tooltip('복원'))
                            export = ui.button(icon='download', on_click=lambda: self.export(item)) \
                                .props('flat round dense aria-label="내보내기"').tooltip('내보내기')
                            if item['supported']:
                                self.controls.append(export)
                            else:
                                export.disable()
                            self.controls.append(ui.button(icon='delete_outline', color='negative', on_click=lambda name=item['name']: self.confirm_delete(name))
                                                 .props('flat round dense aria-label="삭제"').tooltip('삭제'))
                with ui.column().classes('w-full min-w-0 gap-2 py-2'):
                    ui.label(item['name']).classes('break-all text-sm')
                    ui.label(item['verification']).classes('text-sm text-slate-500')
            if not item['supported']:
                ui.label('이 파일은 내보내거나 복원할 수 없습니다. 빈 파일이거나 512MB를 초과합니다.').classes('text-sm text-amber-700')

    def restore_saved_settings(self):
        self.syncing_settings = True
        try:
            self.automatic_enabled.value = self.saved_automatic_enabled
            self.automatic_retain.value = self.saved_automatic_retain
        finally:
            self.syncing_settings = False
        self.update_automatic_status()
        self.apply_busy(self.is_busy())

    def settings_changed(self, event):
        if self.syncing_settings or self.disposed:
            return
        if self.is_busy() and not self.saving_settings:
            self.restore_saved_settings()
            return
        self.pending_settings = (self.automatic_enabled.value, self.automatic_retain.value)
        self.update_automatic_status()
        self.apply_busy(self.is_busy())
        return self.save_settings()

    async def save_settings(self):
        if self.saving_settings or self.is_busy():
            return
        self.saving_settings = True
        self.set_busy(True)
        try:
            while self.pending_settings is not None:
                enabled, retain = self.pending_settings
                self.pending_settings = None
                await run.io_bound(save_automatic_backup_settings, self.database,
                                   enabled=enabled, retain=retain)
                self.saved_automatic_enabled, self.saved_automatic_retain = enabled, retain
        except (DatabaseError, ValueError, OSError) as error:
            self.pending_settings = None
            if not self.disposed:
                self.restore_saved_settings()
                ui.notify(f'자동 백업 설정을 저장하지 못해 이전 설정으로 되돌렸습니다. {error}', type='negative')
        finally:
            self.saving_settings = False
            if not self.disposed:
                self.set_busy(False)
                self.render()

    async def retry(self):
        if self.progress.busy() or not self.automatic_enabled.value:
            return
        operation = self.progress.start(self.retry_automatic)
        if operation is None:
            return
        try:
            operation.step('자동 백업 확인 중')
            self.progress.update()
            result = await run.io_bound(run_automatic_backup, self.database, retry=True, operation=operation)
            if self.disposed:
                return
            messages = {
                'created': '자동 백업을 저장했습니다.', 'disabled': '자동 백업 사용 설정을 켜 주세요.',
                'not_due': '오늘 자동 백업이 이미 완료되었습니다.', 'unchanged': '마지막 자동 백업 이후 변경이 없습니다.',
                'skipped': 'DB가 잠겨 있거나 다른 작업 중입니다. 잠시 후 다시 확인해 주세요.',
                'waiting': '다음 재시도 시각을 기다리고 있습니다.',
            }
            external = result.get('external', {})
            if external.get('status') == 'failed':
                ui.notify(f"외부 백업: {external['error']} 로컬 백업은 유지됩니다.", type='warning')
            ui.notify(result.get('error') or messages[result['status']],
                      type='warning' if result['status'] == 'failed' else 'info')
        finally:
            self.progress.finish()
            if not self.disposed:
                self.render()

    async def export(self, item):
        operation = self.progress.start()
        if operation is None:
            return
        try:
            workspace, path = await run.io_bound(prepare_download, self.database, name=item['name'],
                                                 operation=operation)
            if self.disposed:
                workspace.close()
                return
            deliver_backup(workspace, path, export_filename(item))
            ui.notify('다운로드를 요청했습니다. 저장된 파일을 확인해 주세요.')
        except DatabaseError as error:
            if not self.disposed:
                ui.notify(str(error), type='negative')
        finally:
            self.progress.finish()

    def confirm_delete(self, name):
        if self.is_busy():
            return
        with ui.dialog() as dialog, ui.card().classes('w-full max-w-lg gap-3'):
            ui.label('보관 중인 백업을 삭제할까요?').classes('text-lg font-semibold')
            ui.label(name).classes('break-all')
            ui.label('삭제하면 이 파일로 복원할 수 없습니다. 내보낸 사본은 삭제하지 않습니다.').classes('text-sm text-red-700')
            with ui.row():
                ui.button('취소', on_click=dialog.close).props('flat')
                ui.button('삭제', on_click=lambda: self.remove(name, dialog)).props('color=negative')
        dialog.on('hide', dialog.delete)
        dialog.open()

    async def remove(self, name, dialog):
        if self.is_busy():
            return
        self.set_busy(True)
        dialog.close()
        try:
            await run.io_bound(delete_backup, self.database, name)
            if not self.disposed:
                ui.notify('백업 파일을 삭제했습니다.')
        except DatabaseError as error:
            if not self.disposed:
                ui.notify(str(error), type='negative')
        finally:
            if not self.disposed:
                self.set_busy(False)
                self.render()
