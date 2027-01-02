"""STEP 15. 같은 학생·사례를 끝까지 유지하는 오프라인 회귀 검사와 조회 횟수 검사."""

from contextlib import closing, nullcontext
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pypdfium2 as pdfium

from maeumnarae.core import live_database as live
from maeumnarae.core.case_models import CaseGoalInput, CaseReportInput, GoalReviewInput
from maeumnarae.core.database import ConflictError, Database, DatabaseError, NotFoundError
from maeumnarae.core.dates import KST
from maeumnarae.core.models import CounselingInput, StudentInput
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_ai_repo import CaseAIRepository
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_reference_repo import CaseReferenceRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository, CaseTemplateRepository
from maeumnarae.repositories.journals.closing_repo import ClosingRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.journals.followup_repo import FollowupRepository
from maeumnarae.repositories.reports.case_print_repo import CasePrintRepository
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services import language_models
from maeumnarae.services.case_management.closing import goal_rows
from maeumnarae.services.case_management.followups import Appointment, PlanDetails
from maeumnarae.services.case_management.formulation import FORMULATION
from maeumnarae.services.case_management.report_diff import differences
from maeumnarae.services.case_management.templates import BlankTemplate, export_json
from maeumnarae.services.data_management import backup_files, independent_backup
from maeumnarae.services.reports.case_pdf import build_case_pdf
from maeumnarae.services.reports.case_print_models import CasePrintRequest
from maeumnarae.views.journals.case_management.goal_progress import chart_options
from maeumnarae.views.journals.case_management.report_dialog import open_document
from maeumnarae.views.journals.case_progress import transition
from tests.test_case_management import DatabaseTest, PASSWORD, seed, snapshot


