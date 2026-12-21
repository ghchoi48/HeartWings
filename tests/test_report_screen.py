"""STEP 4~7. 임시 DB와 합성 자료로 화면, 저장 경계와 사례별 읽기를 검증한다."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from nicegui import Client, ui

from maeumnarae.core.case_models import CaseEvidenceInput, CaseGoalInput, CaseReportInput, FollowupInput
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.core.report_forms import FormData, ReportForm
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
        return ReportDialog(self.cases, self.student, case, open_document(self.db, case, kind, self.student), lambda: True)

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
            self.assertEqual(panel.target.value, 'presenting_problem')
            await panel.insert(panel.request, item, excerpt.value, excerpt, message)
            self.assertEqual(screen.body.content.controls['presenting_problem'].value, '<b>문구</b>')
            self.data.delete_goal(item.key, 1)
            await panel.insert(panel.request, item, excerpt.value, excerpt, message)
            self.assertIsNone(panel.add)
            self.assertEqual(screen.body.content.controls['presenting_problem'].value, '<b>문구</b>')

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
            screen.body.content.controls['presenting_problem'].value = '한 줄'
            await screen.save()
            repo = CaseReportRepository(self.db, screen.case)
            self.assertEqual(repo.get('intake', 'legacy_html').html, '')
            self.assertEqual(repo.get('intake', 'structured').data.values['presenting_problem'], '한 줄')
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

    def test_intake_expand_collapse_and_reopen(self):
        async def check():
            screen = self.screen()
            screen.switch('simple')
            view = screen.body.content
            self.assertEqual(len(view.form.sections), 17)
            self.assertFalse(screen.unsaved())
            self.assertNotIn('onset', screen.targets())
            self.assertFalse(screen.outline.buttons['onset'][0].visible)
            self.assertEqual(set(screen.editor.data.values), {'student_snapshot'})
            controls = view.controls
            controls['presenting_problem'].value = '발표 부담'
            controls['received_on'].value = '2026-12-20'
            controls['referral_types'].value = ['friend', 'other']
            self.assertTrue(view.groups['referral_other'].visible)
            controls['referral_other'].value = '안내문'
            controls['statements'].add(dict(provider='보호자', topic='경과', statement='최근 변화',
                                            source='전화', confirmed_on='2026-12-21'))
            screen.switch('detail')
            self.assertIn('onset', screen.targets())
            self.assertEqual(controls['presenting_problem'].value, '발표 부담')
            self.assertIsNone(controls['crisis_status'].value)
            self.assertIsNone(controls['treatment_status'].value)
            self.assertFalse(view.groups['treatment_provider'].visible)
            controls['treatment_status'].value = 'present'
            self.assertTrue(view.groups['treatment_provider'].visible)
            controls['treatment_provider'].value = '상담기관'
            controls['treatment_status'].value = 'declined'
            controls['family_members'].add(dict(relationship='부', cohabitation='미확인'))
            controls['family_members'].add(dict(relationship='모'))
            controls['crisis_status'].value = 'unknown'
            controls['strengths'].value = '꾸준함'
            screen.switch('simple')
            self.assertNotIn('strengths', screen.targets())
            screen.toggle_preview()
            self.assertIn('꾸준함', screen.editor.preview())
            self.assertNotIn('상담기관', screen.editor.preview())
            screen.toggle_preview()
            await screen.save(complete=True)
            self.assertFalse(screen.error.text)
            self.assertFalse(screen.unsaved())
            self.student = self.student.model_copy(update={'name': '변경된 이름'})
            reopened = self.screen()
            reopened.switch('structured')
            self.assertTrue(reopened.detailed)
            values = reopened.editor.data.values
            self.assertNotIn('변경된 이름', values['student_snapshot'])
            self.assertEqual(values['student_snapshot'], screen.editor.data.values['student_snapshot'])
            self.assertEqual(values['statements'][0]['provider'], '보호자')
            self.assertEqual(len(values['family_members']), 2)
            self.assertEqual(values['presenting_problem'], '발표 부담')
            self.assertEqual(values['referral_other'], '안내문')
            self.assertEqual(values['crisis_status'], 'unknown')
            self.assertEqual(values['treatment_status'], 'declined')
            reopened.body.content.controls['treatment_status'].value = 'present'
            self.assertEqual(reopened.body.content.controls['treatment_provider'].value, '상담기관')
            self.assertIsNone(self.data.state())
        self.exercise(check)

    def test_intake_simple_only_reopens_without_detail(self):
        async def check():
            screen = self.screen()
            screen.switch('simple')
            screen.body.content.controls['initial_plan'].value = '재면접'
            await screen.save()
            reopened = self.screen()
            reopened.switch('structured')
            self.assertFalse(reopened.detailed)
            reopened.switch('detail')
            self.assertEqual(reopened.body.content.controls['initial_plan'].value, '재면접')
            self.assertFalse(reopened.unsaved())
        self.exercise(check)

    def test_saved_common_intake_keeps_definition(self):
        form = ReportForm(template_id='common.intake', template_version=1, name='접수 면접', kind='intake',
                          sections=[dict(id='main', title='보고서', fields=[
                              dict(id='body', type='multiline', label='본문', searchable=True)])])
        self.reports.save(CaseReportInput.from_form(FormData.new(form).updated({'body': '기존 본문'})))

        async def check():
            screen = self.screen()
            self.assertEqual(set(screen.modes), {'structured', 'legacy_html'})
            screen.switch('structured')
            self.assertEqual(screen.body.content.controls['body'].value, '기존 본문')
            screen.body.content.controls['body'].value = '수정 본문'
            await screen.save()
            saved = self.reports.get('intake', 'structured').data
            self.assertEqual(saved.definition, form)
            self.assertEqual(saved.values, {'body': '수정 본문'})
        self.exercise(check)

    def test_formulation_switch_all_preserve_shared_and_legacy(self):
        from maeumnarae.services.case_management.formulation import APPROACHES, goal_candidate

        async def check():
            screen = self.screen('formulation')
            screen.body.content.value = '별개 자유서식'
            screen.switch('structured')
            view = screen.body.content
            fields = view.controls
            self.assertEqual(fields['approach'].value, 'integrated')
            self.assertEqual(len(fields['approach'].options), 8)
            fields['facts'].value = '관찰한 사실'
            fields['interpretation'].value = '해석한 내용'
            fields['goals'].value = '합의한 목표'
            for key, (_, items) in APPROACHES.items():
                fields['approach'].value = key
                self.assertEqual({k for k, g in view.groups.items() if g.visible},
                                 {'approach', 'facts', 'interpretation', 'hypotheses', *(i[0] for i in items)})
                self.assertEqual(screen.targets().keys(), {
                    'facts', 'interpretation', *(i[0] for i in items if i[0] not in ('core_beliefs', 'defenses'))})
                fields[items[0][0]].value = f'본문{key}'
            self.assertFalse(screen.outline.buttons['goals'][0].visible)
            screen.toggle_preview()
            self.assertNotIn('합의한 목표', screen.editor.preview())
            self.assertIn('본문free', screen.editor.preview())
            screen.toggle_preview()
            await screen.save(complete=True)
            self.assertFalse(screen.error.text)
            self.assertEqual(screen.unsaved(), ['자유서식'])
            self.assertIn('개념원문', self.reports.get('formulation', 'legacy_html').html)
            reopened = self.screen('formulation')
            self.assertEqual(reopened.editor.mode, 'structured')
            self.assertFalse(reopened.unsaved())
            self.assertEqual(reopened.editor.data.values['approach'], 'free')
            for key, (_, items) in APPROACHES.items():
                self.assertIn('본문' + key, reopened.editor.data.values[items[0][0]])
            reopened.body.content.controls['approach'].value = 'integrated'
            reopened.toggle_preview()
            self.assertEqual(goal_candidate(reopened.editor.data), ('goals', '합의한 목표'))
            self.assertIn('관찰한 사실', reopened.editor.preview())
            self.assertIn('해석한 내용', reopened.editor.preview())
            self.assertNotIn('본문free', reopened.editor.preview())
        self.exercise(check)

    def test_hypothesis_sources_dates_reopen_and_changes(self):
        from maeumnarae.services.case_management.intake import INTAKE

        intake = FormData.new(INTAKE).updated({
            'presenting_problem': '부담', 'treatment_status': 'absent', 'treatment_content': '숨은 값',
            'statements': [dict(provider='보호자', statement='달라짐', source='전화', confirmed_on='2026-12-20')]})
        self.reports.save(CaseReportInput.from_form(intake))
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET content_markdown='회기 원본' WHERE id=1")
        journal, = self.refs.page('journal')
        items = {i.field_id: i for i in self.refs.intake_items()}
        self.assertNotIn('treatment_content', items)
        statement = items['statements']
        text = reference_text(self.refs, statement)
        for word in ('보호자', '달라짐', '전화', '2026-12-20'):
            self.assertIn(word, text)
        self.assertNotIn('부담', text)

        async def check():
            screen = self.screen('formulation')
            screen.switch('structured')
            panel = screen.references
            control = screen.body.content.controls['hypotheses']
            a, b = control.add(), control.add()
            a.inputs['content'].value = '가설 <1>'
            b.inputs['content'].value = '다른 가설'
            a.inputs['questions'].value = '후속 질문'
            a.inputs['reviewed_on'].value = '2026-12-21'
            a.inputs['revised_on'].value = '2026-02-30'
            await screen.save()
            self.assertTrue(screen.error.text)
            a.inputs['revised_on'].value = '2026-12-21'
            await panel.detail('intake', 0, self.refs.page('intake')[1])
            self.assertIsNone(panel.target)
            for item, role in [(statement, 'support'), (journal, 'against')]:
                await panel.detail(item.source, 0, item)
                self.assertEqual(len(panel.link_target.options), 2)
                self.assertIsNone(panel.link_target.value)
                panel.link_target.value = a.region.id
                panel.role.value = role
                snap = self.refs.snapshot(item)
                if item == statement:
                    self.assertFalse(screen.body.content.controls['facts'].value)
                    excerpt = next(e for e in panel.region if isinstance(e, ui.textarea))
                    await panel.insert(panel.request, item, text, excerpt, ui.label(), snapshot=snap)
                await panel.attach(panel.request, snap, ui.label())
                await panel.attach(panel.request, snap, ui.label())
            self.assertEqual(len(a.links), 2)
            self.assertFalse(b.links)
            await screen.save()
            self.assertFalse(screen.error.text)
            saved = self.reports.get('formulation', 'structured').data
            self.assertIn('보호자', saved.values['facts'])
            self.assertNotIn('회기 원본', saved.model_dump_json())
            self.assertNotIn('비밀표식', saved.model_dump_json())
            self.assertIn('가설 &lt;1&gt;', screen.editor.preview())
            self.assertNotIn('fingerprint', screen.editor.preview())
            self.assertNotIn('가설', ''.join(saved.texts(searchable_only=True)))
            with self.db.session(write=True) as con:
                con.execute("UPDATE counseling SET content_markdown='수정한 회기' WHERE id=1")
            self.reports.delete_structured('intake', 1)
            reopened = self.screen('formulation')
            panel = reopened.references
            await panel.check_links()
            row, other = reopened.body.content.controls['hypotheses'].rows
            self.assertEqual(row.value, a.value)
            self.assertEqual(other.value, b.value)
            first, second = row.links
            self.assertIn('삭제', row.links[first][1].text)
            self.assertIn('수정', row.links[second][1].text)
            await panel.open_source(row, second)
            self.assertTrue(any(isinstance(e, ui.label) and e.text == '수정한 회기' for e in panel.region))
            self.assertFalse(reopened.unsaved())
            self.assertEqual(reopened.editor.data, saved)
            row.detach(second)
            self.assertTrue(reopened.unsaved())
            await reopened.save()
            self.assertEqual(self.reports.history('formulation', 'structured')[0].data, saved)
        self.exercise(check)

    def test_guardian_test_connection_scope_reuse_and_late_attach(self):
        with self.db.session(write=True) as con:
            con.execute("UPDATE psychological_tests SET content='검사 결과',target='보호자(학부모)' WHERE id=1")
        candidate, = self.refs.page('unlinked_test')
        self.assertIn('보호자', candidate.title)
        self.assertEqual(candidate.key, 1)
        with self.assertRaises(ValueError):
            self.refs.read(candidate)
        generation = self.db.session_generation
        with self.assertRaises(NotFoundError):
            self.refs.connect_test(candidate, generation + 1)
        self.refs.connect_test(candidate, generation)
        with self.assertRaises(NotFoundError):
            self.refs.connect_test(candidate, generation)
        test, = self.refs.page('test')
        snap = self.refs.snapshot(test)
        self.assertEqual(snap.value, '검사 결과')
        other = CaseReferenceRepository(self.db, self.other)
        link = snap.link('related')
        self.assertIsNone(other.inspect_link(link)[1])
        journal = self.refs.snapshot(self.refs.page('journal')[0]).link('related')
        self.assertIsNone(other.inspect_link(journal)[1])

        async def check():
            screen = self.screen('formulation')
            screen.switch('structured')
            fields = screen.body.content.controls
            fields['approach'].value = 'cbt'
            row = fields['core_beliefs'].add()
            row.inputs['content'].value = '신념 가설'
            panel = screen.references
            await panel.detail('test', 0, test)
            panel.link_target.value = row.region.id
            with self.db.session(write=True) as con:
                con.execute("UPDATE psychological_tests SET content='바뀐 내용' WHERE id=1")
            message = ui.label()
            await panel.attach(panel.request, snap, message)
            self.assertIn('변경', message.text)
            self.assertFalse(row.links)
            fields['approach'].value = 'dynamic'
            self.assertFalse(panel.link_box.visible)
            fields['defenses'].add().inputs['content'].value = '방어 가설'
            self.assertNotIn(row.region.id, panel.link_target.options)
            await screen.save()
            self.assertFalse(screen.error.text)
            self.assertIn('방어 가설', screen.editor.preview())
            self.assertNotIn('신념 가설', screen.editor.preview())
        self.exercise(check)
        self.assertIn('수정', self.refs.inspect_link(link)[0])
        with self.db.session(write=True) as con:
            con.execute("UPDATE psychological_tests SET created_at='2026-12-21T12:00:00+00:00' WHERE id=1")
        self.assertIsNone(self.refs.inspect_link(link)[1])
        self.assertIsNone(self.refs.inspect_link(journal.model_copy(update={'key': 2}))[1])

    def test_formulation_restore_and_hidden_source(self):
        from maeumnarae.services.case_management.formulation import FORMULATION
        from maeumnarae.services.case_management.intake import INTAKE
        from maeumnarae.services.data_management import backup_files as files
        from tests.test_case_management import PASSWORD

        source = self.open('backup', legacy=True)
        seed(source)
        case = CaseRepository(source).summaries(1)[1]
        refs = CaseReferenceRepository(source, case)
        intake = FormData.new(INTAKE).updated({'treatment_status': 'present', 'treatment_content': '숨김치료경험표식-6401'})
        refs.save(CaseReportInput.from_form(intake))
        item = next(i for i in refs.intake_items() if i.field_id == 'treatment_content')
        link = refs.snapshot(item).link('related')
        data = FormData.new(FORMULATION).updated({
            'approach': 'free', 'core_beliefs': [dict(content='가설', links=[link])]})
        refs.save(CaseReportInput.from_form(data))
        refs.save(CaseReportInput.from_form(intake.updated({'treatment_status': 'unknown'})), revision=1)
        path = files.create_local_backup(source, kind='counseling_school')
        plan = files.prepare_restore(self.db, path, PASSWORD, expected_kind='counseling_school')
        try:
            restored = CaseReferenceRepository(plan.candidate, CaseRepository(plan.candidate).summaries(1)[1])
            saved = restored.get('formulation', 'structured').data
            self.assertEqual(saved, data)
            self.assertNotIn('가설', ''.join(saved.texts()))
            status, snapshot = restored.inspect_link(saved.values['core_beliefs'][0].links[0])
            self.assertIn('수정', status)
            self.assertFalse(snapshot.value)
            self.assertNotIn('숨김치료경험표식-6401', saved.model_dump_json())
        finally:
            plan.close()

    def test_goal_dialog_and_both_report_references(self):
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.load()
            await screen.edit()
            fields = screen.editor.fields
            fields['goal'].value = '수업 발표'
            fields['evaluation'].value = 'custom'
            fields['scale_min'].value = '1'
            fields['scale_max'].value = '5'
            fields['target'].value = '6'
            await screen.save()
            self.assertTrue(screen.error.text)
            self.assertFalse(self.data.goals())
            fields['target'].value = '1'
            fields['direction'].value = 'lower'
            await screen.save()
            goal, = self.data.goals()
            self.assertEqual((goal.status, goal.direction, goal.scale_min), ('planned', 'lower', 1))
            screen.review(goal)
            screen.editor.fields['score'].value = '3'
            screen.editor.fields['evaluator'].value = 'other'
            screen.editor.fields['next_plan'].value = '다음 계획 표식'
            await screen.save()
            self.assertFalse(screen.error.text)
            for kind in ('formulation', 'closing'):
                dialog = self.screen(kind)
                panel = dialog.references
                await panel.page('goal')
                item, = panel.repo.page('goal')
                text = reference_text(panel.repo, item)
                self.assertIn('다음 계획 표식', text)
                self.assertIn('기타 평가', text)
                self.assertIn('낮을수록 개선', text)
                self.assertNotIn('비밀표식', text)
        self.exercise(check)

    def test_optional_journal_goals_save_reopen_and_edit(self):
        first = self.data.save_goal(CaseGoalInput(goal='첫 목표', evaluation='ten'))
        second = self.data.save_goal(CaseGoalInput(goal='둘째 목표', evaluation='narrative'))

        async def check():
            view = CounselingView(StudentRepository(self.db), CounselingRepository(self.db))
            view.build()
            view.selected = self.student
            view.selected_case = self.case
            view.refresh_summaries = view.load_logs = AsyncMock()
            async def open_journal(entry_id=None):
                callbacks = []
                register = ui.button.on_click

                def capture(button, callback):
                    if button.text == '일지 저장':
                        callbacks.append(callback)
                    return register(button, callback)

                with patch.object(ui.button, 'on_click', capture):
                    await view.open_editor(entry_id)
                return callbacks[0]

            save = await open_journal()
            panel = view.journal_goals
            self.assertFalse(panel.panel.value)
            self.assertFalse(panel.loaded)
            await save()
            self.assertIsNotNone(panel.entry)
            self.assertFalse(self.data.reviews(first.id))
            await panel.reload()
            for goal in (first, second, first):
                panel.choice.value = goal.id
                panel.add_selected()
            self.assertTrue(view.editor_dirty())
            new = self.data.save_goal(CaseGoalInput(goal='추가한 목표', evaluation='narrative'))
            await panel.refresh_choices()
            self.assertIn(new.id, panel.choice.options)
            self.assertEqual(len(panel.rows), 3)
            panel.rows[0].fields['score'].value = '11'
            panel.rows[0].fields['evaluator'].value = 'client'
            panel.rows[1].fields['change'].value = '점수 없이 변화만'
            panel.rows[2].fields['evaluator'].value = 'counselor'
            panel.rows[2].fields['score'].value = '7'
            await save()
            self.assertFalse(self.data.reviews(first.id))
            self.assertEqual(len(panel.rows), 3)
            panel.rows[0].fields['score'].value = '0'
            await save()
            self.assertFalse(view.editor_dirty())
            self.assertEqual(self.data.reviews(second.id)[0].change, '점수 없이 변화만')
            self.assertIsNone(self.data.reviews(second.id)[0].score)
            save = await open_journal(panel.entry.id)
            await view.journal_goals.reload()
            rows = view.journal_goals.rows
            self.assertEqual([r.fields['evaluator'].value for r in rows], ['client', None, 'counselor'])
            self.assertEqual(rows[0].fields['score'].value, '0')
            rows[0].fields['score'].value = '2'
            await save()
            await save()
            self.assertEqual([r.score for r in self.data.reviews(first.id)], [7, 2])
            self.assertFalse(view.editor_dirty())
        self.exercise(check)
