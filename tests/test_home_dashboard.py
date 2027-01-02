"""홈 배치, 이름 가림, 한국 시각 일정과 사용자 화면 설정 회귀 검사."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from maeumnarae.core.dates import KST
from maeumnarae.core.live_database import open_live_database
from maeumnarae.core.models import CounselingCaseInput, CounselingInput, StudentInput
from maeumnarae.repositories.home.home_repo import HomeRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.views.home import dashboard_layout
from maeumnarae.views.settings.display_settings import DisplaySettings
from maeumnarae.widgets.base import masked_name
from maeumnarae.widgets.today import schedule_status


class HomeTests(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.db = open_live_database('synthetic home password', self.path / 'example.db', create=True)
        self.addCleanup(self.db.lock)
        self.home = HomeRepository(self.db)

    def test_default_and_saved_dashboard(self):
        state = self.home.dashboard()
        self.assertEqual(set(state['instances'].values()),
                         {'today', 'calendar', 'scheduled_journals', 'followups', 'todo'})
        for columns in dashboard_layout.COLUMNS:
            layout = dashboard_layout.project(state['layouts']['24'], columns)
            dashboard_layout.validate(layout, columns, state['instances'])
        state['instances'].pop('today')
        state['layouts']['24'] = [row for row in state['layouts']['24'] if row['id'] != 'today']
        saved = self.home.save_dashboard(state)
        self.assertEqual(HomeRepository(self.db).dashboard(), saved)

    def test_grid_preserves_shared_edges_between_column_counts(self):
        state = self.home.dashboard()
        for columns in (17, 23, 25, 34, 40, 91):
            with self.subTest(columns=columns):
                cards = dashboard_layout.layout_for_columns(state['layouts'], columns)
                dashboard_layout.validate(cards, columns, state['instances'])
                for y, count in ((0, 2), (8, 3)):
                    row = [card for card in cards if card['y'] == y]
                    self.assertEqual(len(row), count)
                    self.assertEqual(sum(card['w'] for card in row), columns)

    def test_wide_grid_saves_and_reuses_nearest_layout(self):
        state = self.home.dashboard()
        cards = dashboard_layout.layout_for_columns(state['layouts'], 40)
        self.assertGreater(cards[0]['w'], 24)
        cards[-1]['y'] += 2
        state['layouts']['40'] = cards
        self.home.save_dashboard(state)
        saved = HomeRepository(self.db).dashboard()['layouts']
        self.assertEqual(dashboard_layout.layout_for_columns(saved, 40), cards)
        self.assertEqual(dashboard_layout.layout_for_columns(saved, 39)[-1]['y'], cards[-1]['y'])
        self.assertEqual(dashboard_layout.layout_for_columns(saved, 24)[-1]['y'], 8)

    def test_legacy_grid_still_rounds_odd_sizes_up(self):
        legacy = dict(id='memo', kind='memo', grid='square48', x=3, y=5, width=9, height=180)
        state = dashboard_layout.migrate([legacy], {}, HomeRepository.normalize_layout)
        self.assertEqual(state['layouts']['24'], [dict(id='memo', x=1, y=2, w=5, h=5)])

    def test_schedule_is_local_sorted_and_does_not_copy_journal_contents(self):
        student = StudentRepository(self.db).create(StudentInput(name='한서윤', grade=2, classroom='3'))
        case = CaseRepository(self.db).save(CounselingCaseInput(student_id=student.id, title='또래 관계'))
        now = datetime(2026, 12, 31, 12, tzinfo=KST)
        for hour, status in [(4, 'scheduled'), (-3, 'completed'), (12, 'scheduled'),
                             (-2, 'cancelled'), (0, 'scheduled'), (-13, 'scheduled')]:
            CounselingRepository(self.db).create(CounselingInput(
                student_id=student.id, case_id=case.id, starts_at=now + timedelta(hours=hour),
                title='상담', status=status, content_markdown='본문', private_note_html='비밀 메모'))
        rows = self.home.daily_schedule(date(2026, 12, 31))
        self.assertEqual([schedule_status(entry, now)[0] for entry, _ in rows],
                         ['완료', '취소', '미작성', '예약'])
        for entry, classroom in rows:
            self.assertEqual(classroom, '2학년 3반')
            self.assertEqual(entry.content, '')
            self.assertEqual(masked_name(entry.student_name), '○○○')

    def test_privacy_and_display_preferences(self):
        self.assertEqual([masked_name(s) for s in ('', '한', '한별', '한서윤', '가나다라')],
                         ['', '○', '○○', '○○○', '○○○○'])
        path = self.path / 'display.json'
        self.assertEqual(DisplaySettings(path).values['primary'], '#076A62')
        saved = dict(mode='dark', size=21, font='system', primary='#349e49')
        path.write_text(json.dumps(saved), encoding='utf-8')
        self.assertEqual(DisplaySettings(path).values, dict(mode='dark', zoom=130, font='system', primary='#349e49'))
        with patch('maeumnarae.views.settings.display_settings.update_native_zoom', return_value=False), \
                patch('nicegui.ui.run_javascript') as run_js:
            display = DisplaySettings(path)
            display.change('zoom', 125)
            self.assertIn('"--app-zoom", "1.25"', run_js.call_args.args[0])
            self.assertEqual(DisplaySettings(path).values['zoom'], 125)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['primary'], saved['primary'])


class DisplayTests(TestCase):
    def test_native_zoom_only_accepts_slider_levels(self):
        display = DisplaySettings()
        self.assertEqual(display.values['zoom'], 100)
        with patch('maeumnarae.views.settings.display_settings.update_native_zoom', return_value=True) as zoom, \
                patch('nicegui.ui.run_javascript') as run_js:
            for invalid in (70, 108, 145, '100', None):
                display.change('zoom', invalid)
            zoom.assert_not_called()
            display.change('zoom', 75)
            zoom.assert_called_once_with(.75)
            display.change('zoom', 140)
            zoom.assert_called_with(1.4)
            run_js.assert_not_called()

    def test_theme_uses_white_until_black_contrast_exceeds_twice_white(self):
        display = DisplaySettings()
        with patch('nicegui.ui.colors'), patch('nicegui.ui.run_javascript') as apply_theme:
            for color, expected in (('#349e49', '#ffffff'), ('#3875f6', '#ffffff'),
                                    ('#8e8e8e', '#ffffff'), ('#8f8f8f', '#000000')):
                with self.subTest(color=color):
                    display.change('primary', color)
                    apply_theme.assert_called_with(f'applyWorkspaceTheme("{color}", "{expected}")')
