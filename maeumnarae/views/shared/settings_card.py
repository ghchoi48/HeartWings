"""설정 화면에서 사용하는 공통 카드 레이아웃."""

from collections.abc import Iterator
from contextlib import contextmanager

from nicegui import ui


_CARD_SHELL = 'w-full min-w-0 rounded-2xl border border-slate-200 bg-white p-0 overflow-hidden'
_CARD_HEADER = 'p-6 text-slate-800 font-semibold'


def action_card(title, icon, description, on_click):
    with ui.card().classes(_CARD_SHELL):
        with ui.item(on_click=on_click).props('role=button').classes(f'w-full {_CARD_HEADER}') as item:
            with ui.item_section().props('avatar'):
                ui.icon(icon)
            with ui.item_section():
                ui.item_label(title)
                ui.item_label(description).props('caption')
            with ui.item_section().props('side'):
                ui.icon('chevron_right')
    return item


@contextmanager
def settings_card(title: str, icon: str, description: str,
                  badge: str | None = None, *, collapsible: bool = False,
                  show_separator: bool = True) -> Iterator[None]:
    if collapsible:
        with ui.card().classes(_CARD_SHELL):
            with ui.expansion(title, icon=icon, caption=description).classes('w-full').props(
                f'header-class="{_CARD_HEADER}"'
            ) as expansion:
                with ui.column().classes('w-full min-w-0 gap-5 px-6 pb-6'):
                    if badge:
                        ui.label(badge).classes('text-xs text-slate-500')
                    if show_separator:
                        ui.separator()
                    yield expansion
        return
    with ui.card().classes(
        'w-full min-w-0 rounded-2xl border border-slate-200 bg-white p-6 gap-5'
    ):
        with ui.row().classes('w-full items-start justify-between gap-3'):
            with ui.row().classes('items-center gap-3'):
                with ui.element('div').classes(
                    'flex items-center justify-center w-12 h-12 rounded-xl app-primary-soft text-primary'
                ):
                    ui.icon(icon, size='26px')
                ui.label(title).classes('text-xl font-bold text-slate-800')
            if badge:
                ui.label(badge).classes(
                    'rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-500'
                )
        ui.label(description).classes('text-sm text-slate-500')
        if show_separator:
            ui.separator()
        with ui.column().classes('w-full gap-5'):
            yield

