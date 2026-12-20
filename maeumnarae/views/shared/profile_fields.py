"""학생과 집단 상담의 상세 정보 항목."""

from contextlib import contextmanager

from nicegui import ui


@contextmanager
def profile_field(title: str):
    with ui.column().classes('w-full min-w-0 rounded-lg bg-slate-50 gap-1 p-3'):
        ui.label(title).classes('text-sm text-slate-600')
        yield


def profile_text(title: str, value: object) -> None:
    with profile_field(title):
        ui.label(str(value or '미입력')).classes('w-full whitespace-pre-wrap break-words' if value else 'text-slate-500')


def profile_fields(*fields: tuple[str, object]) -> None:
    with ui.element('div').classes('w-full grid grid-cols-2 gap-3'):
        for title, value in fields:
            profile_text(title, value)
