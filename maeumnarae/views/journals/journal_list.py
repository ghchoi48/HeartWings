"""일지 목록의 비동기 조회와 페이지 이동."""

from collections.abc import Awaitable, Callable

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.views.journals.journal_pagination import PAGE_SIZE, load_page
from maeumnarae.views.journals.journal_selection import JournalSelection


class JournalList:
    def __init__(self, reload: Callable[[int], Awaitable[None]], render: Callable,
                 *, loading: str, empty: str, selection: JournalSelection | None = None,
                 count_suffix: str = ' · 한국 표준시'):
        self.reload = reload
        self.render = render
        self.loading = loading
        self.empty = empty
        self.selection = selection
        self.count_suffix = count_suffix
        self._request = 0
        self.offset = 0

    def build(self, prefix: str = '일지 ') -> None:
        self.cards = ui.column().classes('w-full gap-1')
        self.message = ui.label().classes('text-sm text-slate-500')
        with ui.row().classes('journal-pager w-full items-center justify-between gap-1'):
            self.previous = ui.button(icon='chevron_left', on_click=lambda: self.move(-1)).props(
                f'flat round dense aria-label="{prefix}이전"')
            self.page_label = ui.label()
            self.next = ui.button(icon='chevron_right', on_click=lambda: self.move(1)).props(
                f'flat round dense aria-label="{prefix}다음"')
        self.reset()

    def reset(self) -> None:
        """선택 해제나 화면 재구성 시 이전 요청과 카드 참조를 함께 버린다."""
        self._request += 1
        self.offset = 0
        if self.selection:
            self.selection.rows.clear()
        self.cards.clear()
        self.message.text = ''
        self.page_label.text = ''
        self.previous.disable()
        self.next.disable()

    async def move(self, direction: int) -> None:
        await self.reload(max(0, self.offset + direction * PAGE_SIZE))

    async def load(self, offset: int, list_records: Callable, count_records: Callable,
                   *args, **kwargs) -> None:
        self.reset()
        request = self._request
        self.offset = offset
        self.message.text = self.loading
        try:
            entries, offset, pages = await run.io_bound(
                load_page, list_records, count_records, offset, *args, **kwargs)
        except DatabaseError as error:
            if request == self._request and not self.cards.is_deleted:
                self.message.text = str(error)
                self.previous.set_enabled(offset > 0)
                with self.cards:
                    ui.button('다시 시도', on_click=lambda: self.reload(offset)).props('flat')
            return
        if request != self._request or self.cards.is_deleted:
            return
        self.offset = offset
        entries = entries[:PAGE_SIZE]
        with self.cards:
            self.render(entries)
        self.message.text = f'이 페이지에 {len(entries)}건{self.count_suffix}' if entries else self.empty
        page = offset // PAGE_SIZE + 1
        self.page_label.text = f'{page} / {pages} 페이지'
        self.previous.set_enabled(page > 1)
        self.next.set_enabled(page < pages)
