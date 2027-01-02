"""공용 표의 페이지 이동과 학생 검색 상태."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from nicegui import Client, ui

from maeumnarae.views.shared.data_table import data_table
from maeumnarae.views.students.student_list import StudentList


class DataTableTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Client(ui.page('/test-data-table'))
        self.addCleanup(self.client.delete)

    async def test_journal_list_cards_use_the_same_responsive_columns(self):
        from maeumnarae.views.journals.consultation_view import ConsultationView
        from maeumnarae.views.journals.counseling_view import CounselingView
        from maeumnarae.views.journals.education_event_view import EducationEventView
        from maeumnarae.views.journals.transcript_view import TranscriptView

        with self.client.content, patch('nicegui.ui.timer'):
            for view in (ConsultationView(Mock()), CounselingView(Mock(), Mock()),
                         EducationEventView(Mock()), TranscriptView(Mock(), None, None)):
                with self.subTest(view=type(view).__name__), ui.column() as panel:
                    view.build()
                    grid = next(e for e in panel.descendants() if 'grid' in e.classes)
                    self.assertIn('grid-cols-1', grid.classes)
                    self.assertIn('lg:grid-cols-[3fr_7fr]', grid.classes)

    async def test_person_lists_use_native_page_size_and_inline_filters(self):
        from maeumnarae.views.journals.consultation_view import ConsultationView

        with self.client.content, patch('nicegui.ui.timer'):
            for view, options, label in (
                (StudentList(Mock()), {'risk_group_filter': True, 'show_reset': False}, '위험관리군'),
                (StudentList(Mock()), {'special_education_filter': True, 'show_reset': False}, '일지 있음'),
                (ConsultationView(Mock()), {}, '전출자 제외'),
            ):
                with self.subTest(label=label):
                    view.build(**options)
                    table = view.table
                    self.assertFalse(any('table-reset' in e.classes for e in table.slots['top']))
                    self.assertEqual(table.props['rows-per-page-options'], [10, 20, 30])
                    self.assertFalse(any(isinstance(e, ui.select) for e in table.descendants()))
                    search = next(e for e in table.slots['top'] if isinstance(e, ui.input))
                    self.assertTrue(any('field-search' in e.classes for e in search.slots['prepend']))
                    filters = [e.text for e in search.slots['append'] if isinstance(e, ui.checkbox)]
                    self.assertEqual(filters, [label])

    async def test_student_search_binds_to_sortable_table(self):
        with self.client.content:
            students = StudentList(Mock())
            students.build(autoload=False)
            table = students.table
            self.assertTrue(any('table-reset' in e.classes for e in table.slots['top']))
            self.assertIn('pagination', table.slots)
            self.assertTrue(all(column['sortable'] for column in table.columns))
            search = next(element for element in self.client.elements.values() if isinstance(element, ui.input))
            self.assertTrue(any('field-search' in e.classes for e in search.slots['prepend']))
            search.value = '가상'
            self.assertEqual(table.filter, '가상')

    async def test_unpaged_table_has_no_page_controls(self):
        with self.client.content:
            table = data_table(columns=[dict(name='id', field='id', label='번호')], rows=[dict(id=1)], row_key='id')
            self.assertTrue(table.props['hide-pagination'])
            self.assertNotIn('pagination', table.slots)
