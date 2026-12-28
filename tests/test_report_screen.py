"""STEP 4~10. 임시 DB와 합성 자료로 화면, 저장 경계와 사례별 읽기를 검증한다."""

import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from nicegui import Client, ui

from maeumnarae.core.case_models import CaseEvidenceInput, CaseGoalInput, CaseReportInput, FollowupInput
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.core.models import FamilyInput, FamilyMember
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
            await screen.save()
            self.assertEqual(screen.unsaved(), ['자유서식'])
            self.assertEqual(self.reports.get('intake', 'structured').data.values['score'], 0)
            fields['flag'].value = False
            self.assertEqual(screen.outline.buttons['flag'][0].icon, 'check_circle')
            fields['method'].value = 'b'
            await screen.save()
            self.assertFalse(screen.error.text)
            self.assertIs(self.reports.get('intake', 'structured').data.values['flag'], False)
            fields['title'].value = ''
            await screen.save()
            self.assertEqual(self.reports.get('intake', 'structured').data.values['title'], '')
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
            for key in ('received_on', 'interviewed_on', 'crisis_confirmed_on'):
                self.assertIsInstance(controls[key], ui.date_input)
            controls['received_on'].picker.value = '2026-12-19'
            self.assertEqual(controls['received_on'].value, '2026-12-19')
            controls['received_on'].value = None
            self.assertFalse(screen.unsaved())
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
            await screen.save()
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

    def test_intake_imports_family_without_overwriting_report(self):
        async def check():
            students = StudentRepository(self.db)
            parent = FamilyMember(name='가족가', relationship='모', lives_together=True,
                                  contact='연락처표식', occupation='직업표식')
            students.update_family(1, FamilyInput(family_members=[parent]))
            screen = self.screen()
            screen.switch('detail')
            table = screen.body.content.controls['family_members']
            self.assertEqual(table.value, [dict(member='가족가', relationship='모',
                                                cohabitation='동거', characteristics='')])
            self.assertFalse(screen.unsaved())
            next(iter(table.rows.values()))['characteristics'].value = '직접 작성'
            await screen.save()
            self.assertFalse(screen.error.text)
            sibling = FamilyMember(name='가족나', relationship='누나')
            students.update_family(1, FamilyInput(family_members=[parent, sibling]))
            reopened = self.screen()
            reopened.switch('detail')
            table = reopened.body.content.controls['family_members']
            self.assertEqual(len(table.value), 1)
            await reopened.import_family()
            await reopened.import_family()
            self.assertEqual(len(table.value), 2)
            self.assertEqual(table.value[0]['characteristics'], '직접 작성')
            self.assertEqual(table.value[1]['cohabitation'], '비동거')
            self.assertTrue(reopened.unsaved())
            await reopened.save()
            self.assertFalse(reopened.error.text)
            saved = self.reports.get('intake', 'structured').data.values
            self.assertEqual(list(saved['family_members']), table.value)
            self.assertEqual(students.get(1).family_members, [parent, sibling])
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
            self.assertIsInstance(fields['approach'], ui.select)
            self.assertEqual(len(fields['approach'].options), 8)
            fields['facts'].value = '관찰한 사실'
            fields['interpretation'].value = '해석한 내용'
            fields['goals'].value = '합의한 목표'
            for key, (_, items) in APPROACHES.items():
                fields['approach'].value = key
                self.assertEqual({k for k, g in view.groups.items() if g.visible},
                                 {'approach', 'confirmed', 'facts', 'interpretation', 'hypotheses', *(i[0] for i in items)})
                self.assertEqual(screen.targets().keys(), {
                    'confirmed', 'facts', 'interpretation', *(i[0] for i in items if i[0] not in ('core_beliefs', 'defenses'))})
                fields[items[0][0]].value = f'본문{key}'
            self.assertFalse(screen.outline.buttons['goals'][0].visible)
            screen.toggle_preview()
            self.assertNotIn('합의한 목표', screen.editor.preview())
            self.assertIn('본문free', screen.editor.preview())
            screen.toggle_preview()
            await screen.save()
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

    def test_diagram_reads_live_form_and_preview_without_changing_editor(self):
        async def check():
            screen = self.screen('formulation')
            self.assertFalse(screen.diagram_button.visible)
            screen.switch('structured')
            fields = screen.body.content.controls
            self.assertTrue(screen.diagram_button.visible)
            with patch('maeumnarae.views.journals.case_management.report_dialog.show_diagram') as show:
                screen.open_diagram()
                show.assert_not_called()
                fields['approach'].value = 'five_p'
                fields['current'].value = '저장 전'
                original = screen.editor.data
                screen.open_diagram()
                self.assertIs(screen.editor.data, original)
                self.assertTrue(screen.body.pending())
                self.assertEqual(show.call_args.args[0].rows[0][0].text, '저장 전')
                screen.toggle_preview()
                screen.open_diagram()
                self.assertEqual(show.call_count, 2)
                self.assertEqual(show.call_args.args[0].rows[0][0].text, '저장 전')
                screen.toggle_preview()
                screen.body.content.controls['approach'].value = 'free'
                self.assertFalse(screen.diagram_button.visible)
                self.assertIsNone(self.reports.get('formulation', 'structured'))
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
            for key in ('reviewed_on', 'revised_on'):
                self.assertIsInstance(a.inputs[key], ui.date_input)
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

    def test_closing_completed_snapshot_reopen_reclose_and_edit(self):
        from maeumnarae.core.case_models import CaseStateInput, GoalReviewInput
        from maeumnarae.core.models import CounselingInput
        from maeumnarae.services.case_management.closing import CLOSING
        from maeumnarae.services.case_management.report_render import render_html
        from datetime import datetime, timezone

        legacy = self.reports.get('closing', 'legacy_html')
        self.data.link(CaseEvidenceInput(test_id=1))
        CounselingRepository(self.db).create(CounselingInput(
            student_id=1, case_id=1, title='남은 예약', starts_at=datetime(2099, 1, 1, tzinfo=timezone.utc)))
        goal = self.data.save_goal(CaseGoalInput(goal='발표', evaluation='ten'))
        review = self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                      score=0, evaluator='client', counseling_id=1))

        async def check():
            screen = self.screen('closing')
            self.assertEqual(screen.editor.mode, 'legacy_html')
            screen.switch('structured')
            self.assertFalse(screen.unsaved())
            fields = screen.body.content.controls
            self.assertEqual(len(CLOSING.sections), 13)
            self.assertEqual(len(fields['reasons'].options), 11)
            self.assertIn(self.student.name, fields['student'].value)
            self.assertEqual(fields['counselor'].value, '다음작성자')
            fields['student'].value = '편집한 학생 정보'
            fields['minutes'].value = 45
            fields['emotion_before'].value = '긴장'
            fields['emotion_after'].value = '안정'
            fields['custom'].add(dict(name='수면', before='5시간', after='7시간'))
            fields['reasons'].value = ['agreed', 'other']
            fields['other_reason'].value = '개별 사유'
            fields['opinion'].value = '종합표식'
            await screen.tools.goal(self.refs.page('goal')[0], 'goals', ui.label())
            self.assertEqual(len(fields['plans'].value), 1)
            self.assertEqual(len(fields['outcomes'].value), 1)
            await screen.save()
            self.assertEqual(self.reports.get('closing', 'structured').revision, 1)
            self.assertIsNone(self.data.state())
            await screen.save()
            saved = self.reports.get('closing', 'structured')
            self.assertEqual(saved.revision, 1)
            self.assertEqual(saved.data.definition, CLOSING)
            self.assertIsNone(self.data.state())
            html = render_html(saved.data)
            self.assertIn('<td>긴장</td><td>안정</td>', html)
            self.assertIn('<th>수면</th><td>5시간</td><td>7시간</td>', html)
            self.assertIn('closing-graph', html)
            self.assertIn('개별 사유', html)
            self.assertNotIn('비밀표식', html)
            self.assertNotIn('종합표식', list(saved.data.texts(searchable_only=True)))
            with self.db.session(write=True) as con:
                con.execute("UPDATE counseling SET duration_minutes=12,status='cancelled' WHERE id=1")
                con.execute("UPDATE psychological_tests SET title='바뀐 검사' WHERE id=1")
            self.data.delete_review(review.id, review.revision)
            closed = CaseStateInput(status='closed', status_changed_on='2026-02-01', closed_on='2026-02-01')
            self.data.save_state(closed)
            with self.assertRaises(ConflictError):
                self.data.save_state(closed, revision=0)
            self.data.save_state(CaseStateInput(status='active', status_changed_on='2026-02-02'), revision=1)
            self.data.save_state(closed, revision=2)
            self.case = self.cases.summaries(1)[-1]
            self.assertEqual((self.case.status, self.case.scheduled_count), ('closed', 1))
            with patch('maeumnarae.repositories.journals.closing_repo.ClosingRepository.summary',
                       side_effect=AssertionError('저장한 보고서를 자동 재집계함')):
                reopened = self.screen('closing')
            self.assertEqual(reopened.editor.mode, 'structured')
            self.assertEqual(reopened.editor.data, saved.data)
            self.assertFalse(reopened.unsaved())
            reopened.toggle_preview()
            self.assertEqual(reopened.editor.preview(), html)
            reopened.toggle_preview()
            fields = reopened.body.content.controls
            await reopened.tools.load('summary')
            self.assertFalse(reopened.tools.can_fill('minutes'))
            self.assertEqual(fields['minutes'].value, 45)
            self.assertEqual(fields['sessions'].value, 1)
            fields['opinion'].value = '종결 후 보완'
            await reopened.save()
            updated = self.reports.get('closing', 'structured')
            self.assertEqual(updated.data.values['opinion'], '종결 후 보완')
            self.assertEqual(self.reports.history('closing', 'structured')[0].data, saved.data)
            self.assertEqual(self.data.state().status, 'closed')
            self.assertEqual(self.reports.get('closing', 'legacy_html'), legacy)
        self.exercise(check)

    def test_closing_optional_sources_and_manual_input(self):
        from maeumnarae.services.case_management.intake import INTAKE
        from maeumnarae.services.case_management.formulation import FORMULATION

        intake = FormData.new(INTAKE).updated(dict(referral_types=['guardian'], referral_other='숨은 경위',
                                                     presenting_problem='초기표식', crisis_facts='위기표식'))
        form = FormData.new(FORMULATION).updated(dict(approach='five_p', synthesis='종합표식', goals='숨은 목표'))
        for data in (intake, form):
            self.reports.save(CaseReportInput.from_form(data))

        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            fields = screen.body.content.controls
            tools = screen.tools
            self.assertFalse(fields['initial_concern'].value)
            self.assertFalse(fields['understanding'].value)
            for kind in ('intake', 'formulation'):
                await tools.load(kind)
                for target, title, value in tools.repo.excerpts(kind):
                    self.assertNotIn('숨은', value)
                    self.assertNotIn('위기표식', value)
                    if title != '기존 자유서식':
                        fields[target].value = '직접 작성'
                        await tools.append(kind, (target, title, value), target, ui.textarea(value=value))
            self.assertEqual(fields['referral'].value, '직접 작성\n보호자 의뢰')
            self.assertEqual(fields['initial_concern'].value, '직접 작성\n초기표식')
            self.assertEqual(fields['understanding'].value, '직접 작성\n종합표식')
            fields['sessions'].value = 0
            self.assertFalse(tools.can_fill('sessions'))
            for key in ('started_on', 'closed_on'):
                self.assertIsInstance(fields[key], ui.date_input)
            fields['closed_on'].value = '2025-01-01'
            await screen.save()
            self.assertIn('종결일', screen.error.text)
            self.assertIsNone(self.reports.get('closing', 'structured'))
            fields['closed_on'].value = '2026-01-01'
            fields['minutes'].value = 1.5
            await screen.save()
            self.assertIn('정수', screen.error.text)
            fields['minutes'].value = 0
            fields['outcomes'].add(dict(goal='작성한 목표', points='1회기 = 0\n<예시> = -2'))
            screen.toggle_preview()
            self.assertIn('&lt;예시&gt;', screen.editor.preview())
            screen.toggle_preview()
            await screen.save()
            self.assertEqual(self.reports.get('closing', 'structured').data.values['sessions'], 0)
        self.exercise(check)

    def test_closing_old_form_kept_and_late_request_ignored(self):
        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            tools = screen.tools

            async def delayed(callback, *args, **kwargs):
                screen.switch('legacy_html')
                return callback(*args, **kwargs)
            with patch('nicegui.run.io_bound', delayed):
                await tools.load('intake')
            self.assertFalse(screen.unsaved())
            self.assertEqual(screen.editor.mode, 'legacy_html')
            old = ReportForm(template_id='common.closing', template_version=1, name='종결 보고서', kind='closing',
                             sections=[dict(id='main', title='보고서', fields=[
                                 dict(id='body', type='multiline', label='본문', searchable=True)])])
            self.reports.save(CaseReportInput.from_form(FormData.new(old).updated({'body': '이전 본문'})))
            screen = self.screen('closing')
            screen.switch('structured')
            self.assertFalse(screen.closing)
            self.assertEqual(screen.body.content.controls['body'].value, '이전 본문')
        self.exercise(check)

    def test_closing_reload_preserves_edits_and_checks_freshness(self):
        from maeumnarae.services.case_management.intake import INTAKE
        report = self.reports.save(CaseReportInput.from_form(FormData.new(INTAKE).updated(
            dict(presenting_problem='첫 문장'))))

        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            tools = screen.tools
            fields = screen.body.content.controls
            source = tools.repo.excerpts('intake')[0]
            self.reports.save(CaseReportInput.from_form(report.data.updated(dict(presenting_problem='변경'))),
                              revision=report.revision)
            await tools.append('intake', source, 'initial_concern', ui.textarea(value='첫 문장'))
            self.assertEqual(fields['initial_concern'].value, '')
            with self.db.session(write=True) as con:
                con.execute("UPDATE counseling SET duration_minutes=80,counseling_method='면담' WHERE id=1")
            with patch('nicegui.ui.button', wraps=ui.button) as button:
                message = ui.label()
                tools.summary(tools.repo.summary(), message)
                apply = button.call_args.kwargs['on_click']
            fields['minutes'].value = 0
            with self.db.session(write=True) as con:
                con.execute("UPDATE counseling SET counseling_method='전화상담' WHERE id=1")
            await apply()
            self.assertIn('다시 집계', message.text)
            self.assertNotIn('면담', fields['methods'].value)
            with patch('nicegui.ui.button', wraps=ui.button) as button:
                tools.summary(tools.repo.summary(), message)
                await button.call_args.kwargs['on_click']()
            self.assertEqual(fields['minutes'].value, 0)
            self.assertEqual(fields['methods'].value, '전화상담 · 1회')
            self.assertTrue(screen.unsaved())
        self.exercise(check)

    def test_closing_followup_choice_v1_and_v2_do_not_create_reservations(self):
        from maeumnarae.services.case_management.closing import CLOSING_FORMS

        async def check():
            screen = self.screen('closing')
            self.assertTrue(screen.followup_button.enabled)
            screen.switch('structured')
            controls = screen.body.content.controls
            controls['followup_needed'].value = 'no'
            await screen.save()
            controls['followup_needed'].value = 'yes'
            controls['follow_up'].value = '추수 계획 서술'
            await screen.save()
            saved = self.screen('closing')
            self.assertEqual(saved.body.content.controls['followup_needed'].value, 'yes')
            self.assertIn('실시 예정', saved.editor.preview())
            self.assertFalse(self.data.followups())
            self.assertEqual(CounselingRepository(self.db).count(student_id=1, case_id=1), 1)
            old = CaseReportRepository(self.db, self.other)
            old.save(CaseReportInput.from_form(FormData.new(CLOSING_FORMS[0]).updated({'follow_up': '원본'})))
            self.case = self.other
            previous = self.screen('closing')
            self.assertTrue(previous.closing)
            self.assertNotIn('followup_needed', previous.body.content.controls)
            self.assertIn('support_plan', previous.body.content.actions)
            self.assertEqual(previous.body.content.controls['follow_up'].value, '원본')
        self.exercise(check)

    def test_followup_screen_and_dashboard(self):
        from datetime import date
        from maeumnarae.repositories.home.home_repo import HomeRepository
        from maeumnarae.views.journals.case_management.followup_dialog import FollowupDialog
        from maeumnarae.widgets import WIDGETS

        async def check():
            view = FollowupDialog(self.db, self.case, lambda: True)
            await view.load()
            await view.edit()
            view.plan.value = '확인할 사항'
            await view.save()
            self.assertTrue(view.message.text)
            self.assertFalse(self.data.followups())
            with patch('maeumnarae.views.journals.case_management.followup_dialog.today_kst',
                       return_value=date(2028, 1, 31)):
                view.quick('1m')
                self.assertEqual(view.day.value, '2028-02-29')
            view.reminder.value = True
            view.notes.value = '비고'
            await view.save()
            await view.save()
            item, = view.repo.plans()
            self.assertTrue(item.record.reminder)
            await view.edit(item)
            self.assertEqual(view.notes.value, '비고')
            view.status.value = 'postponed'
            await view.save()
            await view.edit()
            view.day.value = '2028-03-01'
            await view.save()
            first, second = view.repo.plans()
            self.assertEqual(first.status, 'postponed')
            context = SimpleNamespace(home=HomeRepository(self.db), is_active=lambda: True, on_open=AsyncMock())
            widget = WIDGETS['followups'](context)
            widget.build()
            with patch('maeumnarae.widgets.followups.today_kst', return_value=date(2028, 3, 1)), \
                    patch('nicegui.ui.button', wraps=ui.button) as buttons:
                await widget.reload()
                self.assertEqual(len(buttons.call_args_list), 2)
                overdue, today = buttons.call_args_list
                self.assertIn('2028.02.29 09:00 · 연기', overdue.args[0])
                self.assertIn('2028.03.01 09:00 · 예정', today.args[0])
                await today.kwargs['on_click']()
                context.on_open.assert_awaited_once_with(second.journal.id)
            await view.edit(second)
            view.status.value = 'completed'
            view.result.value = '점검 결과'
            await view.save()
            self.assertEqual(view.repo.plans()[1].record.result, '점검 결과')
            self.assertEqual(len(context.home.pending_followups()), 1)
            self.assertIsNone(self.data.state())
        self.exercise(check)

    def test_debounce_continuous_input_undo_and_unchanged(self):
        from maeumnarae.views.journals.case_management import report_autosave

        async def check():
            screen = self.screen()
            auto = screen.autosave
            original = screen.body.content.value
            start = self.db.shared_write_revision
            with patch.object(report_autosave, 'monotonic', return_value=0) as clock:
                for n in range(report_autosave.MAX_SECONDS):
                    clock.return_value = n
                    screen.body.content.value = f'연속 {n}'
                    await auto.tick()
                self.assertEqual(self.db.shared_write_revision, start)
                clock.return_value = report_autosave.MAX_SECONDS
                await auto.tick()
                self.assertEqual(self.db.shared_write_revision, start + 1)
                self.assertIn('임시저장 완료', auto.label.text)
                self.assertIn(':', auto.label.text)
                screen.body.content.value = '입력 중단'
                clock.return_value += report_autosave.IDLE_SECONDS - 0.01
                await auto.tick()
                self.assertEqual(self.db.shared_write_revision, start + 1)
                clock.return_value += 0.02
                await auto.tick()
                draft, = self.reports.drafts('intake')
                self.assertEqual((draft.html, draft.revision), ('입력 중단', 2))
                self.assertFalse(self.reports.history('intake', 'legacy_html'))
                await auto.flush()
                self.assertEqual(self.db.shared_write_revision, start + 2)
                screen.body.content.value = original
                await auto.flush()
                self.assertFalse(self.reports.drafts('intake'))
                self.assertFalse(screen.unsaved())
        self.exercise(check)

    def test_typing_during_draft_save_then_manual_commit(self):
        async def check():
            screen = self.screen()
            screen.body.content.value = '저장 시작'
            auto = screen.autosave
            entered, finish = asyncio.Event(), asyncio.Event()

            async def blocked(callback, *args, **kwargs):
                if callback == auto.repo.save_draft:
                    self.assertIn('임시저장 중', auto.label.text)
                    entered.set()
                    await finish.wait()
                return callback(*args, **kwargs)

            with patch('nicegui.run.io_bound', blocked):
                task = asyncio.create_task(auto.flush())
                await entered.wait()
                screen.body.content.value = '저장 중 한글 입력'
                commit = asyncio.create_task(screen.save())
                await asyncio.sleep(0)
                self.assertTrue(screen.saving)
                self.assertFalse(commit.done())
                finish.set()
                await asyncio.gather(task, commit)
            await auto.tick()
            self.assertFalse(self.reports.drafts('intake'))
            self.assertEqual(self.reports.get('intake', 'legacy_html').html, '저장 중 한글 입력')
            self.assertEqual(len(self.reports.history('intake', 'legacy_html')), 1)
            self.assertFalse(screen.unsaved())
        self.exercise(check)

    def test_autosave_failure_retry_inflight_changes_lock_and_late_callback(self):
        async def check():
            screen = self.screen()
            auto = screen.autosave
            screen.body.content.value = '첫 번째'
            with patch.object(auto.repo, 'save_draft', side_effect=DatabaseError('오류')):
                self.assertFalse(await auto.flush())
                self.assertIn('실패', auto.label.text)
                self.assertEqual(screen.body.content.value, '첫 번째')

            async def typing(callback, *args, **kwargs):
                screen.body.content.value = '두 번째'
                return callback(*args, **kwargs)
            with patch('nicegui.run.io_bound', typing):
                await auto.flush()
            self.assertIn('대기', auto.label.text)
            self.assertEqual(self.reports.drafts('intake')[0].html, '첫 번째')
            await auto.flush()
            self.assertEqual(self.reports.drafts('intake')[0].html, '두 번째')
            screen.body.content.value = '세 번째'

            async def lock(callback, *args, **kwargs):
                self.db.lock()
                return callback(*args, **kwargs)
            with patch('nicegui.run.io_bound', lock):
                self.assertFalse(await auto.flush())
            await auto.tick()
            auto.timer.cancel.assert_called_once()
            repo = CaseReportRepository(self.open(create=False), self.case)
            self.assertEqual(repo.drafts('intake')[0].html, '두 번째')
        self.exercise(check)

    def test_unexpected_exit_recover_preview_and_discard(self):
        async def check():
            screen = self.screen()
            screen.title.value = '이름 수정'
            screen.switch('detail')
            screen.body.content.controls['presenting_problem'].value = '작성 도중'
            screen.toggle_preview()
            self.assertTrue(await screen.autosave.flush())
            screen.dialog.delete()
            recovered = self.screen()
            self.assertTrue(recovered.history.recovery.visible)
            draft, = self.reports.drafts('intake')
            await recovered.history.recover(draft)
            self.assertEqual(recovered.title.value, '이름 수정')
            self.assertEqual(recovered.body.content.controls['presenting_problem'].value, '작성 도중')
            self.assertIsNone(self.reports.get('intake', 'structured'))
            self.assertEqual(self.cases.summaries(1)[-1].title, self.case.title)
            await recovered.save()
            self.assertFalse(self.reports.drafts('intake'))
            self.assertEqual(self.reports.get('intake', 'structured').revision, 1)
            recovered.body.content.controls['presenting_problem'].value = '폐기'
            await recovered.autosave.flush()
            with patch('maeumnarae.views.journals.case_management.report_dialog.confirm_discard', return_value=True):
                await recovered.close()
            self.assertFalse(self.reports.drafts('intake'))
            self.assertEqual(self.reports.get('intake', 'structured').data.values['presenting_problem'], '작성 도중')
        self.exercise(check)

    def test_new_case_drafts_both_modes_and_first_save_rollback(self):
        async def check():
            screen = self.screen(new=True)
            screen.title.value = '등록 전'
            screen.body.content.value = '자유서식'
            screen.switch('simple')
            screen.body.content.controls['presenting_problem'].value = '간편'
            await screen.keep_and_close()
            self.assertEqual(len(self.cases.summaries(1)), 2)
            again = self.screen(new=True)
            pending = again.autosave.repo
            self.assertEqual(again.history.count, 2)
            for mode in ('legacy_html', 'structured'):
                await again.history.recover(pending.drafts('intake', mode)[0])
            self.assertEqual(again.title.value, '등록 전')
            with patch.object(CaseReportRepository, 'save_in_session', side_effect=ConflictError('충돌')):
                await again.save()
            self.assertEqual(len(self.cases.summaries(1)), 2)
            self.assertEqual(len(pending.drafts('intake')), 2)
            await again.save()
            self.assertFalse(pending.drafts('intake'))
            saved = CaseReportRepository(self.db, again.case)
            self.assertEqual(saved.drafts('intake')[0].html, '자유서식')
            self.assertEqual(saved.get('intake', 'structured').data.values['presenting_problem'], '간편')
            again.switch('legacy_html')
            await again.save()
            self.assertFalse(saved.drafts('intake'))
            self.assertEqual(saved.get('intake', 'legacy_html').html, '자유서식')
            self.assertEqual(len(self.cases.summaries(1)), 3)
        self.exercise(check)

    def test_restore_keeps_editing_and_stale_window_cannot_overwrite(self):
        async def check():
            screen = self.screen()
            stale = self.screen()
            screen.body.content.value = '버전 2'
            await screen.save()
            screen.body.content.value = '버전 3'
            await screen.save()
            await screen.history.restore(self.reports, 2)
            self.assertEqual(screen.body.content.value, '버전 2')
            self.assertFalse(screen.unsaved())
            screen.body.content.value = '새 버전'
            await screen.save()
            stale.body.content.value = '오래된 편집'
            await stale.autosave.flush()
            await stale.save()
            self.assertTrue(stale.conflict)
            self.assertEqual(self.reports.get('intake', 'legacy_html').revision, 5)
            self.assertEqual(self.reports.drafts('intake')[0].html, '오래된 편집')
        self.exercise(check)

    def test_title_only_draft_retired_on_other_mode_save(self):
        async def check():
            screen = self.screen()
            screen.title.value = '변경한 이름'
            await screen.autosave.flush()
            draft, = self.reports.drafts('intake')
            self.assertEqual(draft.case_title, '변경한 이름')
            screen.switch('simple')
            screen.body.content.controls['presenting_problem'].value = '다른 형식에서 저장'
            await screen.save()
            self.assertFalse(self.reports.drafts('intake'))
            self.assertEqual(screen.case.title, '변경한 이름')
            self.assertFalse(self.reports.history('intake', 'legacy_html'))
        self.exercise(check)

    def test_user_template_switch_draft_recovery_and_saved_lock(self):
        from maeumnarae.repositories.journals.case_report_repo import CaseTemplateRepository
        from maeumnarae.services.case_management.intake import INTAKE
        from tests.test_case_templates import sample

        async def check():
            templates = CaseTemplateRepository(self.db)
            record = templates.save(sample().as_input())
            screen = self.screen()
            screen.body.content.value = '자유서식 작업 유지'
            await screen.select_form(record.form())
            self.assertEqual(screen.editor.html, '자유서식 작업 유지')
            self.assertFalse(screen.detail_ids)
            self.assertEqual(screen.editor.data.definition, record.form())
            controls = screen.body.content.controls
            self.assertFalse(screen.body.content.groups['note'].visible)
            controls['choice'].value = 'yes'
            self.assertTrue(screen.body.content.groups['note'].visible)
            controls['note'].value = '작성 중인 값'
            self.assertFalse(screen.can_select())
            await screen.select_form(INTAKE)
            self.assertEqual(screen.body.content.controls['note'].value, '작성 중인 값')
            await screen.autosave.flush()
            screen.dialog.delete()
            templates.delete(record.template_id, 1)
            reopened = self.screen()
            draft, = self.reports.drafts('intake', 'structured')
            await reopened.history.recover(draft)
            self.assertEqual(reopened.editor.data.definition, record.form())
            self.assertFalse(reopened.detail_ids)
            self.assertEqual(reopened.body.content.controls['note'].value, '작성 중인 값')
            reopened.toggle_preview()
            self.assertNotIn('작성 중인 값', reopened.editor.preview())
            reopened.toggle_preview()
            await reopened.save()
            self.assertFalse(reopened.error.text)
            saved = self.screen()
            self.assertFalse(saved.can_select())
            self.assertEqual(saved.editor.data.definition, record.form())
            self.assertEqual(saved.body.content.controls['note'].value, '작성 중인 값')
        self.exercise(check)

    def test_followup_delete_confirmation_and_journal_preservation(self):
        from datetime import datetime, timezone
        from uuid import uuid4

        from maeumnarae.services.case_management.followups import Appointment, PlanDetails
        from maeumnarae.views.journals.case_management.followup_dialog import FollowupDialog

        async def check():
            screen = FollowupDialog(self.db, self.case, lambda: True)
            target = Appointment(starts_at=datetime(2029, 1, 1, tzinfo=timezone.utc), duration_minutes=45)
            item = screen.repo.save(PlanDetails(plan='확인', reminder=True), target, request_key=uuid4())
            await screen.load()
            confirm = 'maeumnarae.views.journals.case_management.followup_dialog.confirm_discard'
            with patch(confirm, new=AsyncMock(return_value=False)):
                await screen.delete(item, '2029.01.01')
            self.assertFalse(screen.changed)
            self.assertIn(item, screen.repo.plans())
            with patch(confirm, new=AsyncMock(return_value=True)):
                await screen.delete(item, '2029.01.01')
            self.assertTrue(screen.changed)
            self.assertNotIn(item, screen.repo.plans())
            self.assertIn(item.journal, screen.repo.available())
        self.exercise(check)

    def test_personal_family_section_saved_and_masked(self):
        from maeumnarae.repositories.journals.case_report_repo import CaseTemplateRepository
        from maeumnarae.services.case_management.templates import TemplateDraft
        from maeumnarae.services.reports.case_print_models import CasePrintRequest, report_document

        draft = TemplateDraft('intake')
        draft.sections.clear()
        draft.data['name'] = '개인 접수'
        draft.insert_section('basic')
        family = draft.insert_section('family')['fields'][0]
        family['label'] = '관계 자료'
        repo = CaseTemplateRepository(self.db)
        repo.set_default('intake', repo.save(draft.validate().as_input()))
        parent = FamilyMember(name='가족표식', relationship='모', lives_together=True)
        StudentRepository(self.db).update_family(1, FamilyInput(family_members=[parent]))

        async def check():
            screen = self.screen()
            screen.switch('detail')
            table = screen.body.content.controls[family['id']]
            self.assertEqual(table.value[0]['member'], '가족표식')
            await screen.import_family()
            self.assertEqual(len(table.value), 1)
            await screen.save()
            self.assertFalse(screen.error.text)
            report = self.reports.get('intake', 'structured')
            self.assertEqual(report.data.values[family['id']][0]['member'], '가족표식')
            for mask in (False, True):
                options = CasePrintRequest(target='intake', mask_personal=mask)
                doc = report_document('intake', report, options)
                self.assertEqual(any('가족표식' in block.body for block in doc.blocks), not mask)
        self.exercise(check)

    def test_custom_sections_link_by_role_instead_of_field_id(self):
        from maeumnarae.services.case_management.templates import BUILTINS, TemplateDraft
        from maeumnarae.views.journals.case_management.report_dialog import new_document

        async def check():
            screen = self.screen('closing')
            draft = TemplateDraft('closing')
            draft.sections.clear()
            draft.data['name'] = '나의 종결'
            for section in BUILTINS['closing'].sections:
                draft.insert_section(section.id)
            form = draft.validate().form('user.custom')
            data, notice = new_document(self.db, self.case, form, self.student)
            self.assertFalse(notice)
            screen.editor.switch('structured')
            screen.replace_form(data)
            screen.body.show()
            screen.show_mode()
            roles = screen.roles
            self.assertIn(self.student.name, data.values[roles['student']])
            self.assertIn(roles['sessions'], data.values)
            self.assertIn('summary', screen.tools.panels)
            self.data.save_goal(CaseGoalInput(goal='목표', evaluation='ten'))
            await screen.tools.goal(self.refs.page('goal')[0], 'goals', ui.label())
            fields = screen.body.content.controls
            self.assertEqual(fields[roles['plans']].value[0]['goal'], '목표')
            self.assertTrue(screen.body.capture())
            await screen.tools.load('summary')
            self.assertTrue(screen.tools.panels['summary'])
        self.exercise(check)

    def test_user_template_management_and_import_review(self):
        from maeumnarae.services.case_management.templates import export_json
        from maeumnarae.views.journals.case_management.template_dialog import TemplateManager
        from tests.test_case_templates import sample

        async def check():
            manager = TemplateManager(self.db)
            manager.listing()
            manager.edit(None, True)
            editor = manager.editor
            self.assertIn('사본', editor.draft.data['name'])
            editor.add_section()
            editor.add_field(editor.draft.sections[-1])
            editor.change_type(editor.selected, 'single')
            fields = editor.draft.sections[-1]['fields']
            editor.move(fields, 1, fields, 0)
            self.assertTrue(fields[0]['choices'])
            await editor.remove(fields, fields[1])
            await manager.review_edit(None, True)
            self.assertEqual(len(manager.repo.list()), 1)
            record, = manager.records
            manager.edit(record)
            manager.editor.draft.data.update(name='바꾼 이름', description='바꾼 설명')
            await manager.review_edit(record, True)
            current, = manager.repo.list()
            self.assertEqual((current.name, current.description, current.template_version), ('바꾼 이름', '바꾼 설명', 2))
            manager.upload()
            event = SimpleNamespace(sender=manager.uploader, file=SimpleNamespace(read=AsyncMock(return_value=b'{}')))
            await manager.receive(event)
            self.assertTrue(manager.message.text)
            template = sample(name='바꾼 이름')
            event.file.read.return_value = export_json(template)
            await manager.receive(event)
            self.assertFalse(manager.message.text)
            self.assertEqual(manager.repo.list(), [current])
            title = next(c for c in manager.review if isinstance(c, ui.input))
            self.assertIn('사본', title.value)
            await manager.accept(template, title)
            self.assertEqual(len(manager.records), 2)
            self.assertIn(current, manager.records)
            self.assertIsNone(manager.repo.default('intake'))
            self.db.lock()
            await manager.write(manager.repo.delete, current.template_id, 2)
            self.assertFalse(manager.live())
        self.exercise(check)
