import asyncio
import base64
from io import BytesIO
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from nicegui import Client, ui
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from maeumnarae.services import attachment_preview as preview
from maeumnarae.views.journals import attachment_preview as viewer


def bitmap_size(page):
    data = base64.b64decode(page.source.split(',', 1)[1])
    with Image.open(BytesIO(data)) as image:
        return image.size


class AttachmentPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        output = BytesIO()
        pdf = Canvas(output, invariant=True)
        for number in range(1, 7):
            pdf.setPageSize((100 + 10 * number, 200))
            pdf.drawString(20, 150, f'Page{number}')
            pdf.showPage()
        pdf.save()
        cls.pdf = output.getvalue()

    def test_ranges_render_only_selected_bitmaps(self):
        full = preview.render_document('sample.pdf', self.pdf, 100, Event())
        self.assertEqual(len(full), 6)
        render = preview.pdfium.PdfPage.render
        for bounds, expected in [
            (dict(end_page=2), [1, 2]),
            (dict(start_page=3, end_page=4), [3, 4]),
            (dict(start_page=5), [5, 6]),
            (dict(start_page=6, end_page=6), [6]),
        ]:
            drawn = []

            def track_render(page, **kwargs):
                drawn.append(page.get_width())
                return render(page, **kwargs)

            with self.subTest(**bounds), patch.object(preview.pdfium.PdfPage, 'render', track_render):
                pages = preview.render_document('sample.pdf', self.pdf, **bounds)
                self.assertEqual(drawn, [100 + 10 * n for n in expected])
                self.assertEqual(pages, [full[n - 1] for n in expected])
                for page, n in zip(pages, expected):
                    self.assertEqual(page.pages, 6)
                    self.assertEqual((page.width, page.height), (150 + 15 * n, 300))
                    self.assertEqual(''.join(g.text for g in page.text), f'Page{n}')

    def test_invalid_ranges_do_not_render(self):
        with patch.object(preview.pdfium.PdfPage, 'render') as render:
            for first, last in [(0, 2), (3, 2), (1, 7), (7, None), (True, 2),
                                (1, True), (1.0, 3), (1, '3'), (None, 2)]:
                with self.subTest(first=first, last=last), self.assertRaises(preview.PreviewError):
                    preview.render_document('sample.pdf', self.pdf, start_page=first, end_page=last)
            render.assert_not_called()

    def test_zoom_preserves_layout_and_text_coordinates(self):
        normal, enlarged = [
            preview.render_document('sample.pdf', self.pdf, zoom, start_page=3, end_page=3)[0]
            for zoom in (100, 200)
        ]
        self.assertEqual(bitmap_size(normal), (195, 300))
        self.assertEqual(bitmap_size(enlarged), (390, 600))
        self.assertEqual((enlarged.width, enlarged.height), (195, 300))
        self.assertAlmostEqual(normal.text[0].x, 20 / 130, delta=0.02)
        self.assertAlmostEqual(normal.text[0].y, 0.21, delta=0.02)
        for before, after in zip(normal.text, enlarged.text, strict=True):
            self.assertEqual(before.text, after.text)
            for attr in ('x', 'y', 'width', 'height'):
                self.assertAlmostEqual(getattr(before, attr), getattr(after, attr), delta=0.01)

    def test_pixel_limits_use_full_page_count_even_for_single_page(self):
        for document_limit, page_limit in [(60_000, 80_000), (600_000, 20_000)]:
            with self.subTest(limit=document_limit), patch.multiple(
                preview, MAX_DOCUMENT_PIXELS=document_limit, MAX_OUTPUT_PIXELS=page_limit
            ):
                page, = preview.render_document('sample.pdf', self.pdf, 300, start_page=4, end_page=4)
                width, height = bitmap_size(page)
                self.assertLessEqual(width * height, page_limit)
                self.assertLessEqual(width * height * page.pages, document_limit)

    def test_cancel_before_render(self):
        cancelled = Event()
        cancelled.set()
        with patch.object(preview.pdfium.PdfPage, 'render') as render:
            self.assertEqual(preview.render_document('sample.pdf', self.pdf, 100, cancelled, start_page=3), [])
            render.assert_not_called()

    def test_cancel_on_last_selected_page_discards_results_and_closes_resources(self):
        cancelled = Event()
        resources = []
        text_layer = preview._text_layer

        def cancel_during_text(page, bitmap, event):
            self.assertTrue(preview._pdf_lock.locked())
            resources.extend((page.pdf, page, bitmap))
            if page.get_width() == 140:
                event.set()
            return text_layer(page, bitmap, event)

        with patch.object(preview, '_text_layer', cancel_during_text):
            pages = preview.render_document('sample.pdf', self.pdf, 100, cancelled, start_page=3, end_page=4)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(pages, [])
        self.assertFalse(preview._pdf_lock.locked())
        for resource in resources:
            self.assertIsNone(resource.raw)

    def test_image_preview_is_unchanged(self):
        output = BytesIO()
        with Image.new('RGB', (40, 25), 'blue') as image:
            image.save(output, format='PNG')
        data = output.getvalue()
        pages = preview.render_document('sample.png', data, 150, Event())
        self.assertEqual(pages, [preview.render_preview('sample.png', data, zoom=150)])
        self.assertEqual(bitmap_size(pages[0]), (40, 25))


class PreviewWindowTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        output = BytesIO()
        pdf = Canvas(output, invariant=True)
        for number in range(1, 61):
            pdf.setPageSize((200 + number, 320))
            pdf.drawString(20, 270, f'Page{number}')
            pdf.showPage()
        pdf.save()
        cls.pdf = output.getvalue()

    def setUp(self):
        self.client = Client(ui.page('/test-attachment-preview'))
        self.addCleanup(self.client.delete)
        self.javascript = self.enterContext(patch.object(ui, 'run_javascript'))
        self.repo = SimpleNamespace(database=SimpleNamespace(is_locked=False),
                                    download=lambda _: ('sample.pdf', self.pdf))
        with self.client:
            self.view = viewer.AttachmentPreview(
                self.repo, SimpleNamespace(filename='sample.pdf', id=1), asyncio.Lock())
        self.addCleanup(self.view.close)
        self.drawn = []
        render = preview.pdfium.PdfPage.render

        def track(page, **kwargs):
            self.drawn.append(int(page.get_width()) - 200)
            return render(page, **kwargs)

        self.enterContext(patch.object(preview.pdfium.PdfPage, 'render', track))

    async def test_initial_zoom_scroll_and_cache_bounds(self):
        view = self.view
        await view.load()
        self.assertEqual(self.drawn, [1, 2])
        self.assertEqual(view.pages, 60)
        self.assertEqual(view.frames[60].style['--page-width'], '390.0px')
        self.assertEqual(set(view.images), {1, 2})
        self.drawn.clear()
        await view.change_zoom(125)
        self.assertEqual(self.drawn, [1, 2])
        self.drawn.clear()
        await view.fit_screen()
        self.assertEqual(self.drawn, [])
        self.javascript.reset_mock()
        peak_count = peak_bytes = 0
        for number in range(2, 61):
            await view.scrolled(SimpleNamespace(args=number))
            self.assertEqual(set(view.images), set(range(number - 1, min(number + 1, 60) + 1)))
            peak_count = max(peak_count, len(view.cache))
            peak_bytes = max(peak_bytes, view.cache_bytes)
        self.assertEqual(self.drawn, list(range(3, 61)))
        self.assertEqual(peak_count, viewer.MAX_CACHE_PAGES)
        self.assertGreater(peak_bytes, 0)
        self.assertLessEqual(peak_bytes, viewer.MAX_CACHE_BYTES)
        self.javascript.assert_not_called()
        self.drawn.clear()
        await view.change_page(59)
        self.assertEqual(self.drawn, [])
        self.assertEqual(view.number.value, 59)

    async def test_zoom_reuses_text_layer_and_cached_scale(self):
        view = self.view
        await view.load()
        await view.change_page(25)
        view.set_mode(False)
        image = view.images[25]
        layer = view.text_layers[25]
        source = image.props['src']
        self.drawn.clear()
        await view.wheel_zoom(SimpleNamespace(args=1))
        self.assertEqual(self.drawn, [24, 25, 26])
        self.assertIs(view.images[25], image)
        self.assertNotEqual(image.props['src'], source)
        self.assertIs(view.text_layers[25], layer)
        self.assertFalse(view.hand_mode)
        self.drawn.clear()
        await view.wheel_zoom(SimpleNamespace(args=-1))
        self.assertEqual(self.drawn, [])
        self.assertEqual(image.props['src'], source)
        self.assertEqual(view.page, 25)

    async def test_zoomed_out_scroll_fills_visible_pages_after_adjacent_pages(self):
        view = self.view
        await view.load()
        await view.change_zoom(25)
        self.drawn.clear()
        await view.scrolled(SimpleNamespace(args=[10, 10, 13]))
        self.assertEqual(self.drawn, [9, 10, 11, 12, 13])
        self.drawn.clear()
        await view.scrolled(SimpleNamespace(args=[11, 11, 14]))
        self.assertEqual(self.drawn, [14])
        self.assertEqual(set(view.images), {10, 11, 12, 13, 14})
        await view.scrolled(SimpleNamespace(args=[60, 57, 60]))
        self.assertEqual(set(view.images), {57, 58, 59, 60})

    async def test_byte_budget_and_oversized_pages(self):
        view = self.view
        with patch.object(viewer, 'MAX_CACHE_BYTES', 5000):
            await view.load()
            for n in range(2, 10):
                await view.change_page(n)
                self.assertLessEqual(view.cache_bytes, 5000)
                self.assertEqual(view.cache_bytes, sum(size for _, _, size in view.cache.values()))
            self.assertLess(len(view.cache), viewer.MAX_CACHE_PAGES)
        with patch.object(viewer, 'MAX_CACHE_BYTES', 1):
            await view.load()
            self.drawn.clear()
            await view.change_page(2)
            self.assertEqual(self.drawn, [3])
            self.assertFalse(view.cache)
            self.assertEqual(set(view.images), {1, 2, 3})

    async def delayed_render(self, action):
        view = self.view
        await view.load()
        self.assertTrue(view.cache)
        started, release = asyncio.Event(), asyncio.Event()
        io_bound = viewer.run.io_bound

        async def delay(callback, *args, **kwargs):
            result = await io_bound(callback, *args, **kwargs)
            if callback is viewer.render_document and kwargs.get('start_page') == 19:
                started.set()
                await release.wait()
            return result

        with patch.object(viewer.run, 'io_bound', delay):
            task = asyncio.create_task(view.change_page(20))
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                await action()
            finally:
                release.set()
                await task

    def assert_discarded(self):
        self.assertTrue(self.view.closed)
        self.assertTrue(self.view.cancelled.is_set())
        self.assertFalse(self.view.content)
        self.assertFalse(self.view.cache)
        self.assertEqual(self.view.cache_bytes, 0)
        self.assertFalse(self.view.images)
        self.assertFalse(self.view.text_layers)
        self.assertFalse(self.view.frames)

    async def test_cancel_discards_late_result(self):
        async def cancel():
            self.view.cancelled.set()

        await self.delayed_render(cancel)
        self.assert_discarded()

    async def test_close_discards_late_result(self):
        async def close():
            viewer.close_previews(self.client)

        await self.delayed_render(close)
        self.assert_discarded()

    async def test_database_lock_discards_late_result(self):
        async def lock():
            self.repo.database.is_locked = True

        await self.delayed_render(lock)
        self.assert_discarded()

    async def test_newest_scroll_replaces_pending_page(self):
        async def move():
            nonlocal task
            task = asyncio.create_task(self.view.scrolled(SimpleNamespace(args=[41, 41, 42])))
            await asyncio.sleep(0)

        task = None
        await self.delayed_render(move)
        await task
        self.assertEqual(self.view.page, 41)
        self.assertEqual(set(self.view.images), {40, 41, 42})
        self.assertNotIn((100, 20), self.view.cache)

    async def test_same_filename_pdf_replacement_discards_cache_and_late_result(self):
        output = BytesIO()
        pdf = Canvas(output, pagesize=(240, 300), invariant=True)
        pdf.drawString(10, 200, 'Replacement')
        pdf.showPage()
        pdf.save()

        async def replace():
            self.repo.download = lambda _: ('sample.pdf', output.getvalue())
            await self.view.load()

        await self.delayed_render(replace)
        self.assertEqual(self.view.pages, 1)
        self.assertEqual(set(self.view.cache), {(100, 1)})
        self.assertEqual(set(self.view.images), {1})
        self.assertEqual(self.view.frames[1].style['--page-width'], '360.0px')

    async def test_replace_with_image_while_rendering(self):
        output = BytesIO()
        with Image.new('RGB', (24, 48)) as image:
            image.save(output, format='PNG')

        async def replace():
            self.repo.download = lambda _: ('other.png', output.getvalue())
            await self.view.load()

        await self.delayed_render(replace)
        self.assertFalse(self.view.is_pdf)
        self.assertFalse(self.view.cache)
        self.assertEqual((self.view.page, self.view.pages), (1, 1))
        self.assertEqual(set(self.view.images), {1})
        self.assertEqual(bitmap_size(SimpleNamespace(source=self.view.images[1].props['src'])), (24, 48))
