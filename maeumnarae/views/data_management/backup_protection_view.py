"""현재 데이터를 변경하지 않는 백업 복구 점검 카드."""
from nicegui import ui

from maeumnarae.views.data_management.backup_presentation import backup_time
from maeumnarae.services.data_management.recovery_check import last_recovery_check
from maeumnarae.views.data_management.backup_restore_view import BackupRestoreView


class BackupProtectionView:
    def __init__(self, database, is_busy, set_busy):
        self.database, self.is_busy, self.set_busy = database, is_busy, set_busy
        self.check_view = None
        self.status = None

    def apply_busy(self, busy):
        if self.check_view:
            self.check_view.apply_busy(busy)

    def build(self, *, framed=True, compact=False):
        if compact:
            self.check_view = BackupRestoreView(self.database, 'full', self.is_busy, self.set_busy,
                                                check_only=True)
            self.check_view.build(show_intro=False, show_backup=False)
            return
        container = ui.card() if framed else ui.column()
        with container.classes('w-full gap-3').classes(
            'p-5 md:p-6 rounded-xl border border-slate-200 shadow-none' if framed else ''
        ):
            self.check_view = BackupRestoreView(self.database, 'full', self.is_busy, self.set_busy,
                                                on_change=self.refresh, check_only=True)
            self.check_view.build()
            self.status = ui.column().classes('w-full gap-1')
        self.refresh()
        ui.timer(60, self.refresh)

    def refresh(self):
        if self.status is None or self.status.is_deleted:
            return
        self.status.clear()
        with self.status:
            check = last_recovery_check(self.database)
            if check:
                outcome = '점검 당시 복구 가능 확인' if check.get('success') else '점검 실패'
                ui.label(f"마지막 복구 점검: {backup_time(check.get('checked_at'))} / {outcome}").classes('text-sm')
                ui.label(f"파일: {check.get('file_name', '')} / 점검 앱 버전: {check.get('app_version', '')}").classes('text-sm text-slate-500')
                if check.get('error'):
                    ui.label(check['error']).classes('text-sm text-red-700')
            else:
                ui.label('복구 점검 기록 없음').classes('text-sm text-slate-500')

