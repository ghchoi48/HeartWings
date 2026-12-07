"""백업 화면의 날짜와 작업 진행 상태 표시."""
from contextlib import contextmanager
from datetime import datetime

from nicegui import ui


@contextmanager
def backup_button_progress(button, operation):
    label, icon = button.text, button.icon
    button.set_icon(None)
    button.set_text(operation.phase)
    button.props('aria-busy=true')
    with button:
        spinner = ui.spinner(size='1em', color='currentColor').classes('order-first q-mr-sm').props('aria-hidden=true')
    timer = ui.timer(.25, lambda: button.set_text(operation.phase))
    try:
        yield
    finally:
        timer.cancel()
        if not button.is_deleted:
            spinner.delete()
            button.set_text(label)
            button.set_icon(icon)
            button.props(remove='aria-busy')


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
