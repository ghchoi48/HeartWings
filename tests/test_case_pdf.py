"""STEP 12 · 임시 SQLCipher 저장본부터 실제 PDFium 페이지와 미리보기 무효화까지."""

import asyncio
from contextlib import closing, nullcontext
from datetime import date
from threading import Event
from unittest.mock import patch

import pypdfium2 as pdfium
from nicegui import Client, ui
from reportlab.lib.pagesizes import A4

from maeumnarae.core.case_models import (
    CaseEvidenceInput, CaseGoalInput, CaseReportInput, FollowupInput, GoalReviewInput,
)
from maeumnarae.core.database import NotFoundError
from maeumnarae.core.report_forms import FormData, ReportForm
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.reports.case_print_repo import CasePrintRepository, report_preview_snapshot
from maeumnarae.repositories.reports.journal_print_repo import JournalPrintRepository
from maeumnarae.services.case_management.closing import CLOSING
from maeumnarae.services.case_management.formulation import FORMULATION
from maeumnarae.services.case_management.intake import INTAKE
from maeumnarae.services.reports.case_pdf import build_case_pdf
from maeumnarae.services.reports.case_print_models import CasePrintRequest, SECTIONS
from maeumnarae.services.reports.journal_pdf import build_pdf
from maeumnarae.services.reports.journal_print_models import PrintRequest, KINDS
from maeumnarae.views.reports import case_print_view as view
from tests.test_case_management import DatabaseTest, seed
from tests.test_report_engine import filled


class CasePDFTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.other, self.case = CaseRepository(self.db).summaries(1)
        self.repo = CasePrintRepository(self.db, self.case)
        self.data = CaseDataRepository(self.db, self.case)
        self.reports = CaseReportRepository(self.db, self.case)

    def pages(self, **kwargs):
        content = build_case_pdf(self.repo.snapshot(CasePrintRequest(**kwargs)))
        with pdfium.PdfDocument(content) as pdf:
            self.assertEqual(pdf.get_metadata_value('Author'), '마음나래')
            pages = []
            for page in pdf:
                for actual, expected in zip(page.get_size(), A4):
                    self.assertAlmostEqual(actual, expected, places=2)
                with closing(page.get_textpage()) as text:
                    pages.append(text.get_text_bounded())
                self.assertIsNotNone(page.render(scale=.5).to_pil().getextrema())
            return pages

    def test_writer_preview_matches_default_print_for_same_content(self):
        from maeumnarae.repositories.students.student_repo import StudentRepository

        student = StudentRepository(self.db).get(self.case.student_id)
        self.reports.save(CaseReportInput.from_form(filled()))
        for mode in ('legacy_html', 'structured'):
            report = self.reports.get('intake', mode)
            preview = report_preview_snapshot(self.db, report, student.name, self.case.title)
            request = CasePrintRequest(target='intake', legacy=('intake',) if mode == 'legacy_html' else ())
            self.assertEqual(preview, self.repo.snapshot(request))

    def test_import_metadata_stays_out_of_pdf(self):
        from maeumnarae.services.case_management.report_import import new_document
        from maeumnarae.repositories.students.student_repo import StudentRepository

        data, notice = new_document(self.db, self.case, CLOSING, StudentRepository(self.db).get(1))
        self.assertFalse(notice)
        self.reports.save(CaseReportInput.from_form(data.updated({'initial_concern': '가져온 문장'})))
        text = ''.join(self.pages(target='closing'))
        self.assertIn('가져온 문장', text)
        self.assertNotIn('fingerprint', text)
        for trace in data.origins.values():
            self.assertNotIn(trace.target[:12], text)
            self.assertNotIn(trace.sources[0].fingerprint[:12], text)

    def test_diagram_opt_in_masking_and_saved_scope(self):
        data = FormData.new(FORMULATION).updated(dict(
            approach='cbt', result='가상학생가 결과표식', current='숨은표식',
            core_beliefs=[dict(content='가상학생가 가설표식', links=[])]))
        self.reports.save(CaseReportInput.from_form(data))
        self.reports.save_draft(CaseReportInput.from_form(data.updated(dict(result='임시표식'))),
                                'autosave', base_revision=1)
        plain = ''.join(self.pages(target='formulation'))
        self.assertNotIn('사례개념화 도식', plain)
        self.assertEqual(plain.count('결과표식'), 1)
        for opts in [dict(target='formulation', mask_name=True),
                     dict(sections=('formulation',), mask_personal=True)]:
            text = ''.join(self.pages(**opts, include_diagram=True))
            self.assertIn('사례개념화 도식', text)
            self.assertIn('인과관계를 뜻하지 않습니다', text)
            for marker in ['가상학생가', '숨은표식', '임시표식']:
                self.assertNotIn(marker, text)
            for marker in ['결과표식', '가설표식']:
                self.assertEqual(text.count(marker), 2)
        for opts in [dict(sections=('student',)), dict(target='formulation', legacy=('formulation',))]:
            self.assertNotIn('사례개념화 도식', ''.join(self.pages(**opts, include_diagram=True)))

    def test_diagram_long_node_continues_without_truncation(self):
        data = FormData.new(FORMULATION).updated(dict(
            approach='five_p', protective='한' * 5200 + '끝표식', perpetuating='짧은표식'))
        self.reports.save(CaseReportInput.from_form(data))
        pages = self.pages(target='formulation', include_diagram=True)
        self.assertGreater(len(pages), 4)
        self.assertIn('짧은표식', pages[0])
        text = ''.join(pages)
        self.assertIn('보호 요인 · 계속', text)
        self.assertEqual(''.join(text.splitlines()).count('끝표식'), 2)
        self.assertEqual(text.count('한'), 10400)

    def test_diagram_option_resets_when_source_changes(self):
        async def run():
            client = Client(ui.page('/case_pdf_diagram'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'):
                    screen = view.CasePrintDialog(self.db, self.case, lambda: True)
                    option = screen.options['include_diagram']
                    self.assertFalse(option.visible)
                    screen.formats['formulation'].value = 'structured'
                    self.assertTrue(option.visible)
                    self.assertFalse(option.value)
                    option.value = True
                    self.assertTrue(screen.request().include_diagram)
                    screen.sections['formulation'].value = False
                    self.assertFalse(option.visible)
                    self.assertFalse(screen.request().include_diagram)
                    screen.target.value = 'formulation'
                    self.assertTrue(option.visible)
                    option.value = True
                    screen.formats['formulation'].value = 'legacy_html'
                    self.assertFalse(screen.request().include_diagram)
                    self.assertFalse(option.visible)
            finally:
                client.delete()
        asyncio.run(run())

    def test_legacy_targets_and_nested_list(self):
        with self.db.session(write=True) as con:
            con.execute("""UPDATE counseling_cases SET intake_html='<ol><li>상위<ul><li>하위</li></ul></li>
                <li>다음</li></ol><script>제외</script>' WHERE id=1""")
        for target, marker in [('intake', '하위'), ('formulation', '개념원문'), ('closing', '종결원문')]:
            with self.subTest(target):
                text, = self.pages(target=target, legacy=(target,))
                self.assertIn(marker, text)
                self.assertNotIn('제외', text)
                self.assertNotIn('회기별', text)
                if target == 'intake':
                    self.assertIn('1. 상위', text)
                    self.assertIn('2. 다음', text)

    def test_saved_form_visibility_history_and_drafts(self):
        raw = filled().definition.model_dump()
        next(f for s in raw['sections'] for f in s['fields'] if f['id'] == 'title')['printable'] = False
        form = ReportForm.model_validate(raw)
        data = FormData(definition=form, values=filled().values).updated({'method': 'b', 'title': '이력표식'})
        self.reports.save(CaseReportInput.from_form(data))
        self.reports.save(CaseReportInput.from_form(data.updated({'title': '현재표식', 'amount': None})), revision=1)
        self.reports.save_draft(CaseReportInput.from_form(data.updated({'title': '임시표식'})),
                                'autosave', base_revision=2)
        text = ''.join(self.pages(target='intake', skip_empty=False))
        for word in ['이력표식', '임시표식', '현재표식', '조건부표식', '접수원문', '작성안내표식', '숨은코드']:
            self.assertNotIn(word, text)
        for word in ['연습 <서식>', '표내용', '0 (0~5)', '아니요', '미입력', '연동표식']:
            self.assertIn(word, text)
        self.assertNotIn('미입력', ''.join(self.pages(target='intake')))
        self.assertNotIn('연동표식', ''.join(self.pages(target='intake', mask_name=True)))

    def test_scope_read_whitelist_and_no_mix_with_student_pdf(self):
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET content_markdown=CASE id WHEN 1 THEN '일지본문' ELSE '다른사례' END")
            con.execute("UPDATE psychological_tests SET title='연결검사' WHERE id=1")
        self.assertFalse(self.repo.snapshot(CasePrintRequest(sections=('tests',))).documents)
        self.data.link(CaseEvidenceInput(test_id=1))
        self.data.link(CaseEvidenceInput(test_id=1, kind='intake', format='legacy_html'))
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            text = ''.join(self.pages(sections=('tests', 'journals')))
            con.set_trace_callback(None)
        self.assertIn('일지본문', text)
        self.assertEqual(text.count('연결검사'), 1)
        for marker in ('다른사례', '비밀표식', '접수원문', '가상학생가', 'a.txt', 'a.wav'):
            self.assertNotIn(marker, text)
        for column in ('private_note', 'contact', 'transcript', 'attachment', 'case_report', 'case_goal'):
            self.assertNotIn(column, ' '.join(queries).lower())
        request = PrintRequest(student_id=1)
        self.assertEqual(len(KINDS), 6)
        with pdfium.PdfDocument(build_pdf(JournalPrintRepository(self.db).snapshot(request), request)) as pdf:
            self.assertNotIn('접수원문', ''.join(p.get_textpage().get_text_bounded() for p in pdf))
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET status='scheduled' WHERE id=1")
        self.assertFalse(self.repo.snapshot(CasePrintRequest(sections=('journals',))).documents)

    def test_masking_headers_saved_fields_and_options(self):
        with self.db.session(write=True) as con:
            con.execute("UPDATE school_settings SET school_name='가상중학교'")
            con.execute("UPDATE counseling_cases SET title='가상학생가 동명' WHERE id=1")
        data = FormData.new(INTAKE, linked={'student_snapshot': '이전이름 · 학적표식'}).updated(
            {'counselor': '저장상담자', 'presenting_problem': '가상학생가의 고민'})
        self.reports.save(CaseReportInput.from_form(data))
        opts = dict(school=True, counselor=True, sections=('student', 'intake'))
        full = ''.join(self.pages(**opts))
        self.assertNotIn('결재', full)
        for word in ('가상중학교', '다음작성자', '저장상담자', '학적표식', '가상학생가', '출력일', '1 쪽'):
            self.assertIn(word, full)
        masked = ''.join(self.pages(**opts, mask_personal=True, page_numbers=False, print_date=False))
        for word in ('가상중학교', '다음작성자', '저장상담자', '학적표식', '가상학생가', '동명', '출력일', '1 쪽', '학년도'):
            self.assertNotIn(word, masked)
        self.assertIn('고민', masked)
        name_only = ''.join(self.pages(mask_name=True))
        self.assertIn('학년도', name_only)
        for word in ('가상학생가', '저장상담자', '가상중학교', '다음작성자', '이전이름', '결재'):
            self.assertNotIn(word, name_only)

    def test_score_points_legacy_storage_and_pdf_graph(self):
        from maeumnarae.services.case_management.report_scores import parse_scores, serialize_scores

        original = '첫 평가 = 0\r\n중간 평가 = 미평가\r\n마지막 평가 = 7'
        lines = parse_scores(original)
        points = serialize_scores((line, line.label, '5' if i == 2 else line.score) for i, line in enumerate(lines))
        legacy = '예전에 작성한 설명\n기존 회기 = 3'
        self.reports.save(CaseReportInput.from_form(FormData.new(CLOSING).updated(
            {'outcomes': [{'points': points}, {'points': legacy}]})))
        stored = self.reports.get('closing', 'structured').data.values['outcomes']
        self.assertEqual(stored[0]['points'], original[:-1] + '5')
        self.assertEqual(stored[1]['points'], legacy)
        text = ''.join(self.pages(target='closing'))
        for label in ('평가 시점', '평가값', '첫 평가', '0', '중간 평가', '미평가', '마지막 평가', '5',
                      '예전에 작성한 설명', '기존 회기'):
            self.assertIn(label, text)

    def test_goals_criteria_graph_and_saved_closing_are_independent(self):
        goal = self.data.save_goal(CaseGoalInput(goal='감정 표현', evaluation='ten'))
        for score in (0, None, 7):
            self.data.save_review(GoalReviewInput(goal_id=goal.id, evaluator='client', score=score,
                                                 reviewed_on=date(2026, 2, 2), notes='서술기록'))
        self.data.save_goal(CaseGoalInput(goal='수정한목표'), goal.id, revision=1)
        self.reports.save(CaseReportInput.from_form(FormData.new(CLOSING).updated(
            {'outcomes': [{'points': '저장시점 = 4'}], 'emotion_after': '편안함'})))
        goals = ''.join(self.pages(target='goals'))
        for word in ('감정 표현', '수정한목표', '서술기록'):
            self.assertIn(word, goals)
        chart, closing = self.pages(sections=('charts', 'closing'), page_breaks=True)
        for word in ('미평가', '감정 표현', '평가값', '0', '7'):
            self.assertIn(word, chart)
        self.assertNotIn('서술기록', chart)
        self.assertNotIn('저장시점', chart)
        self.assertIn('저장시점', closing)
        self.assertIn('편안함', closing)
        self.assertNotIn('감정 표현', closing)

    def test_all_sections_breaks_empty_and_followups(self):
        self.data.save_followup(FollowupInput(plan='점검계획'))
        pages = self.pages(skip_empty=False, page_breaks=True)
        self.assertEqual(len(pages), len(SECTIONS))
        for title, page in zip(SECTIONS.values(), pages):
            self.assertIn(title, page)
        self.assertIn('점검계획', pages[-1])
        self.assertIn('미작성', pages[1])
        with self.assertRaises(ValueError):
            self.pages(target='closing')
        for opts in (dict(target='unknown'), dict(sections=()), dict(legacy=('bad',)), dict(sections=('notes',))):
            with self.assertRaises(ValueError):
                self.repo.snapshot(CasePrintRequest(**opts))

    def test_long_table_multi_page_and_wide_template(self):
        content = '<table><tr><th>반복제목</th><th>항목</th></tr><tr><td>왼쪽</td><td>' + '긴 문장입니다. '*560
        content += '마지막</td></tr></table><table><tr>' + '<th>열</th>'*12 + '</tr><tr>'
        content += '<td>넓은표</td>'*12 + '</tr></table>'
        with self.db.session(write=True) as con:
            con.execute('UPDATE counseling_cases SET report_html=? WHERE id=1', (content,))
        pages = self.pages(target='formulation', legacy=('formulation',))
        self.assertGreater(len(pages), 3)
        self.assertIn('반복제목', pages[1])
        text = ''.join(pages)
        self.assertEqual(text.count('긴'), 560)
        self.assertEqual(text.count('넓은표'), 12)
        self.assertIn('마지막', text)

    def test_scope_replacement_and_cancel(self):
        for change in ({'student_id': 2}, {'created_at': self.other.created_at}):
            with self.assertRaises(NotFoundError):
                CasePrintRepository(self.db, self.case.model_copy(update=change)).snapshot(CasePrintRequest())
        job = Event()
        snapshot = self.repo.snapshot(CasePrintRequest())
        job.set()
        with self.assertRaises(ValueError):
            build_case_pdf(snapshot, cancelled=job)
        with self.assertRaises(ValueError):
            self.repo.snapshot(CasePrintRequest(), cancelled=job)

    def test_stale_preview_rejected_after_generation(self):
        async def run():
            client = Client(ui.page('/case_pdf_stale'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'), \
                        patch.object(view, 'live', side_effect=lambda element, epoch: not element.is_deleted), patch.object(view, 'DocumentPreview') as preview:
                    for event in ('write', 'option', 'cancel', 'lock'):
                        dialog = view.CasePrintDialog(self.db, self.case, lambda: not self.db.is_locked)
                        dialog.dialog.open()

                        async def immediate(fn, *args, **kwargs):
                            result = fn(*args, **kwargs)
                            if fn is build_case_pdf:
                                if event == 'write':
                                    self.data.save_followup(FollowupInput(plan='늦은 변경'))
                                elif event == 'option':
                                    dialog.options['mask_name'].value = True
                                elif event == 'cancel':
                                    dialog.dialog.delete()
                                else:
                                    self.db.lock()
                            return result
                        with patch('nicegui.run.io_bound', immediate):
                            await dialog.create()
                        preview.assert_not_called()
                        if not dialog.dialog.is_deleted:
                            dialog.dialog.delete()
            finally:
                client.delete()
        asyncio.run(run())

    def test_split_html_name_and_template_column_mask(self):
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling_cases SET intake_html='<b>가상</b>학<i>생가</i>의 기록' WHERE id=1")
        text, = self.pages(target='intake', legacy=('intake',), mask_name=True)
        self.assertNotIn('가상', text)
        self.assertIn('[가림]의 기록', text)
        form = ReportForm(template_id='custom', template_version=1, kind='closing', name='학교 기록',
            sections=[dict(id='section', title='정보', fields=[dict(id='table', type='table', label='결과',
                columns=[dict(id='a', label='학생 이름'), dict(id='b', label='관찰 내용')])])])
        self.reports.save(CaseReportInput.from_form(FormData.new(form).updated({
            'table': [{'a': '이전이름', 'b': '관찰표식'}]})))
        text, = self.pages(target='closing', mask_personal=True)
        self.assertIn('관찰표식', text)
        self.assertNotIn('이전이름', text)

    def test_long_body_heading_and_multiple_graph_pages(self):
        self.reports.save(CaseReportInput.from_form(FormData.new(CLOSING).updated({
            'outcomes': [{'points': '\n'.join(f'측정{i} = {i-20}' for i in range(90))}],
            'opinion': '긴 문장입니다. ' * 1200 + '마지막문장'})))
        pages = self.pages(target='closing')
        self.assertGreater(len(pages), 5)
        self.assertEqual(''.join(pages).count('측정'), 90)
        for page in pages:
            if '측정' in page:
                self.assertIn('평가값', page)
            if '종합 소견' in page:
                self.assertIn('긴 문장', page)
        self.assertEqual(''.join(pages).count('긴'), 1200)
        self.assertIn('마지막문장', pages[-1])

    def test_export_reuses_preview_and_rechecks_before_release(self):
        async def immediate(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        async def run():
            client = Client(ui.page('/case_pdf_export'))
            try:
                with (client.content, patch('nicegui.core.loop', asyncio.get_running_loop()),
                      patch('nicegui.ui.timer'), patch.object(view, 'live', return_value=True),
                      patch('nicegui.run.io_bound', immediate), patch('nicegui.ui.download.content') as download):
                    screen = view.CasePrintDialog(self.db, self.case, lambda: True)
                    await screen.load()
                    screen.dialog.open()
                    await screen.create()
                    source = screen.viewer
                    self.assertTrue(source.content.startswith(b'%PDF'))
                    self.assertNotIn('가상학생', source.filename)
                    with patch.object(source.print_frame, 'print_pdf') as printer:
                        await screen.export('print', source)
                        printer.assert_called_once_with(source.content)
                        await screen.export('download', source)
                        download.assert_called_once_with(source.content, source.filename, media_type='application/pdf')
                        self.data.save_followup(FollowupInput(plan='다른 창에서 수정'))
                        await screen.export('print', source)
                        self.assertEqual(printer.call_count, 1)
                        self.assertFalse(source.content)
                        self.assertFalse(source.cache)
                    screen.dialog.delete()
            finally:
                client.delete()
        asyncio.run(run())
