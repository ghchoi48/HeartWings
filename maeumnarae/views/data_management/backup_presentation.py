"""백업 화면의 날짜와 작업 진행 상태 표시."""
from datetime import datetime

from nicegui import ui

from maeumnarae.services.data_management.backup_io import BackupOperation


class BackupProgress:
    """한 화면에서 진행 중인 작업 하나와 해당 작업의 표시만 관리한다."""

    def __init__(self, is_busy, set_busy, *, cancel_text='작업 취소', classes='text-sm text-primary',
                 hide_idle=False):
        self.is_busy, self.set_busy = is_busy, set_busy
        self.hide_idle = hide_idle
        self.operation = self.timer = self.button = None
        self._disposed = False
        self.label = ui.label('').props('role=status').classes(classes)
        self.cancel_button = ui.button(cancel_text, on_click=self.cancel).props('flat')
        self.update()
        ui.context.client.on_delete(self.dispose)

    @property
    def disposed(self):
        return self._disposed or self.label.is_deleted or self.cancel_button.is_deleted

    @property
    def working(self):
        return self.operation is not None

    def busy(self):
        return self.disposed or self.working or self.is_busy()

    def start(self, button=None):
        if self.busy() or (button is not None and button.is_deleted):
            return None
        self.operation = BackupOperation()
        try:
            self.set_busy(True)
            if button is not None:
                self.button = button
                self.spinner = None
                self.original = button.text, button.icon
                button.set_icon(None)
                button.props('aria-busy=true')
                with button:
                    self.spinner = ui.spinner(size='1em', color='currentColor').classes(
                        'order-first q-mr-sm').props('aria-hidden=true')
            self.update()
            with self.label.parent_slot:
                self.timer = ui.timer(.25, self.update)
            return self.operation
        except Exception:
            self.finish()
            raise

    def update(self):
        if self.disposed:
            self.dispose()
            return
        if self.button is not None:
            if self.button.is_deleted:
                self.stop_timer()
                self.operation.cancel()
                return
            self.button.set_text(self.operation.phase)
            return
        op = self.operation
        self.label.set_text(op.phase if op else '')
        if self.hide_idle:
            self.label.set_visibility(self.working)
        self.cancel_button.set_visibility(self.working)
        self.cancel_button.set_enabled(bool(op and op.cancelable and not op.event.is_set()))

    def cancel(self):
        if self.operation:
            self.operation.cancel()
            self.update()

    def stop_timer(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def dispose(self):
        self._disposed = True
        self.stop_timer()
        if self.operation:
            self.operation.cancel()

    def finish(self):
        self.stop_timer()
        self.operation = None
        button, self.button = self.button, None
        if self.disposed:
            return
        if button is not None and not button.is_deleted:
            if self.spinner is not None and not self.spinner.is_deleted:
                self.spinner.delete()
            self.spinner = None
            label, icon = self.original
            button.set_text(label)
            button.set_icon(icon)
            button.props(remove='aria-busy')
        self.update()
        self.set_busy(False)


def backup_time(value):
    if not value:
        return '기록 없음'
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return str(value)
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return moment.strftime('%Y년 %m월 %d일 %H:%M')
