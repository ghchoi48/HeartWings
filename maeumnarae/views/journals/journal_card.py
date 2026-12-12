"""일지 목록 카드와 PDF·삭제 버튼을 배치할 영역."""

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager

from nicegui import ui


@contextmanager
def journal_card(
    title: str,
    details: str,
    on_open: Callable[[], Awaitable[None]],
    *,
    wrap_title: bool = False,
) -> Iterator[ui.row]:
    """버튼 영역을 열고 JournalSelection에 등록할 수 있는 카드 행을 반환한다."""
    with ui.row().classes(
        'w-full items-center justify-between border rounded-xl p-4 cursor-pointer hover:bg-slate-50 focus-visible:outline'
    ).props('role=button tabindex=0 aria-label="일지 열기"') as row:
        row.on('click', on_open)
        row.on('keydown.enter.self.prevent', on_open)
        row.on('keydown.space.self.prevent', on_open)
        with ui.column().classes('gap-1 min-w-0 flex-1' if wrap_title else 'gap-1'):
            ui.label(title).classes('font-semibold break-words w-full' if wrap_title else 'font-semibold')
            ui.label(details).classes('text-sm text-slate-500')
        with ui.row().classes('items-center gap-2 flex-nowrap shrink-0'):
            yield row
