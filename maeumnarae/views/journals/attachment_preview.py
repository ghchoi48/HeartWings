"""첨부파일 및 일지 PDF를 위한 클라이언트별 메모리 전용 열람창."""
import asyncio
from base64 import b64encode
from collections import OrderedDict
from html import escape
from pathlib import Path
from sys import getsizeof
from threading import Event
from weakref import WeakKeyDictionary

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.services.attachment_preview import pdf_page_sizes, render_document

_previews = WeakKeyDictionary()
MAX_CACHE_PAGES = 8
MAX_CACHE_BYTES = 16 * 1024 * 1024


def _text_svg(glyphs):
    if not glyphs:
        return ''
    spans = []
    for glyph in glyphs:
        length = f'textLength="{glyph.width * 1000}" lengthAdjust="spacingAndGlyphs"' if glyph.width else ''
        spans.append(f'<tspan x="{glyph.x * 1000}" y="{(glyph.y + glyph.height) * 1000}" '
                     f'font-size="{glyph.height * 1000}" {length}>{escape(glyph.text)}</tspan>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000" '
            'preserveAspectRatio="none" xml:space="preserve"><text>' + ''.join(spans) + '</text></svg>')


def _ranges(numbers):
    """연속된 누락 페이지만 한 번의 PDFium 호출로 묶는다."""
    if not numbers:
        return
    start = last = numbers[0]
    for number in numbers[1:]:
        if number != last + 1:
            yield start, last
            start = number
        last = number
    yield start, last


def close_previews(client):
    for preview in tuple(_previews.get(client, ())):
        preview.close()


class PreviewDialog(ui.dialog):
    def _handle_delete(self):
        self.preview.close(delete_dialog=False)
        super()._handle_delete()


class PdfPrintFrame(ui.element, component=RESOURCE_ROOT / 'reports' / 'pdf_print.js'):
    def print_pdf(self, content):
        self.run_method('printPdf', b64encode(content).decode('ascii'))


