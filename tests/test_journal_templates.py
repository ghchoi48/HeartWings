"""실제 예제 HWPX와 가상 일지로 검사하는 PDF 출력 회귀 테스트."""
import asyncio
from base64 import b64decode
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from nicegui import Client, ui
from nicegui.testing.user_interaction import UserInteraction
import pypdfium2 as pdfium
from reportlab.lib.units import mm

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.repositories.reports.journal_print_repo import JournalPrintRepository
from maeumnarae.repositories.reports.journal_templates_repo import JournalTemplates
from maeumnarae.services.data_management import database_maintenance
from maeumnarae.services import attachment_preview
from maeumnarae.services.reports.journal_fields import field_names, field_values, sample_snapshot
from maeumnarae.services.reports.journal_hwpx import parse_hwpx, TemplateError
from maeumnarae.services.reports.journal_pdf import build_pdf, masked_snapshot
from maeumnarae.services.reports.journal_print_models import KINDS, PrintRequest, PrintSnapshot
from maeumnarae.views.reports.journal_print_view import print_dialog, invalidate_prints
from maeumnarae.views.reports.journal_template_view import TemplateSettings, TemplateDialog, EXAMPLES

REQUEST = PrintRequest(all_records=True)


def example(kind='individual'):
    return (EXAMPLES / f'{kind}.hwpx').read_bytes()


def changed(old, new, *, part='Contents/section0.xml', extra=None):
    output = BytesIO()
    with ZipFile(BytesIO(example())) as src, ZipFile(output, 'w', ZIP_DEFLATED) as out:
        for filename in src.namelist():
            content = src.read(filename)
            if filename == part:
                assert old.encode() in content
                content = content.replace(old.encode(), new.encode(), 1)
            out.writestr(filename, content)
        for filename, content in (extra or {}).items():
            out.writestr(filename, content)
    return output.getvalue()


def pages(content):
    with pdfium.PdfDocument(content) as doc:
        return [page.get_textpage().get_text_bounded() for page in doc]


