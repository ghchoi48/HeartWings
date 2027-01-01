"""잠금 해제된 클라이언트의 통합 검색 창과 검색 설정."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.search_index import SCOPES, SOURCES
from maeumnarae.repositories.search_repo import MAX_QUERY, PAGE_SIZE, SEARCH_FIELDS, SearchRepository
from maeumnarae.views.shared.search_fields import search_input
from maeumnarae.views.shared.settings_card import settings_card


class SearchResults:
    def __init__(self, repository, open_record):
        self.repository = repository
        self.open_record = open_record
        self.active = False
        self.ticket = 0
        self.scopes = list(SCOPES)

    def build_results(self):
        with ui.column().classes('w-full min-h-0 gap-2 px-2 pb-2') as self.output:
            self.status = ui.label().props('role=status aria-live=polite').classes('text-sm text-slate-600 px-3')
            self.results = ui.list().classes('w-full min-h-0 overflow-y-auto')
            with ui.row().classes('w-full items-center justify-end gap-2') as self.pager:
                self.previous = ui.button('이전', on_click=lambda: self.lookup(self.offset - PAGE_SIZE)).props('flat dense')
                self.next = ui.button('다음', on_click=lambda: self.lookup(self.offset + PAGE_SIZE)).props('flat dense')
            self.pager.set_visibility(False)
        self.output.set_visibility(False)
        self.watcher = ui.timer(1, self.refresh_if_changed, active=False)

    def activate(self):
        self.active = True
        self.revision = self.repository.database.shared_write_revision
        self.watcher.activate()

    def deactivate(self):
        self.active = False
        self.ticket += 1
        self.watcher.deactivate()
        self.results.clear()
        self.output.set_visibility(False)

    def selected_scopes(self):
        return self.scopes

    def filters(self):
        return {}

    def before_open(self):
        pass

    def lock(self):
        self.deactivate()
        self.query.value = ''

    async def refresh_if_changed(self):
        database = self.repository.database
        if not self.active:
            return
        if database.is_locked:
            self.lock()
        elif self.revision != database.shared_write_revision:
            self.revision = database.shared_write_revision
            await self.lookup()

    def current(self, ticket):
        return (ticket == self.ticket and self.active and not self.query.is_deleted
                and not self.repository.database.is_locked)

    def read_page(self, query, scopes, offset, filters):
        database = self.repository.database
        with database.session_guard():
            hits = self.repository.search(query, scopes, offset=offset, limit=PAGE_SIZE + 1, **filters)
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
        scopes = self.selected_scopes()
        if not scopes and self.scopes:
            self.status.text = '검색 대상을 하나 이상 선택해 주세요.'
            return
        if not self.scopes:
            self.status.text = '설정 → 일반 → 검색 대상에서 검색할 자료를 선택해 주세요.'
            return
        self.status.text = '검색 중…'
        try:
            found = await run.io_bound(self.read_page, query, scopes, offset, self.filters())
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
            with self.query.client.content:
                self.before_open()
                try:
                    await self.open_record(hit)
                except DatabaseError as error:
                    if not self.repository.database.is_locked:
                        ui.notify(str(error), type='warning')


class SearchPage(SearchResults):
    def build(self, scopes, query):
        self.scopes = scopes
        with ui.column().classes('search-page w-full max-w-7xl mx-auto p-4 md:p-8 gap-5'):
            ui.label('통합 검색').classes('text-3xl font-bold text-slate-800')
            with ui.card().tight().props('flat bordered').classes('w-full overflow-hidden bg-white'):
                with ui.row().classes('w-full justify-center bg-slate-100 px-4 py-8'):
                    self.query = search_input(value=query, with_icon=False, placeholder='이름, 제목 또는 본문 검색',
                                              on_change=self.lookup).props(
                        f'outlined clearable autocomplete=off aria-label="통합 검색어" maxlength={MAX_QUERY}'
                    ).classes('w-full max-w-2xl bg-white rounded')
                    with self.query.add_slot('append'):
                        ui.button(icon='search', color=None, on_click=self.lookup).props(
                            'flat round dense aria-label="검색"').classes('field-action field-search-button')
                with ui.element('div').classes('search-layout w-full grid items-start p-5 md:p-8 gap-8'):
                    with ui.column().classes('w-full min-w-0 gap-4').props('role=region aria-label="상세 조건"'):
                        self.build_filters()
                    with ui.column().classes('search-results w-full min-w-0 gap-3').props(
                            'role=region aria-label="검색 결과"'):
                        ui.label('검색 결과').classes('text-lg font-bold')
                        ui.separator()
                        ui.label('위 검색창에 이름, 제목 또는 본문을 입력해 주세요.').classes(
                            'text-slate-500 py-6').bind_visibility_from(self.query, 'value',
                                                                     backward=lambda value: not (value or '').strip())
                        self.build_results()
                        self.output.classes(remove='px-2')
                        self.results.props('separator')
        self.activate()
        self.query.run_method('focus')
        ui.timer(0, self.lookup, once=True)

    def build_filters(self):
        with ui.row().classes('w-full items-center justify-between gap-1'):
            ui.label('상세 조건').classes('text-lg font-bold')
            ui.button('조건 초기화', icon='restart_alt', on_click=self.reset).props('flat dense')
        ui.separator()
        ui.label('검색 대상').classes('font-bold')
        with ui.element('div').classes('w-full grid grid-cols-2 gap-3'):
            self.choices = {key: ui.checkbox(SCOPES[key], value=True, on_change=self.lookup).props('dense')
                            for key in self.scopes}
        if not self.scopes:
            ui.label('설정 → 일반 → 검색 대상에서 검색할 자료를 선택해 주세요.')
        ui.separator()
        self.field = ui.select(SEARCH_FIELDS, label='검색 위치', value='all',
                               on_change=self.lookup).props('outlined dense').classes('w-full')
        self.mode = ui.select({'words': '모든 단어 포함', 'phrase': '입력한 문구 그대로'},
                              label='일치 방식', value='words', on_change=self.lookup).props(
            'outlined dense').classes('w-full')
        self.exclude = search_input('제외할 단어', with_icon=False, placeholder='공백으로 구분', on_change=self.lookup).props(
            f'outlined dense clearable autocomplete=off maxlength={MAX_QUERY}').classes('w-full')

    def selected_scopes(self):
        return [key for key, choice in self.choices.items() if choice.value]

    def filters(self):
        return dict(field=self.field.value, phrase=self.mode.value == 'phrase',
                    exclude=self.exclude.value or '')

    def reset(self):
        self.field.value = 'all'
        self.mode.value = 'words'
        self.exclude.value = ''
        for choice in self.choices.values():
            choice.value = True

    def lock(self):
        super().lock()
        self.exclude.value = ''


class GlobalSearch(SearchResults):
    def __init__(self, database, store, open_record, open_page):
        super().__init__(SearchRepository(database), open_record)
        self.store = store
        self.open_page = open_page
        self.dialog = None

    def install(self, header):
        with header:
            self.button = ui.button(icon='search', color=None, on_click=self.open).props(
                'flat no-caps aria-label="통합 검색" aria-keyshortcuts="Control+f"'
            ).classes('quick-search')
            with self.button:
                ui.label('통합 검색').classes('gt-xs ml-1')
                ui.label('Ctrl + F').classes('gt-sm ml-auto')
                ui.tooltip('통합 검색 (Ctrl+F)').classes('lt-md')
        self.button.on('vnodeMounted', js_handler='''({el: button}) => {
            button.searchKeys = new AbortController();
            document.addEventListener('keydown', event => {
                if (!event.ctrlKey || event.shiftKey || event.altKey || event.metaKey ||
                    (event.code !== 'KeyF' && event.key.toLowerCase() !== 'f')) return;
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
            # 닫기 전환이 끝날 때 NiceGUI가 보관한 이전 입력 대신 clear()의 값을 다시 보낸다.
            self.query.update()
            self.dialog.open()
            self.activate()
        self.query.run_method('focus')

    def build_dialog(self):
        self.dialog = ui.dialog().classes('global-search-dialog').props(
            'aria-label="통합 검색" position=top transition-show=fade transition-hide=fade transition-duration=150')
        with self.dialog, ui.card().classes('global-search-panel flex flex-col flex-nowrap shadow-xl') as panel:
            self.query = search_input(placeholder='이름, 제목 또는 본문 검색', on_change=self.lookup).props(
                f'autofocus borderless clearable autocomplete=off aria-label="검색어" maxlength={MAX_QUERY}'
            ).classes('w-full px-4 shrink-0')
            with self.query.add_slot('append'):
                ui.button('상세 검색', icon='tune', on_click=lambda: self.show_page(self.query.value or '')).props(
                    'flat dense aria-keyshortcuts=Enter').classes('text-sm').tooltip('통합 검색 페이지 열기 (Enter)')
            self.build_results()
        panel.on('vnodeMounted', js_handler='''({el: panel}) => {
            const header = document.querySelector('.q-header');
            const inner = panel.closest('.q-dialog__inner');
            const align = () => inner.style.top = header.getBoundingClientRect().bottom + 'px';
            align();
            panel.headerObserver = new ResizeObserver(align);
            panel.headerObserver.observe(header);
        }''')
        panel.on('vnodeBeforeUnmount', js_handler='({el: panel}) => panel.headerObserver?.disconnect()')
        panel.on('keydown', lambda event: self.show_page(event.args), js_handler='''event => {
            if (event.isComposing || event.ctrlKey || event.altKey || event.metaKey) return;
            const panel = event.currentTarget;
            const input = panel.querySelector('input');
            if (event.key === 'Enter' && document.activeElement === input) {
                event.preventDefault();
                if (!event.repeat) emit(input.value);
                return;
            }
            const rows = [...panel.querySelectorAll('[data-search-result]')];
            const index = rows.indexOf(document.activeElement);
            if (!rows.length || (index < 0 && document.activeElement !== input)) return;
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                const next = event.key === 'ArrowDown' ? Math.min(index + 1, rows.length - 1) : index - 1;
                (rows[next] || input).focus();
            }
        }''')
        self.dialog.on_value_change(lambda e: self.clear() if not e.value else None)

    async def show_page(self, query):
        if self.current(self.ticket):
            self.dialog.close()
            await self.open_page(query, self.scopes)

    def before_open(self):
        self.dialog.close()

    def clear(self):
        self.deactivate()
        self.query.value = ''

    def lock(self):
        self.button.disable()
        if self.dialog is not None:
            self.dialog.close()

    def build_settings(self):
        self.read_scopes()
        with settings_card('검색 대상', 'manage_search',
                           '통합 검색 결과에 포함할 자료를 선택하세요.', collapsible=True):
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

        with settings_card('검색 인덱스', 'storage',
                           '현재 저장된 자료를 다시 읽어 검색 인덱스를 만듭니다.', collapsible=True):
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