class CaseIntegrationTests(DatabaseTest):
    def test_offline_lifecycle(self):
        self.enterContext(patch.object(language_models, 'model_directory', return_value=self.root / 'empty'))
        network = self.enterContext(patch('socket.socket.connect', side_effect=AssertionError('외부 연결')))
        inference = self.enterContext(patch('maeumnarae.services.llm.Generation.structured',
                                            side_effect=AssertionError('모델 호출')))
        with self.assertNoLogs(level='WARNING'):
            self.lifecycle()
        network.assert_not_called()
        inference.assert_not_called()

    def lifecycle(self):
        old, before = self.v11(legacy=False)
        old.lock()
        db = self.open('v11', create=False)
        self.assertEqual(snapshot(db), before)
        cases = CaseRepository(db)
        students = StudentRepository(db)
        search = SearchRepository(db)
        original = cases.summaries(1)[-1]
        owner = students.get(1)
        editor = open_document(db, original, 'intake', owner)
        self.assertEqual(editor.legacy.html, '  <b>접수원문</b> ')
        self.assertEqual(search.search('접수원문')[0].record_id, original.id)
        editor.set_html('<p>이관후수정</p>')
        edited, _ = cases.save_document(owner, original.title, editor.for_save(), expected=original,
                                        revision=1, generation=db.session_generation)
        self.assertFalse(search.search('접수원문'))
        self.assertEqual(edited.report_html, '<p>개념원문 &amp; 그대로</p>\n')
        self.assertEqual(edited.closing_html, ' 종결원문  ')
        self.assertEqual(CaseReportRepository(db, edited).version('intake', 'legacy_html', 1).html,
                         editor.legacy.html)

        student = students.create(StudentInput(name=owner.name, grade=1, classroom='나'))
        intake = open_document(db, None, 'intake', student)
        intake.switch('structured')
        intake.update(dict(presenting_problem='합성고민표식'))
        case, report = cases.save_document(student, original.title, intake.for_save(), expected=None,
                                           revision=0, generation=db.session_generation)
        data = CaseDataRepository(db, case)
        refs = CaseReferenceRepository(db, case)
        ai = CaseAIRepository(db, case)
        detail = report.data.updated(dict(strengths='상세강점표식'))
        refs.save(CaseReportInput.from_form(detail), revision=1)
        item = next(r for r in refs.intake_items() if r.field_id == 'strengths')
        text, _ = refs.read(item)
        self.assertEqual(text, '상세강점표식')
        form = FormData.new(FORMULATION).updated(dict(approach='five_p', protective=text))
        first = refs.save(CaseReportInput.from_form(form))
        goal = data.save_goal(CaseGoalInput(goal='합성목표표식', evaluation='ten', target='8', direction='higher'))
        day = datetime(2026, 3, 10, 9, tzinfo=KST)
        for n, score in enumerate((0, 3, 7)):
            start = day + timedelta(days=n)
            entry = CounselingRepository(db).create(CounselingInput(
                student_id=student.id, case_id=case.id, title='연습', starts_at=start, duration_minutes=40,
                content_markdown=f'공개회기표식{n}', private_note_html='사적메모표식', status='completed'))
            data.save_review(GoalReviewInput(goal_id=goal.id, counseling_id=entry.id, score=score,
                                            evaluator='client', reviewed_on=start.date()))
        history = data.goal_history(goal.id)
        series, = chart_options(history.series()[0])['series']
        self.assertEqual([d['value'] for d in series['data']], [0, 3, 7])
        self.assertEqual([ai.preview(r).text for r in ai.candidates('journal')],
                         [f'공개회기표식{n}' for n in (2, 1, 0)])
        second = refs.save(CaseReportInput.from_form(form.updated(dict(current='개념화수정표식'))), revision=1)
        self.assertEqual(refs.version('formulation', 'structured', 1), first)
        self.assertEqual([d.after for d in differences(first, second)], ['개념화수정표식'])
        ending = open_document(db, case, 'closing', student)
        ending.switch('structured')
        plan, outcomes = goal_rows(history)
        ending.update(dict(plans=[plan], outcomes=outcomes, opinion='종결의견표식'))
        saved = refs.save(ending.for_save())
        self.assertEqual((saved.data.values['sessions'], saved.data.values['minutes']), (3, 120))
        self.assertEqual(data.state().status, 'intake')

        def change(status):
            summary, = cases.summaries(student.id)
            data.save_state(transition(summary, status), revision=summary.revision)

        change('closed')
        followups = FollowupRepository(db, case)
        appointment = Appointment(starts_at=day + timedelta(days=20), duration_minutes=30)
        details = PlanDetails(plan='추수 확인')
        booked = followups.save(details, appointment, request_key=uuid4())
        self.assertEqual(ClosingRepository(db, case).summary()['sessions'], 3)
        followups.save(PlanDetails(plan=details.plan, result='진행 완료'),
                       appointment.model_copy(update=dict(status='completed')), request_key=uuid4(), original=booked)
        change('active')
        self.assertIsNone(data.state().closed_on)
        self.assertEqual(ClosingRepository(db, case).summary()['sessions'], 4)
        self.assertEqual(refs.get('closing', 'structured'), saved)

        draft_input = CaseReportInput.from_form(detail.updated(dict(presenting_problem='미저장표식')))
        draft = refs.save_draft(draft_input, 'old', base_revision=2)
        claimed = refs.recover(draft, 'new', 2)
        with self.assertRaises(ConflictError):
            refs.save(draft_input, draft=draft, revision=2)
        self.assertEqual(refs.drafts('intake'), [claimed])
        self.assertEqual(search.search('합성고민표식')[0].owner_id, student.id)
        for term in ('미저장표식', '사적메모표식'):
            self.assertFalse(search.search(term))
        pdf = build_case_pdf(CasePrintRepository(db, case).snapshot(CasePrintRequest()))
        with pdfium.PdfDocument(pdf) as document:
            pages = []
            for page in document:
                with closing(page.get_textpage()) as contents:
                    pages.append(contents.get_text_bounded())
        printed = ''.join(pages)
        self.assertIn('종결의견표식', printed)
        for marker in ('사적메모표식', '미저장표식', '이관후수정'):
            self.assertNotIn(marker, printed)
        refs.save(draft_input, draft=claimed, revision=2)
        self.assertFalse(refs.drafts('intake'))
        self.assertFalse(search.search('합성고민표식'))
        self.assertEqual(search.search('미저장표식')[0].record_id, case.id)
        search.rebuild()
        self.assertEqual(search.search('미저장표식')[0].record_id, case.id)
        DeletionRepository(db).delete('case', case.id)
        self.assertFalse(search.search('합성목표표식'))
        self.assertFalse(search.search('공개회기표식'))
        self.assertFalse(search.search('미저장표식'))
        with self.assertRaises(NotFoundError):
            refs.read(item)
        self.assertEqual(cases.list(owner.id)[-1], edited)
        self.integrity(db)
        db.lock()
        for file in self.root.rglob('*'):
            if file.is_file():
                raw = file.read_bytes()
                for marker in ('사적메모표식', '공개회기표식', '미저장표식', '이관후수정'):
                    self.assertNotIn(marker.encode(), raw)

    def test_blank_metadata_is_not_a_formulation_and_cutoff_preserves_microseconds(self):
        db = self.open()
        seed(db)
        student = StudentRepository(db).get(1)
        intake = open_document(db, None, 'intake', student)
        case, _ = CaseRepository(db).save_document(student, '새 사례', intake.for_save(), expected=None,
                                                   revision=1, generation=db.session_generation)
        ai = CaseAIRepository(db, case)
        self.assertIsNone(ai.last_formulation())
        ai.save(CaseReportInput.from_form(FormData.new(FORMULATION).updated({'facts': '관찰'})))
        with db.session(write=True) as con:
            con.execute("""UPDATE case_reports SET updated_at='2026-03-12T01:00:00.123100+00:00'
                           WHERE case_id=? AND kind='formulation' AND format='structured'""", (case.id,))
        since = ai.last_formulation()
        for delta in (-1, 0, 1):
            entry = CounselingRepository(db).create(CounselingInput(
                student_id=1, case_id=case.id, title='시각', starts_at=since, status='completed', content_markdown='새 자료'))
            with db.session(write=True) as con:
                con.execute('UPDATE counseling SET created_at=? WHERE id=?',
                            ((since + timedelta(microseconds=delta)).isoformat(), entry.id))
        self.assertEqual([item.key for item in ai.candidates('journal', since=since)], [entry.id])

    def test_partial_restore_checks_committed_copy_before_replacement(self):
        source = self.open()
        seed(source)
        kind = 'counseling_school'
        path = independent_backup.create(source, self.root / 'source.mnbak', PASSWORD, kind=kind)
        target = live.open_live_database(PASSWORD, self.root / 'target' / 'test.db', create=True,
                                         recovery_material=live.issue_recovery_material(PASSWORD))
        self.addCleanup(target.lock)
        StudentRepository(target).create(StudentInput(name='유지표식', grade=1, classroom='가'))
        search = SearchRepository(target)
        search.rebuild()
        before = target.path.read_bytes()
        original = live._integrity
        checked = []

        def fail_verification(con):
            original(con)
            file = Path(con.execute('PRAGMA database_list').fetchone()[2])
            if file == plan.workspace.path / 'replacement.db':
                # 독립 읽기 연결에서 변경이 보이고, 실제 대상은 아직 교체 전이어야 한다.
                copy = Database._from_dek(target._dek, file)
                self.addCleanup(copy.lock)
                with copy.session() as probe:
                    checked.append(probe.execute('SELECT count(*) FROM students').fetchone()[0])
                raise DatabaseError('사본 검증 실패')

        for failure in ('space', 'verify'):
            plan = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
            if failure == 'space':
                fault = patch.object(backup_files, 'require_space', side_effect=DatabaseError('공간 부족'))
            else:
                fault = patch.object(live, '_integrity', side_effect=fail_verification)
            with fault, self.assertRaisesRegex(DatabaseError, '공간 부족|사본 검증 실패'):
                backup_files.apply_restore(target, plan, current_password=PASSWORD)
            self.assertFalse(plan.workspace.path.exists())
            self.assertFalse(target.is_locked)
            self.assertEqual(target.path.read_bytes(), before)
            self.assertTrue(search.search('유지표식'))
            self.assertFalse(search.search('접수원문'))
        self.assertEqual(checked, [2])

    def test_template_export_and_editor_snapshot(self):
        db = self.open()
        seed(db)
        case = CaseRepository(db).summaries(1)[-1]
        student = StudentRepository(db).get(1)
        templates = CaseTemplateRepository(db)
        blank = BlankTemplate.from_form(FORMULATION)
        custom = templates.save(blank.as_input())
        reports = CaseReportRepository(db, case)
        document = CaseReportInput.from_form(FormData.new(custom.form()).updated(dict(facts='상담원문표식')))
        reports.save(document)
        reports.save_draft(document, 'copy', base_revision=1)
        templates.save(blank.model_copy(update=dict(name='교체')).as_input(custom.template_id), version=1)
        with patch.object(db, 'session', wraps=db.session) as calls:
            editor = open_document(db, case, 'formulation', student)
        self.assertEqual(editor.data, document.data)
        self.assertEqual(editor.draft_count, 1)
        exported = export_json(BlankTemplate.from_form(editor.data.definition)).decode()
        for marker in ('상담원문표식', student.name, custom.template_id):
            self.assertNotIn(marker, exported)
        self.assertEqual(calls.call_count, 1)

    def test_pdf_queries_independent_of_goal_count(self):
        db = self.open()
        seed(db)
        other, case = CaseRepository(db).summaries(1)
        data = CaseDataRepository(db, case)
        CaseDataRepository(db, other).save_goal(CaseGoalInput(goal='별도사례'))
        printer = CasePrintRepository(db, case)
        request = CasePrintRequest(sections=('goals', 'charts'))
        for n in range(6):
            goal = data.save_goal(CaseGoalInput(goal=f'목표명{n}', position=5-n, evaluation='ten'))
            if n:
                data.save_review(GoalReviewInput(goal_id=goal.id, counseling_id=1, reviewed_on='2026-01-02',
                                                evaluator='client', score=n))
        queries = []
        with db.session() as con, patch.object(db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            goals, charts = printer.snapshot(request).documents
            con.set_trace_callback(None)
        self.assertEqual([b.title.split(' · ')[-1] for b in goals.blocks if b.title.startswith('목표 ')],
                         [f'목표명{n}' for n in reversed(range(6))])
        self.assertEqual(len(charts.blocks), 5)
        self.assertNotIn('별도사례', str(goals))
        self.assertEqual(len(queries), 4)
