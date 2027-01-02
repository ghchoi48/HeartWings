"""암호화 백업 다운로드, 파일 업로드 복원 컨트롤."""

from collections.abc import Callable

from nicegui import run, ui

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.services.data_management.database_maintenance import (reset_database,
                                                     soft_reset_database, reset_counseling_data)
from maeumnarae.views.students.roster_import_view import RosterImportView
from maeumnarae.views.students.year_preparation_view import YearPreparationView
from maeumnarae.views.data_management.legacy_import_view import LegacyImportView
from maeumnarae.views.shared.settings_card import settings_card
from maeumnarae.views.reports.journal_print_view import invalidate_prints
from maeumnarae.views.data_management.backup_history_view import BackupHistoryView
from maeumnarae.views.data_management.backup_restore_view import BackupRestoreView
from maeumnarae.views.data_management.backup_protection_view import BackupProtectionView


def build_database_settings(database: Database, on_roster_import=None, *,
                            active_visit: Callable[[], int | None] = lambda: 0) -> Callable[[], None]:
    busy = False
    import_views = []
    protection = BackupProtectionView(database, lambda: busy, lambda value: set_busy(value))
    history = BackupHistoryView(database, lambda: busy, lambda value: set_busy(value),
                                active_visit=active_visit,
                                on_restore=lambda name, kind: full_view.select_backup(name),
                                on_backup=lambda kind, button: full_view.save_backup(kind, button))
    full_view = BackupRestoreView(database, 'full', lambda: busy, lambda value: set_busy(value),
                                  on_change=lambda: (history.render(), protection.refresh()), auto_detect=True)

    def set_busy(value: bool):
        nonlocal busy
        busy = value
        for control in (open_reset, reset_confirm, reset, reset_cancel,
                        open_counseling_reset, counseling_confirm, counseling_reset, counseling_cancel,
                        open_soft_reset, new_counselor, soft_confirm, soft_reset, soft_cancel):
            control.set_enabled(not value)
        for view in import_views:
            view.apply_busy(value)
        history.apply_busy(value)
        full_view.apply_busy(value)
        protection.apply_busy(value)

    def show_reset():
        if busy:
            return
        if database.uses_keyslots and not database.has_recovery_key:
            ui.notify('초기화 전 백업에 복구 키가 필요합니다. 보안 설정에서 복구 키를 먼저 만들어 주세요.', type='warning')
            return
        reset_dialog.open()

    def close_reset():
        if not busy:
            reset_dialog.close()

    async def initialize_database():
        if busy:
            return
        if not reset_confirm.value:
            ui.notify('DB 파일 삭제 확인에 체크해 주세요.', type='warning')
            return
        set_busy(True)
        reset.props('loading')
        try:
            backup = await run.io_bound(reset_database, database)
            if backup is None:
                raise DatabaseError('초기화 결과를 확인하지 못했습니다. 마음나래를 다시 열어 주세요.')
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
            set_busy(False)
        else:
            invalidate_prints()
            reset_dialog.close()
            ui.navigate.to('/')
        finally:
            reset.props(remove='loading')

    async def handover_reset():
        if busy:
            return
        if not soft_confirm.value or not (new_counselor.value or '').strip():
            ui.notify('새 상담교사 이름을 입력하고 초기화 확인에 체크해 주세요.', type='warning')
            return
        set_busy(True)
        soft_reset.props('loading')
        try:
            await run.io_bound(soft_reset_database, database, new_counselor.value)
        except (DatabaseError, ValueError, OSError) as error:
            ui.notify(str(error), type='negative')
            set_busy(False)
        else:
            invalidate_prints()
            soft_dialog.close()
            ui.navigate.to('/')
        finally:
            soft_reset.props(remove='loading')

    def clear_soft_reset():
        new_counselor.set_value('')
        soft_confirm.set_value(False)

    async def initialize_counseling_data():
        if busy:
            return
        if not counseling_confirm.value:
            ui.notify('상담데이터 삭제 확인에 체크해 주세요.', type='warning')
            return
        set_busy(True)
        counseling_reset.props('loading')
        try:
            await run.io_bound(reset_counseling_data, database)
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
            set_busy(False)
        else:
            invalidate_prints()
            counseling_dialog.close()
            ui.navigate.to('/')
        finally:
            counseling_reset.props(remove='loading')

    ui.add_css("""
        .db-workspace { color: #334155; gap: var(--panel-gap); }
        .db-workspace .db-danger-card { background: #fff1f2; box-shadow: inset 0 0 0 1px #fca5a5; }
        .db-workspace .db-danger-header { color: #991b1b; }
        .db-workspace .db-danger-header .q-item__section--avatar { color: var(--app-muted); }
        .db-workspace .db-danger-card .q-expansion-item--expanded > .q-expansion-item__container > .db-danger-header {
            background: transparent;
        }
        .db-workspace .db-danger-header .q-item__label--caption { color: #9f1239; }
        .db-workspace .db-danger-header .q-icon { color: inherit; }
        .body--dark .db-workspace .db-danger-card { background: #3b1820; box-shadow: inset 0 0 0 1px #b45360; }
        .body--dark .db-workspace .db-danger-header { color: #fecaca; }
        .body--dark .db-workspace .db-danger-header .q-item__label--caption { color: #fda4af; }
        .db-workspace .q-btn:focus-visible { outline: 2px solid var(--q-primary); outline-offset: 3px; }
        .db-workspace .q-item__label--caption { color: #64748b; line-height: 1.6 !important; }
        .body--dark .db-workspace { color: #e2e8f0; }
        .body--dark .db-workspace .text-slate-700 { color: #e2e8f0; }
        .body--dark .db-workspace .text-slate-500,
        .body--dark .db-workspace .q-item__label--caption { color: #cbd5e1; }
        .body--dark .db-workspace .text-red-700 { color: #fca5a5; }
        .body--dark .db-workspace .text-amber-700 { color: #fcd34d; }
    """)
    with ui.column().classes('db-workspace w-full'):
        with settings_card('백업·복원', 'backup',
                           '백업 만들기, 보관된 백업 관리와 복구 점검을 한곳에서 진행하세요.', collapsible=True):
            full_view.build(show_backup=False, show_intro=False)
            history.build(framed=False)
            full_view.open_restore_button.move(history.header_actions)
            protection.build(compact=True)
            protection.check_view.open_restore_button.move(history.header_actions, target_index=2)
        with ui.card().classes('settings-card db-danger-card w-full min-w-0 rounded-2xl p-0 overflow-hidden'):
            with ui.expansion('데이터 초기화', icon='warning_amber',
                              caption='주의: 데이터가 삭제됩니다. 필요한 데이터를 백업한 뒤 진행하세요.').classes('w-full').props(
                                  'header-class="settings-heading db-danger-header font-semibold"'):
                with ui.element('div').classes('grid grid-cols-1 md:grid-cols-3 gap-6 w-full px-6 pb-6'):
                    with ui.column().classes('w-full min-w-0 gap-3'):
                        ui.label('인수인계 초기화').classes('font-semibold text-slate-700')
                        ui.label('사례·상담목표·일지 PDF 서식, 위젯 배치·데이터, NEIS 인증키, Google 캘린더 연결과 사용자 캘린더를 삭제하고 상담교사 이름을 변경합니다.').classes('text-sm text-slate-500')
                        with ui.dialog().props('persistent') as soft_dialog, ui.card().classes('w-full max-w-xl p-6 gap-4'):
                            ui.label('인수인계 초기화를 진행할까요?').classes('text-xl font-bold text-slate-800')
                            ui.label('사례·상담목표·일지 PDF 서식, 위젯 메모·할 일·배치 등 위젯 데이터, NEIS 인증키, Google 캘린더 연결 및 저장된 일정, 사용자 캘린더와 그 일정이 삭제됩니다.').classes('text-sm text-red-700')
                            ui.label('학생·교사 명부와 상담 기록, 기존 일지의 작성자 이름은 유지됩니다. Google 원본 캘린더는 삭제하지 않습니다.').classes('text-sm text-slate-600')
                            ui.label('필요한 개인 데이터는 먼저 백업해 주세요. 기존 비밀번호와 복구 키는 유지됩니다.').classes('text-sm text-slate-600')
                            new_counselor = ui.input('* 새 상담교사 이름').props('outlined maxlength=100 required').classes('w-full')
                            soft_confirm = ui.checkbox('위 항목을 삭제하고 새 상담교사 이름으로 변경하겠습니다.')
                            with ui.row().classes('w-full justify-end gap-2'):
                                soft_cancel = ui.button('취소', on_click=lambda: soft_dialog.close() if not busy else None).props('flat')
                                soft_reset = ui.button('인수인계 초기화', icon='restart_alt', color='negative', on_click=handover_reset)
                        soft_dialog.on('hide', clear_soft_reset)
                        open_soft_reset = ui.button('인수인계 초기화', icon='restart_alt',
                                                    on_click=soft_dialog.open).props('outline')
                    with ui.column().classes('w-full min-w-0 gap-3 border-t border-red-200 pt-6 md:border-t-0 md:border-l md:pt-0 md:pl-6'):
                        ui.label('상담데이터 초기화').classes('font-semibold text-slate-700')
                        ui.label('학교 설정과 개인 데이터를 유지하고 학생·교사 명부와 상담 관련 데이터를 삭제합니다.').classes('text-sm text-slate-500')
                        with ui.dialog().props('persistent') as counseling_dialog, ui.card().classes('w-full max-w-xl p-6 gap-4'):
                            ui.label('상담데이터를 초기화할까요?').classes('text-xl font-bold text-slate-800')
                            ui.label('학생·교사 명부, 개인·집단 상담 및 자문, 특별교육, 심리검사, 교육·행사 기록, 첨부파일, 상담 일정과 기존 자료 이관 이력·설정이 삭제됩니다.').classes('text-sm text-red-700')
                            ui.label('학교 정보, 상담교사 이름, NEIS 인증키, 위젯 메모·할 일·배치, Google 캘린더 연결과 사용자 캘린더·일정은 유지됩니다.').classes('text-sm text-slate-600')
                            ui.label('필요한 상담 데이터는 먼저 백업해 주세요. 기존 비밀번호와 복구 키는 유지됩니다.').classes('text-sm text-slate-600')
                            counseling_confirm = ui.checkbox('위 상담데이터를 삭제하겠습니다.')
                            with ui.row().classes('w-full justify-end gap-2'):
                                counseling_cancel = ui.button('취소', on_click=lambda: counseling_dialog.close() if not busy else None).props('flat')
                                counseling_reset = ui.button('상담데이터 초기화', icon='delete_sweep', color='negative', on_click=initialize_counseling_data)
                        counseling_dialog.on('hide', lambda: counseling_confirm.set_value(False))
                        open_counseling_reset = ui.button('상담데이터 초기화', icon='delete_sweep', color='negative', on_click=counseling_dialog.open).props('outline')
                    with ui.column().classes('w-full min-w-0 gap-3 border-t border-red-200 pt-6 md:border-t-0 md:border-l md:pt-0 md:pl-6'):
                        ui.label('DB 전체 초기화').classes('font-semibold text-slate-700')
                        ui.label('암호화된 전체 백업을 만들고 복원 가능 여부를 확인한 뒤 첫 실행 화면으로 돌아갑니다.').classes('text-sm text-slate-500')
                        with ui.dialog().props('persistent') as reset_dialog, ui.card().classes('w-full max-w-xl p-6 gap-4'):
                            ui.label('DB 전체를 초기화할까요?').classes('text-xl font-bold text-slate-800')
                            ui.label('학생, 상담 기록, 첨부파일을 포함한 현재 DB와 보안 설정 파일을 삭제합니다.').classes('text-sm text-red-700')
                            ui.label('기존 백업은 유지됩니다. 전체 백업 생성이나 복원 점검에 실패하면 초기화를 중단합니다.').classes('text-sm')
                            ui.label(f'백업 저장 위치 · {database.path.parent / "backups"}').classes('text-sm break-all')
                            ui.label('초기화 전 백업을 복원하려면 현재 마음나래 복구 키가 필요합니다. 따로 보관했는지 확인해 주세요.'
                                     if database.uses_keyslots else '초기화 전 백업을 복원하려면 현재 DB 비밀번호가 필요합니다.').classes('text-sm font-semibold')
                            ui.label(str(database.path.resolve())).classes('w-full break-all text-sm text-slate-500')
                            reset_confirm = ui.checkbox('백업 검증이 끝나면 현재 DB를 삭제하고 처음부터 시작하겠습니다.')
                            with ui.row().classes('w-full justify-end gap-2'):
                                reset_cancel = ui.button('취소', on_click=close_reset).props('flat')
                                reset = ui.button('백업 후 전체 초기화', icon='delete_forever', color='negative', on_click=initialize_database)
                        reset_dialog.on('hide', lambda: reset_confirm.set_value(False))
                        open_reset = ui.button('DB 전체 초기화', icon='delete_forever', color='negative', on_click=show_reset).props('outline')
    async def imported(kind):
        if on_roster_import is not None:
            await on_roster_import(kind)

    view = RosterImportView(database, lambda: busy, set_busy, imported)
    view.build()
    import_views.append(view)
    view = YearPreparationView(database, lambda: busy, set_busy, imported)
    view.build()
    import_views.append(view)
    legacy = LegacyImportView(database, lambda: busy, set_busy, imported)
    legacy.build(as_dialog=True)
    import_views.append(legacy)
    return history.render