class DocumentPreview:
    def __init__(self, filename, valid, *, download=None, on_export=None):
        self.valid, self.download = valid, download
        self.client = ui.context.client
        self.content = b''
        self.cancelled = Event()
        self.frames = {}
        self.images = {}
        self.text_layers = {}
        self.display_zoom = None
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.hand_mode = True
        self.is_pdf = Path(filename).suffix.lower() == '.pdf'
        self.filename = filename
        self.export_buttons = ()
        self.page, self.pages, self.zoom = 1, 1, 100
        self.fit, self.busy, self.closed = True, True, False
        if self.client not in _previews:
            _previews[self.client] = set()
            self.client.on_disconnect(close_previews)
            self.client.on_delete(close_previews)
        _previews[self.client].add(self)
        with PreviewDialog().props('persistent') as self.dialog:
            self.dialog.preview = self
            with ui.card().classes('w-full max-w-none gap-0').style('width:94vw; height:92dvh') as self.viewer_card:
                with ui.row().classes('w-full items-center flex-nowrap mb-3'):
                    self.title = ui.label(self.filename).classes('grow min-w-0 break-all font-bold')
                    ui.button('닫기', on_click=self.close).props('flat')
                with ui.element('q-toolbar').props('role="toolbar" aria-label="문서 열람 도구"').classes(
                        'w-full gap-2 rounded-t border border-slate-200 overflow-x-auto shrink-0'):
                    with ui.row().props('role="group" aria-label="페이지 이동"').classes(
                            'items-center flex-nowrap gap-1 shrink-0') as self.page_tools:
                        self.previous = ui.button(icon='chevron_left', on_click=lambda: self.change_page(self.page - 1)).props('flat round dense aria-label="이전 페이지"').tooltip('이전 페이지')
                        self.number = ui.number(value=1, min=1, max=1, step=1, precision=0).props(
                            'dense outlined hide-bottom-space hide-arrows aria-label="페이지" input-class="text-center"').classes('w-16')
                        self.number.on('keydown.enter', lambda: self.change_page(self.number.value))
                        self.number.tooltip('페이지 번호 입력 후 Enter로 이동')
                        self.total = ui.label('/ 1').classes('text-sm tabular-nums whitespace-nowrap px-1')
                        self.next = ui.button(icon='chevron_right', on_click=lambda: self.change_page(self.page + 1)).props('flat round dense aria-label="다음 페이지"').tooltip('다음 페이지')
                    self.toolbar_separator = ui.separator().props('vertical inset').classes('mx-1')
                    with ui.row().props('role="group" aria-label="확대 및 축소"').classes(
                            'items-center flex-nowrap gap-1 shrink-0'):
                        self.ratio = ui.input(value='화면 맞춤').props(
                            'dense outlined hide-bottom-space aria-label="배율" input-class="text-center tabular-nums"').classes('w-36')
                        self.ratio.on('keydown.enter', self.apply_zoom_input)
                        self.ratio.tooltip('25~300% 입력 후 Enter로 적용 · Ctrl + 마우스 휠로 확대·축소')
                        with self.ratio.add_slot('append'):
                            self.zoom_menu_button = ui.button(icon='arrow_drop_down').props(
                                'flat round dense aria-label="배율 옵션" aria-haspopup="menu"').classes('field-action field-dropdown')
                            with self.zoom_menu_button:
                                with ui.menu().props('anchor="bottom right" self="top right"').classes('min-w-36') as self.zoom_menu:
                                    for zoom in (50, 100, 150, 200):
                                        ui.menu_item(f'{zoom}%', on_click=lambda zoom=zoom: self.change_zoom(zoom)).props('dense')
                                    ui.separator()
                                    ui.menu_item('확대', on_click=lambda: self.change_zoom(self.zoom + 25)).props('dense')
                                    ui.menu_item('축소', on_click=lambda: self.change_zoom(self.zoom - 25)).props('dense')
                                    ui.separator()
                                    ui.menu_item('화면 맞춤', on_click=self.fit_screen).props('dense')
                        self.minus = ui.button(icon='remove', on_click=lambda: self.change_zoom(self.zoom - 25)).props('flat round dense aria-label="축소"').tooltip('축소')
                        self.plus = ui.button(icon='add', on_click=lambda: self.change_zoom(self.zoom + 25)).props('flat round dense aria-label="확대"').tooltip('확대')
                    ui.separator().props('vertical inset').classes('mx-1')
                    with ui.row().classes('items-center flex-nowrap gap-1 shrink-0').props('role="group" aria-label="문서 조작 모드"'):
                        self.hand_button = ui.button(icon='pan_tool', on_click=lambda: self.set_mode(True)).props(
                            'flat round dense aria-label="손 도구" aria-pressed="true"').classes('bg-blue-100').tooltip('손 도구: 잡아 끌어 스크롤')
                        self.cursor_button = ui.button(icon='ads_click', on_click=lambda: self.set_mode(False)).props(
                            'flat round dense aria-label="텍스트 선택 도구" aria-pressed="false"').tooltip('커서 도구: PDF 텍스트 선택')
                    ui.space()
                    self.spinner = ui.spinner(size='sm').classes('shrink-0').props('aria-label="미리보기 로딩 중"')
                    if on_export is not None:
                        with ui.row().props('role="group" aria-label="PDF 출력"').classes(
                                'items-center flex-nowrap gap-1 shrink-0'):
                            self.export_buttons = (
                                ui.button('PDF 다운로드', icon='download', on_click=lambda: on_export('download', self))
                                .props('flat dense no-wrap'),
                                ui.button('인쇄', icon='print', on_click=lambda: on_export('print', self))
                                .props('flat dense no-wrap'),
                            )
                        self.print_frame = PdfPrintFrame().on('unavailable', lambda: ui.notify(
                            '인쇄 창을 열 수 없습니다. PDF를 다운로드해 인쇄해 주세요.', type='warning'))
                with ui.element('div').classes(
                        'w-full flex-1 min-h-0 overflow-auto bg-slate-100 rounded-b border border-t-0 border-slate-200').style(
                            'position:relative; container-type:size; cursor:grab; overscroll-behavior:contain; overflow-anchor:none').props(
                                'aria-label="문서 스크롤 영역" tabindex="0" data-mode="hand"') as self.viewport:
                    self.message = ui.label().classes('absolute text-red-700 px-3 empty:hidden').props('role=alert')
                    self.page_stack = ui.element('div').style(
                        'display:flex; flex-direction:column; gap:24px; padding:24px; '
                        'width:max-content; min-width:100%; min-height:100%; justify-content:safe center; '
                        'box-sizing:border-box; pointer-events:none')
        ui.add_css(f'''
            #c{self.page_stack.id} [data-document-page] {{
                width:min(var(--page-width), calc(100cqw - 48px), calc((100cqh - 48px) * var(--page-ratio)));
            }}
            #c{self.page_stack.id}[data-zoomed] [data-document-page] {{
                width:calc(var(--page-width) * var(--zoom));
            }}
            #c{self.viewport.id} .preview-text-layer {{ position:absolute; inset:0; pointer-events:none; user-select:none; }}
            #c{self.viewport.id}[data-mode="select"] .preview-text-layer {{ pointer-events:auto; user-select:text; cursor:text; }}
            #c{self.viewport.id} .preview-text-layer svg {{ display:block; width:100%; height:100%; }}
            #c{self.viewport.id} .preview-text-layer text {{ fill:transparent; white-space:pre; }}
            #c{self.viewport.id}[data-mode="select"] .preview-text-layer text {{ user-select:text; }}
            #c{self.viewport.id} .preview-text-layer text::selection {{ background:rgb(59 130 246 / 35%); }}
        ''')
        self.viewer_card.on('wheel', self.wheel_zoom, throttle=0.15, js_handler='''event => {
            if (!event.ctrlKey) return;
            event.preventDefault();
            event.stopPropagation();
            if (event.deltaY !== 0) emit(event.deltaY < 0 ? 1 : -1);
        }''')
        self.viewport.on('dragstart', js_handler='event => event.preventDefault()')
        self.viewport.on('pointerdown', js_handler='''event => {
            if (event.button !== 0 || event.pointerType === 'touch') return;
            const el = event.currentTarget;
            if (el.dataset.mode !== 'hand') return;
            const rect = el.getBoundingClientRect();
            if (event.clientX - rect.left >= el.clientWidth ||
                event.clientY - rect.top >= el.clientHeight) return;
            el.previewPan = {x: event.clientX, y: event.clientY,
                             left: el.scrollLeft, top: el.scrollTop};
            el.setPointerCapture(event.pointerId);
            el.style.cursor = 'grabbing';
            event.preventDefault();
        }''')
        self.viewport.on('pointermove', js_handler='''event => {
            const el = event.currentTarget, pan = el.previewPan;
            if (!pan) return;
            el.scrollLeft = pan.left + pan.x - event.clientX;
            el.scrollTop = pan.top + pan.y - event.clientY;
        }''')
        for event in ('pointerup', 'pointercancel', 'lostpointercapture'):
            self.viewport.on(event, js_handler='''event => {
                const el = event.currentTarget;
                delete el.previewPan;
                el.style.cursor = el.dataset.mode === 'hand' ? 'grab' : 'default';
                if (el.hasPointerCapture(event.pointerId)) el.releasePointerCapture(event.pointerId);
            }''')
        self.viewport.on('scroll', self.scrolled, throttle=0.1, js_handler='''event => {
            const el = event.currentTarget;
            const pages = el.querySelector('[data-document-page]')?.parentElement.children;
            if (!pages?.length) return;
            const top = el.scrollTop + 24;
            let low = 0, high = pages.length - 1;
            while (low < high) {
                const mid = Math.floor((low + high) / 2);
                if (pages[mid].offsetTop + pages[mid].offsetHeight <= top) low = mid + 1;
                else high = mid;
            }
            const bottom = el.scrollTop + el.clientHeight;
            const current = el.scrollTop > 0 && bottom >= el.scrollHeight - 2 ? pages.length - 1 : low;
            let last = low;
            while (last + 1 < pages.length && pages[last + 1].offsetTop < bottom) last++;
            emit([current + 1, low + 1, last + 1]);
        }''')
        for control in (self.page_tools, self.toolbar_separator):
            control.set_visibility(self.is_pdf)
        self.cursor_button.set_enabled(self.is_pdf)
        self.lock_watch = ui.timer(0.5, self.alive)
        self.controls()
        self.dialog.open()

    def alive(self):
        if not self.closed and (self.cancelled.is_set() or not self.valid()):
            self.close()
        return not self.closed

    def controls(self):
        for control in (self.previous, self.number, self.next, self.ratio, self.zoom_menu_button, self.minus, self.plus, self.hand_button):
            control.set_enabled(not self.busy and bool(self.content))
        self.previous.set_enabled(not self.busy and self.page > 1)
        self.next.set_enabled(not self.busy and self.page < self.pages)
        self.minus.set_enabled(not self.busy and bool(self.content) and self.zoom > 25)
        self.plus.set_enabled(not self.busy and bool(self.content) and self.zoom < 300)
        self.spinner.set_visibility(self.busy)
        self.cursor_button.set_enabled(self.is_pdf and not self.busy and bool(self.images))
        for button in self.export_buttons:
            button.set_enabled(not self.busy and bool(self.images))

    def set_mode(self, hand):
        if self.busy or not self.alive() or (not hand and not self.is_pdf):
            return
        self.hand_mode = hand
        self.viewport.props(f'data-mode="{"hand" if hand else "select"}"')
        self.viewport.style(f'cursor:{"grab" if hand else "default"}')
        for button, selected in ((self.hand_button, hand), (self.cursor_button, not hand)):
            button.props(f'aria-pressed="{str(selected).lower()}"')
            button.classes(add='bg-blue-100' if selected else '', remove='' if selected else 'bg-blue-100')
        if hand:
            ui.run_javascript('window.getSelection()?.removeAllRanges()')

    async def load(self, content=None):
        if not self.alive():
            return
        self.cancelled.set()
        self.cancelled = cancelled = Event()
        self.render_lock = asyncio.Lock()
        self.busy = True
        self.content = b''
        self.clear_pages()
        self.page, self.pages, self.zoom, self.fit = 1, 1, 100, True
        self.message.set_text('')
        self.controls()
        try:
            download = await self.download(cancelled) if self.download else (self.filename, content)
            if cancelled is not self.cancelled or not self.alive():
                return
            if download is None:
                self.close()
                return
            self.filename, self.content = download
            self.title.set_text(self.filename)
            self.is_pdf = Path(self.filename).suffix.lower() == '.pdf'
            for control in (self.page_tools, self.toolbar_separator):
                control.set_visibility(self.is_pdf)
            if self.is_pdf:
                sizes = await run.io_bound(pdf_page_sizes, self.content, cancelled, generated=self.download is None)
            else:
                results = await run.io_bound(render_document, self.filename, self.content)
                sizes = [(p.width, p.height) for p in results] if results else []
            if cancelled is not self.cancelled or not self.alive():
                return
            if not sizes:
                self.close()
                return
            self.pages = len(sizes)
            self.total.set_text(f'/ {self.pages}')
            self.number.max = self.pages
            self.number.value = self.page
            with self.page_stack:
                for index, (width, height) in enumerate(sizes, 1):
                    self.frames[index] = ui.element('div').props(f'data-document-page="{index}"').style(
                        f'position:relative; flex:none; margin:0 auto; --page-width:{width}px; '
                        f'--page-ratio:{width / height}; aspect-ratio:{width}/{height}; '
                        'box-shadow:0 3px 12px rgb(15 23 42 / 18%), 0 1px 3px rgb(15 23 42 / 12%)')
            if self.is_pdf:
                await self.render()
            else:
                self.show_page(1, results[0].source, '')
            if cancelled is self.cancelled and self.alive():
                self.apply_layout(reset=True)
        except (DatabaseError, ValueError, OSError) as error:
            if cancelled is self.cancelled and self.alive():
                self.message.set_text(str(error))
        finally:
            if cancelled is self.cancelled and self.alive():
                self.busy = False
                if not self.is_pdf:
                    self.set_mode(True)
                self.controls()

    def remember(self, key, source, svg):
        # 문서 하나의 모든 배율이 같은 예산을 공유한다. 선택용 SVG도 포함한다.
        size = getsizeof(source) + getsizeof(svg)
        if size > MAX_CACHE_BYTES:
            return
        while len(self.cache) >= MAX_CACHE_PAGES or self.cache_bytes + size > MAX_CACHE_BYTES:
            _, (_, _, removed) = self.cache.popitem(last=False)
            self.cache_bytes -= removed
        self.cache[key] = (source, svg, size)
        self.cache_bytes += size

    async def render(self, *, visible=None):
        page, zoom, cancelled = self.page, self.zoom, self.cancelled

        def current():
            return (cancelled is self.cancelled and self.alive()
                    and page == self.page and zoom == self.zoom)

        # 연속 스크롤 중 대기하던 요청은 최신 위치에서만 실행한다.
        async with self.render_lock:
            if not current():
                return
            first, last = visible or (page, page)
            window = range(max(1, min(first, page - 1)), min(self.pages, max(last, page + 1)) + 1)
            ready, missing = {}, []
            for number in window:
                key = (zoom, number)
                if key in self.cache:
                    self.cache.move_to_end(key)
                    source, svg, _ = self.cache[key]
                    ready[number] = (source, svg)
                elif self.display_zoom != zoom or number not in self.images:
                    missing.append(number)
            self.spinner.set_visibility(bool(missing))
            try:
                for start, end in _ranges(missing):
                    results = await run.io_bound(render_document, self.filename, self.content, zoom, cancelled,
                                                 start_page=start, end_page=end, generated=self.download is None)
                    if not current():
                        return
                    if not results:
                        self.close()
                        return
                    for number, result in enumerate(results, start):
                        source, svg = result.source, _text_svg(result.text)
                        self.remember((zoom, number), source, svg)
                        ready[number] = (source, svg)
                for number in self.images.keys() - set(window):
                    self.images.pop(number).props(remove='src')
                    self.text_layers.pop(number, None)
                    self.frames[number].clear()
                for number, data in ready.items():
                    if number not in self.images or zoom != self.display_zoom:
                        self.show_page(number, *data)
                self.display_zoom = zoom
                self.message.set_text('' if self.text_layers else '현재 구간에는 선택 가능한 텍스트가 없습니다.')
            except (ValueError, OSError) as error:
                if current():
                    self.message.set_text(str(error))
            finally:
                if cancelled is self.cancelled and self.alive():
                    self.spinner.set_visibility(False)

    def show_page(self, number, source, svg):
        if number in self.images:
            # 배율 변경 시 선택 영역과 휠 이벤트 대상은 그대로 유지한다.
            image = self.images[number]
            image._props['src'] = source
            image.update()
        else:
            with self.frames[number]:
                image = ui.element('img').props(
                    f'alt="문서 미리보기 {number}페이지" draggable="false" data-page="{number}"').style(
                    'display:block; width:100%; height:100%; user-select:none')
                image._props['src'] = source
                self.images[number] = image
        if svg and number not in self.text_layers:
            with self.frames[number]:
                self.text_layers[number] = ui.html(svg, sanitize=False).classes('preview-text-layer')

    async def change_page(self, value):
        if self.busy or not self.alive():
            return
        if not isinstance(value, (int, float)) or not 1 <= value <= self.pages or int(value) != value:
            self.number.value = self.page
            return
        self.page = int(value)
        self.number.value = self.page
        self.controls()
        ui.run_javascript(f'''requestAnimationFrame(() => {{
            const viewport = document.getElementById('c{self.viewport.id}');
            const page = viewport?.querySelector('[data-document-page="{self.page}"]');
            if (page) viewport.scrollTop = page.offsetTop - 24;
        }});''')
        if self.is_pdf:
            await self.render()

    def clear_pages(self):
        self.cache.clear()
        self.cache_bytes = 0
        self.display_zoom = None
        for image in self.images.values():
            image.props(remove='src')
        self.images.clear()
        self.text_layers.clear()
        self.frames.clear()
        self.page_stack.clear()

    def apply_layout(self, *, reset=False):
        self.ratio.set_value('화면 맞춤' if self.fit else f'{self.zoom}%')
        # 같은 프레임에서 배율 변경 전후의 페이지 내 상대 위치를 맞춘다.
        ui.run_javascript(f'''requestAnimationFrame(() => {{
            const viewport = document.getElementById('c{self.viewport.id}');
            const page = viewport?.querySelector('[data-document-page="{self.page}"]');
            if (!page) return;
            const stack = page.parentElement;
            const x = (viewport.scrollLeft + viewport.clientWidth / 2 - page.offsetLeft) / page.offsetWidth;
            const y = (viewport.scrollTop + 24 - page.offsetTop) / page.offsetHeight;
            stack.toggleAttribute('data-zoomed', {str(not self.fit).lower()});
            stack.style.setProperty('--zoom', '{self.zoom / 100}');
            viewport.scrollTop = {0 if reset else 'page.offsetTop + y * page.offsetHeight - 24'};
            viewport.scrollLeft = page.offsetLeft + {0.5 if reset else 'x'} * page.offsetWidth - viewport.clientWidth / 2;
            viewport.dispatchEvent(new Event('scroll'));
        }});''')

    async def scrolled(self, event):
        if self.busy or not self.alive() or not self.is_pdf:
            return
        if type(event.args) is int:
            page = first = last = event.args
        elif (isinstance(event.args, list) and len(event.args) == 3
              and all(type(n) is int for n in event.args)):
            page, first, last = event.args
        else:
            return
        if not 1 <= first <= page <= last <= self.pages:
            return
        cancelled, zoom = self.cancelled, self.zoom
        if self.page != page:
            self.page = page
            self.number.value = self.page
            self.controls()
            await self.render()
        # 축소하면 인접 페이지 너머까지 보인다. 우선 구간을 표시한 뒤 빈 곳만 채운다.
        if cancelled is not self.cancelled or self.page != page or self.zoom != zoom or not self.alive():
            return
        if first < page - 1 or last > page + 1:
            first = max(first, page - MAX_CACHE_PAGES + 2)
            last = min(last, max(1, min(first, page - 1)) + MAX_CACHE_PAGES - 1)
            if first not in self.images or last not in self.images:
                await self.render(visible=(first, last))

    async def apply_zoom_input(self):
        if self.busy or not self.alive():
            return
        text = (self.ratio.value or '').strip()
        if text == '화면 맞춤':
            await self.fit_screen()
            return
        try:
            value = int(text.removesuffix('%').strip())
            if not 25 <= value <= 300:
                raise ValueError
        except ValueError:
            self.ratio.set_value('화면 맞춤' if self.fit else f'{self.zoom}%')
            ui.notify('배율은 25~300 사이의 정수로 입력해 주세요.', type='warning')
            return
        await self.change_zoom(value)

    async def wheel_zoom(self, event):
        if event.args in (-1, 1):
            await self.change_zoom(self.zoom + event.args * 25)

    async def change_zoom(self, value):
        if self.busy or not self.alive():
            return
        zoom = max(25, min(300, value))
        if not self.fit and zoom == self.zoom:
            return
        self.zoom, self.fit = zoom, False
        self.apply_layout()
        if self.is_pdf:
            await self.render()

    async def fit_screen(self):
        if self.busy or not self.alive():
            return
        self.zoom, self.fit = 100, True
        self.apply_layout()
        if self.is_pdf:
            await self.render()

    def close(self, *, delete_dialog=True):
        if self.closed:
            return
        self.closed = True
        self.cancelled.set()
        self.content = b''
        self.lock_watch.cancel()
        _previews.get(self.client, set()).discard(self)
        self.clear_pages()
        if delete_dialog and not self.dialog.is_deleted:
            self.dialog.close()
            self.dialog.delete()


class AttachmentPreview(DocumentPreview):
    def __init__(self, repository, entry, lock):
        self.repository, self.entry, self.lock = repository, entry, lock
        super().__init__(entry.filename, lambda: not repository.database.is_locked, download=self._download)

    async def _download(self, cancelled):
        async with self.lock:
            if cancelled is not self.cancelled or not self.alive():
                return None
            return await run.io_bound(self.repository.download, self.entry.id)