class TemplateTests(TestCase):
    def test_examples_short_long_and_headers(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                template = parse_hwpx(kind, example(kind))
                snapshot = sample_snapshot(kind)
                short = build_pdf(snapshot, REQUEST, {kind: template})
                self.assertEqual(len(pages(short)), 1)
                self.assertNotIn('{{', pages(short)[0])
                self.assertEqual(set(field_values(snapshot.records[0])), set(field_names(kind)) - {'본문'})
                long = replace(sample_snapshot(kind, True), school_level='Wee센터')
                pdf = build_pdf(long, REQUEST, {kind: template})
                text = pages(pdf)
                self.assertGreater(len(text), 1)
                self.assertEqual(re.findall(r'(\d+)\. 오늘', '\n'.join(text)), [str(i) for i in range(1, 81)])
                self.assertEqual(''.join(text).count('김마음 (인)'), 1)
                for data, org in [(short, 'Wee클래스'), (pdf, 'Wee센터')]:
                    with pdfium.PdfDocument(data) as doc:
                        for i, page in enumerate(doc):
                            reader = page.get_textpage()
                            index, _ = reader.search('예시중학교 ' + org).get_next()
                            x, y, _, _ = reader.get_charbox(index)
                            self.assertAlmostEqual(x/mm, 30, delta=.5)
                            self.assertLess((page.get_height()-y)/mm, 20)
                            self.assertTrue(reader.get_text_bounded().rstrip().endswith(str(i+1)))

    def test_per_kind_selection_and_cover(self):
        template = parse_hwpx('individual', changed('개인상담 일지', '새로운 기록지'))
        records = tuple(sample_snapshot(k).records[0] for k in KINDS)
        snapshot = PrintSnapshot('가상', records)
        default = pages(build_pdf(snapshot, REQUEST))
        mixed = pages(build_pdf(snapshot, REQUEST, {'individual': template}))
        self.assertEqual(len(mixed), 6)
        self.assertIn('새로운 기록지', mixed[0])
        self.assertEqual(mixed[1:], default[1:])
        annual = pages(build_pdf(snapshot, PrintRequest(school_year=2026), {'individual': template}))
        self.assertEqual(len(annual), 7)
        self.assertIn('전체 6건', annual[0])
        self.assertIn('새로운 기록지', annual[1])
        with self.assertRaises(TemplateError):
            build_pdf(snapshot, REQUEST, {'education': template})

    def test_generated_preview_is_independent_of_attachment_upload_limit(self):
        pdf = build_pdf(sample_snapshot('individual'), REQUEST)
        with patch.object(attachment_preview, 'MAX_ATTACHMENT_BYTES', len(pdf)-1):
            with self.assertRaises(attachment_preview.PreviewError):
                attachment_preview.pdf_page_sizes(pdf, Event())
            self.assertEqual(len(attachment_preview.pdf_page_sizes(pdf, Event(), generated=True)), 1)
            page, = attachment_preview.render_document('sample.pdf', pdf, generated=True)
            self.assertTrue(page.text)

    def test_split_markers_styles_and_literal_data(self):
        content = changed('{{학생명}}', '이름 {{학</hp:t></hp:run><hp:run charPrIDRef="8"><hp:t>생명}} · {{학생명}}')
        template = parse_hwpx('individual', content)
        self.assertIn('학년', template.omitted)
        self.assertNotIn('학생명', template.omitted)
        self.assertTrue(template.blocks[0].spans[0].font.bold)
        self.assertEqual(template.blocks[0].style.align, 'CENTER')
        self.assertEqual(template.blocks[1].cells[0].fill.background.upper(), '#E6EDEF')
        self.assertTrue(any(c.cols == 3 for c in template.blocks[1].cells))
        snapshot = sample_snapshot('individual')
        record = replace(snapshot.records[0], subject='<A&B>', follow_up='{{학생명}}')
        text, = pages(build_pdf(replace(snapshot, records=(record,)), REQUEST, {'individual': template}))
        self.assertEqual(text.count('<A&B>'), 2)
        self.assertIn('{{학생명}}', text)

    def test_masked_subject_participants_and_attendance(self):
        for kind in ('individual', 'special', 'test', 'group', 'consultation'):
            snapshot = sample_snapshot(kind)
            record, = masked_snapshot(snapshot).records
            self.assertNotIn(record.subject, ('이하늘', '김예시', '마음 성장반'))
            text, = pages(build_pdf(snapshot, replace(REQUEST, mask_names=True),
                                    {kind: parse_hwpx(kind, example(kind))}))
            for name in ('이하늘', '박가람', '김예시', '마음 성장반'):
                self.assertNotIn(name, text)
            if kind == 'group':
                self.assertIn('1, 2', text)

    def test_rich_body_and_very_long_single_paragraph(self):
        snapshot = sample_snapshot('individual')
        html = ('<p><b>강조</b></p><ul><li>목록</li></ul><table><tr><td>자료</td></tr></table>'
                '<p>' + '소통' * 4000 + '끝</p>')
        record = replace(snapshot.records[0], content=html)
        pdf = build_pdf(replace(snapshot, records=(record,)), REQUEST, {'individual': parse_hwpx('individual', example())})
        text = ''.join(pages(pdf))
        self.assertEqual(text.count('소'), 4000)
        self.assertEqual(text.count('통'), 4000)
        for key in ('강조', '목록', '자료', '끝', '후속조치'):
            self.assertIn(key, text)

    def test_body_spanning_multiple_rows_and_columns(self):
        name = 'Contents/section0.xml'
        with ZipFile(BytesIO(example())) as archive:
            original = archive.read(name).decode()
        section = ET.fromstring(original)
        table, body = section.findall('.//{*}tbl')
        # 본문을 첫 표의 2행 2열 병합 셀로 옮긴다.
        next(e for e in body.iterfind('.//{*}t') if e.text == '{{본문}}').text = '서명'
        rows = table.findall('{*}tr')
        for row in rows[:2]:
            for cell in row.findall('{*}tc')[:2]:
                if cell.find('{*}cellAddr').attrib == {'colAddr': '0', 'rowAddr': '0'}:
                    cell.find('{*}cellSpan').attrib.update(rowSpan='2', colSpan='2')
                    cell.find('{*}cellSz').set('width', '21260')
                    next(e for e in cell.iterfind('.//{*}t') if e.text).text = '{{본문}}'
                else:
                    row.remove(cell)
        data = changed(original, ET.tostring(section, encoding='unicode'))
        template = parse_hwpx('individual', data)
        text = pages(build_pdf(sample_snapshot('individual', True), REQUEST, {'individual': template}))
        self.assertEqual(re.findall(r'(\d+)\. 오늘', '\n'.join(text)), [str(i) for i in range(1, 81)])
        self.assertEqual(''.join(text).count('학년·반·번호'), 1)

    def test_reject_unsupported_and_malformed_input(self):
        for invalid in ('', '내용 {{본문}}', '{{본문}}{{본문}}', '{{본문}', '{{교사성명}}', '{{비밀메모}}'):
            with self.subTest(invalid=invalid), self.assertRaises(TemplateError):
                parse_hwpx('individual', changed('{{본문}}', invalid))
        for data in (b'broken', changed('{{학생명}}', '{{잘못된항목}}'),
                     changed('colCount="1"', 'colCount="2"'), changed('colSpan="1"', 'colSpan="2"'),
                     changed('<hp:t/>', '<hp:pic/>'), changed('<hs:sec ', '<!DOCTYPE foo><hs:sec '),
                     changed('Contents/header.xml', 'https://example.invalid/x', part='Contents/content.hpf'),
                     changed('', '', extra={'../test': b''}), changed('', '', extra={'Contents/section1.xml': b''}),
                     changed('', '', extra={'test': b'x' * (20*1024*1024)}),
                     changed('', '', extra={str(i): b'' for i in range(256)})):
            with self.assertRaises(TemplateError):
                parse_hwpx('individual', data)
        with self.assertRaisesRegex(TemplateError, '1번 표 1행 2열'):
            parse_hwpx('individual', changed('{{학생명}}', '{{학생이름}}'))


class TemplateWindowTests(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.db = Database('test', Path(folder) / 'synthetic.db')
        self.db.initialize()
        self.addCleanup(self.db.lock)
        self.repo = JournalTemplates(self.db)
        self.client = Client(ui.page('/test-journal-template'))
        self.addCleanup(self.client.delete)
        self.client.tab_id = 'test'

        async def immediate(func, *args, **kwargs):
            return func(*args, **kwargs)

        self.enterContext(patch('nicegui.run.io_bound', immediate))
        self.enterContext(patch.object(ui, 'run_javascript'))
        self.enterContext(patch.object(ui, 'timer'))

    def upload(self, content):
        return SimpleNamespace(file=SimpleNamespace(name='test.hwpx', read=AsyncMock(return_value=content)))

    async def test_review_before_replace_and_invalid_upload(self):
        with self.client:
            settings = TemplateSettings(self.db)
            dialog = TemplateDialog(settings, 'individual')
            await dialog.receive(self.upload(example()))
            self.assertFalse(dialog.save.enabled)
            self.assertEqual(self.repo.list(), {})
            await dialog.show()
            self.assertTrue(dialog.viewer.images)
            dialog.viewer.close()
            self.assertTrue(dialog.save.enabled)
            await dialog.commit()
            settings.items = self.repo.list()
            info = settings.items['individual']
            self.assertTrue(info.is_default)
            replacement = TemplateDialog(settings, 'individual')
            await replacement.receive(self.upload(b'not hwpx'))
            self.assertIn('HWPX', replacement.message.text)
            await replacement.receive(self.upload(changed('개인상담 일지', '수정')))
            replacement.close()
            self.assertEqual(self.repo.read('individual', info), example())
            self.repo.save('individual', info, 'new.hwpx', example(), False)
            with self.assertRaises(DatabaseError):
                self.repo.delete('individual', info)
            self.repo.delete('individual', self.repo.list()['individual'])
            self.assertEqual(self.repo.list(), {})

    def test_cancelled_save_and_default_change_preserve_original_file(self):
        self.repo.save('individual', None, 'one.hwpx', example(), True)
        info = self.repo.list()['individual']
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(DatabaseError):
            self.repo.save('individual', info, 'two.hwpx', changed('개인상담 일지', '수정'), True,
                           cancelled=cancelled)
        self.assertEqual(self.repo.list()['individual'], info)
        self.repo.set_default('individual', info, False)
        current = self.repo.list()['individual']
        self.assertFalse(current.is_default)
        self.assertEqual(self.repo.read('individual', current), example())

    async def click(self, text):
        button, = [e for e in self.client.elements.values() if isinstance(e, ui.button) and e.text == text]
        with patch('nicegui.core.loop', asyncio.get_running_loop()):
            UserInteraction(SimpleNamespace(client=self.client), {button}, text).click()
            await asyncio.sleep(0)

    async def test_preview_matches_download_and_override_is_temporary(self):
        self.repo.save('individual', None, 'test.hwpx', changed('개인상담 일지', '맞춤 기록지'), True)
        with (self.client, patch.object(JournalPrintRepository, 'snapshot', return_value=sample_snapshot('individual')),
              patch.object(ui.download, 'content') as download):
            await print_dialog(self.db, REQUEST, ui.button('PDF'))
            select, = [e for e in self.client.elements.values() if isinstance(e, ui.select)]
            self.assertEqual(select.value, 'custom')
            await self.click('미리보기')
            viewer, = [e.preview for e in self.client.elements.values() if hasattr(e, 'preview')]
            content = viewer.content
            self.assertIn('맞춤 기록지', pages(content)[0])
            toolbar, = [e for e in viewer.dialog.descendants() if e.tag == 'q-toolbar']
            toolbar_labels = {e.text for e in toolbar.descendants() if isinstance(e, ui.button)}
            self.assertTrue({'PDF 다운로드', '인쇄'} <= toolbar_labels)
            with patch.object(viewer.print_frame, 'run_method') as print_method:
                await self.click('인쇄')
                print_method.assert_called_once()
                method, encoded = print_method.call_args.args
                self.assertEqual(method, 'printPdf')
                self.assertEqual(b64decode(encoded), content)
                download.assert_not_called()
            await self.click('PDF 다운로드')
            download.assert_called_once_with(content, viewer.filename, media_type='application/pdf')
            self.assertFalse(viewer.closed)
            download.reset_mock()
            viewer.close()
            await self.click('PDF 생성 및 다운로드')
            download.assert_called_once()
            self.assertIs(download.call_args.args[0], content)
            select.value = 'basic'
            await self.click('PDF 생성 및 다운로드')
            self.assertIn('개인상담 일지', pages(download.call_args.args[0])[0])
            self.assertTrue(self.repo.list()['individual'].is_default)
            await self.click('닫기')

    async def test_closing_preview_during_print_check_cancels_print(self):
        with self.client, patch.object(JournalPrintRepository, 'snapshot', return_value=sample_snapshot('group')):
            await print_dialog(self.db, REQUEST, ui.button('PDF'))
            await self.click('미리보기')
            viewer, = [e.preview for e in self.client.elements.values() if hasattr(e, 'preview')]
            with (patch('maeumnarae.views.reports.journal_print_view.check_database', side_effect=lambda _: viewer.close()),
                  patch.object(viewer.print_frame, 'run_method') as print_method):
                await self.click('인쇄')
                print_method.assert_not_called()
            await self.click('닫기')

    async def test_lock_or_scope_change_discards_late_output(self):
        with (self.client, patch.object(JournalPrintRepository, 'snapshot', return_value=sample_snapshot('group')),
              patch.object(ui.download, 'content') as download):
            for cancel in (lambda: invalidate_prints(self.client), self.db.lock):
                await print_dialog(self.db, REQUEST, ui.button('PDF'))

                def build(*args, **kwargs):
                    cancel()
                    return b'late'

                with patch('maeumnarae.services.reports.journal_pdf.build_pdf', build):
                    await self.click('PDF 생성 및 다운로드')
                download.assert_not_called()
                await self.click('닫기')

    async def test_preview_is_invalidated_by_mask_or_template_change(self):
        self.repo.save('individual', None, 'test.hwpx', example(), True)
        with (self.client, patch.object(JournalPrintRepository, 'snapshot', return_value=sample_snapshot('individual')),
              patch.object(ui.download, 'content') as download):
            await print_dialog(self.db, REQUEST, ui.button('PDF'))
            await self.click('미리보기')
            viewer, = [e.preview for e in self.client.elements.values() if hasattr(e, 'preview')]
            self.assertIn('이하늘', pages(viewer.content)[0])
            mask, = [e for e in self.client.elements.values() if isinstance(e, ui.checkbox)]
            mask.value = True
            self.assertTrue(viewer.closed)
            await self.click('PDF 생성 및 다운로드')
            self.assertNotIn('이하늘', pages(download.call_args.args[0])[0])
            await self.click('미리보기')
            info = self.repo.list()['individual']
            self.repo.save('individual', info, 'two.hwpx', changed('개인상담 일지', '교체된 일지'), True)
            await self.click('PDF 다운로드')
            download.assert_called_once()
            await self.click('PDF 생성 및 다운로드')
            download.assert_called_once()
            await self.click('PDF 생성 및 다운로드')
            self.assertIn('교체된 일지', pages(download.call_args.args[0])[0])
            await self.click('닫기')

    def test_reset_scope(self):
        self.repo.save('individual', None, 'test.hwpx', example(), True)
        database_maintenance.reset_counseling_data(self.db)
        db = Database('test', self.db.path)
        self.addCleanup(db.lock)
        self.assertIn('individual', JournalTemplates(db).list())
        database_maintenance.soft_reset_database(db, '인계')
        db = Database('test', db.path)
        self.addCleanup(db.lock)
        self.assertEqual(JournalTemplates(db).list(), {})
