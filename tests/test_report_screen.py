"""STEP 4~10. 임시 DB와 합성 자료로 화면, 저장 경계와 사례별 읽기를 검증한다."""

import asyncio
from contextlib import closing, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pypdfium2 as pdfium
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

    def test_reference_search_scope_types_session_and_pagination(self):
        from maeumnarae.views.journals.case_management.references import SOURCES, display_text

        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET content_markdown='**합성 본문**',follow_up='추후 확인' WHERE id=1")
            con.execute("UPDATE counseling SET content_markdown='범위 밖' WHERE id<>1")
            con.execute("UPDATE psychological_tests SET content='미연결 검사'")
        student = StudentRepository(self.db).update_family(1, FamilyInput(family_members=[
            FamilyMember(name='가상구성원', relationship='형제', contact='비공개연락처')]))
        self.assertEqual(student.id, self.student.id)
        self.data.save_goal(CaseGoalInput(goal='합성 목표'))
        self.data.save_goal(CaseGoalInput(goal='합성 과제'))
        CaseDataRepository(self.db, self.other).save_goal(CaseGoalInput(goal='범위 밖'))
        for word in ('범위 밖', '비밀표식', '비공개연락처', '미연결 검사'):
            self.assertEqual(self.refs.search(SOURCES, word, display_text), [])
        result = self.refs.search(SOURCES, '합성', display_text)
        self.assertEqual([kind for kind, item in result], ['journal', 'goal', 'goal'])
        self.assertEqual(result[1:2], self.refs.search(SOURCES, '합성', display_text, offset=1, limit=1))
        self.assertEqual(result[1:], self.refs.search(['goal'], '합성', display_text))
        _, journal = result[0]
        self.assertIn('1회기', journal.caption)
        self.assertIn('2026.01.01', journal.caption)
        self.assertEqual(self.refs.page('early'), [journal])
        family, = self.refs.page('family')
        self.assertIn('가상구성원', reference_text(self.refs, family))
        self.assertNotIn('비공개연락처', reference_text(self.refs, family))
        old = self.refs.snapshot(family)
        StudentRepository(self.db).update_family(1, FamilyInput())
        self.assertNotEqual(old, self.refs.snapshot(family))

    def test_journal_search_does_not_fetch_each_record_or_expose_private_notes(self):
        from maeumnarae.views.journals.case_management.references import display_text

        with self.db.session(write=True) as con:
            con.executemany("""INSERT INTO counseling
                (student_id,case_id,starts_at,duration_minutes,category,status,title,content_markdown,
                 follow_up,created_at,updated_at,private_note_html)
                SELECT student_id,case_id,starts_at,45,category,status,?,?,'',created_at,updated_at,'비공개표식'
                FROM counseling WHERE id=1""",
                [(f'기록 {i}', f'**일지** 본문 {i}') for i in range(80)])
            con.execute("UPDATE counseling SET content_markdown='비공개표식' WHERE case_id<>1")
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            self.assertFalse(self.refs.search(['journal'], '비공개표식', display_text))
            con.set_trace_callback(None)
        self.assertEqual(sum('FROM counseling ' in sql for sql in queries), 1)
        self.assertNotIn('private_note_html', ' '.join(queries))
        hits = self.refs.search(['journal'], '일지 본문', display_text, offset=34, limit=3)
        self.assertEqual([item for _, item in hits], self.refs.page('journal', offset=34, limit=3))
        self.assertEqual([item.session for _, item in hits], [47, 46, 45])
        self.assertEqual(reference_text(self.refs, hits[0][1]), '일지 본문 45')

    def test_input_only_updates_dirty_flag_on_transition(self):
        async def check():
            screen = self.screen()
            screen.switch('structured')
            control = screen.body.content.controls['presenting_problem']
            original = control.value
            control.value = '첫 입력'
            self.assertIn('data-unsaved', screen.card.props)
            with patch.object(screen.card, 'update', wraps=screen.card.update) as update:
                for text in ('내용', '내용 추가', '내용 추가 입력'):
                    control.value = text
                update.assert_not_called()
            self.assertIs(control, screen.body.content.controls['presenting_problem'])
            control.value = original
            self.assertNotIn('data-unsaved', screen.card.props)
            self.assertFalse(screen.changed('structured'))
            before = screen.editor.data
            self.assertTrue(screen.body.capture())
            self.assertIs(screen.editor.data, before)
        self.exercise(check)

    def test_reference_focus_preserves_excerpt_and_resets_recent(self):
        self.data.save_goal(CaseGoalInput(goal='목표 표식'))

        async def check():
            view = self.screen()
            view.switch('detail')
            panel = view.references
            fields = view.body.content

            def focus(key, control):
                panel.focused(SimpleNamespace(args={'group': f'c{fields.groups[key].id}', 'control': f'c{control.id}'}))

            focus('client_expectations', fields.controls['client_expectations'])
            item, = panel.repo.page('goal')
            await panel.detail('goal', 0, item)
            self.assertEqual(panel.target.value, 'client_expectations')
            excerpt = next(e for e in panel.region if isinstance(e, ui.textarea))
            excerpt.value = '일부만 선택'
            ticket = panel.request
            focus('presenting_problem', fields.controls['presenting_problem'])
            self.assertEqual(panel.request, ticket)
            self.assertEqual(panel.target.value, 'presenting_problem')
            self.assertEqual(panel.suggestion[1], ('intake', 'early'))
            self.assertEqual(excerpt.value, '일부만 선택')
            fields.controls['family_members'].add()
            cell = next(iter(fields.controls['family_members'].rows.values()))['characteristics']
            focus('family_members', cell)
            self.assertEqual(panel.suggestion[1], ('family', 'journal'))
            self.assertIs(panel.targets()[panel.target.value][1], cell)
            self.assertNotIn(panel.target.value, view.targets())
            await panel.insert(ticket, item, item.title, excerpt, ui.label(), action='cursor')
            self.assertFalse(cell.value)
            self.assertEqual(len(panel.recent), 1)
            panel.reset(self.db, self.other)
            self.assertFalse(panel.current(ticket))
            self.assertFalse(panel.recent)
            self.assertIsNone(panel.target)
            self.assertIsNone(panel.preferred)
        self.exercise(check)

    def test_reference_insert_rechecks_text_and_destination(self):
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET content_markdown='일지 원문' WHERE id=1")

        async def check():
            view = self.screen()
            view.switch('simple')
            panel = view.references
            item, = panel.repo.page('journal')
            snap = panel.repo.snapshot(item)
            await panel.detail('journal', 0, item)
            excerpt = next(e for e in panel.region if isinstance(e, ui.textarea))
            control = view.body.content.controls['presenting_problem']

            async def edit(callback, *args, **kwargs):
                control.value = '나중 입력'
                return callback(*args, **kwargs)

            with patch('nicegui.run.io_bound', edit):
                await panel.insert(panel.request, item, '일지 원문', excerpt, ui.label(), snapshot=snap)
            self.assertEqual(control.value, '나중 입력')
            with self.db.session(write=True) as con:
                con.execute("UPDATE counseling SET content_markdown='수정된 본문' WHERE id=1")
            await panel.insert(panel.request, item, '일지 원문', excerpt, ui.label(), snapshot=snap)
            self.assertEqual(control.value, '나중 입력')
            self.assertIsNone(panel.add)
        self.exercise(check)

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

    def test_writer_controls_by_kind_and_preview(self):
        async def check():
            for kind in ('intake', 'formulation', 'closing'):
                screen = self.screen(kind)
                screen.dialog.open()
                self.assertEqual(hasattr(screen, 'maps_button'), kind != 'closing')
                self.assertEqual(hasattr(screen, 'diagram_button'), kind == 'formulation')
                self.assertEqual(hasattr(screen, 'followup_button'), kind == 'closing')
                self.assertFalse(screen.undo_ai_button.visible)
                self.assertTrue(screen.history.versions.enabled)
                self.assertIn(screen.more, screen.history.versions.ancestors())
                self.assertNotIn(screen.more, screen.save_button.ancestors())
                header = next(e for e in screen.preview_button.ancestors() if 'writer-header' in e.classes)
                icons = {e.icon for e in header.descendants() if isinstance(e, ui.button)}
                self.assertTrue(icons.isdisjoint({'center_focus_strong', 'center_focus_weak', 'format_size'}))
                self.assertFalse(screen.history.keep.visible)
                for mode in ('legacy_html', 'structured'):
                    screen.switch(mode)
                    self.assertEqual(screen.editor.mode, mode)
                    screen.toggle_preview()
                    self.assertEqual(screen.preview_button.text, '작성 화면')
                    self.assertFalse(screen.save_button.enabled)
                    self.assertTrue(screen.save_hint.visible)
                    self.assertFalse(screen.ai_button.enabled)
                    screen.toggle_preview()
                    self.assertEqual(screen.editor.mode, mode)
                    self.assertEqual(screen.preview_button.text, 'PDF 미리보기')
                    self.assertTrue(screen.save_button.enabled)
                    self.assertIn('Ctrl+S', screen.save_hint.text)
                await screen.close()
                self.assertTrue(screen.dialog.submitted.is_set())
        self.exercise(check)

    def test_writer_pdf_uses_live_source_and_keeps_the_editor(self):
        from tests.test_case_management import report

        async def preview(screen):
            writing = screen.body.content
            screen.toggle_preview()
            viewer = screen.viewer
            await viewer.generate()
            self.assertTrue(viewer.content.startswith(b'%PDF-'), viewer.message.text)
            self.assertIn(1, viewer.images)
            with pdfium.PdfDocument(viewer.content) as pdf:
                with closing(pdf[0].get_textpage()) as page:
                    text = page.get_text_bounded()
            viewer.close()
            self.assertFalse(viewer.content or viewer.images)
            self.assertIsNone(screen.viewer)
            self.assertIs(screen.body.content, writing)
            return text

        async def check():
            self.reports.save(CaseReportInput.from_form(filled()))
            original = self.reports.get('intake', 'legacy_html')
            screen = self.screen()
            screen.title.value = '바뀐사례명'
            screen.body.content.value = '<p>미저장자유서술</p>'
            text = await preview(screen)
            self.assertIn('미저장자유서술', text)
            self.assertIn('바뀐사례명', text)
            self.assertNotIn('접수원문', text)
            screen.switch('structured')
            controls = screen.body.content.controls
            controls['method'].value = 'b'
            controls['body'].value = '<b>미저장서식본문</b>'
            text = await preview(screen)
            self.assertIn('미저장서식본문', text)
            for private in ('미저장자유서술', '조건부표식', '작성안내표식'):
                self.assertNotIn(private, text)
            self.assertEqual(self.reports.get('intake', 'legacy_html'), original)
            self.assertEqual(self.reports.get('intake', 'structured').data, filled())
            self.assertEqual(controls['body'].value, '<b>미저장서식본문</b>')
            self.reports.save(report())
            old = self.screen('closing')
            old.switch('structured')
            self.assertIn('현재표식', await preview(old))
            self.assertFalse(old.save_button.enabled)
        self.exercise(check)

    def test_writer_pdf_empty_failure_and_close_while_rendering(self):
        async def check():
            screen = self.screen(new=True)
            screen.toggle_preview()
            await screen.viewer.generate()
            self.assertIn('표시할 내용이 없습니다', screen.viewer.message.text)
            screen.viewer.close()
            screen.body.content.value = '입력유지'
            screen.toggle_preview()
            target = 'maeumnarae.views.journals.case_management.report_pdf.build_case_pdf'
            with patch(target, side_effect=ValueError('민감한 본문')):
                await screen.viewer.generate()
            self.assertNotIn('민감한', screen.viewer.message.text)
            self.assertIn('다시 시도', screen.viewer.message.text)
            screen.viewer.close()
            screen.toggle_preview()
            pending = screen.viewer

            def cancel(snapshot, *, cancelled):
                pending.close()
                return b'late'

            with patch(target, side_effect=cancel) as render:
                await pending.generate()
            self.assertTrue(render.call_args.kwargs['cancelled'].is_set())
            self.assertTrue(pending.closed)
            self.assertFalse(pending.content)
            self.assertEqual(screen.body.content.value, '입력유지')
            self.assertTrue(screen.save_button.enabled)
        self.exercise(check)

    def test_writer_new_case_actions_after_save(self):
        async def check():
            screen = self.screen(new=True)
            self.assertFalse(screen.maps_button.enabled)
            self.assertFalse(screen.history.versions.enabled)
            screen.title.value = '새 상담'
            screen.body.content.value = '접수 내용'
            self.assertTrue(screen.history.keep.visible)
            self.assertIn('미저장', screen.state.text)
            await screen.save()
            self.assertTrue(screen.maps_button.enabled)
            self.assertTrue(screen.history.versions.enabled)
            self.assertFalse(screen.history.keep.visible)
            self.assertIn('저장됨', screen.state.text)
        self.exercise(check)

    def test_review_new_document_and_full_input_do_not_imply_completion(self):
        async def check():
            view = self.screen(new=True)
            self.assertEqual(view.review.button.text, '미작성')
            view.body.content.value = '가상 문서'
            self.assertEqual(view.outline.progress.value, 1)
            self.assertEqual(view.review.button.text, '작성 중')
            view.switch('structured')
            self.assertEqual(view.review.button.text, '미작성')
            view.switch('legacy_html')
            view.review.choose('complete')
            self.assertEqual(view.review.button.text, '작성 완료')
            view.title.value = '가상 사례'
            await view.save()
            self.assertFalse(view.unsaved())
            self.assertEqual(self.cases.summaries(1)[0].report_label('intake'), '작성 완료')
        self.exercise(check)

    def test_review_marks_progress_completion_and_recovery(self):
        self.reports.save(CaseReportInput.from_form(FormData.new(example())))

        async def check():
            screen = self.screen()
            screen.switch('structured')
            fields = {f.id: f for f in screen.editor.data.definition.fields()}
            controls = screen.body.content.controls
            tools, outline = screen.review, screen.outline
            self.assertNotIn('info', tools.flags)
            tools.choose('complete')
            self.assertIn('필수', screen.error.text)
            self.assertEqual(screen.editor.review.state, 'writing')
            self.assertFalse(screen.unsaved())
            with self.assertRaises(ValueError):
                tools.mark(fields['score'], 'na')
            tools.mark(fields['amount'], 'na')
            self.assertEqual(outline.total.text, '전체 2/8 입력됨')
            outline.set_filter('미입력')
            self.assertFalse(outline.buttons['amount'][0].visible)
            controls['amount'].value = 0
            self.assertTrue(outline.status['amount'][0])
            self.assertEqual(outline.total.text, '전체 2/8 입력됨')
            tools.mark(fields['title'], 'later')
            outline.set_filter('검토')
            self.assertTrue(outline.buttons['title'][0].visible)
            self.assertIn('나중에 검토', outline.buttons['title'][0].text)
            self.assertFalse(outline.buttons['amount'][0].visible)
            self.assertTrue(screen.body.content.groups['amount'].visible)
            controls['flag'].value = False
            controls['score'].value = 0
            self.assertEqual(outline.required.text, '필수 3/3 입력됨')
            self.assertEqual(screen.editor.review.state, 'writing')
            tools.choose('review')
            await screen.autosave.flush()
            tools.mark(fields['title'], '')
            self.assertIn('없습니다', outline.empty.text)
            await screen.autosave.flush()
            draft, = self.reports.drafts('intake')
            self.assertEqual(draft.revision, 2)
            self.assertEqual(draft.review.marks, {'amount': 'na'})
            other = self.screen()
            await other.history.recover(draft)
            self.assertEqual(other.editor.review, draft.review)
            self.assertIn('해당 없음', other.outline.buttons['amount'][0].text)
            other.review.choose('complete')
            await other.save()
            saved = self.reports.get('intake', 'structured')
            self.assertEqual(saved.review.state, 'complete')
            self.assertEqual(saved.data.values['amount'], 0)
            other.switch('legacy_html')
            self.assertEqual(other.editor.review.state, 'writing')
            other.switch('structured')
            other.toggle_preview()
            other.toggle_preview()
            self.assertEqual(other.editor.review.state, 'complete')
            other.body.content.controls['amount'].value = 1
            self.assertEqual(other.editor.review.state, 'review')
            await other.save()
            await other.history.restore(self.reports, saved.revision)
            self.assertEqual(other.editor.review, saved.review)
            self.assertFalse(other.unsaved())
        self.exercise(check)

    def test_review_legacy_independent_save_and_status_only_draft(self):
        async def check():
            screen = self.screen()
            original = screen.editor.legacy
            screen.review.choose('complete')
            self.assertTrue(screen.unsaved())
            await screen.autosave.flush()
            draft, = self.reports.drafts('intake')
            self.assertEqual(draft.review.state, 'complete')
            self.assertEqual(draft.html, original.html)
            screen.switch('structured')
            screen.review.choose('review')
            await screen.autosave.flush()
            self.assertEqual(len(self.reports.drafts('intake')), 2)
            screen.switch('legacy_html')
            await screen.save()
            self.assertTrue(screen.changed('structured'))
            self.assertEqual(self.reports.get('intake', 'legacy_html').review.state, 'complete')
            self.assertEqual(screen.editor.legacy.html, original.html)
            screen.title.value = '사례명만 변경'
            self.assertEqual(screen.editor.review.state, 'complete')
            screen.body.content.value = '<b>추가 수정</b>'
            self.assertEqual(screen.editor.review.state, 'review')
            await screen.save()
            await screen.history.restore(self.reports, 2)
            self.assertTrue(screen.changed('structured'))
            self.assertEqual(screen.editor.review.state, 'review')
        self.exercise(check)

    def test_outline_progress_filters_and_field_error(self):
        self.reports.save(CaseReportInput.from_form(FormData.new(example(), linked={'info': '자동 표시'})))

        async def check():
            screen = self.screen()
            screen.switch('structured')
            view, outline = screen.body.content, screen.outline
            fields = view.controls
            self.assertEqual(outline.total.text, '전체 2/9 입력됨')
            self.assertEqual(outline.required.text, '필수 1/3 입력됨')
            self.assertAlmostEqual(outline.progress.value, 2 / 9)
            fields['flag'].value = False  # 일자 표시
            fields['score'].value = 0
            fields['amount'].value = 0
            fields['body'].value = '<div>&nbsp;<br></div>'
            fields['grid'].add({'a': '  '})
            self.assertEqual(outline.total.text, '전체 5/10 입력됨')
            self.assertEqual(outline.required.text, '필수 3/3 입력됨')
            outline.set_filter('미입력')
            self.assertFalse(outline.buttons['info'][0].visible)
            self.assertFalse(outline.buttons['score'][0].visible)
            self.assertTrue(outline.buttons['grid'][0].visible)
            row = next(iter(fields['grid'].rows.values()))
            row['a'].value = '표 내용'
            self.assertFalse(outline.buttons['grid'][0].visible)
            self.assertEqual(outline.total.text, '전체 6/10 입력됨')
            outline.set_filter('필수')
            self.assertFalse(outline.next.enabled)
            self.assertTrue(outline.buttons['flag'][0].visible)
            fields['tags'].value = ['b']
            self.assertTrue(outline.next.enabled)
            self.assertEqual(outline.required.text, '필수 3/4 입력됨')
            fields['detail'].value = '  '
            self.assertEqual(outline.required.text, '필수 3/4 입력됨')
            fields['tags'].value = []
            self.assertEqual(outline.required.text, '필수 3/3 입력됨')
            self.assertIs(screen.body.content, view)
            self.assertTrue(view.groups['amount'].visible)
            fields['amount'].value = 11
            with patch('maeumnarae.views.journals.case_management.report_dialog.jump') as jump:
                await screen.save()
                jump.assert_called_once_with(view.groups['amount'])
            self.assertIn('최댓값 10', screen.field_error.text)
            fields['amount'].value = 0
            self.assertIsNone(screen.field_error)
            await screen.save()
            self.assertFalse(screen.error.text)
        self.exercise(check)

    def test_outline_free_and_linked_only(self):
        form = ReportForm(template_id='only', template_version=1, kind='intake', name='표시용', sections=[
            dict(id='main', title='기본', description='안내', fields=[dict(id='info', type='linked', label='정보')])])
        self.reports.save(CaseReportInput.from_form(FormData.new(form)))

        async def check():
            screen = self.screen()
            outline = screen.outline
            screen.body.content.value = '<p> &nbsp; </p>'
            self.assertEqual(outline.total.text, '전체 0/1 입력됨')
            outline.set_filter('미입력')
            screen.body.content.value = '<b>본문</b>'
            self.assertFalse(outline.next.enabled)
            self.assertIn('미입력 항목이 없습니다', outline.empty.text)
            screen.switch('structured')
            self.assertEqual(outline.progress.value, 0)
            self.assertEqual(outline.total.text, '입력 대상 없음')
            self.assertFalse(outline.next.enabled)
            outline.set_filter('필수')
            self.assertIn('필수 항목이 없습니다', outline.empty.text)
            self.assertTrue(all(not block.visible for block in outline.sections))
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
            self.assertEqual(screen.state.text, '저장 실패')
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
            self.assertIn('미저장', screen.state.text)
            self.assertFalse(screen.dialog.submitted.is_set())
            await screen.save()
            await screen.save()
            self.assertEqual(self.reports.get('closing', 'legacy_html').revision, 3)
            self.assertRegex(screen.state.text, r'^\d\d:\d\d 저장됨$')
            self.assertFalse(screen.autosave.label.text)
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
            simple = screen.outline.total.text
            screen.switch('detail')
            self.assertNotEqual(screen.outline.total.text, simple)
            screen.switch('simple')
            self.assertEqual(screen.outline.total.text, simple)
            self.assertIs(screen.body.content, view)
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

    def test_goal_dialog_reentry_releases_controls_and_preserves_dirty_forms(self):
        from maeumnarae.core.case_models import GoalReviewInput
        goal = self.data.save_goal(CaseGoalInput(goal='긴' * 2000, evaluation='ten'))
        self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                              evaluator='client', score=0, change='변' * 20000))

        async def check():
            view = self.journal_view()
            client = ui.context.client

            def resources():
                elements = list(client.elements.values())
                return len(elements), sum(len(e._event_listeners) for e in elements)

            def charts():
                return sum(isinstance(e, ui.echart) for e in client.elements.values())

            async def open_goals():
                with client.content:
                    await view.open_goals()

            initial = resources()
            for _ in range(3):
                task = asyncio.create_task(open_goals())
                await asyncio.sleep(0)
                screen = view.report_dialog
                self.assertEqual(charts(), 0)
                cards = resources()
                await screen.select(goal.id)
                self.assertEqual(charts(), 1)
                await screen.load()
                self.assertEqual(charts(), 0)
                self.assertEqual(resources(), cards)
                await screen.edit(goal)
                screen.change_action.value = 'subgoal'
                screen.editor.fields['goal'].value = '작성 중'
                screen.change_action.value = 'edit'
                with patch('maeumnarae.views.journals.case_management.goal_dialog.confirm_discard',
                           return_value=False) as confirm:
                    await screen.cancel(goal.id)
                    confirm.assert_awaited_once()
                screen.change_action.value = 'subgoal'
                self.assertEqual(screen.editor.fields['goal'].value, '작성 중')
                with patch('maeumnarae.views.journals.case_management.goal_dialog.confirm_discard',
                           return_value=True):
                    await screen.cancel(goal.id)
                screen.review(goal)
                await screen.save()
                self.assertTrue(screen.error.text)
                self.assertEqual(len(self.data.reviews(goal.id)), 1)
                await screen.cancel(goal.id)
                screen.dialog.submit(None)
                await task
                self.assertEqual(resources(), initial)
        self.exercise(check)

    def test_goal_cards_groups_lazy_detail_and_status(self):
        from maeumnarae.core.case_models import GoalReviewInput
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog

        goals = [self.data.save_goal(CaseGoalInput(goal=status, status=status, evaluation='ten',
                                                  target='0', direction='lower', desired_change='긴장 줄이기',
                                                  review_on='2027-01-15'))
                 for status in ('active', 'planned', 'paused', 'revised', 'achieved', 'ended')]
        goal = goals[0]
        for who, score in [('client', 7), ('counselor', 5), ('client', 0), ('client', None)]:
            self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01', counseling_id=1,
                                                  evaluator=who, score=score, notes='상세 근거만'))

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            with patch.object(screen.repo, 'goal_detail', wraps=screen.repo.goal_detail) as read:
                await screen.load()
                read.assert_not_called()
                self.assertIn('overflow-auto', screen.body.classes)
                self.assertNotIn(screen.close, screen.body.descendants())
                self.assertEqual([e.text for e in screen.toolbar.descendants() if isinstance(e, ui.button)],
                                 ['목표 추가'])
                self.assertEqual(list(screen.cards), [g.id for g in goals])
                self.assertFalse(any(isinstance(e, (ui.select, ui.echart)) for e in screen.body.descendants()))
                archive, = [e for e in screen.body.descendants() if isinstance(e, ui.expansion)]
                self.assertFalse(archive.value)
                labels = '\n'.join(e.text for e in screen.dialog.descendants() if isinstance(e, ui.label))
                for text in ('진행 중 1개 · 달성 1개', '원하는 변화 · 긴장 줄이기', '내담자 자기평가 · 7점 → 0점',
                             '상담자 평가 · 5점', '7점 감소 · 개선 방향', '1회기', '목표 수준 · 0점',
                             '검토 예정일 · 2027-01-15', '아직 평가 기록이 없습니다.'):
                    self.assertIn(text, labels)
                self.assertNotIn('상세 근거만', labels)
                for g in goals:
                    items = [e.text for e in screen.cards[g.id].descendants() if isinstance(e, ui.item_section)]
                    self.assertEqual('목표 삭제' in items, g != goal)
                    buttons = [e.text for e in screen.cards[g.id].descendants() if isinstance(e, ui.button)]
                    self.assertTrue({'평가 기록', '상세 보기', '목표 수정', '상태 변경'} <= set(buttons))
                await screen.select(goal.id)
                read.assert_called_once_with(goal.id)
                chart, = [e for e in screen.body.descendants() if isinstance(e, ui.echart)]
                self.assertEqual(len(chart.options['series']), 2)
                self.assertTrue(any(isinstance(e, ui.label) and '상세 근거만' in e.text
                                    for e in screen.body.descendants()))
            await screen.load(goal.id)
            await screen.change_status(goal, 'achieved')
            self.assertTrue(screen.changed and screen.archive_open)
            self.assertIn('selected-goal', screen.cards[goal.id].classes)
            self.assertEqual(self.data.goals()[0].status, 'achieved')
            self.assertEqual(len(self.data.reviews(goal.id)), 4)
            await screen.change_status(goal, 'ended')
            self.assertTrue(screen.error.text)
            self.assertEqual(self.data.goals()[0].status, 'achieved')
            with patch('maeumnarae.views.journals.case_management.goal_dialog.confirm_discard',
                       new=AsyncMock(side_effect=[False, True])):
                await screen.delete(goals[1])
                self.assertIn(goals[1].id, screen.cards)
                await screen.delete(goals[1])
                self.assertNotIn(goals[1].id, screen.cards)
        self.exercise(check)

    def test_goal_templates_preview_filter_cancel_and_apply(self):
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.edit()
            form = screen.editor
            f = form.fields
            f['goal'].value = '기존 목표'
            f['baseline'].value = '시작 수준'
            f['target'].value = '0'
            f['review_on'].value = '2026-05-01'
            f['set_on'].value = '2026-02-01'
            f['desired_change'].value = '개별 호소'
            before = form.input_state()
            task = asyncio.create_task(screen.open_templates(False))
            await asyncio.sleep(0)
            library = screen.templates
            self.assertTrue(library.dialog.value)
            library.kind.value = 'mine'
            self.assertFalse(library.load_button.enabled)
            library.kind.value = 'default'
            library.area.value = '불안과 긴장'
            self.assertEqual(len(library.choice.options), 2)
            library.search.value = '발표'
            self.assertEqual(len(library.choice.options), 1)
            item = library.items[library.choice.value]
            labels = [e.text for e in library.preview.descendants() if isinstance(e, ui.label)]
            self.assertIn(item.goal, labels)
            self.assertTrue(any(item.intervention in text for text in labels))
            self.assertEqual(form.input_state(), before)
            with patch('maeumnarae.views.journals.case_management.goal_templates.confirm_discard',
                       new=AsyncMock(side_effect=[False, True])) as confirm:
                await library.apply()
                self.assertEqual(form.input_state(), before)
                self.assertTrue(library.dialog.value)
                await library.apply()
                self.assertEqual(confirm.await_count, 2)
            await task
            self.assertFalse(self.data.goals())
            for key in ('goal', 'indicator', 'intervention', 'direction', 'evaluation'):
                self.assertEqual(f[key].value, getattr(item, key))
            self.assertTrue(form.details.value)
            self.assertEqual((f['baseline'].value, f['target'].value, f['set_on'].value, f['review_on'].value),
                             ('시작 수준', '0', '2026-02-01', '2026-05-01'))
            self.assertEqual(f['desired_change'].value, '개별 호소')
            f['goal'].value = '내가 정한 목표'
            await screen.save()
            saved, = self.data.goals()
            self.assertEqual((saved.goal, saved.direction, saved.target), ('내가 정한 목표', 'lower', '0'))
            self.assertNotEqual(item.goal, saved.goal)
        self.exercise(check)

    def test_goal_templates_keep_binary_target_and_ignore_stale_dialog(self):
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.edit()
            editor = screen.editor
            editor.fields['evaluation'].value = 'binary'
            editor.binary.value = 0
            task = asyncio.create_task(screen.open_templates(False))
            await asyncio.sleep(0)
            library = screen.templates
            self.assertFalse(library.use_method.value)
            with patch('maeumnarae.views.journals.case_management.goal_templates.confirm_discard',
                       new=AsyncMock(return_value=True)):
                await library.apply()
            await task
            self.assertEqual((editor.read().evaluation, editor.read().target), ('binary', '0'))
            before = editor.input_state()
            task = asyncio.create_task(screen.open_templates(False))
            await asyncio.sleep(0)
            library = screen.templates
            screen.ticket += 1
            await library.apply()
            self.assertEqual(before, editor.input_state())
            library.dialog.close()
            await task
        self.exercise(check)

    def test_goal_templates_privacy_copy_edit_delete_and_independence(self):
        from maeumnarae.repositories.journals.case_report_repo import GoalTemplateRepository
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog

        repo = GoalTemplateRepository(self.db)
        goal = self.data.save_goal(CaseGoalInput(goal='학생이름 표식', indicator='학번 표식', intervention='상담일지 표식',
                                                evaluation='ten', direction='lower', target='7',
                                                desired_change='호소 표식', evidence='평가 표식'))

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.edit(goal)
            task = asyncio.create_task(screen.open_templates(True))
            await asyncio.sleep(0)
            library = screen.templates
            fields = library.fields
            self.assertFalse(any(fields[k].value for k in ('name', 'goal', 'indicator', 'intervention')))
            self.assertEqual((fields['evaluation'].value, fields['direction'].value), ('ten', 'lower'))
            self.assertFalse(library.save_button.enabled)
            fields['name'].value = '내 연습'
            library.take('goal')
            self.assertEqual(fields['goal'].value, goal.goal)
            library.checked.value = True
            fields['goal'].value = '일반 연습'
            self.assertFalse(library.checked.value)
            await library.save()
            self.assertFalse(repo.list())
            library.checked.value = True
            await library.save()
            await task
            saved, = repo.list()
            self.assertNotIn('표식', saved.model_dump_json())
            self.assertEqual(screen.editor.read().goal, goal.goal)
            await screen.edit()
            task = asyncio.create_task(screen.open_templates(False))
            await asyncio.sleep(0)
            library = screen.templates
            library.kind.value = 'mine'
            library.edit(saved, copy=True)
            library.fields['name'].value = '복제 서식'
            library.checked.value = True
            await library.save()
            copied = library.items[library.choice.value]
            self.assertNotEqual(copied.template_id, saved.template_id)
            library.edit(copied)
            library.fields['goal'].value = '수정된 연습'
            library.checked.value = True
            await library.save()
            updated = library.items[library.choice.value]
            self.assertEqual(updated.template_version, 2)
            with patch('maeumnarae.views.journals.case_management.goal_templates.confirm_discard',
                       new=AsyncMock(side_effect=[False, True])):
                await library.delete(saved)
                self.assertEqual(len(repo.list()), 2)
                await library.delete(saved)
            self.assertEqual(repo.list(), [updated])
            with patch('maeumnarae.views.journals.case_management.goal_templates.confirm_discard',
                       new=AsyncMock()) as confirm:
                await library.apply()
                confirm.assert_not_awaited()
            await task
            await screen.save()
            repo.delete(updated)
            first, second = self.data.goals()
            self.assertEqual(first, goal)
            self.assertEqual(second.goal, '수정된 연습')
            self.assertFalse(second.baseline or second.target)
            self.assertFalse(self.data.goal_detail(first.id)[0].changes)
        self.exercise(check)

    def test_goal_change_modes_and_history_preserve_reviews(self):
        from maeumnarae.core.case_models import GoalReviewInput
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog

        goal = self.data.save_goal(CaseGoalInput(goal='손 들기', evaluation='ten', direction='higher', target='7'))
        prior = self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                     evaluator='client', counseling_id=1, score=0))

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.select(goal.id)
            screen.detail.show_changes()
            self.assertIn('저장된 변경 이력이 없습니다.', [e.text for e in screen.detail.change_list.descendants()
                                                      if isinstance(e, ui.label)])
            await screen.edit(goal)
            self.assertEqual(screen.change_action.value, 'edit')
            screen.editor.fields['goal'].value = '발표하기'
            screen.editor.fields['target'].value = '9'
            screen.reason.value = '학생과 재합의'
            screen.change_action.value = 'successor'
            self.assertFalse(screen.editor.fields['goal'].value)
            screen.editor.fields['goal'].value = '새 초안'
            screen.change_action.value = 'edit'
            self.assertEqual(screen.editor.fields['goal'].value, '발표하기')
            self.assertEqual(screen.reason.value, '학생과 재합의')
            with patch.object(screen.repo, 'save_goal', side_effect=ConflictError('충돌')):
                await screen.save()
            self.assertTrue(screen.error.text)
            self.assertEqual(screen.reason.value, '학생과 재합의')
            await screen.save()
            revised, = self.data.goals()
            await screen.select(goal.id)
            detail = screen.detail
            self.assertFalse(detail.change_panel.value)
            self.assertEqual(detail.chart.options['series'][0]['markLine']['data'], [{'yAxis': 7}])
            self.assertTrue(any(isinstance(e, ui.label) and '최근 평가 기준 수정' in e.text
                                for e in detail.summary.descendants()))
            detail.show_changes()
            item, = [e for e in detail.change_list.descendants() if isinstance(e, ui.expansion)]
            self.assertIn('평가 기준 변경', item.props['label'])
            self.assertIn('목표 수준', item.props['caption'])
            text = next(e.text for e in item.descendants() if isinstance(e, ui.label))
            for part in ('변경 전 · 손 들기', '변경 후 · 발표하기', '7 → 9', '학생과 재합의'):
                self.assertIn(part, text)
            await screen.edit(revised)
            screen.change_action.value = 'subgoal'
            screen.editor.fields['goal'].value = '친구와 연습'
            screen.change_action.value = 'edit'
            screen.change_action.value = 'subgoal'
            self.assertEqual(screen.editor.fields['goal'].value, '친구와 연습')
            await screen.save()
            parent, child = self.data.goals()
            self.assertEqual(parent, revised)
            await screen.edit(parent)
            screen.change_action.value = 'successor'
            screen.reason.value = '활동 변경'
            screen.editor.fields['goal'].value = '발표 후 질문받기'
            await screen.save()
            ended, _, new = self.data.goals()
            self.assertEqual(ended.status, 'ended')
            for key, buttons in [(ended.id, {'세부 목표 보기', '후속 목표 보기'}),
                                 (new.id, {'이전 목표 보기'}), (child.id, {'상위 목표 보기'})]:
                await screen.select(key)
                screen.detail.show_changes()
                self.assertTrue(buttons <= {e.text for e in screen.detail.change_list.descendants()
                                             if isinstance(e, ui.button)})
            await screen.change_status(child, 'active', reason='시작')
            self.assertEqual(self.data.goal_detail(child.id)[0].changes[0].reason, '시작')
            self.assertEqual(self.data.reviews(ended.id), [prior])
            self.assertFalse(self.data.reviews(new.id))
        self.exercise(check)

    def test_goal_timeline_point_id_paging_and_journal_scope(self):
        from datetime import timedelta
        from maeumnarae.core.case_models import GoalReviewInput
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog

        goal = self.data.save_goal(CaseGoalInput(goal='긴장', evaluation='ten', direction='lower', target='0'))
        journals = CounselingRepository(self.db)
        first = journals.get(1)
        with self.db.session(write=True) as con:
            con.execute("UPDATE counseling SET content_markdown='일지 표식',follow_up='후속 표식' WHERE id=1")

        def review(entry, score, who='client'):
            return self.data.save_review(GoalReviewInput(
                goal_id=goal.id, reviewed_on=entry.starts_at.date(), counseling_id=entry.id,
                evaluator=who, score=score, notes='<script>근거</script>', intervention='개입 표식',
                change='변화 표식', next_plan='다음 계획'))

        original = review(first, 8)
        counselor = review(first, 8, 'counselor')
        repeated = review(first, 6)
        for day in range(1, 14):
            entry = journals.create(first.model_copy(update={'starts_at': first.starts_at + timedelta(days=day)}))
            if day != 1:
                review(entry, None if day == 2 else 0)

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.select(goal.id)
            detail = screen.detail
            chart = detail.chart
            options = chart.options
            self.assertNotIn('<script>', str(options))
            self.assertEqual(options['legend']['selectedMode'], 'multiple')
            self.assertEqual(options['tooltip']['renderMode'], 'richText')
            self.assertIn('dataZoom', options)
            client, teacher = options['series']
            self.assertNotEqual(client['lineStyle'], teacher['lineStyle'])
            self.assertNotEqual(client['itemStyle'], teacher['itemStyle'])
            self.assertEqual(client['markLine']['data'], [{'yAxis': 0}])
            self.assertNotEqual(client['data'][0]['symbolOffset'], teacher['data'][0]['symbolOffset'])
            self.assertEqual(client['data'][2:4], [None, None])
            self.assertIn('2회기', options['xAxis']['data'][2])
            self.assertEqual(client['data'][-1]['value'], 0)
            for i in (0, -1):
                self.assertGreater(client['data'][i]['symbolSize'], client['data'][1]['symbolSize'])
            labels = [e.text for e in detail.summary.descendants() if isinstance(e, ui.label)]
            for label in ('초기 평가', '최근 평가', '최근 평가일', '8점 감소 · 개선 방향', '0점', '2026-01-14'):
                self.assertIn(label, labels)
            self.assertEqual(sum(isinstance(e, ui.expansion) for e in detail.timeline.descendants()), 10)
            listener, = [e for e in chart._event_listeners.values() if e.type == 'componentClick']

            def click(series, index):
                line = options['series'][series]
                data = line['data'][index]
                listener.handler(SimpleNamespace(args=dict(
                    componentType='series', seriesType='line', seriesIndex=series, seriesName=line['name'],
                    name=options['xAxis']['data'][index], dataIndex=index, data=data, value=data and data['value'])))

            click(0, 2)
            self.assertIsNone(detail.selected)
            for series, index, record in [(0, 0, original), (0, 1, repeated), (1, 0, counselor)]:
                click(series, index)
                self.assertEqual((detail.offset, detail.selected), (10, record.id))
                item, = [e for e in detail.timeline.descendants() if isinstance(e, ui.expansion) and e.value]
                self.assertIn('app-primary-border', item.classes)
                text = next(e.text for e in item.descendants() if isinstance(e, ui.label))
                for part in ('개입 표식', '변화 표식', '다음 계획', '<script>근거</script>'):
                    self.assertIn(part, text)
            point = detail.history.records[1]
            with self.assertRaises(NotFoundError):
                CaseDataRepository(self.db, self.other).linked_journal(point)
            task = asyncio.create_task(detail.open_journal(point))
            await asyncio.sleep(0)
            reader = detail.reader
            self.assertTrue(reader.value)
            await detail.open_journal(point)
            self.assertIs(detail.reader, reader)
            text = ' '.join(e.text for e in reader.descendants() if isinstance(e, ui.label))
            self.assertIn('읽기 전용', text)
            self.assertIn('일지 표식', text)
            self.assertIn('후속 표식', text)
            self.assertNotIn('비밀표식', text)
            reader.submit(None)
            await task
            self.assertEqual(detail.selected, counselor.id)
            journals.delete(1)
            with self.assertRaises(NotFoundError):
                self.data.linked_journal(point)
            await screen.load()
            click(0, 0)
            self.assertEqual(detail.selected, counselor.id)
        self.exercise(check)

    def test_goal_detail_criteria_switch_narrative_and_standalone(self):
        from maeumnarae.core.case_models import GoalReviewInput
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog
        from maeumnarae.views.journals.case_management.goal_progress import chart_options

        goal = self.data.save_goal(CaseGoalInput(goal='발표', evaluation='frequency', scale='주', target='4'))
        for method, scale, scores in [('frequency', '주', [2, 4]), ('frequency', '하루', [1]),
                                      ('frequency', '주', [0]), ('binary', '', [0, 1]),
                                      ('narrative', '', [None, None])]:
            goal = self.data.save_goal(CaseGoalInput(goal='발표', evaluation=method, scale=scale,
                                                      target='4' if scale else ''), goal.id, revision=goal.revision)
            for i, score in enumerate(scores):
                self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01', evaluator='other',
                                                      score=score, notes=['처음 관찰', '최근 관찰'][i],
                                                      change='혼자서 발표함' if i else ''))

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.select(goal.id)
            detail = screen.detail
            self.assertEqual(len(detail.periods), 5)
            self.assertIsNone(detail.chart)
            labels = [e.text for e in detail.summary.descendants() if isinstance(e, ui.label)]
            self.assertIn('처음 관찰', labels)
            self.assertIn('최근 관찰', labels)
            self.assertIn('혼자서 발표함', labels)
            self.assertTrue(all('회기 외 평가' in e.props['label'] for e in detail.timeline.descendants()
                                if isinstance(e, ui.expansion)))
            self.assertFalse(any(isinstance(e, ui.button) and e.text == '연결된 상담일지 보기'
                                 for e in detail.timeline.descendants()))
            with self.assertRaises(ValueError):
                chart_options(detail.periods[-1])
            with self.assertRaises(ValueError):
                chart_options(detail.periods[0] + detail.periods[1])
            detail.choose(3)
            old = detail.chart
            self.assertEqual(old.options['series'][0]['step'], 'end')
            self.assertEqual(old.options['yAxis']['interval'], 1)
            self.assertIn('미달성 → 달성', [e.text for e in detail.summary.descendants() if isinstance(e, ui.label)])
            detail.choose(0)
            self.assertTrue(old.is_deleted)
            self.assertEqual(sum(isinstance(e, ui.echart) for e in screen.body.descendants()), 1)
            self.assertEqual([d['value'] for d in detail.chart.options['series'][0]['data']], [2, 4])
            self.assertIn('주 4회', [e.text for e in detail.summary.descendants() if isinstance(e, ui.label)])
            detail.inspect(SimpleNamespace(sender=old, series_index=0, data_index=0))
            self.assertIsNone(detail.selected)
        self.exercise(check)

    def test_goal_card_previews_batched_separate_current_criteria(self):
        from maeumnarae.core.case_models import GoalReviewInput

        def record(goal, score=None, **values):
            self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                  evaluator='client', score=score, **values))

        frequency = self.data.save_goal(CaseGoalInput(goal='연습', evaluation='frequency', scale='주'))
        record(frequency, 10)
        frequency = self.data.save_goal(frequency.model_copy(update={'direction': 'higher'}),
                                        frequency.id, revision=frequency.revision)
        record(frequency, 2)
        record(frequency, 4)
        binary = self.data.save_goal(CaseGoalInput(goal='단계', evaluation='binary'))
        record(binary, 0)
        record(binary, 1)
        narrative = self.data.save_goal(CaseGoalInput(goal='표현', evaluation='narrative'))
        record(narrative, notes='첫 평가')
        record(narrative, notes='최근 평가' * 500, change='먼저 인사함', next_plan='다음 계획')
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            cards = self.data.goal_cards()
            con.set_trace_callback(None)
        self.assertEqual(len(queries), 3)
        self.assertNotIn('r.*', queries[-1])
        self.assertNotIn('next_plan', queries[-1])
        first, second, third = (' '.join(card.lines) for card in cards)
        self.assertIn('주 2회 → 주 4회', first)
        self.assertNotIn('10회', first)
        self.assertIn('미달성 → 달성', second)
        self.assertIn('먼저 인사함', third)
        self.assertIn('최근 평가', third)
        self.assertNotIn('첫 평가', third)
        self.assertLess(len(third), 200)
        self.assertEqual(self.data.goal_history(narrative.id).records[-1].review.notes, '최근 평가' * 500)

    def test_goal_quick_save_details_errors_and_reference(self):
        from maeumnarae.services.case_management.formulation import FORMULATION_V1
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog
        form = FormData.new(FORMULATION_V1).updated(dict(goals='참고할 계획'))
        self.reports.save(CaseReportInput.from_form(form))

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.edit()
            editor = screen.editor
            f = editor.fields
            self.assertFalse(editor.details.value)
            self.assertFalse(any(f[k].visible for k in ('scale_min', 'scale_max', 'direction', 'scale')))
            await screen.save()
            self.assertTrue(f['goal'].error)
            f['goal'].value = '발표하기'
            await screen.save()
            goal, = self.data.goals()
            self.assertEqual((goal.goal, goal.status, goal.evaluation, goal.agreed_goal),
                             ('발표하기', 'planned', 'narrative', ''))
            await screen.edit(goal)
            editor = screen.editor
            self.assertIn('참고할 계획', [e.text for e in screen.body.descendants() if isinstance(e, ui.label)])
            editor.details.open()
            f = editor.fields
            f['agreed_goal'].value = '주 1회 자원하기'
            f['method'].value = '담임 관찰'
            f['review_on'].value = '2027-02-30'
            editor.details.close()
            await screen.save()
            self.assertTrue(editor.details.value)
            self.assertTrue(f['review_on'].error)
            self.assertEqual(self.data.goals(), [goal])
            f['review_on'].value = '2027-02-28'
            editor.details.close()
            await screen.save()
            edited, = self.data.goals()
            await screen.edit(edited)
            self.assertFalse(screen.editor.details.value)
            self.assertIn('입력한 내용', screen.editor.details.text)
            self.assertEqual((edited.goal, edited.agreed_goal, edited.method), ('발표하기', '주 1회 자원하기', '담임 관찰'))
        self.exercise(check)

    def test_goal_method_switch_preserves_inputs_and_review_criteria(self):
        from maeumnarae.core.case_models import GoalReviewInput
        from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog
        goal = self.data.save_goal(CaseGoalInput(goal='발표', evaluation='ten', position=4))
        review = self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                      evaluator='client', score=0))

        async def check():
            screen = GoalDialog(self.db, self.case, lambda: True)
            await screen.edit(goal)
            editor = screen.editor
            f = editor.fields
            self.assertIsNone(editor.read().direction)
            f['evaluation'].value = 'custom'
            self.assertTrue(f['scale_min'].visible)
            f['scale_min'].value = '3'
            f['scale_max'].value = '2'
            await screen.save()
            self.assertTrue(f['scale_max'].error)
            f['evaluation'].value = 'binary'
            self.assertTrue(editor.binary.visible)
            self.assertFalse(f['target'].visible)
            editor.binary.value = 0
            self.assertEqual(editor.read().target, '0')
            f['evaluation'].value = 'frequency'
            self.assertFalse(f['scale_min'].visible)
            self.assertEqual(f['scale_min'].value, '3')
            self.assertIn('관찰 기간', f['scale'].label)
            self.assertIn('회', f['target'].label)
            f['scale'].value = '일주일'
            f['target'].value = '-1'
            await screen.save()
            self.assertTrue(f['target'].error)
            f['target'].value = '2'
            await screen.save()
            saved, = self.data.goals()
            self.assertEqual((saved.evaluation, saved.scale, saved.position), ('frequency', '일주일', 4))
            self.assertEqual(self.data.reviews(goal.id), [review])
            legacy = self.data.save_goal(CaseGoalInput(goal='기존', scale='주간', target='두 번'))
            await screen.edit(legacy)
            self.assertEqual(screen.editor.read(), CaseGoalInput(goal='기존', scale='주간', target='두 번'))
        self.exercise(check)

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
            screen.review(goal)
            screen.editor.fields['score'].value = '1'
            screen.editor.fields['evaluator'].value = 'other'
            await screen.save()
            labels = [e.text for e in screen.content.descendants() if isinstance(e, ui.label)]
            self.assertIn('초기 대비 2점 감소 · 개선 방향', labels)
            self.assertEqual(self.data.goals()[0].status, 'planned')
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

    def journal_view(self):
        view = CounselingView(StudentRepository(self.db), CounselingRepository(self.db))
        view.build()
        view.selected = self.student
        view.selected_case = self.case
        view.refresh_summaries = view.load_logs = AsyncMock()
        return view

    async def open_journal(self, view, entry_id=None):
        callbacks = []
        register = ui.button.on_click

        def capture(button, callback):
            if button.text == '일지 저장':
                callbacks.append(callback)
            return register(button, callback)

        with patch.object(ui.button, 'on_click', capture):
            await view.open_editor(entry_id)
        return callbacks[0]

    def test_optional_journal_goals_save_reopen_and_edit(self):
        first = self.data.save_goal(CaseGoalInput(goal='첫 목표', evaluation='ten'))
        second = self.data.save_goal(CaseGoalInput(goal='둘째 목표', evaluation='narrative'))

        async def check():
            view = self.journal_view()
            save = await self.open_journal(view)
            panel = view.journal_goals
            self.assertTrue(panel.panel.value and panel.loaded)
            first_row, second_row = panel.rows
            self.assertEqual(list(first_row.fields['score'].options), list(range(11)))
            first_row.details.open()
            first_row.details.close()
            panel.panel.close()
            panel.panel.open()
            self.assertFalse(view.editor_dirty())
            await save()
            self.assertIsNotNone(panel.entry)
            self.assertFalse(self.data.reviews(first.id))
            panel.add_another(first.id)
            self.assertFalse(view.editor_dirty())
            panel.rows[0].fields['score'].value = 0
            panel.rows[1].fields['change'].value = '점수 없이 변화만'
            panel.rows[1].details.open()
            self.assertIn(panel.rows[1].fields['change'], panel.rows[1].details.descendants())
            panel.rows[1].details.close()
            self.assertEqual(panel.rows[1].fields['change'].value, '점수 없이 변화만')
            panel.rows[2].fields['evaluator'].value = 'counselor'
            panel.rows[2].fields['score'].value = 7
            self.assertTrue(view.editor_dirty())
            new = self.data.save_goal(CaseGoalInput(goal='추가한 목표', evaluation='narrative'))
            await panel.reload()
            self.assertIn(new.id, panel.choice.options)
            self.assertEqual(len(panel.rows), 4)
            await save()  # 0점에도 평가 주체가 필요하다.
            self.assertFalse(self.data.reviews(first.id))
            self.assertEqual(panel.rows[0].fields['score'].value, 0)
            panel.rows[0].fields['evaluator'].value = 'client'
            await save()
            self.assertFalse(view.editor_dirty())
            self.assertFalse(self.data.reviews(new.id))
            self.assertEqual(self.data.reviews(second.id)[0].change, '점수 없이 변화만')
            self.assertIsNone(self.data.reviews(second.id)[0].score)
            save = await self.open_journal(view, panel.entry.id)
            rows = view.journal_goals.rows
            self.assertEqual([r.fields['evaluator'].value for r in rows], ['client', None, 'counselor', None])
            self.assertEqual(rows[0].fields['score'].value, 0)
            rows[0].fields['score'].value = 2
            await save()
            await save()
            self.assertEqual([r.score for r in self.data.reviews(first.id)], [7, 2])
            self.assertFalse(view.editor_dirty())
        self.exercise(check)

    def test_journal_goal_register_without_leaving_editor(self):
        async def check():
            view = self.journal_view()
            save = await self.open_journal(view)
            panel = view.journal_goals
            self.assertFalse(panel.rows)
            self.assertTrue(any(isinstance(e, ui.button) and e.text == '상담 목표 등록'
                                for e in panel.body.descendants()))
            view.editor_fields['follow_up'].value = '작성 중'
            async def register():
                with panel.body:
                    await panel.add_goal()

            task = asyncio.create_task(register())
            await asyncio.sleep(0)
            dialog = view.report_dialog
            self.assertTrue(dialog.dialog.value)
            dialog.editor.fields['goal'].value = '새 목표'
            await dialog.save()
            await task
            row, = panel.rows
            self.assertEqual(row.goal.status, 'planned')
            self.assertEqual(view.editor_fields['follow_up'].value, '작성 중')
            self.assertFalse(panel.changed())
            panel.cancel(row)
            self.assertFalse(panel.rows)
            panel.choice.value = row.goal.id
            panel.add_selected()
            panel.rows[0].addressed.value = True
            await save()
            review, = self.data.reviews(row.goal.id)
            self.assertEqual((review.score, review.evaluator, review.notes), (None, 'unknown', ''))
            self.assertEqual(panel.entry.follow_up, '작성 중')
        self.exercise(check)

    def test_journal_goal_inputs_cancel_and_large_ranges(self):
        for method, opts in [('custom', dict(scale_min=-2, scale_max=3)),
                             ('custom', dict(scale_min=-2147483648, scale_max=2147483647)),
                             ('frequency', dict(scale='주간')), ('binary', {}), ('legacy', {})]:
            self.data.save_goal(CaseGoalInput(goal=method, evaluation=method, **opts))

        async def check():
            view = self.journal_view()
            save = await self.open_journal(view)
            panel = view.journal_goals
            small, large, frequency, binary, legacy = panel.rows
            self.assertEqual(list(small.fields['score'].options), list(range(-2, 4)))
            self.assertIsInstance(large.fields['score'], ui.input)
            self.assertIsInstance(legacy.fields['score'], ui.input)
            self.assertTrue(any(isinstance(e, ui.label) and '주간' in e.text
                                for e in frequency.section.descendants()))
            frequency.adjust(-1)
            self.assertFalse(panel.changed())
            frequency.adjust(1)
            self.assertEqual(frequency.fields['score'].value, '1')
            frequency.adjust(-1)
            self.assertEqual(frequency.fields['score'].value, '0')
            panel.cancel(frequency)
            self.assertFalse(view.editor_dirty())
            small.fields['evaluator'].value = 'other'
            small.fields['score'].value = -2
            self.assertTrue(view.editor_dirty())
            small.fields['score'].value = None
            self.assertFalse(view.editor_dirty())
            panel.add_another(small.goal.id)
            panel.rows[-1].fields['intervention'].value = '취소할 입력'
            panel.cancel(panel.rows[-1])
            self.assertFalse(view.editor_dirty())
            binary.fields['score'].value = 0
            binary.fields['evaluator'].value = 'other'
            large.fields['score'].value = '2147483648'
            large.fields['evaluator'].value = 'client'
            await save()
            self.assertIsNone(panel.entry)
            self.assertEqual(large.fields['score'].value, '2147483648')
            large.fields['score'].value = '-123'
            await save()
            self.assertEqual(self.data.reviews(large.goal.id)[0].score, -123)
            self.assertEqual(self.data.reviews(binary.goal.id)[0].score, 0)
            self.assertFalse(self.data.reviews(small.goal.id))
            self.assertFalse(self.data.reviews(frequency.goal.id))
        self.exercise(check)

    def test_journal_goal_historical_scale_and_cancel_edit(self):
        from maeumnarae.core.case_models import GoalReviewInput
        goal = self.data.save_goal(CaseGoalInput(goal='이전', evaluation='ten', target='8'))
        old = self.data.save_review(GoalReviewInput(goal_id=goal.id, counseling_id=1, reviewed_on='2026-01-02',
                                                  evaluator='client', score=0, notes='근거', change='변화',
                                                  intervention='개입', next_plan='계획'))
        self.data.save_goal(CaseGoalInput(goal='수정', evaluation='binary', status='ended'), goal.id, revision=1)
        self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-03',
                                              evaluator='client', score=1))

        async def check():
            view = self.journal_view()
            save = await self.open_journal(view, 1)
            row, = view.journal_goals.rows
            self.assertEqual(row.criteria, old.criteria)
            self.assertEqual(row.fields['score'].value, 0)
            self.assertNotIn('0점', row.recent.text)  # 편집 중인 회기는 이전 평가가 아니다.
            self.assertNotIn('달성', row.recent.text)
            self.assertEqual(row.fields['next_plan'].value, '계획')
            row.fields['score'].value = 9
            row.fields['change'].value = '수정 중'
            view.journal_goals.cancel(row)
            self.assertFalse(view.editor_dirty())
            self.assertEqual(row.fields['score'].value, 0)
            row.fields['score'].value = 6
            await save()
            saved, = self.data.journal_goals(view.journal_goals.entry)[1]
            self.assertEqual((saved.criteria, saved.score, saved.change, saved.reviewed_on),
                             (old.criteria, 6, '변화', old.reviewed_on))
            self.assertFalse(view.editor_dirty())
        self.exercise(check)

    def test_journal_goal_atomic_failure_retry_and_conflict(self):
        goal = self.data.save_goal(CaseGoalInput(goal='발표', evaluation='ten'))

        async def check():
            view = self.journal_view()
            save = await self.open_journal(view)
            panel = view.journal_goals
            row, = panel.rows
            row.fields['intervention'].value = '발표 연습'
            view.editor_fields['follow_up'].value = '작성한 일지'
            with patch.object(CaseDataRepository, '_review', side_effect=DatabaseError('저장 실패')):
                await save()
            self.assertEqual(view.counseling.count(student_id=1, case_id=1), 1)
            self.assertFalse(self.data.reviews(goal.id))
            self.assertFalse(panel.saving)
            self.assertTrue(view.editor_dirty())
            self.assertEqual(row.fields['intervention'].value, '발표 연습')
            await save()
            old, = self.data.reviews(goal.id)
            self.assertEqual((old.score, old.intervention, panel.entry.follow_up), (None, '발표 연습', '작성한 일지'))
            panel.rows[0].fields['next_plan'].value = '내 계획'
            view.editor_fields['follow_up'].value = '두 번째 수정'
            self.data.save_review(old.model_copy(update={'next_plan': '다른 창'}), old.id, revision=old.revision)
            await save()
            self.assertEqual(view.counseling.get(panel.entry.id).follow_up, '작성한 일지')
            self.assertEqual(self.data.reviews(goal.id)[0].next_plan, '다른 창')
            self.assertEqual(panel.rows[0].fields['next_plan'].value, '내 계획')
            self.assertTrue(view.editor_dirty())
        self.exercise(check)

    def test_journal_goal_recent_results_without_prefill_or_repeated_queries(self):
        from maeumnarae.core.case_models import GoalReviewInput
        for n in range(5):
            goal = self.data.save_goal(CaseGoalInput(goal=f'목표 {n}', evaluation='ten'))
            for who, score in [('client', 3), ('client', 0), ('counselor', 4), ('client', None)]:
                self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                      evaluator=who, score=score))

        async def check():
            view = self.journal_view()
            await self.open_journal(view)
            panel = view.journal_goals
            queries = []
            with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
                con.set_trace_callback(queries.append)
                await panel.reload()
                con.set_trace_callback(None)
            self.assertEqual(len(queries), 5)  # 사례·목표·최근 평가·직전 회기·해당 회기 평가
            self.assertNotIn('private_note_html', ' '.join(queries))
            self.assertEqual(len(panel.rows), 5)
            for row in panel.rows:
                self.assertIn('내담자 자기평가 · 0점', row.recent.text)
                self.assertIn('상담자 평가 · 4점', row.recent.text)
                self.assertNotIn('3점', row.recent.text)
                self.assertIsNone(row.fields['score'].value)
                self.assertIsNone(row.fields['evaluator'].value)
            self.assertFalse(view.editor_dirty())
        self.exercise(check)

    def test_previous_session_read_only_append_and_date_changes(self):
        from maeumnarae.core.case_models import GoalReviewInput
        journals = CounselingRepository(self.db)
        entry = journals.get(1)
        journals.update(1, entry.model_copy(update={'content_markdown': '**지난 본문**', 'follow_up': '별도 후속'}))
        first = self.data.save_goal(CaseGoalInput(goal='발표', evaluation='ten'))
        second = self.data.save_goal(CaseGoalInput(goal='인사', evaluation='narrative'))
        plan = '계획 내용 ' * 50 + '마지막'
        self.data.save_review(GoalReviewInput(goal_id=first.id, counseling_id=1, reviewed_on='2026-01-01',
                                              evaluator='client', score=0, change='발표 시도', next_plan=plan))
        self.data.save_review(GoalReviewInput(goal_id=second.id, counseling_id=1, reviewed_on='2026-01-01',
                                              evaluator='counselor', notes='먼저 인사함', next_plan='다른 계획'))

        async def check():
            view = self.journal_view()
            await self.open_journal(view)
            panel = view.journal_goals
            previous = panel.previous
            session = previous.session
            self.assertEqual((session.id, session.number), (1, 1))
            self.assertFalse(previous.expansion.value)
            previous.expansion.open()
            labels = '\n'.join(e.text for e in previous.container.descendants() if isinstance(e, ui.label))
            for part in ('발표', '내담자 자기평가 · 0점', '발표 시도', '인사', '상담자 평가 · 먼저 인사함', '계획 내용'):
                self.assertIn(part, labels)
            self.assertNotIn('마지막', labels)
            self.assertFalse(panel.rows[0].recent.visible)
            self.assertFalse(view.editor_dirty())
            fields = view.editor_fields
            fields['content_markdown'].value = '<p>현재 본문</p>'
            fields['follow_up'].value = '작성 중'
            row = panel.rows[0]
            row.fields['change'].value = '현재 변화'
            async def open_previous():
                with previous.container:
                    await previous.open(session)
            task = asyncio.create_task(open_previous())
            await asyncio.sleep(0)
            dialog = previous.dialog
            contents = '\n'.join(e.text for e in dialog.descendants() if isinstance(e, ui.label))
            for part in ('지난 본문', '별도 후속', '마지막'):
                self.assertIn(part, contents)
            self.assertNotIn('비밀표식', contents)
            dialog.close()
            await task
            self.assertEqual(fields['follow_up'].value, '작성 중')
            previous.append(session, session.reviews[0])
            previous.append(session, session.reviews[0])
            self.assertEqual(fields['follow_up'].value, '작성 중\n지난 계획 · 발표\n' + plan)
            self.assertEqual(fields['content_markdown'].value, '<p>현재 본문</p>')
            fields['starts_on'].value = '2025-12-31'
            await asyncio.sleep(0)
            self.assertFalse(previous.container.visible)
            self.assertNotIn('0점', row.recent.text)
            previous.append(session, session.reviews[1])
            self.assertNotIn('다른 계획', fields['follow_up'].value)
            fields['starts_on'].value = '2026-01-01'
            fields['starts_time'].value = '오전 08:59'
            await asyncio.sleep(0)
            self.assertIsNone(previous.session)
            fields['starts_time'].value = '오전 09:30'
            await asyncio.sleep(0)
            self.assertEqual(previous.session.id, 1)
            self.assertIs(panel.rows[0], row)
            self.assertEqual(row.fields['change'].value, '현재 변화')
            self.assertEqual(journals.get(1).follow_up, '별도 후속')
        self.exercise(check)

    def test_previous_session_no_evaluation_and_late_date_response(self):
        from datetime import timedelta
        from maeumnarae.core.case_models import GoalReviewInput
        journals = CounselingRepository(self.db)
        first = journals.get(1)
        second = journals.create(first.model_copy(update={'starts_at': first.starts_at + timedelta(days=1)}))
        goal = self.data.save_goal(CaseGoalInput(goal='이전 목표', evaluation='ten'))
        self.data.save_review(GoalReviewInput(goal_id=goal.id, counseling_id=1, reviewed_on='2026-01-01',
                                              evaluator='client', score=4))

        async def check():
            view = self.journal_view()
            await self.open_journal(view)
            panel = view.journal_goals
            self.assertEqual(panel.previous.session.id, second.id)
            labels = [e.text for e in panel.previous.container.descendants() if isinstance(e, ui.label)]
            self.assertIn('지난 회기에는 목표 평가가 없습니다.', labels)
            self.assertIn('마지막 목표 평가일 · 2026-01-01', labels)
            started, resume, done = asyncio.Event(), asyncio.Event(), asyncio.Event()

            async def delayed(fn, *args):
                result = fn(*args)
                if args[-1] and args[-1].day == 4:
                    started.set()
                    await resume.wait()
                    done.set()
                return result

            with patch('nicegui.run.io_bound', delayed):
                panel.day.value = '2026-01-04'
                await started.wait()
                panel.day.value = '2025-12-31'
                await asyncio.sleep(0)
                resume.set()
                await done.wait()
            self.assertIsNone(panel.previous.session)
            self.assertNotIn('4점', panel.rows[0].recent.text)
        self.exercise(check)

    def test_journal_goal_late_response_after_case_switch(self):
        self.data.save_goal(CaseGoalInput(goal='첫 사례'))
        other = CaseDataRepository(self.db, self.other)
        other.save_goal(CaseGoalInput(goal='둘째 사례'))

        async def check():
            view = self.journal_view()
            entered, resume = asyncio.Event(), asyncio.Event()

            async def delayed(fn, *args, **kwargs):
                result = fn(*args, **kwargs)
                if getattr(fn, '__name__', '') == 'journal_goal_context' and fn.__self__.case_id == self.case.id:
                    entered.set()
                    await resume.wait()
                return result

            with patch('nicegui.run.io_bound', delayed):
                opening = asyncio.create_task(self.open_journal(view))
                await entered.wait()
                stale = view.journal_goals
                await view.select_case(self.other)
                await view.open_editor()
                resume.set()
                old_save = await opening
            await old_save()
            self.assertFalse(stale.active())
            self.assertFalse(stale.rows)
            self.assertEqual(view.journal_goals.previous.session.id, 2)
            self.assertEqual([row.goal.goal for row in view.journal_goals.rows], ['둘째 사례'])
            self.assertEqual(view.counseling.count(student_id=1, case_id=self.case.id), 1)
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
            selection = reopened.tools.summary(reopened.tools.repo.summary(), ui.label())
            self.assertFalse(selection.boxes['minutes'].value)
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

    def test_score_table_sessions_validation_reorder_draft_and_save(self):
        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            table = screen.body.content.controls['outcomes']
            table.add(dict(goal='가상 목표', criteria='상담자 평가\n0~10점 척도'))
            editor = next(iter(table.rows.values()))['points']
            self.assertFalse(editor.value)
            self.assertFalse(editor.raw.visible)
            self.assertNotIn(f'cell:{editor.raw.id}', screen.references.targets())
            options = await table.sessions()
            self.assertEqual(list(options), [1])
            point = editor.points[0]
            point.label.value = options[1]
            self.assertFalse(editor.error)
            point.score.value = '0'
            self.assertTrue(editor.value.endswith(' = 0'))
            self.assertIn('closing-graph', editor.plot.content)
            editor.add(focus=True)
            second = editor.points[-1]
            second.label.value = '직접 정한 시점'
            second.score.value = '11'
            self.assertIn('0~10', editor.error)
            editor.switch()
            self.assertIn('0~10', editor.error)
            editor.switch()
            second = editor.points[-1]
            await screen.save()
            self.assertIn('0~10', screen.error.text)
            self.assertIsNone(self.reports.get('closing', 'structured'))
            second.score.value = '잘못된 점수'
            self.assertIn('정수', editor.error)
            second.score.value = '5'
            self.assertFalse(editor.error)
            editor.move(second, -1)
            text = f'직접 정한 시점 = 5\n{options[1]} = 0'
            self.assertEqual(editor.value, text)
            self.assertTrue(await screen.autosave.flush())
            self.assertEqual(self.reports.drafts('closing')[0].data.values['outcomes'][0]['points'], text)
            editor.switch()
            self.assertIn(f'cell:{editor.raw.id}', screen.references.targets())
            self.assertEqual(editor.raw.value, text)
            editor.switch()
            await screen.save()
            saved = self.reports.get('closing', 'structured')
            self.assertEqual(saved.data.values['outcomes'][0]['points'], text)
            reopened = self.screen('closing')
            self.assertFalse(reopened.unsaved())
            self.assertEqual(reopened.body.content.controls['outcomes'].value[0]['points'], text)
        self.exercise(check)

    def test_score_table_preserves_legacy_raw_and_empty_scores(self):
        from maeumnarae.services.case_management.closing import CLOSING

        raw = '기존 표기 그대로\r\n2회기 = 판독 보류\r\n'
        normal = ' 초반  =  0 \r\n후반=미평가\r\n'
        self.reports.save(CaseReportInput.from_form(FormData.new(CLOSING).updated(
            dict(outcomes=[dict(points=raw), dict(points=normal)]))))

        async def check():
            screen = self.screen('closing')
            table = screen.body.content.controls['outcomes']
            first, second = [cells['points'] for cells in table.rows.values()]
            self.assertTrue(first.raw.visible)
            first.switch()
            self.assertTrue(first.raw.visible)
            self.assertEqual(first.value, raw)
            self.assertFalse(screen.unsaved())
            second.switch()
            second.switch()
            self.assertEqual(second.value, normal)
            self.assertFalse(screen.unsaved())
            second.points[1].score.value = '3'
            self.assertEqual(second.value, ' 초반  =  0 \r\n후반=3\r\n')
            screen.toggle_preview()
            screen.toggle_preview()
            await screen.save()
            saved = self.reports.get('closing', 'structured')
            self.assertEqual(saved.data.values['outcomes'][0]['points'], raw)
            self.assertEqual(saved.data.values['outcomes'][1]['points'], second.value)
        self.exercise(check)

    def test_score_table_delete_confirmation_and_repeated_row_identity(self):
        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            table = screen.body.content.controls['outcomes']
            table.add(dict(goal='첫 목표', points='1회기 = 0\n2회기 = 4'))
            table.add(dict(goal='남길 목표'))
            first, second = table.rows
            keep = table.rows[second]['goal']
            editor = table.rows[first]['points']
            old, retained = editor.points
            with patch('maeumnarae.views.journals.case_management.report_scores.confirm_discard',
                       new_callable=AsyncMock) as confirm:
                confirm.return_value = False
                await table.remove(first)
                await editor.remove(old)
                self.assertEqual(confirm.await_count, 2)
                self.assertEqual(len(table.rows), 2)
                self.assertEqual(editor.points, [old, retained])
                confirm.return_value = True
                await editor.remove(old)
                self.assertIs(editor.points[0], retained)
                self.assertEqual(editor.value, '2회기 = 4')
                await table.remove(first)
                self.assertIs(table.rows[second]['goal'], keep)
                self.assertEqual(keep.value, '남길 목표')
                table.add()
                await table.remove(list(table.rows)[-1])
                self.assertEqual(confirm.await_count, 4)
        self.exercise(check)

    def test_scale_control_step_zero_unanswered_and_single_value(self):
        from maeumnarae.views.journals.case_management.report_fields import ReportFields

        form = ReportForm(template_id='user.steps', template_version=1, kind='intake', name='척도', sections=[
            dict(id='main', title='점수', fields=[
                dict(id='s', type='scale', label='척도', minimum=-4, maximum=8, step=2),
                dict(id='fixed', type='scale', label='고정', minimum=0, maximum=0)])])

        async def check():
            data = FormData.new(form)
            view = ReportFields(data)
            self.assertIsNone(view.controls['s'].value)
            self.assertEqual(view.controls['s'].props['step'], 2)
            view.controls['s'].value = 0
            view.controls['fixed'].value = 0
            self.assertEqual(data.updated(view.changes()).values, {'s': 0, 'fixed': 0})
            view.controls['s'].value = 3
            self.assertIn('간격 2', view.first_error()[1])
            view.controls['s'].value = None
            self.assertNotIn('s', view.changes())
        self.exercise(check)

    def test_source_states_keep_replace_undo_and_restore_versions(self):
        from maeumnarae.services.case_management.intake import INTAKE
        from maeumnarae.services.case_management.report_sources import BOTH, LOCAL, REMOTE, SAME

        key = 'initial_concern'
        source = FormData.new(INTAKE).updated(dict(presenting_problem='최초 문장'))
        self.reports.save(CaseReportInput.from_form(source))

        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            tools = screen.imports
            tracker = tools.tracker
            control = screen.body.content.controls[key]
            pick = await tools.open()
            await pick.apply()
            trace = screen.editor.data.origins[key]
            self.assertEqual(trace.sources[0].fields, ('presenting_problem',))
            self.assertNotIn('최초 문장', trace.model_dump_json())
            self.assertTrue(await screen.autosave.flush())
            self.assertEqual(self.reports.drafts('closing')[0].data.origins[key], trace)
            await screen.save()
            self.reports.save(CaseReportInput.from_form(source.updated(dict(counselor='다른 항목'))), revision=1)
            await tracker.check()
            current, = tracker.checks[key]
            self.assertEqual(current.status(False), SAME)
            self.assertNotIn(key, tracker.panels)
            control.value = '직접 수정'
            self.assertEqual(current.status(True), LOCAL)
            self.assertTrue(tracker.panels[key].visible)
            self.reports.save(CaseReportInput.from_form(source.updated(dict(presenting_problem='새 문장'))), revision=2)
            await tracker.check()
            current, = tracker.checks[key]
            self.assertEqual(current.status(False), REMOTE)
            self.assertEqual(current.status(True), BOTH)
            self.assertEqual(control.value, '직접 수정')
            tracker.keep(key, current)
            self.assertFalse(tracker.panels[key].visible)
            self.assertEqual(screen.editor.data.origins[key], trace)
            await tracker.check()
            self.assertTrue(tracker.panels[key].visible)
            popup = tracker.compare(key, current)
            self.assertFalse(await tracker.replace(key, current, control.value, tracker.ticket, popup))
            self.assertEqual(control.value, '새 문장')
            self.assertNotEqual(screen.editor.data.origins[key], trace)
            self.assertEqual(self.reports.get('closing', 'structured').revision, 1)
            tools.undo()
            self.assertEqual(control.value, '직접 수정')
            self.assertEqual(screen.editor.data.origins[key], trace)
            await tracker.check()
            popup = tracker.compare(key, current)
            self.assertFalse(await tracker.replace(key, current, control.value, tracker.ticket, popup))
            await screen.save()
            self.assertFalse(screen.error.text)
            self.assertEqual(self.reports.history('closing', 'structured')[0].data.origins[key], trace)
            await screen.history.restore(self.reports, 1)
            self.assertEqual(screen.editor.data.origins[key], trace)
            self.assertEqual(screen.body.content.controls[key].value, '최초 문장')
            await tracker.check()
            self.assertEqual(tracker.checks[key][0].status(False), REMOTE)
            self.assertFalse(screen.unsaved())
        self.exercise(check)

    def test_source_recheck_rejects_stale_edits_deleted_and_unavailable(self):
        from maeumnarae.services.case_management.intake import INTAKE
        from maeumnarae.services.case_management.report_sources import MISSING, UNKNOWN

        key = 'presenting_problem'
        data = FormData.new(INTAKE).updated({key: '정식 본문'})
        self.reports.save(CaseReportInput.from_form(data))

        async def check():
            screen = self.screen('formulation')
            screen.switch('structured')
            await (await screen.imports.open()).apply()
            await screen.save()
            self.reports.save(CaseReportInput.from_form(data.updated({key: '새 문장'})), revision=1)
            reopened = self.screen('formulation')
            tracker = reopened.imports.tracker
            control = reopened.body.content.controls[key]
            await tracker.check()
            current, = tracker.checks[key]
            popup = tracker.compare(key, current)
            before = control.value
            control.value = '비교 중 수정'
            self.assertTrue(await tracker.replace(key, current, before, tracker.ticket, popup))
            self.assertEqual(control.value, '비교 중 수정')
            control.value = before
            self.reports.delete_structured('intake', 2)
            self.assertTrue(await tracker.replace(key, current, before, tracker.ticket, popup))
            await tracker.check()
            self.assertEqual(tracker.checks[key][0].status(False), MISSING)
            with patch.object(CaseReportRepository, 'get', side_effect=DatabaseError('읽기 오류')):
                await tracker.check()
            self.assertEqual(tracker.checks[key][0].status(False), UNKNOWN)
            self.reports.save(CaseReportInput.from_form(data.updated({key: '다시 만든 원본'})))
            await tracker.check()
            self.assertEqual(tracker.checks[key][0].status(False), MISSING)
            self.assertEqual(control.value, '정식 본문')
            self.assertFalse(reopened.unsaved())
        self.exercise(check)

    def test_source_family_summary_goals_and_detached_test(self):
        from maeumnarae.core.case_models import GoalReviewInput
        from maeumnarae.repositories.journals.closing_repo import ClosingRepository
        from maeumnarae.services.case_management.report_sources import MISSING, REMOTE, SAME

        students = StudentRepository(self.db)
        parent = FamilyMember(name='가족가', relationship='모')
        students.update_family(1, FamilyInput(family_members=[parent]))
        link = self.data.link(CaseEvidenceInput(test_id=1))
        goal = self.data.save_goal(CaseGoalInput(goal='목표가', evaluation='ten'))

        async def check():
            intake = self.screen()
            intake.switch('detail')
            students.update_family(1, FamilyInput(family_members=[parent, FamilyMember(name='가족나', relationship='형')]))
            await intake.imports.tracker.check()
            self.assertEqual(intake.imports.tracker.checks['family_members'][0].status(False), REMOTE)
            screen = self.screen('closing')
            screen.switch('structured')
            await (await screen.imports.open()).apply()
            await screen.save()
            tracker = screen.imports.tracker
            await tracker.check()
            self.assertTrue(all(c.status(False) == SAME for checks in tracker.checks.values() for c in checks))
            self.assertNotIn('as_of', tracker.checks)
            self.data.unlink(link.id)
            self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01',
                                                 score=0, evaluator='client', counseling_id=1))
            with self.db.session(write=True) as con:
                con.execute("UPDATE counseling SET duration_minutes=75 WHERE id=1")
            with patch.object(ClosingRepository, 'summary', autospec=True, side_effect=ClosingRepository.summary) as agg, \
                    patch.object(ClosingRepository, 'goal_histories', autospec=True,
                                 side_effect=ClosingRepository.goal_histories) as goals:
                await tracker.check()
                self.assertEqual((agg.call_count, goals.call_count), (1, 1))
            self.assertEqual(tracker.checks['tests'][0].status(False), MISSING)
            self.assertEqual(tracker.checks['outcomes'][0].status(False), REMOTE)
            self.assertEqual(tracker.checks['minutes'][0].status(False), REMOTE)
            self.assertEqual(tracker.checks['sessions'][0].status(False), SAME)
            self.assertFalse(screen.unsaved())
        self.exercise(check)

    def test_source_draft_recovery_then_restore_report_without_origins(self):
        from maeumnarae.services.case_management.formulation import FORMULATION
        from maeumnarae.services.case_management.intake import INTAKE

        self.reports.save(CaseReportInput.from_form(FormData.new(INTAKE).updated(
            {'presenting_problem': '임시본에 가져올 문장'})))
        old = self.reports.save(CaseReportInput.from_form(FormData.new(FORMULATION)))

        async def check():
            view = self.screen('formulation')
            self.assertFalse(view.imports.tracker.button.visible)
            await (await view.imports.open()).apply()
            self.assertTrue(await view.autosave.flush())
            draft, = self.reports.drafts('formulation')
            self.assertTrue(draft.data.origins)
            reopened = self.screen('formulation')
            await reopened.history.recover(draft)
            self.assertEqual(reopened.editor.data.origins, draft.data.origins)
            self.assertTrue(reopened.imports.tracker.button.visible)
            await reopened.save()
            await reopened.history.restore(self.reports, old.revision)
            self.assertEqual(reopened.editor.data, old.data)
            self.assertFalse(reopened.imports.tracker.button.visible)
            self.assertFalse(reopened.imports.tracker.checks)
            self.assertFalse(reopened.unsaved())
        self.exercise(check)

    def test_source_manual_excerpts_and_individual_goal_preserve_other_links(self):
        from maeumnarae.services.case_management.intake import INTAKE
        from maeumnarae.services.case_management.report_sources import MISSING, REMOTE, SAME

        goal = self.data.save_goal(CaseGoalInput(goal='개별 목표'))
        data = FormData.new(INTAKE).updated(dict(presenting_problem='처음 문장'))
        self.reports.save(CaseReportInput.from_form(data))

        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            tracker = screen.imports.tracker
            tools = screen.tools
            target = 'initial_concern'
            for item, created, ids in tools.repo.excerpts('intake', locations=True):
                await tools.append('intake', item, target, ui.textarea(value=item[2]), (created, ids))
            old = screen.body.content.controls[target].value
            self.assertIn('접수원문', old)
            self.assertIn('처음 문장', old)
            await tools.goal(self.refs.page('goal')[0], 'goals', ui.label())
            await tracker.check()
            self.assertEqual(len(tracker.checks[target]), 2)
            self.assertTrue(all(c.status(False) == SAME for c in tracker.checks[target]))
            self.assertEqual(tracker.checks['plans'][0].original.key, goal.id)
            self.assertEqual(tracker.checks['plans'][0].original.source, 'goal')
            self.reports.save(CaseReportInput.from_form(data.updated(dict(presenting_problem='변경 문장'))), revision=1)
            self.data.delete_goal(goal.id, goal.revision)
            await tracker.check()
            self.assertCountEqual([c.status(False) for c in tracker.checks[target]], [REMOTE, SAME])
            self.assertEqual(tracker.checks['plans'][0].status(False), MISSING)
            self.assertEqual(screen.body.content.controls[target].value, old)
            self.assertEqual(screen.body.content.controls['plans'].value[0]['goal'], '개별 목표')
        self.exercise(check)

    def test_source_metadata_legacy_custom_scope_and_backup(self):
        from maeumnarae.services.case_management.intake import INTAKE
        from maeumnarae.services.case_management.report_import import collect, trace_for
        from maeumnarae.services.case_management.report_render import render_html
        from maeumnarae.services.case_management.report_sources import UNKNOWN, inspect_sources

        form = ReportForm(template_id='user.sources', template_version=2, kind='closing', name='개인 서식', sections=[
            dict(id='main', title='항목', fields=[
                dict(id='my_field', label='옮긴 문장', type='multiline', role='initial_concern', searchable=True)])])
        empty = FormData.new(form)
        self.assertEqual(set(empty.model_dump(mode='json')), {'definition', 'values'})
        self.assertEqual(FormData.model_validate_json(empty.model_dump_json()), empty)
        source = FormData.new(INTAKE).updated(dict(presenting_problem='합성 예시'))
        self.reports.save(CaseReportInput.from_form(source))
        item = collect(self.db, self.case, self.student, 'closing', {'initial_concern': 'my_field'})['my_field']
        trace = trace_for(next(iter(form.fields())), item.value, item.origin)
        body = empty.updated({'my_field': item.value}, origins={'my_field': trace})
        self.assertEqual(body, FormData.model_validate_json(body.model_dump_json()))
        self.assertNotIn(trace.target, render_html(body))
        self.assertEqual(list(body.texts(searchable_only=True)), ['합성 예시'])
        with self.assertRaises(ValueError):
            empty.updated({}, origins={'missing': trace})
        with self.assertRaises(ValueError):
            empty.updated({}, origins={'my_field': {'target': '임의 본문', 'sources': []}})
        checks = inspect_sources(self.db, self.other, self.student, form, body.origins)
        self.assertEqual(checks['my_field'][0].status(False), UNKNOWN)
        self.reports.save(CaseReportInput.from_form(body))
        changed = body.updated({'my_field': '편집 내용'})
        self.reports.save(CaseReportInput.from_form(changed), revision=1)
        self.reports.save_draft(CaseReportInput.from_form(changed), 'draft', base_revision=2)

        from maeumnarae.repositories.search_repo import SearchRepository
        from maeumnarae.services.data_management import backup_files, independent_backup
        from tests.test_case_management import PASSWORD, snapshot

        search = SearchRepository(self.db)
        search.rebuild()
        self.assertTrue(search.search('편집 내용'))
        self.assertFalse(search.search(trace.target[:16]))
        before = snapshot(self.db, ['case_reports', 'case_report_versions', 'case_report_drafts'])
        target = self.open('backup-target')
        for kind in ('full', 'counseling_school'):
            path = independent_backup.create(self.db, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
            restored = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
            try:
                self.assertEqual(snapshot(restored.candidate, before), before)
            finally:
                restored.close()

    def test_import_formulation_uses_formal_visible_sources_and_preserves_edits(self):
        from maeumnarae.services.case_management.intake import INTAKE

        source = FormData.new(INTAKE).updated(dict(
            presenting_problem='발표가 어려움', initial_observation='발표 순서에 손을 들었음',
            statements=[dict(provider='학생', statement='연습하고 싶어요')], protective_resources='친구의 응원',
            strengths='준비를 잘함', crisis_facts='제외표식'))
        original = self.reports.save(CaseReportInput.from_form(source))
        self.reports.save_draft(CaseReportInput.from_form(source.updated({'presenting_problem': '임시표식'})),
                                'draft', base_revision=1)

        async def check():
            screen = self.screen('formulation')
            screen.switch('structured')
            fields = screen.body.content.controls
            fields['approach'].value = 'five_p'
            fields['current'].value = '작성하던 내용'
            pick = await screen.imports.open()
            self.assertEqual(set(pick.boxes), {'facts', 'current', 'protective'})
            self.assertFalse(pick.boxes['current'].value)
            self.assertTrue(pick.boxes['facts'].value)
            self.assertNotIn('제외표식', str(pick.items))
            pick.select(True)
            await pick.apply()
            self.assertEqual(fields['current'].value, '작성하던 내용\n발표가 어려움')
            self.assertIn('정보 제공자 · 학생', fields['facts'].value)
            self.assertIn('손을 들었음', fields['facts'].value)
            self.assertEqual(fields['protective'].value, '친구의 응원')
            self.assertFalse(fields['presenting_problem'].value)
            self.assertTrue(await screen.autosave.flush())
            self.assertIsNone(self.reports.get('formulation', 'structured'))
            draft, = self.reports.drafts('formulation')
            self.assertEqual(draft.data.values['current'], fields['current'].value)
            fields['facts'].value = '이후에 추가한 관찰'
            screen.imports.undo()
            self.assertEqual(fields['facts'].value, '이후에 추가한 관찰')
            self.assertEqual(fields['current'].value, '작성하던 내용')
            self.assertFalse(fields['protective'].value)
            self.assertTrue(await screen.autosave.flush())
            self.assertEqual(self.reports.drafts('formulation')[0].data.values['current'], '작성하던 내용')
            self.assertEqual(self.reports.get('intake', 'structured'), original)
            self.assertEqual(self.reports.drafts('intake')[0].data.values['presenting_problem'], '임시표식')
        self.exercise(check)

    def test_import_closing_compares_replaces_and_matches_existing_output(self):
        from maeumnarae.core.case_models import GoalReviewInput
        from maeumnarae.services.case_management.closing import goal_rows
        from maeumnarae.services.case_management.formulation import FORMULATION
        from maeumnarae.services.case_management.intake import INTAKE
        from maeumnarae.services.case_management.report_render import render_html

        self.reports.save(CaseReportInput.from_form(FormData.new(INTAKE).updated(dict(
            referral_types=['guardian'], referral_other='숨은 경위', presenting_problem='가상 주호소'))))
        self.reports.save(CaseReportInput.from_form(FormData.new(FORMULATION).updated(dict(
            understanding='숨은 이해', approach='five_p', synthesis='사례 이해'))))
        goal = self.data.save_goal(CaseGoalInput(goal='발표', evaluation='ten'))
        self.data.save_review(GoalReviewInput(goal_id=goal.id, reviewed_on='2026-01-01', score=0,
                                             evaluator='client', counseling_id=1))
        CaseDataRepository(self.db, self.other).save_goal(CaseGoalInput(goal='다른 사례'))
        plan, outcomes = goal_rows(self.data.goal_history(goal.id))

        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            fields = screen.body.content.controls
            fields['minutes'].value = 0
            fields['initial_concern'].value = '직접 입력'
            fields['sessions'].value = None
            pick = await screen.imports.open()
            self.assertFalse(pick.boxes['initial_concern'].value)
            self.assertFalse(pick.boxes['minutes'].value)
            self.assertTrue(pick.boxes['sessions'].value)
            self.assertNotIn('숨은', str(pick.items))
            self.assertNotIn('다른 사례', str(pick.items))
            pick.select(False)
            self.assertFalse(any(box.value for box in pick.boxes.values()))
            pick.select(True)
            pick.boxes['minutes'].value = False
            pick.modes['initial_concern'].value = 'replace'
            await pick.apply()
            self.assertEqual(fields['initial_concern'].value, '가상 주호소')
            self.assertEqual(fields['minutes'].value, 0)
            self.assertEqual(fields['sessions'].value, 1)
            self.assertEqual(fields['plans'].value, [plan])
            self.assertEqual(fields['outcomes'].value, outcomes)
            self.assertTrue(screen.unsaved())
            expected = screen.editor.data.updated(dict(
                minutes=0, sessions=1, referral='보호자 의뢰', initial_concern='가상 주호소',
                understanding='사례 이해', plans=[plan], outcomes=outcomes, as_of=fields['as_of'].value))
            self.assertIsNone(self.reports.get('closing', 'structured'))
            await screen.save()
            saved = self.reports.get('closing', 'structured')
            self.assertEqual(render_html(saved.data), render_html(expected))
            self.assertFalse(screen.imports.undo_button.visible)
            self.assertEqual(self.screen('closing').editor.data, saved.data)
        self.exercise(check)

    def test_import_rechecks_source_target_and_open_form_before_writing(self):
        from maeumnarae.services.case_management.intake import INTAKE

        data = FormData.new(INTAKE).updated(dict(referral_route='상담실 안내', presenting_problem='원문'))
        self.reports.save(CaseReportInput.from_form(data))

        async def check():
            screen = self.screen('closing')
            screen.switch('structured')
            fields = screen.body.content.controls
            first = await screen.imports.open()
            self.reports.save(CaseReportInput.from_form(data.updated({'presenting_problem': '변경'})), revision=1)
            await first.apply()
            self.assertIn('다시 불러', first.message.text)
            self.assertFalse(fields['referral'].value)
            second = await screen.imports.open()
            fields['initial_concern'].value = '나중에 입력'
            await second.apply()
            self.assertIn('작성 내용', second.message.text)
            self.assertEqual(fields['initial_concern'].value, '나중에 입력')
            self.assertFalse(fields['referral'].value)
            third = await screen.imports.open()
            screen.switch('legacy_html')
            await third.apply()
            screen.switch('structured')
            self.assertFalse(screen.body.content.controls['referral'].value)
            self.assertFalse(screen.imports.last)
        self.exercise(check)

    def test_import_blank_intake_and_family_undo_with_extra_edits(self):
        students = StudentRepository(self.db)
        members = [FamilyMember(name='가족가', relationship='모', contact='연락처표식', occupation='직업표식')]
        students.update_family(1, FamilyInput(family_members=members))

        async def check():
            screen = self.screen()
            screen.switch('detail')
            table = screen.body.content.controls['family_members']
            original = table.value
            pick = await screen.imports.open()
            self.assertNotIn('표식', str(pick.items))
            screen.imports.blank(pick.close)
            self.assertEqual(table.value, [])
            self.assertIn(self.student.name, screen.editor.data.values['student_snapshot'])
            self.assertTrue(screen.unsaved())
            screen.imports.undo()
            self.assertEqual(table.value, original)
            self.assertFalse(screen.unsaved())
            next(iter(table.rows.values()))['characteristics'].value = '기존 기록'
            members.append(FamilyMember(name='가족나', relationship='형'))
            students.update_family(1, FamilyInput(family_members=members))
            screen.switch('simple')
            pick = await screen.imports.open()
            self.assertFalse(pick.boxes['family_members'].value)
            pick.select(True)
            await pick.apply()
            self.assertTrue(screen.detailed)
            self.assertEqual(len(table.value), 2)
            self.assertEqual(table.value[0]['characteristics'], '기존 기록')
            list(table.rows.values())[1]['characteristics'].value = '새 기록'
            screen.imports.undo()
            self.assertEqual(table.value[1]['characteristics'], '새 기록')
            self.assertEqual(len(students.get(1).family_members), 2)
        self.exercise(check)

    def test_import_requires_roles_on_both_sides_and_matching_student(self):
        from maeumnarae.services.case_management.report_import import collect
        from maeumnarae.services.case_management.report_roles import roles_for

        form = ReportForm(template_id='user.import', template_version=1, kind='intake', name='가상 접수', sections=[
            dict(id='main', title='내용', fields=[
                dict(id='presenting_problem', label='주호소 내용', type='multiline'),
                dict(id='new_source', label='다른 제목', type='multiline', role='presenting_problem')])])
        target = ReportForm(template_id='user.target', template_version=1, kind='closing', name='가상 종결', sections=[
            dict(id='main', title='내용', fields=[
                dict(id='initial_concern', label='초기 주호소', type='multiline'),
                dict(id='new_target', label='다른 제목', type='multiline', role='initial_concern')])])
        self.reports.save(CaseReportInput.from_form(FormData.new(form).updated(
            dict(presenting_problem='잘못된 연결', new_source='역할 연결'))))
        roles = roles_for(target)
        items = collect(self.db, self.case, self.student, 'closing', roles)
        self.assertEqual(list(items), ['new_target'])
        self.assertEqual(items['new_target'].value, '역할 연결')
        with self.assertRaises(DatabaseError):
            collect(self.db, self.case, StudentRepository(self.db).get(2), 'closing', roles)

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
            selection = tools.summary(tools.repo.summary(), ui.label())
            self.assertFalse(selection.boxes['sessions'].value)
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
                selection = tools.summary(tools.repo.summary(), message)
                selection.boxes['methods'].value = True
                apply = button.call_args.kwargs['on_click']
            fields['minutes'].value = 0
            with self.db.session(write=True) as con:
                con.execute("UPDATE counseling SET counseling_method='전화상담' WHERE id=1")
            await apply()
            self.assertIn('다시 집계', message.text)
            self.assertNotIn('면담', fields['methods'].value)
            with patch('nicegui.ui.button', wraps=ui.button) as button:
                selection = tools.summary(tools.repo.summary(), message)
                self.assertFalse(selection.boxes['methods'].value)
                selection.boxes['methods'].value = True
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

    def test_goal_widget_privacy_settings_and_navigation(self):
        from maeumnarae.repositories.home.home_repo import HomeRepository
        from maeumnarae.views.home.home_view import HomeView
        from maeumnarae.views.home.dashboard_layout import first_free
        from maeumnarae.views.journals.case_management.goal_list import show_goals
        from maeumnarae.views.home.widget_host import WidgetCard
        from maeumnarae.widgets import WIDGETS

        goal = self.data.save_goal(CaseGoalInput(goal='비공개목표'))
        home = HomeRepository(self.db)

        async def check():
            view = HomeView(home, None, None, on_goals=AsyncMock())
            view.build()
            state = home.dashboard()
            initial = list(state['layouts']['24'])
            state['instances']['extra'] = 'goals'
            state['layouts']['24'].append(first_free(initial, 24, WIDGETS['goals'].size, 'extra'))
            view.columns = 24
            view.editing = True
            with patch.object(WidgetCard, 'update'):
                self.assertTrue(await view.commit(state))
                opts = dict(items=['active'], ahead=3, gap=45, hidden=True)
                with patch('nicegui.ui.button', wraps=ui.button) as buttons:
                    async def configure():
                        with client.content:
                            await view.cards['extra'].view.open_settings()
                    client = ui.context.client
                    task = asyncio.create_task(configure())
                    await asyncio.sleep(0)
                    save = buttons.call_args.kwargs['on_click']
                # 실제 설정 입력기를 이용해 숨긴 뒤 편집 화면에서 다시 표시한다.
                form = next(e for e in ui.context.client.elements.values() if isinstance(e, ui.dialog)
                            and e.value and not e.is_deleted)
                fields = list(form.descendants())
                for field in fields:
                    if isinstance(field, ui.switch):
                        field.value = False
                    elif isinstance(field, ui.checkbox):
                        field.value = field.text == '진행 중'
                ahead, gap = [e for e in fields if isinstance(e, ui.number)]
                ahead.value, gap.value = 3, 45
                await save()
                await task
                self.assertTrue(form.is_deleted)
                self.assertEqual(view.state['goal_options']['extra'], opts)
                view.toggle_edit()
                self.assertNotIn('extra', view.cards)
                self.assertEqual(view.grid._props['layout'], initial)
                view.toggle_edit()
                opts = dict(opts, hidden=False)
                self.assertTrue(await view.save_options('extra', opts))
                view.toggle_edit()
            self.assertEqual(HomeRepository(self.db).dashboard()['goal_options']['extra'], opts)
            card = view.cards['extra']
            card.mount()
            versions = card.data_versions()
            self.data.save_goal(CaseGoalInput(goal='새 비공개목표', status='planned'))
            self.assertNotEqual(versions, card.data_versions())
            with patch('nicegui.ui.button', wraps=ui.button) as buttons:
                await card.view.reload()
                buttons.assert_called_once()
                await buttons.call_args.kwargs['on_click']()
            rendered = str([e._to_dict() for e in card.element.descendants()])
            self.assertNotIn('비공개목표', rendered)
            self.assertNotIn('가상학생', rendered)
            self.assertIn('1개', rendered)
            args = view.on_goals.await_args.args
            self.assertEqual((args[0], *args[2:]), ('active', 3, 45))
            journal = self.journal_view()
            journal.open_case_tool = AsyncMock()
            shell = SimpleNamespace(home_view=view, active_page='goal_list', counseling_view=journal,
                                    counseling_tabs=ui.toggle(['logs']))
            async def navigate(page):
                shell.active_page = page
                return True
            shell.navigate = navigate
            with patch('nicegui.ui.button', wraps=ui.button) as buttons:
                await show_goals(shell, *args)
                action, = [b.kwargs['on_click'] for b in buttons.call_args_list if b.args == ('사례 열기',)]
            await action()
            self.assertEqual(journal.selected_case.id, self.case.id)
            self.assertEqual(journal.open_case_tool.await_args.kwargs['goal_id'], goal.id)
            view.dispose()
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
            view.notes.value = '비고'
            await view.save()
            await view.save()
            item, = view.repo.plans()
            self.assertEqual(item.record.planned_on, date(2028, 2, 29))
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

    def test_independent_save_feedback_and_resume(self):
        from maeumnarae.views.journals.case_management import report_position as position

        async def check():
            view = self.screen()
            self.assertEqual(view.state.text, '변경사항 없음')
            view.body.content.value = '자유 본문 비공개'
            view.switch('detail')
            self.assertTrue(view.other_changes.visible)
            self.assertIn('자유서식', view.other_changes.text)
            self.assertEqual(view.state.text, '자유서식 미저장')
            self.assertIn('data-pending', view.modes['legacy_html'].props)
            view.body.content.controls['presenting_problem'].value = '항목 본문 비공개'
            await view.autosave.flush()
            self.assertIn('미저장', view.state.text)
            self.assertIn('자동 임시저장됨', view.autosave.label.text)
            await view.save()
            self.assertTrue(view.other_changes.visible)
            self.assertIn('저장됨', view.state.text)
            self.assertEqual(view.unsaved(), ['자유서식'])
            snapshot = dict(outline=False, reference=True, field=position.token('presenting_problem'))
            with patch.object(position, 'capture', AsyncMock(return_value=snapshot)):
                await view.keep_and_close()
            self.assertTrue(view.dialog.submitted.is_set())
            self.assertEqual(len(self.reports.drafts('intake')), 1)
            reopened = self.screen()
            self.assertEqual(reopened.editor.mode, 'structured')
            self.assertTrue(reopened.detailed)
            self.assertTrue(reopened.history.recovery.visible)
            item = position.read_position(reopened)
            self.assertEqual(item['field'], snapshot['field'])
            self.assertFalse(item['outline'])
            self.assertTrue(item['reference'])
            raw = position._store(view).path.read_text(encoding='utf-8')
            for secret in (self.student.name, self.case.title, '본문 비공개', 'presenting_problem'):
                self.assertNotIn(secret, raw)
            await reopened.history.recover(self.reports.drafts('intake')[0])
            self.assertEqual(reopened.editor.mode, 'legacy_html')
            self.assertEqual(reopened.body.content.value, '자유 본문 비공개')
        self.exercise(check)

    def test_position_scope_version_and_unavailable_settings(self):
        from maeumnarae.views.journals.case_management import report_position as position

        async def check():
            view = self.screen()
            view.switch('detail')
            snapshot = dict(outline=True, reference=False, field='잘못된 항목')
            with patch.object(position, 'capture', AsyncMock(return_value=snapshot)):
                await view.close()
            self.assertIsNone(position.read_position(view)['field'])
            self.assertIsNone(position.read_position(self.screen('closing')))
            student = StudentRepository(self.db).get(2)
            case, = self.cases.summaries(2)
            editor = open_document(self.db, case, 'intake', student)
            another = ReportDialog(self.cases, student, case, editor, lambda: True)
            self.assertIsNone(position.read_position(another))
            self.assertEqual(another.editor.mode, 'legacy_html')
            with patch.object(view, 'student', student):
                self.assertIsNone(position.read_position(view))
            with patch.object(view, 'case', self.other):
                self.assertIsNone(position.read_position(view))
            form = view.editor.data.definition
            changed = form.model_copy(update={'template_version': form.template_version + 1})
            with patch.object(view.editor, 'data', FormData.new(changed)):
                self.assertIsNone(position.read_position(view))
            with patch.object(position.SettingsStore, 'read', side_effect=OSError):
                reopened = self.screen()
            self.assertEqual(reopened.editor.mode, 'legacy_html')
            reopened.body.content.value = '저장 유지'
            with patch.object(position, 'capture', AsyncMock(return_value=snapshot)), patch.object(
                    position.SettingsStore, 'update', side_effect=OSError):
                await reopened.save()
                await reopened.close()
            self.assertTrue(reopened.dialog.submitted.is_set())
            self.assertEqual(self.reports.get('intake', 'legacy_html').html, '저장 유지')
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
                self.assertIn('자동 임시저장됨', auto.label.text)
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
            item = screen.repo.save(PlanDetails(plan='확인'), target, request_key=uuid4())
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

    def test_long_writing_controls_share_drafts_and_saved_values(self):
        self.reports.save(CaseReportInput.from_form(filled()))

        async def check():
            screen = self.screen()
            free = screen.body.content
            self.assertEqual(sum('writer-expand' in e.classes for e in screen.body.region.descendants()), 1)
            free.value = '<p>자유서식 원본</p>'
            screen.switch('structured')
            view = screen.body.content
            expandable = {key for key, group in view.groups.items() if 'writer-long' in group.classes}
            self.assertEqual(expandable, {'detail', 'body'})
            for key in expandable:
                children = list(view.groups[key].descendants())
                self.assertIn(view.controls[key], children)
                for name in ('writer-expand', 'writer-return', 'writer-count'):
                    self.assertEqual(sum(name in e.classes for e in children), 1)
            long_text = '한글 장문 입력과 줄바꿈을 확인합니다.\n' * 80
            view.controls['detail'].value = long_text
            view.controls['body'].value = '<p>첫 문단</p><p><b>다음 문단</b></p>'
            await screen.autosave.flush()
            draft, = self.reports.drafts('intake', 'structured')
            self.assertEqual(draft.data.values['detail'], long_text)
            await screen.save()
            self.assertIs(screen.body.content, view)
            self.assertEqual(self.reports.get('intake', 'structured').data, draft.data)
            screen.switch('legacy_html')
            self.assertEqual(screen.body.content.value, '<p>자유서식 원본</p>')
            screen.switch('structured')
            self.assertEqual(screen.body.content.controls['detail'].value, long_text)
            self.assertEqual(screen.body.content.controls['body'].value, draft.data.values['body'])
        self.exercise(check)

    def test_field_guides_are_display_only(self):
        from maeumnarae.services.case_management.report_guides import GUIDES, guides_for

        async def check():
            for kind, catalog in GUIDES.items():
                screen = self.screen(kind)
                screen.switch('structured')
                view = screen.body.content
                self.assertEqual(guides_for(view.form, view.roles), catalog)
                self.assertFalse(view.changes())
                self.assertFalse(screen.unsaved())
                self.assertIsNone(screen.autosave.first)
                self.assertEqual(set(screen.outline.buttons), set(view.groups))
                snapshot = screen.body.snapshot('structured')
                self.assertEqual(snapshot.data, screen.editor.data)
                preview = screen.editor.preview(show_empty=True)
                search = ' '.join(snapshot.data.texts(searchable_only=True))
                stored = snapshot.model_dump_json()
                for key, group in view.groups.items():
                    buttons = [e for e in group.descendants() if 'report-help' in e.classes]
                    if key not in catalog:
                        self.assertFalse(buttons)
                        continue
                    button, = buttons
                    self.assertIn(key, view.controls)
                    self.assertEqual(button.props['aria-expanded'], 'false')
                    self.assertTrue(button.props['aria-label'])
                    panel, = [e for e in group.descendants() if f'c{e.id}' == button.props['aria-controls']]
                    self.assertIn('hidden', panel.classes)
                    guide = catalog[key]
                    self.assertTrue(2 <= len(guide.questions) <= 4)
                    for text in (guide.description, *guide.questions, guide.example):
                        self.assertNotIn(text, stored)
                        self.assertNotIn(text, preview)
                        self.assertNotIn(text, search)
        self.exercise(check)

    def test_guides_require_a_verified_role_on_custom_forms(self):
        from maeumnarae.services.case_management.report_guides import guides_for
        from maeumnarae.services.case_management.report_roles import roles_for

        form = ReportForm(template_id='user.guide', template_version=1, kind='intake', name='가상 서식', sections=[
            dict(id='main', title='기본', fields=[
                dict(id='presenting_problem', type='multiline', label='주호소 내용'),
                dict(id='different', type='multiline', label='학생의 말', role='presenting_problem'),
                dict(id='other', type='number', label='다른 항목', role='client_expectations')])])
        self.assertEqual(set(guides_for(form, roles_for(form))), {'different'})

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

    def test_template_library_batch_undo_and_limit(self):
        from maeumnarae.services.case_management.templates import TemplateDraft
        from maeumnarae.services.case_management.template_library import ENTRIES
        from maeumnarae.views.journals.case_management.template_editor import TemplateEditor

        async def check():
            draft = TemplateDraft('formulation')
            editor = TemplateEditor(draft, ui.label())
            editor.add_section()
            target = editor.selected
            editor.add_library(target, ENTRIES[:3])
            self.assertIs(editor.selected, target['fields'][1])
            self.assertEqual(len(draft.sections[0]['fields']), 1)
            editor.restore()
            self.assertIs(editor.selected, target)
            self.assertEqual(len(target['fields']), 1)
            editor.restore(redo=True)
            self.assertEqual(len(target['fields']), 4)
            editor.add_library(target, ENTRIES * 6)
            self.assertIn('200', editor.message.text)
            self.assertEqual(len(target['fields']), 4)
        self.exercise(check)

    def test_template_editor_history_duplicate_delete_move_and_options(self):
        from copy import deepcopy
        from maeumnarae.services.case_management.templates import TemplateDraft
        from maeumnarae.views.journals.case_management.template_editor import TemplateEditor

        async def check():
            draft = TemplateDraft('formulation')
            editor = TemplateEditor(draft, ui.label())
            editor.history_buttons()
            states = []

            def remember():
                states.append(deepcopy(draft.data))
                self.assertEqual(len(editor.history.past), len(states) - 1)

            def prop(label):
                return next(c for c in editor.details.descendants()
                            if (c.props.get('label') or getattr(c, 'text', None)) == label)

            remember()
            editor.name.value = '새'
            editor.name.value = '새 서식'
            remember()
            field = editor.selected
            editor.change_type(field, 'single')
            remember()
            title = prop('* 항목 이름')
            title.value = '희'
            title.value = '희망 사항'
            remember()
            prop('* 선택지 1').value = '첫 선택'
            remember()
            prop('필수').value = True
            remember()
            section = draft.sections[0]
            fields = section['fields']
            editor.duplicate(fields, field)
            remember()
            self.assertIs(editor.selected, fields[1])
            self.assertNotEqual(fields[0]['id'], fields[1]['id'])
            self.assertNotEqual(fields[0]['choices'][0]['id'], fields[1]['choices'][0]['id'])
            self.assertEqual(fields[1]['choices'][0]['label'], '첫 선택')
            editor.move(fields, 1, fields, 0)
            remember()
            await editor.remove(fields, fields[0])
            remember()
            editor.add_field(section)
            remember()
            editor.add_section()
            remember()
            editor.duplicate(draft.sections, section)
            self.assertIs(editor.selected, draft.sections[1])
            remember()
            with patch('maeumnarae.views.journals.case_management.template_editor.confirm_discard',
                       return_value=True) as confirm:
                await editor.remove(draft.sections, editor.selected)
                self.assertIn('항목 2개', confirm.call_args.args[0])
            remember()
            for _ in range(2):
                for expected in reversed(states[:-1]):
                    editor.restore()
                    self.assertEqual(draft.data, expected)
                self.assertFalse(editor.undo_button.enabled)
                self.assertEqual(editor.name.value, '')
                for expected in states[1:]:
                    editor.restore(redo=True)
                    self.assertEqual(draft.data, expected)
                self.assertFalse(editor.redo_button.enabled)
            editor.restore()
            self.assertEqual(editor.selected['id'], states[-2]['sections'][1]['id'])
            editor.description.value = '새 작업'
            self.assertFalse(editor.redo_button.enabled)
            self.assertFalse(editor.history.future)

        self.exercise(check)

    def test_template_special_role_copy_and_undo(self):
        from maeumnarae.services.case_management.templates import TemplateDraft
        from maeumnarae.views.journals.case_management.template_editor import TemplateEditor

        async def check():
            draft = TemplateDraft('formulation')
            draft.data['name'] = '가상 서식'
            editor = TemplateEditor(draft, ui.label())
            editor.insert_section('method')
            method = editor.selected
            editor.duplicate(draft.sections, method)
            self.assertIn('원본', ui.notify.call_args.args[0])
            self.assertNotIn('role', editor.selected['fields'][0])
            self.assertEqual(method['fields'][0]['role'], 'approach')
            editor.restore()
            self.assertIs(editor.selected, method)
            editor.restore(redo=True)
            fields = draft.sections[0]['fields']
            editor.change_type(fields[0], 'linked')
            editor.duplicate(fields, fields[0])
            self.assertEqual(editor.selected['type'], 'multiline')
            self.assertEqual(fields[0]['type'], 'linked')
            self.assertIn('직접 입력', ui.notify.call_args.args[0])
            draft.validate()

        self.exercise(check)

    def test_template_live_preview_temporary_values_and_local_changes(self):
        from maeumnarae.services.case_management.templates import TemplateDraft
        from maeumnarae.views.journals.case_management.template_editor import TemplateEditor

        async def check():
            draft = TemplateDraft('formulation')
            draft.data['name'] = '가상 서식'
            editor = TemplateEditor(draft, ui.label())
            section = draft.sections[0]
            field = editor.selected
            card = editor.preview.cards[id(field)]
            editor.preview.heading()
            self.assertEqual(editor.preview.name.text, '가상 서식')
            temporary = card.control
            self.assertIsInstance(temporary, ui.textarea)
            temporary.value = '미리보기 전용 표식'

            def prop(kind, label):
                return next(c for c in editor.details.descendants()
                            if isinstance(c, kind) and (c.props.get('label') or getattr(c, 'text', None)) == label)

            title = prop(ui.input, '* 항목 이름')
            title.value = '가상 질문'
            prop(ui.textarea, '작성 안내 문구 (선택)').value = '가상 안내'
            prop(ui.switch, '필수').value = True
            prop(ui.checkbox, '출력에 포함').value = False
            self.assertEqual(card.title.text, '* 가상 질문')
            self.assertEqual(card.hint.text, '가상 안내')
            self.assertEqual(card.flags.text, '출력 제외')
            self.assertIs(temporary, card.control)
            self.assertIs(title, prop(ui.input, '* 항목 이름'))
            self.assertEqual(editor.locations[id(field)][2].text, '가상 질문')
            self.assertEqual(field['label'], '가상 질문')
            self.assertNotIn('미리보기 전용 표식', draft.validate().model_dump_json())
            editor.add_field(section)
            other = editor.selected
            index_row = editor.locations[id(other)][1]
            prop(ui.select, '* 입력 형식').value = 'single'
            choice = editor.preview.cards[id(other)]
            self.assertIsInstance(choice.control, ui.radio)
            self.assertIs(index_row, editor.locations[id(other)][1])
            option = other['choices'][0]
            choice.control.value = option['id']
            prop(ui.input, '* 선택지 1').value = '변경 선택지'
            self.assertEqual(choice.control.options[option['id']], '변경 선택지')
            self.assertEqual(choice.control.value, option['id'])
            for required in (True, False):
                prop(ui.switch, '필수').value = required
                self.assertEqual(choice.control.value, option['id'])
                self.assertEqual(any(isinstance(c, ui.button) and c.text == '선택 해제'
                                     for c in choice.body.descendants()), not required)
            self.assertNotIn('initial_choice', other)
            editor.tabs.value = 'preview'
            self.assertEqual(editor.split.props['data-pane'], 'preview')
            editor.pick(field, True)
            self.assertEqual(editor.split.props['data-pane'], 'properties')
            self.assertIs(editor.selected, field)
            self.assertIn('active', card.box.classes)
            self.assertNotIn('active', choice.box.classes)
            self.assertIn('selected', editor.locations[id(field)][1].classes)
            self.assertEqual(prop(ui.input, '* 항목 이름').value, '가상 질문')
            editor.select(section)
            prop(ui.textarea, '섹션 설명 (선택)').value = '섹션 설명 표식'
            self.assertEqual(editor.preview.cards[id(section)].hint.text, '섹션 설명 표식')
            self.assertEqual(temporary.value, '미리보기 전용 표식')
        self.exercise(check)

    def test_template_preview_drag_buttons_and_conditional_visibility(self):
        from maeumnarae.services.case_management.templates import TemplateDraft, new_field
        from maeumnarae.views.journals.case_management.template_editor import TemplateEditor

        async def check():
            draft = TemplateDraft('formulation')
            fields = draft.sections[0]['fields']
            source = fields[0]
            source.update(type='checkbox')
            conditional = dict(new_field(), show_when=dict(field_id=source['id'], equals=True))
            other = new_field()
            fields.extend([conditional, other])
            editor = TemplateEditor(draft, ui.label())
            preview = editor.preview
            question = preview.cards[id(source)].control
            dependent = preview.cards[id(conditional)]
            self.assertFalse(dependent.box.visible)
            editor.select(conditional)
            self.assertTrue(dependent.box.visible and dependent.hidden_note.visible)
            editor.select(source)
            question.value = True
            self.assertTrue(dependent.box.visible)
            self.assertFalse(dependent.hidden_note.visible)
            dependent.control.value = '시험 입력'
            editor.drop(SimpleNamespace(args=dict(source=3, target=1, after=False)))
            self.assertEqual(fields, [other, source, conditional])
            self.assertIs(editor.selected, other)
            self.assertIs(preview.cards[id(source)].control, question)
            self.assertEqual(list(preview.stack), [preview.cards[id(i)].box for i in draft.items()])
            editor.move(fields, 0, fields, 2)
            self.assertEqual(fields, [source, conditional, other])
            self.assertEqual(dependent.control.value, '시험 입력')
            self.assertEqual(list(preview.stack), [preview.cards[id(i)].box for i in draft.items()])
            editor.drop(SimpleNamespace(args=dict(source=2, target=1, after=False)))
            self.assertTrue(editor.message.text)
            self.assertEqual(fields, [source, conditional, other])
            editor.duplicate(fields, other)
            duplicate = editor.selected
            self.assertIsNot(preview.cards[id(duplicate)].control, preview.cards[id(other)].control)
            await editor.remove(fields, duplicate)
            self.assertNotIn(id(duplicate), preview.cards)
            self.assertEqual(dependent.control.value, '시험 입력')
        self.exercise(check)

    def test_template_preview_has_no_student_or_case_access(self):
        from maeumnarae.services.case_management.templates import BUILTINS, BlankTemplate, TemplateDraft
        from maeumnarae.views.journals.case_management.template_editor import TemplateEditor

        async def check():
            with patch.object(self.db, 'session', side_effect=AssertionError('미리보기에서 DB 접근')), \
                    patch('nicegui.run.io_bound', side_effect=AssertionError('미리보기에서 자료 조회')), \
                    patch('maeumnarae.views.journals.case_management.report_dialog.ReportAutosave',
                          side_effect=AssertionError('미리보기에서 임시저장')):
                for kind, form in BUILTINS.items():
                    draft = TemplateDraft(kind, BlankTemplate.from_form(form, include_initial=True))
                    editor = TemplateEditor(draft, ui.label())
                    before = draft.validate().model_dump_json()
                    self.assertEqual(len(editor.preview.cards), len(list(draft.items())))
                    for field in draft.fields():
                        card = editor.preview.cards[id(field)]
                        if field['type'] == 'linked':
                            self.assertNotIn(self.student.name, card.control.text)
                        if field['type'] == 'multiline':
                            card.control.value = '시험 본문'
                        if field['type'] == 'hypotheses':
                            self.assertIsNone(card.control.open_source)
                        if field['type'] == 'table':
                            self.assertIsNone(card.control.sessions)
                    self.assertEqual(before, draft.validate().model_dump_json())
                    if draft.fixed_count:
                        fixed = draft.sections[0]
                        editor.select(fixed)
                        self.assertFalse(any(isinstance(c, ui.input) for c in editor.details.descendants()))
                        editor.drop(SimpleNamespace(args=dict(source=0, target=len(editor.rows) - 1, after=True)))
                        self.assertIs(draft.sections[0], fixed)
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
