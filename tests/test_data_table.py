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

    async def test_page_size_keeps_sort_and_search(self):
        with self.client.content:
            students = StudentList(Mock())
            students.build(autoload=False, risk_group_filter=True)
            table = students.table
            self.assertIn('pagination', table.slots)
            self.assertTrue(all(column['sortable'] for column in table.columns))
            search = next(element for element in self.client.elements.values() if isinstance(element, ui.input))
            size = next(element for element in self.client.elements.values() if isinstance(element, ui.select))
            search.value = '가상'
            table.pagination = dict(page=3, rowsPerPage=10, sortBy='name', descending=True)
            size.value = 20
            self.assertEqual(table.pagination, dict(page=1, rowsPerPage=20, sortBy='name', descending=True))
            self.assertEqual(table.filter, '가상')

    async def test_unpaged_table_has_no_page_controls(self):
        with self.client.content:
            table = data_table(columns=[dict(name='id', field='id', label='번호')], rows=[dict(id=1)], row_key='id')
            self.assertTrue(table.props['hide-pagination'])
            self.assertNotIn('pagination', table.slots)
