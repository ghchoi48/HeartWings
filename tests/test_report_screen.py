"""STEP 4. 임시 DB와 합성 자료로 화면, 저장 경계와 사례별 읽기를 검증한다."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from nicegui import Client, ui

from maeumnarae.core.case_models import CaseEvidenceInput, CaseGoalInput, CaseReportInput, FollowupInput
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_reference_repo import CaseReferenceRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.views.journals.case_management.references import reference_text
from maeumnarae.views.journals.case_management.report_dialog import ReportDialog, open_document
from maeumnarae.views.journals.counseling_view import CounselingView
from tests.test_case_management import DatabaseTest, seed
from tests.test_report_engine import example, filled


async def immediate(callback, *args, **kwargs):
    return callback(*args, **kwargs)


class ScreenTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.cases = CaseRepository(self.db)
        self.student = StudentRepository(self.db).get(1)
        self.other, self.case = self.cases.summaries(1)
        self.reports = CaseReportRepository(self.db, self.case)
        self.data = CaseDataRepository(self.db, self.case)
        self.refs = CaseReferenceRepository(self.db, self.case)

    def exercise(self, check):
        async def run():
            client = Client(ui.page('/' + self._testMethodName))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), \
                        patch('nicegui.ui.timer'), patch('nicegui.run.io_bound', immediate), patch('nicegui.ui.notify'):
                    async with asyncio.timeout(8):
                        await check()
            finally:
                client.delete()
        asyncio.run(run())

    def screen(self, kind='intake', new=False):
        case = None if new else self.case
        return ReportDialog(self.cases, self.student, case, open_document(self.db, case, kind), lambda: True)

    def test_reference_scope_and_private_columns(self):
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET content_markdown='**본문**',follow_up='후속' WHERE id=1")
            con.execute("UPDATE counseling SET content_markdown='다른 사례',follow_up='타 사례' WHERE id<>1")
        self.data.save_goal(CaseGoalInput(goal='내 목표'))
        self.data.save_followup(FollowupInput(plan='추수 계획'))
        CaseDataRepository(self.db, self.other).save_goal(CaseGoalInput(goal='다른 목표'))
        self.reports.save(CaseReportInput.from_form(filled().updated({'method': 'b'})))
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            journal, = self.refs.page('journal')
            self.assertNotIn('content_markdown', ' '.join(queries))
            self.assertEqual(reference_text(self.refs, journal), '본문')
            self.assertEqual([reference_text(self.refs, i) for i in self.refs.page('goal')], ['내 목표'])
            self.assertCountEqual([reference_text(self.refs, i) for i in self.refs.page('followup')], ['후속', '추수 계획'])
            self.assertEqual(reference_text(self.refs, self.refs.page('formulation')[0]), '개념원문 & 그대로')
            legacy, form = self.refs.page('intake')
            self.assertEqual(reference_text(self.refs, legacy), '접수원문')
            self.assertNotIn('조건부표식', reference_text(self.refs, form))
            con.set_trace_callback(None)
        self.assertNotIn('private_note_html', ' '.join(queries))
        self.assertNotIn('SELECT * FROM counseling ', ' '.join(queries))

    def test_only_linked_tests_and_recheck(self):
        self.assertFalse(self.refs.page('test'))
        other = CaseDataRepository(self.db, self.other)
        other.link(CaseEvidenceInput(test_id=1))
        self.assertFalse(self.refs.page('test'))
        link = self.data.link(CaseEvidenceInput(test_id=1))
        self.data.link(CaseEvidenceInput(kind='intake', format='legacy_html', test_id=1))
        item, = self.refs.page('test')
        self.assertEqual(item.key, 1)
        self.data.unlink(link.id)
        self.refs.read(item)
        with self.db.session(write=True) as con:
            con.execute('DELETE FROM psychological_tests WHERE id=1')
        with self.assertRaises(NotFoundError):
            self.refs.read(item)
        self.assertFalse(self.refs.page('test'))

    def test_lazy_read_insert_and_stale_result(self):
        self.data.save_goal(CaseGoalInput(goal='<b>문구</b>'))
        async def check():
            with patch.object(CaseReferenceRepository, 'page', autospec=True) as loader:
                screen = self.screen()
                screen.toggle_preview()
                screen.toggle_preview()
                loader.assert_not_called()
            panel = screen.references
            with patch.object(panel.repo, 'read', wraps=panel.repo.read) as read:
                await panel.page('goal')
                read.assert_not_called()
            item, = panel.repo.page('goal')
            await panel.detail('goal', 0, item)
            self.assertFalse(screen.unsaved())
            excerpt = next(e for e in panel.region if isinstance(e, ui.textarea))
            message = ui.label()
            await panel.insert(panel.request, item, excerpt.value, excerpt, message)
            self.assertIn('&lt;b&gt;문구&lt;/b&gt;', screen.body.content.value)
            self.assertNotIn('문구', self.reports.get('intake', 'legacy_html').html)
            screen.switch('structured')
            self.assertEqual(panel.target.value, 'body')
            await panel.insert(panel.request, item, excerpt.value, excerpt, message)
            self.assertEqual(screen.body.content.controls['body'].value, '<b>문구</b>')
            self.data.delete_goal(item.key, 1)
            await panel.insert(panel.request, item, excerpt.value, excerpt, message)
            self.assertIsNone(panel.add)
            self.assertEqual(screen.body.content.controls['body'].value, '<b>문구</b>')

            async def late(*args, **kwargs):
                panel.home()
                return '지난 응답'
            with patch('nicegui.run.io_bound', late):
                await panel.detail('goal', 0, item)
            self.assertIsNone(panel.target)
        self.exercise(check)

    def test_modes_required_fields_save_repeat_and_close(self):
        self.reports.save(CaseReportInput.from_form(FormData.new(example())))
        async def check():
            screen = self.screen()
            screen.body.content.value = '자유 수정'
            screen.switch('structured')
            fields = screen.body.content.controls
            fields['score'].value = 0
            fields['title'].value = '수정'
            self.assertFalse(screen.outline.buttons['detail'][0].visible)
            fields['tags'].value = ['b']
            self.assertTrue(screen.outline.buttons['detail'][0].visible)
            await screen.save(complete=True)
            self.assertIn('세부기록', screen.error.text)
            await screen.save()
            self.assertEqual(screen.unsaved(), ['자유서식'])
            self.assertEqual(self.reports.get('intake', 'structured').status, 'in_progress')
            fields['flag'].value = False
            self.assertEqual(screen.outline.buttons['flag'][0].icon, 'check_circle')
            fields['method'].value = 'b'
            await screen.save(complete=True)
            self.assertFalse(screen.error.text)
            self.assertEqual(self.reports.get('intake', 'structured').status, 'completed')
            fields['title'].value = ''
            await screen.save()
            self.assertEqual(self.reports.get('intake', 'structured').status, 'in_progress')
            self.assertEqual(self.reports.get('intake', 'legacy_html').html, self.case_html)
            screen.toggle_preview()
            self.assertFalse(screen.save_button.enabled)
            with patch('maeumnarae.views.journals.case_management.report_dialog.confirm_discard', return_value=False):
                await screen.close()
            self.assertFalse(screen.dialog.submitted.is_set())
            screen.switch('legacy_html')
            self.assertEqual(screen.body.content.value, '자유 수정')
            await screen.save()
            self.assertFalse(screen.unsaved())
            self.assertEqual(self.reports.get('intake', 'legacy_html').html, '자유 수정')
            await screen.close()
            self.assertTrue(screen.dialog.submitted.is_set())
        self.case_html = self.reports.get('intake', 'legacy_html').html
        self.exercise(check)

    def test_failure_duplicate_save_and_late_input(self):
        async def check():
            screen = self.screen('closing')
            screen.title.value = '사례명 변경'
            screen.body.content.value = '내용'
            with patch.object(self.cases, 'save_document', side_effect=DatabaseError('저장 실패')):
                await screen.save()
            self.assertIn('유지', screen.error.text)
            self.assertEqual(screen.body.content.value, '내용')
            self.assertEqual(screen.title.value, '사례명 변경')

            async def delayed(callback, *args, **kwargs):
                await screen.save()
                await screen.close()
                screen.switch('structured')
                screen.body.content.value = '추가 입력'
                return callback(*args, **kwargs)
            with patch('nicegui.run.io_bound', delayed), patch.object(
                    self.cases, 'save_document', wraps=self.cases.save_document) as write:
                await screen.save()
                write.assert_called_once()
            self.assertEqual(self.reports.get('closing', 'legacy_html').html, '내용')
            self.assertEqual(screen.unsaved(), ['자유서식'])
            self.assertFalse(screen.dialog.submitted.is_set())
            await screen.save()
            await screen.save()
            self.assertEqual(self.reports.get('closing', 'legacy_html').revision, 3)
            self.assertIsNone(self.data.state())
        self.exercise(check)

    def test_new_case_first_structured_then_legacy_and_title_only(self):
        async def check():
            screen = self.screen(new=True)
            await screen.save()
            self.assertIn('사례명', screen.error.text)
            screen.title.value = '신규'
            screen.body.content.value = '저장 전'
            screen.switch('structured')
            screen.body.content.controls['body'].value = '한 줄'
            await screen.save()
            repo = CaseReportRepository(self.db, screen.case)
            self.assertEqual(repo.get('intake', 'legacy_html').html, '')
            self.assertEqual(repo.get('intake', 'structured').data.values, {'body': '한 줄'})
            screen.switch('legacy_html')
            await screen.save()
            self.assertEqual(repo.get('intake', 'legacy_html').html, '저장 전')
            self.assertEqual(len(self.cases.summaries(1)), 3)
            self.assertEqual(self.cases.summaries(1)[0].status, 'intake')
            existing = self.screen()
            existing.title.value = '새 이름'
            await existing.save()
            self.assertEqual(self.reports.get('intake', 'legacy_html').html, '  <b>접수원문</b> ')
            self.assertFalse(self.reports.history('intake', 'legacy_html'))
        self.exercise(check)

    def test_stale_structured_rolls_back_title(self):
        self.reports.save(CaseReportInput.from_form(filled()))
        async def check():
            screen = self.screen()
            screen.switch('structured')
            screen.title.value = '다른 제목'
            screen.body.content.controls['title'].value = '내 입력'
            self.reports.save(CaseReportInput.from_form(filled().updated({'title': '먼저 저장'})), revision=1)
            await screen.save()
            self.assertIn('유지', screen.error.text)
            self.assertEqual(screen.body.content.controls['title'].value, '내 입력')
            self.assertEqual(self.cases.summaries(1)[-1].title, self.case.title)
            self.assertEqual(self.reports.get('intake', 'structured').data.values['title'], '먼저 저장')
        self.exercise(check)

    def test_document_scope_session_and_atomic_registration(self):
        report = self.reports.get('intake', 'legacy_html')
        with self.assertRaises(NotFoundError):
            self.cases.save_document(self.student, '다른 사례', report, expected=self.other, revision=1,
                                     generation=self.db.session_generation)
        with self.assertRaises(ConflictError):
            self.cases.save_document(self.student, '이전 세션', report, expected=self.case, revision=1,
                                     generation=self.db.session_generation + 1)
        before = self.cases.summaries(1)
        with self.assertRaises(ConflictError):
            self.cases.save_document(self.student, '등록 취소', CaseReportInput.from_form(filled()),
                                     expected=None, revision=1, generation=self.db.session_generation)
        self.assertEqual(before, self.cases.summaries(1))

    def test_pagination_readonly_and_invalid_exit(self):
        from tests.test_case_management import report
        for i in range(10):
            self.data.save_goal(CaseGoalInput(goal=f'목표 {i}', position=i))
        first = self.refs.page('goal', limit=8)
        second = self.refs.page('goal', limit=8, offset=8)
        self.assertEqual([i.title for i in first + second], [f'목표 {i}' for i in range(10)])
        self.reports.save(report())
        self.reports.save(CaseReportInput.from_form(filled()))

        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            self.assertFalse(screen.save_button.enabled)
            self.assertFalse(screen.targets())
            screen.switch('legacy_html')
            self.assertTrue(screen.save_button.enabled)
            screen = self.screen()
            screen.switch('structured')
            screen.body.content.controls['score'].value = 99
            screen.toggle_preview()
            self.assertEqual(screen.editor.mode, 'structured')
            with patch('maeumnarae.views.journals.case_management.report_dialog.confirm_discard',
                       return_value=False) as confirm:
                await screen.close()
                confirm.assert_awaited_once()
            self.assertEqual(screen.body.content.controls['score'].value, 99)
        self.exercise(check)

    def test_open_once_preserve_journal_lock_and_late_open(self):
        async def check():
            view = CounselingView(StudentRepository(self.db), CounselingRepository(self.db))
            view.build()
            view.selected = self.student
            view.selected_case = self.case
            view.refresh_summaries = AsyncMock()
            view.editor_fields = {'body': SimpleNamespace(value='미저장 일지')}
            view.editor_attachments = SimpleNamespace(pending=True)
            client = ui.context.client

            async def open_report():
                with client.content:
                    await view.open_case_editor(self.case)

            task = asyncio.create_task(open_report())
            await asyncio.sleep(0)
            screen = view.report_dialog
            await view.open_case_editor(self.case)
            self.assertIs(view.report_dialog, screen)
            second = CounselingView(StudentRepository(self.db), CounselingRepository(self.db))
            second.selected = self.student
            second.selected_case = self.case
            await second.open_case_editor(self.case)
            self.assertIsNone(second.report_dialog)
            screen.body.content.value = '저장'
            await screen.save()
            await screen.close()
            await task
            view.refresh_summaries.assert_awaited_once()
            self.assertEqual(view.editor_fields['body'].value, '미저장 일지')
            self.assertTrue(view.editor_attachments.pending)
            task = asyncio.create_task(open_report())
            await asyncio.sleep(0)
            screen = view.report_dialog
            view.close_reports()
            await task
            self.assertTrue(screen.dialog.is_deleted)
            self.assertFalse(view.report_open)

            async def stale(callback, *args):
                view.selected_case = self.other
                return callback(*args)
            with patch('nicegui.run.io_bound', stale):
                await view.open_case_editor(self.case)
            self.assertIsNone(view.report_dialog)
        self.exercise(check)
