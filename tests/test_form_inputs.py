"""화면에 표시하는 날짜·시각과 폼이 저장하는 값의 호환성."""

from types import SimpleNamespace
from unittest import TestCase

from nicegui import Client, binding, ui

from maeumnarae.repositories.journals.attachment_repo import DraftAttachments, MAX_ATTACHMENT_BYTES
from maeumnarae.views.journals.attachment_view import AttachmentView
from maeumnarae.views.shared.form_inputs import DateInput, password_input, period_days
from maeumnarae.views.shared.school_picker import build_school_picker
from maeumnarae.views.shared.time_inputs import storage_time, time_input
from maeumnarae.views.students.enrollment_fields import bind_grade_state
from maeumnarae.views.students.roster_import_view import RosterImportView


class FormInputTests(TestCase):
    def setUp(self):
        client = Client(ui.page('/test-form-inputs'))
        self.addCleanup(client.delete)
        self.enterContext(client.content)

    def test_enrollment_labels_follow_status_without_duplicate_markers(self):
        status = ui.select(['재학', '졸업'], value='재학')
        grade = ui.select([1, 2], label='학년')
        classroom = ui.input('반')
        refresh = bind_grade_state(status, grade, classroom)
        for value, prefix in [('재학', '* '), ('졸업', ''), ('재학', '* ')]:
            status.value = value
            refresh()
            for control, label in [(grade, '학년'), (classroom, '반')]:
                self.assertEqual(control.label, prefix + label)
                self.assertEqual(control.props['aria-required'], str(bool(prefix)).lower())

    def test_roster_upload_follows_the_current_step(self):
        view = RosterImportView(None, lambda: False, lambda busy: None, lambda: None)
        view.build(on_finished=lambda: None)
        for stage, title in [(1, '학생'), (4, '교사')]:
            view.workspace.show(stage)
            binding._refresh_step()
            self.assertEqual(view.upload.label, f'* {title} 명단 선택')
            self.assertEqual(view.upload.props['format-hint'], f'{title} 명단은 XLSX 파일로 선택하세요.')
            self.assertEqual(view.upload.props['accept'], '.xlsx')
            self.assertEqual(view.upload.props['max-file-size'], 10 * 1024 ** 2)
            self.assertEqual(view.upload.props['max-files'], 1)

    def test_attachment_upload_describes_when_files_are_saved(self):
        for record_id, hint in [(None, '일지를 저장하면 함께 저장됩니다.'), (1, '일지에 저장되었습니다.')]:
            view = AttachmentView(DraftAttachments(None, 'counseling', record_id))
            view.build()
            self.assertEqual(view.upload.props['success-hint'], hint)
            self.assertTrue(view.upload.props['batch'])
            self.assertEqual(view.upload.props['max-file-size'], MAX_ATTACHMENT_BYTES)
            self.assertEqual(view.upload.props['max-files'], 10)
            self.assertEqual(view.upload.props['max-total-size'], 10 * MAX_ATTACHMENT_BYTES)

    def test_school_name_marker_tracks_registration_and_school_level(self):
        for required, prefix in [(True, '* '), (False, '')]:
            level = ui.select(['중학교', 'Wee센터'], value='중학교')
            fields = {'school_level': level}
            build_school_picker(fields, lambda: '', required=required)
            self.assertEqual(fields['school_name'].label, prefix + '학교명')
            level.value = 'Wee센터'
            self.assertEqual(fields['school_name'].label, prefix + '센터명')

    def test_single_date_picker_keeps_iso_in_change_events(self):
        events = []
        field = DateInput('상담 날짜', value='2026-12-16',
                          on_change=lambda event: events.append((event.previous_value, event.value)))
        self.assertEqual(field.props['model-value'], '2026.12.16')
        field.picker.value = '2027-01-03'
        self.assertEqual(field.value, '2027-01-03')
        self.assertEqual(field.props['model-value'], '2027.01.03')
        self.assertEqual(events, [('2026-12-16', '2027-01-03')])
        field.value = None
        self.assertIsNone(field.picker.value)
        self.assertIsNone(field.props['model-value'])

    def test_typed_range_and_calendar_use_the_same_dates(self):
        field = DateInput('운영 기간', range_input=True)
        field.value = field._event_args_to_value(SimpleNamespace(args='2026.12.01 ~ 2026.12.20'))
        self.assertEqual(field.value, '2026-12-01 - 2026-12-20')
        self.assertEqual(field.picker.value, {'from': '2026-12-01', 'to': '2026-12-20'})
        field.picker.value = {'from': '2026-12-13', 'to': '2026-12-24'}
        self.assertEqual(field.props['model-value'], '2026.12.13 ~ 2026.12.24')
        self.assertEqual(field._event_args_to_value(SimpleNamespace(args='2026-12-31')), '2026-12-31')

    def test_period_length_includes_both_ends_and_leap_day(self):
        self.assertEqual(period_days('2024-02-28 - 2024-03-01'), 3)
        self.assertEqual(period_days('2026-12-16'), 1)
        for invalid in [None, '', '2026-12-', '2026-12-16 - ', '2026-12-16 - 2026-12-12']:
            self.assertEqual(period_days(invalid), 0)

    def test_time_picker_preserves_midnight_and_noon(self):
        field = time_input('시각', value='00:05')
        self.assertEqual(field.value, '오전 12:05')
        self.assertEqual(field.picker.value, 'AM 12:05')
        field.picker.value = 'PM 12:05'
        self.assertEqual(field.value, '오후 12:05')
        self.assertEqual(storage_time(field.value), '12:05')
        field.value = '오전 12:30'
        self.assertEqual(storage_time(field.value), '00:30')
        self.assertEqual(field.picker.value, 'AM 12:30')

    def test_password_visibility_control_follows_enabled_state(self):
        field = password_input('비밀번호')
        self.assertEqual(field.props['type'], 'password')
        button, = field.slots['append'].children
        field.disable()
        self.assertFalse(button.enabled)
        field.enable()
        self.assertTrue(button.enabled)

    def test_disabled_fields_disable_picker_buttons(self):
        for field in (DateInput('날짜'), time_input('시각')):
            field.disable()
            self.assertFalse(field.button.enabled)
            field.enable()
            self.assertTrue(field.button.enabled)
