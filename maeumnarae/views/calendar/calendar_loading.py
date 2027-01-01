"""Shared refresh controls for calendar views."""
from nicegui import ui


def calendar_refresh_button(*, on_click, compact=False):
    button = ui.button('' if compact else '새로고침', icon='refresh', on_click=on_click).props(
        'flat round dense aria-label="캘린더 새로고침"' if compact else 'flat aria-label="캘린더 새로고침"'
    )
    if compact:
        button.tooltip('새로고침')
    return button


def set_calendar_refreshing(button, busy):
    if button is None or button.is_deleted:
        return
    button.classes(add='calendar-refreshing' if busy else '',
                   remove='' if busy else 'calendar-refreshing')
    button.props(f'aria-busy={str(busy).lower()}')
    button.set_enabled(not busy)


def google_status(window, display):
    label = ui.label().classes('text-xs max-w-full break-words').props('role=status')

    def update():
        service = window.google_sync
        message = display().status(service.syncing, service.last_success) if service else display().status()
        label.set_visibility(bool(message))
        label.text = f'구글 · {message}' if message else ''

    update()
    if window.google_sync:
        ui.timer(1, update)
    return update
