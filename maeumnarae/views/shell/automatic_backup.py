"""열린 앱 화면에서 자동 백업을 검사하며 DB 키를 별도로 보관하지 않는다."""

from nicegui import run, ui

from maeumnarae.services.data_management.automatic_backup import CHECK_SECONDS, run_automatic_backup


class AutomaticBackupMonitor:
    def __init__(self, database):
        self.database = database
        self.running = False
        self.stopped = False
        self.timer = None

    def install(self):
        self.timer = ui.timer(CHECK_SECONDS, self.check, immediate=True)
        ui.context.client.on_delete(self.stop)

    def stop(self):
        self.stopped = True
        if self.timer is not None:
            self.timer.deactivate()

    async def check(self):
        if self.stopped or self.running:
            return
        if self.database.is_locked:
            self.stop()
            return
        self.running = True
        try:
            result = await run.io_bound(run_automatic_backup, self.database)
            external = result.get('external', {})
            if not self.stopped and external.get('status') == 'failed':
                ui.notify(f"외부 백업: {external['error']} 로컬 백업은 유지됩니다.", type='warning')
            if not self.stopped and result['status'] == 'failed':
                ui.notify(f"자동 백업: {result['error']} DB 관리에서 확인하거나 재시도할 수 있습니다.",
                          type='warning')
        finally:
            self.running = False
