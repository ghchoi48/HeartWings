"""명부 파일 검토와 단계 전환. 실제 학생 자료나 DB를 사용하지 않는다."""

from dataclasses import replace
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

from nicegui import Client, binding, ui
from openpyxl import Workbook

from maeumnarae.services.students.roster_import import parse_import
from maeumnarae.services.students.year_preparation import prepare_draft
from maeumnarae.views.students.roster_import_view import RosterImportView
from maeumnarae.views.students.year_preparation_view import YearPreparationView


def batch(kind, *rows):
    book = Workbook()
    book.active.title = '학생' if kind == 'students' else '교사'
    for row in rows:
        book.active.append(row)
    data = BytesIO()
    book.save(data)
    return parse_import(data.getvalue(), kind)


class RosterPatternTests(TestCase):
    def setUp(self):
        client = Client(ui.page('/test-roster-patterns'))
        self.addCleanup(client.delete)
        self.enterContext(client.content)
        self.enterContext(patch('nicegui.ui.timer'))

    def build(self, view_type):
        view = view_type(None, lambda: False, lambda busy: None, None)
        view.build(on_finished=lambda: None)
        return view

    def test_file_order_and_invalid_rows_are_separate_from_save_candidates(self):
        view = self.build(RosterImportView)
        data = batch('students', ['이름', '학년', '반', '메모'],
                     ['가', 1, '1', ''], ['나', 2, '', '비공개'], ['다', 1, '2', ''])
        self.assertEqual([row.number for row in data.rows], [2, 4])
        self.assertNotIn('notes', data.invalid_rows[3])
        view.batch = replace(data, errors=(*data.errors, '4행: 이미 등록된 학생 번호입니다.'))
        view.show_preview()
        view.apply_busy(False)
        table = next(e for e in view.preview.descendants() if isinstance(e, ui.table))
        self.assertEqual([row['number'] for row in table.rows], [2, 3, 4])
        self.assertEqual(table.rows[1]['cells'][0], '나')
        self.assertIn('반', table.rows[1]['error'])
        self.assertEqual((view.total.text, view.valid.text, view.invalid.text), ('전체 3명', '정상 1명', '오류 2건'))
        self.assertFalse(view.register.enabled)

    def test_breadcrumb_keeps_all_six_steps_and_marks_only_current_step(self):
        for cls in (RosterImportView, YearPreparationView):
            workspace = self.build(cls).workspace
            self.assertEqual(workspace.steps, ('학생 파일 선택', '학생 등록 대상 확인', '학생 등록 완료',
                                               '교사 파일 선택', '교사 등록 대상 확인', '교사 등록 완료'))
            for stage in range(1, 7):
                workspace.show(stage)
                self.assertEqual(len(workspace.labels), 6)
                for index, step in enumerate(workspace.labels, 1):
                    self.assertEqual(step.props['aria-current'], 'step' if index == stage else 'false')
                    self.assertEqual(step.props['aria-label'], f'{index}단계 {workspace.steps[index - 1]}')
                    self.assertEqual('step-complete' in step.classes, index < stage)

    def test_skipping_students_keeps_teacher_at_step_four(self):
        for cls in (RosterImportView, YearPreparationView):
            view = self.build(cls)
            view.workspace.show(2)
            self.assertIn('step-complete', view.workspace.labels[0].classes)
            view.skip('students')
            binding._refresh_step()
            self.assertTrue(all('step-skipped' in step.classes for step in view.workspace.labels[:3]))
            self.assertEqual(view.workspace.labels[3].props['aria-current'], 'step')
            self.assertEqual(view.workspace.pick.text, '교사 명단 선택')
            self.assertTrue(view.workspace.files.visible)
            self.assertFalse(view.workspace.review.visible)
            view.workspace.show(5)
            view.workspace.finish('교사 명단을 저장했습니다.')
            self.assertTrue(view.workspace.completion.visible)
            self.assertEqual(view.workspace.result.text, '교사 명단을 저장했습니다.')
            self.assertEqual(view.workspace.done.text, '완료')

    def test_cancel_returns_to_student_file_selection_and_is_disabled_while_busy(self):
        for cls, attr in ((RosterImportView, 'batch'), (YearPreparationView, 'draft')):
            view = cls(None, lambda: False, lambda busy: None, None)
            view.build()
            workspace = view.workspace
            workspace.open()
            for stage in (2, 4, 5):
                if stage == 4:
                    view.skip('students')
                workspace.show(stage)
                setattr(view, attr, batch('students', ['이름', '학년', '반'], ['가', 1, '2']))
                view.apply_busy(True)
                workspace.cancel()
                self.assertTrue(workspace.dialog.value)
                self.assertEqual(workspace.stage, stage)
                self.assertTrue(all(not b.enabled for b in workspace.cancel_buttons))
                view.apply_busy(False)
                workspace.cancel()
                binding._refresh_step()
                self.assertIsNone(getattr(view, attr))
                self.assertTrue(workspace.dialog.value)
                self.assertEqual(workspace.stage, 1)
                self.assertEqual(workspace.pick.text, '학생 명단 선택')
                self.assertEqual(workspace.labels[0].props['aria-current'], 'step')
                self.assertFalse(workspace.skipped)
                self.assertTrue(workspace.files.visible)
                self.assertFalse(workspace.review.visible)
            workspace.cancel()
            self.assertFalse(workspace.dialog.value)

    def test_inline_cancel_returns_to_first_step_before_leaving_onboarding_roster(self):
        moves = []
        view = RosterImportView(None, lambda: False, lambda busy: None, None)
        view.build(on_finished=lambda: moves.append('welcome'), on_cancel=lambda: moves.append('choice'))
        view.workspace.show(5)
        view.workspace.cancel()
        self.assertEqual(moves, [])
        self.assertEqual(view.workspace.stage, 1)
        view.workspace.cancel()
        self.assertEqual(moves, ['choice'])

    def test_unresolved_students_block_confirmation_even_when_filtered_out(self):
        view = self.build(YearPreparationView)
        draft = prepare_draft(batch('students', ['이름', '학년', '반'], ['가', 1, '2']),
                              2026, 3, {7: {'name': '나'}},
                              {(7, 2026): dict(school_year=2026, grade=1, classroom='3', status='재학')}, '')
        view._set_review(draft, draft.validate())
        self.assertEqual(view.table.rows[1]['after'], '상태 미지정')
        view.search.value = '가'
        self.assertEqual(len(view.table.rows), 1)
        self.assertFalse(view.save_button.enabled)
        draft.missing_edits[7] = {'status': '전학'}
        view._set_review(draft, draft.validate())
        self.assertTrue(view.save_button.enabled)
        self.assertFalse(view.fix_errors_button.enabled)

    def test_teacher_comparison_masks_contact_and_warns_before_removal(self):
        view = self.build(YearPreparationView)
        view.workspace.show(5)
        contact = '01012345678'
        draft = prepare_draft(batch('teachers', ['이름', '연락처'], ['가', contact]), 2026, 3,
                              {1: dict(name='가', contact=contact), 2: dict(name='나', contact='1234')}, {}, '')
        view._set_review(draft, draft.validate())
        self.assertEqual(view.table.rows[0]['contact'], '일치  ·  010-••••-5678')
        self.assertNotIn(contact, str(view.table.rows))
        self.assertEqual(view.table.rows[1]['contact'], '연락처 삭제 예정')
        self.assertTrue(view.save_button.enabled)
