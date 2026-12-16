"""잠금 해제된 클라이언트의 통합 검색 창과 검색 설정."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.search_index import SCOPES, SOURCES
from maeumnarae.repositories.search_repo import MAX_QUERY, PAGE_SIZE, SearchRepository
from maeumnarae.views.shared.search_fields import search_input
from maeumnarae.views.shared.settings_card import settings_card


class GlobalSearch:
    def __init__(self, database, store, open_record):
        self.repository = SearchRepository(database)
        self.store = store
        self.open_record = open_record
        self.dialog = None
        self.ticket = 0
        self.scopes = list(SCOPES)

    def install(self, header):
        with header:
            self.button = ui.button(icon='search', color=None, on_click=self.open).props(
                'flat no-caps aria-label="통합 검색" aria-keyshortcuts="Control+k"'
            ).classes('shrink-0 rounded-lg')
            with self.button:
                ui.label('통합 검색').classes('gt-xs ml-1')
                ui.label('Ctrl+K').classes('gt-sm text-xs ml-2')
                ui.tooltip('통합 검색 (Ctrl+K)')
        self.button.on('vnodeMounted', js_handler='''({el: button}) => {
            button.searchKeys = new AbortController();
            document.addEventListener('keydown', event => {
                if (!event.ctrlKey || event.shiftKey || event.altKey || event.metaKey ||
                    (event.code !== 'KeyK' && event.key.toLowerCase() !== 'k')) return;
                if (button.disabled) return;
                if (document.querySelector('.q-dialog') && !document.querySelector('.global-search-panel')) return;
                event.preventDefault();
                event.stopPropagation();
                if (!event.repeat) button.click();
            }, {capture: true, signal: button.searchKeys.signal});
        }''')
        self.button.on('vnodeBeforeUnmount', js_handler='({el: button}) => button.searchKeys?.abort()')

    def read_scopes(self):
        try:
            saved = self.store.read().get('global_search_scopes')
        except (ValueError, OSError):
            ui.notify('검색 대상 설정을 읽지 못했습니다.', type='warning')
        else:
            self.scopes = [key for key in SCOPES if key in saved] if isinstance(saved, list) else list(SCOPES)

    def open(self):
        if self.repository.database.is_locked or not self.button.enabled:
            return
        if self.dialog is None:
            with self.button.client.content:
                self.build_dialog()
        if not self.dialog.value:
            self.read_scopes()
            self.dialog.open()
            self.revision = self.repository.database.shared_write_revision
            self.watcher.activate()
        self.query.run_method('focus')

    def build_dialog(self):
        self.dialog = ui.dialog().classes('global-search-dialog').props(
            'aria-label="통합 검색" position=top transition-show=none transition-hide=fade transition-duration=120')
        with self.dialog, ui.card().classes('global-search-panel flex flex-col flex-nowrap') as panel:
            self.query = search_input(placeholder='이름, 제목 또는 본문 검색', on_change=self.lookup).props(
                f'autofocus borderless clearable autocomplete=off aria-label="검색어" maxlength={MAX_QUERY}'
            ).classes('w-full px-4 shrink-0')
            with self.query.add_slot('prepend'):
                ui.icon('search')
            with ui.column().classes('w-full min-h-0 gap-2 px-2 pb-2') as self.output:
                self.status = ui.label().props('role=status aria-live=polite').classes('text-sm text-slate-600 px-3')
                self.results = ui.list().classes('w-full min-h-0 overflow-y-auto')
                with ui.row().classes('w-full items-center justify-end gap-2') as self.pager:
                    self.previous = ui.button('이전', on_click=lambda: self.lookup(self.offset - PAGE_SIZE)).props('flat dense')
                    self.next = ui.button('다음', on_click=lambda: self.lookup(self.offset + PAGE_SIZE)).props('flat dense')
                self.pager.set_visibility(False)
            self.output.set_visibility(False)
            self.watcher = ui.timer(1, self.refresh_if_changed, active=False)
        panel.on('vnodeMounted', js_handler='''({el: panel}) => {
            const header = document.querySelector('.q-header');
            const inner = panel.closest('.q-dialog__inner');
            const align = () => inner.style.top = header.getBoundingClientRect().bottom + 'px';
            align();
            panel.headerObserver = new ResizeObserver(align);
            panel.headerObserver.observe(header);
        }''')
        panel.on('vnodeBeforeUnmount', js_handler='({el: panel}) => panel.headerObserver?.disconnect()')
        panel.on('keydown', js_handler='''event => {
            if (event.isComposing || event.ctrlKey || event.altKey || event.metaKey) return;
            const panel = event.currentTarget;
            const input = panel.querySelector('input');
            const rows = [...panel.querySelectorAll('[data-search-result]')];
            const index = rows.indexOf(document.activeElement);
            if (!rows.length || (index < 0 && document.activeElement !== input)) return;
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                const next = event.key === 'ArrowDown' ? Math.min(index + 1, rows.length - 1) : index - 1;
                (rows[next] || input).focus();
            } else if (event.key === 'Enter' && document.activeElement === input) {
                event.preventDefault();
                rows[0].click();
            }
        }''')
        self.dialog.on_value_change(lambda e: self.clear() if not e.value else None)

    def clear(self):
        self.ticket += 1
        self.watcher.deactivate()
        self.results.clear()
        self.query.value = ''
        self.output.set_visibility(False)
        self.status.text = ''
        self.pager.set_visibility(False)

    def lock(self):
        self.button.disable()
        if self.dialog is not None:
            self.dialog.close()

    async def refresh_if_changed(self):
        database = self.repository.database
        if database.is_locked:
            self.lock()
        elif self.revision != database.shared_write_revision:
            self.revision = database.shared_write_revision
            await self.lookup()

    def current(self, ticket):
        return (ticket == self.ticket and self.dialog.value and not self.dialog.is_deleted
                and self.button.enabled and not self.repository.database.is_locked)

    def read_page(self, query, scopes, offset):
        database = self.repository.database
        with database.session_guard():
            hits = self.repository.search(query, scopes, offset=offset, limit=PAGE_SIZE + 1)
            return hits, database.shared_write_revision

    async def lookup(self, offset=0):
        if not self.current(self.ticket):
            return
        self.ticket += 1
        ticket = self.ticket
        query = (self.query.value or '').strip()
        self.results.clear()
        self.pager.set_visibility(False)
        self.output.set_visibility(bool(query))
        if not query:
            self.status.text = ''
            return
        if not self.scopes:
            self.status.text = '설정의 통합 검색 탭에서 검색 대상을 선택해 주세요.'
            return
        self.status.text = '검색 중…'
        try:
            found = await run.io_bound(self.read_page, query, self.scopes, offset)
        except (DatabaseError, ValueError) as error:
            if self.current(ticket):
                self.status.text = str(error)
            return
        if found is None or not self.current(ticket):
            return
        hits, self.revision = found
        self.offset = offset
        more = len(hits) > PAGE_SIZE
        page = hits[:PAGE_SIZE]
        if page:
            self.status.text = (f'검색 결과 {offset + 1}–{offset + len(page)}번째' if more or offset
                                else f'검색 결과 {len(page)}개')
        else:
            self.status.text = '검색 결과가 없습니다. 이름이나 단어를 짧게 바꿔 보세요.'
        with self.results:
            for hit in page:
                with ui.item(on_click=lambda hit=hit: self.choose(hit, ticket)).props(
                    'data-search-result role=button'
                ).classes('rounded-lg px-3 py-2'), ui.item_section().classes('min-w-0'):
                    ui.item_label(hit.title).classes('font-bold break-words')
                    detail = ' · '.join(filter(None, (SOURCES[hit.source].label, hit.detail)))
                    ui.item_label(detail).classes('text-sm text-slate-600')
                    if hit.excerpt:
                        ui.item_label(hit.excerpt).classes('text-sm text-slate-600 break-words')
        self.previous.set_enabled(offset > 0)
        self.next.set_enabled(more)
        self.pager.set_visibility(more or offset > 0)

    async def choose(self, hit, ticket):
        if self.current(ticket):
            # Closing clears the clicked row. Open its destination in the persistent page slot.
            with self.button.client.content:
                self.dialog.close()
                try:
                    await self.open_record(hit)
                except DatabaseError as error:
                    if not self.repository.database.is_locked:
                        ui.notify(str(error), type='warning')

    def build_settings(self):
        self.read_scopes()
        with settings_card('검색 대상', 'manage_search', '통합 검색 결과에 포함할 자료를 선택하세요.'):
            with ui.element('div').classes('grid grid-cols-2 md:grid-cols-3 gap-2'):
                choices = {key: ui.checkbox(label, value=key in self.scopes) for key, label in SCOPES.items()}

            def save():
                scopes = [key for key, choice in choices.items() if choice.value]
                try:
                    self.store.update(lambda data: data.update(global_search_scopes=scopes))
                except (ValueError, OSError):
                    ui.notify('검색 대상을 저장하지 못했습니다. 설정 폴더의 권한을 확인해 주세요.', type='negative')
                    return
                self.scopes = scopes
                ui.notify('검색 대상을 저장했습니다.', type='positive')

            ui.button('검색 대상 저장', icon='check', on_click=save)

        with settings_card('검색 인덱스', 'storage', '현재 저장된 자료를 다시 읽어 검색 인덱스를 만듭니다.'):
            async def rebuild():
                if not button.enabled or self.repository.database.is_locked:
                    return
                button.disable()
                message.text = '검색 인덱스를 재구축하고 있습니다…'
                try:
                    count = await run.io_bound(self.repository.rebuild)
                    result = (f'{count:,}건의 검색 인덱스를 재구축했습니다.' if count is not None
                              else '재구축이 중단되었습니다. 다시 시도해 주세요.')
                except DatabaseError as error:
                    result = str(error)
                if not button.is_deleted and not self.repository.database.is_locked:
                    message.text = result
                    button.enable()

            button = ui.button('검색 인덱스 재구축', icon='refresh', on_click=rebuild).props('outline')
            message = ui.label().props('role=status').classes('text-sm text-slate-600')
