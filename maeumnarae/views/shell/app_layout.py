"""사이드바와 클라이언트별 화면 전환. 화면 인스턴스를 유지해 검색 상태를 보존한다."""

from nicegui import background_tasks, run, ui
from collections.abc import Awaitable, Callable

from maeumnarae.core.dates import KST, today_kst
from maeumnarae.core.database import DatabaseError
from maeumnarae.core.program_info import WEBSITE_URL
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.views.home.home_view import HomeView
from maeumnarae.repositories.home.home_repo import HomeRepository
from maeumnarae.views.students.student_view import StudentView
from maeumnarae.views.journals.counseling_view import CounselingView
from maeumnarae.views.journals.transcript_view import TranscriptView
from maeumnarae.views.journals.group_counseling_view import GroupCounselingView
from maeumnarae.repositories.journals.group_counseling_repo import GroupCounselingRepository
from maeumnarae.repositories.reports.reporting_repo import ReportingRepository
from maeumnarae.views.calendar.calendar_view import CalendarView
from maeumnarae.repositories.calendar.calendar_repo import CalendarRepository
from maeumnarae.services.calendar.calendar_window import CalendarWindow
from maeumnarae.views.reports.statistics_view import StatisticsView
from maeumnarae.views.journals.special_education_view import SpecialEducationView
from maeumnarae.views.journals.consultation_view import ConsultationView
from maeumnarae.repositories.students.teacher_repo import TeacherRepository
from maeumnarae.repositories.journals.education_event_repo import EducationEventRepository
from maeumnarae.views.journals.education_event_view import EducationEventView
from maeumnarae.views.journals.psychological_test_view import PsychologicalTestView
from maeumnarae.views.settings.settings_view import build_settings
from maeumnarae.views.settings.display_settings import DisplaySettings
from maeumnarae.views.shared.confirm_dialog import confirm_discard
from maeumnarae.views.shell.auto_lock import AutoLock
from maeumnarae.views.shell.global_search import GlobalSearch, SearchPage
from maeumnarae.views.shell.automatic_backup import AutomaticBackupMonitor
from maeumnarae.views.reports.journal_print_view import invalidate_prints
from maeumnarae.core.settings_store import SettingsStore
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository


class AppLayout:
    """DB를 연 클라이언트 안에서 홈, 학생 관리, 상담 일지를 조립한다."""

    def __init__(self, students: StudentRepository, counseling: CounselingRepository, reporting: ReportingRepository,
                 on_lock: Callable[[], Awaitable[None]] | None = None,
                 display: DisplaySettings | None = None,
                 *, google_sync=None, show_google_connect: bool = False,
                 counselor_name: str = '', on_header_change: Callable[[str], None] | None = None):
        self.students = students
        self.counseling = counseling
        self.transcripts = TranscriptView(students.database, lambda: self.navigate('transcripts'), self.open_journal)
        self.reporting = reporting
        self.on_lock = on_lock
        self.display = display
        store = display.store if display else SettingsStore(None)
        self.auto_lock = AutoLock(store, self.lock_database)
        self.search = GlobalSearch(students.database, store, self.open_search_result, self.open_search_page)
        self.search_page = SearchPage(self.search.repository, self.open_search_result)
        self.counselor_name = counselor_name
        self.on_header_change = on_header_change
        self.school = SchoolSettingsRepository(students.database)
        self.active_page = 'home'
        self.confirming_navigation = False
        self.student_view: StudentView | None = None
        self.counseling_view: CounselingView | None = None
        self.group_view: GroupCounselingView | None = None
        self.calendar_view: CalendarView | None = None
        self.calendar_repository = CalendarRepository(reporting.database)
        self.calendar_window = CalendarWindow(self.calendar_repository, google_sync)
        self.show_google_connect = show_google_connect
        self.statistics_view: StatisticsView | None = None
        self.refresh_settings: Callable[[], Awaitable[None]] | None = None
        self.consultation_view: ConsultationView | None = None
        self.special_education_view: SpecialEducationView | None = None
        self.education_event_view: EducationEventView | None = None
        self.psychological_test_view: PsychologicalTestView | None = None
        self.opening_schedule = False
        self.panels = {}
        self.buttons = {}
        self.student_revision = students.database.student_revision
        self.refreshing_students = False

    def build(self, content: ui.column, drawer: ui.left_drawer, header: ui.header) -> None:
        """최상위 레이아웃 요소는 진입점에서 생성하고 여기서는 내용만 구성한다."""
        drawer.classes('flex flex-col flex-nowrap')

        def collapsed_tooltip(text=''):
            return ui.tooltip(text).props('delay=500').bind_visibility_from(
                drawer.client.layout, 'classes', backward=lambda classes: 'sidebar-collapsed' in classes)

        with drawer:
            with ui.row().classes('sidebar-profile items-center flex-nowrap'):
                ui.icon('person').classes('profile-avatar')
                self.profile_name = ui.label().classes('truncate')
                self.profile_tooltip = collapsed_tooltip()
                self._update_profile()
            for page, title, icon in [('home', '홈', 'home'), ('students', '학생 관리', 'person_outline'),
                                      ('calendar', '캘린더', 'calendar_month'),
                                      ('groups', '집단 상담', 'groups'),
                                      ('education_events', '교육/행사', 'event'),
                                      ('special_education', '특별교육', 'menu_book'),
                                      ('consultation', '자문', 'forum'),
                                      ('transcripts', '녹음 축어록', 'graphic_eq'),
                                      ('statistics', '통계', 'bar_chart'),
                                      ('settings', '설정', 'settings')]:
                if page == 'settings':
                    ui.space().classes('min-h-4')
                    with ui.button(icon='help_outline').props(
                        f'flat align=left href={WEBSITE_URL}/wiki/ '
                        'target=_blank rel=noopener aria-label="도움말"'
                    ).classes('w-full rounded-lg'):
                        ui.label('도움말').classes('sidebar-label')
                        collapsed_tooltip('도움말')
                self.buttons[page] = ui.button(
                    icon=icon, on_click=lambda page=page: self.navigate(page),
                ).props(f'flat align=left aria-label="{title}"').classes('w-full rounded-lg')
                with self.buttons[page]:
                    ui.label(title).classes('sidebar-label')
                    collapsed_tooltip(title)
                if page in ('calendar', 'consultation'):
                    ui.separator()
        self.search.install(header)
        self.auto_lock.install_header(header)
        with content:
            self.panels['home'] = ui.column().classes('w-full')
            with self.panels['home']:
                self.home_view = HomeView(HomeRepository(self.students.database,
                                                          self.display.store if self.display else None),
                                          TeacherRepository(self.students.database),
                                          lambda: self.navigate('students'),
                                          calendar_window=self.calendar_window,
                                          on_calendar=lambda: self.navigate('calendar'),
                                          on_goals=self.open_goal_list,
                                          is_active=lambda: self.active_page == 'home',
                                          on_open_schedule=self.open_schedule, on_open_linked=self.open_linked_schedule)
                self.home_view.build(self.counselor_name)
            self.panels['search'] = ui.column().classes('w-full')
            self.panels['goal_list'] = ui.column().classes('w-full')
            self.panels['students'] = ui.column().classes('w-full')
            self.panels['counseling'] = ui.column().classes('w-full')
            self.panels['groups'] = ui.column().classes('w-full')
            self.panels['special_education'] = ui.column().classes('w-full')
            self.panels['consultation'] = ui.column().classes('w-full')
            self.panels['education_events'] = ui.column().classes('w-full')
            self.panels['settings'] = ui.column().classes('w-full')
            self.panels['calendar'] = ui.column().classes('w-full')
            self.panels['transcripts'] = ui.column().classes('w-full')
            self.transcripts.panel = self.panels['transcripts']
            self.panels['statistics'] = ui.column().classes('w-full')
            for name, panel in self.panels.items():
                panel.classes(f'app-page page-{name}')
                if name not in ('home', 'settings', 'statistics', 'calendar', 'search', 'goal_list'):
                    panel.classes('scrollable-card-page')
        self._show_page('home')
        with content:
            content.client.on_delete(self.calendar_window.stop)
            content.client.on_delete(self.clear_transcripts)
            ui.timer(0, self.prepare_calendar, once=True)
            ui.timer(0.5, self.refresh_students)
            self.automatic_backup = AutomaticBackupMonitor(self.students.database)
            self.automatic_backup.install()

    def _update_profile(self) -> None:
        name = self.counselor_name.strip()
        label = f'{name} 선생님' if name else '상담교사'
        self.profile_name.set_text(label)
        self.profile_tooltip.set_text(label)

    def school_saved(self, header_title: str, counselor_name: str) -> None:
        self.counselor_name = counselor_name
        self._update_profile()
        self.home_view.set_counselor_name(counselor_name)
        if self.on_header_change is not None:
            self.on_header_change(header_title)

    def prepare_calendar(self) -> None:
        self.calendar_window.prepare(self.calendar_view.anchor if self.calendar_view else today_kst())

    async def lock_database(self) -> None:
        self.automatic_backup.stop()
        try:
            self.active_page = 'locked'
            if self.counseling_view:
                self.counseling_view.close_reports()
            self.search.lock()
            if self.search_page.active:
                self.search_page.lock()
            self.panels['search'].clear()
            self.panels['goal_list'].clear()
            self.panels['settings'].clear()
            await self.clear_transcripts()
            self.calendar_window.stop()
            invalidate_prints(self.panels['home'].client)
        finally:
            if self.on_lock is not None:
                await self.on_lock()
            else:
                await run.io_bound(self.students.database.lock)
                ui.navigate.to('/')

    async def clear_transcripts(self):
        if self.transcripts.save_task is not None:
            await self.transcripts.flush_changes(self.transcripts.ticket)
        self.transcripts.close()

    async def refresh_roster(self, kind: str) -> None:
        if kind == 'legacy':
            await self.refresh_students()
            if self.consultation_view is not None:
                await self.consultation_view.reload()
            if self.group_view and not self.group_view.editor_open:
                await self.group_view.load_groups()
        elif kind == 'students':
            await self.refresh_students()
        elif self.consultation_view is not None:
            await self.consultation_view.reload()

    async def refresh_students(self) -> None:
        """커밋된 학생 변경을 숨겨진 화면에도 반영하고 편집 중에는 갱신을 미룬다."""
        revision = self.students.database.student_revision
        if self.refreshing_students or revision == self.student_revision:
            return
        if any(view and view.editor_open for view in
               (self.student_view, self.counseling_view, self.group_view, self.special_education_view, self.psychological_test_view)):
            return
        self.refreshing_students = True
        try:
            if self.student_view:
                await self.student_view.student_list.reload()
                if self.student_view.selected:
                    await self.student_view.load_profile(self.student_view.selected.id)
            for view in (self.counseling_view, self.special_education_view, self.psychological_test_view):
                if view is None:
                    continue
                if hasattr(view, 'student_list'):
                    await view.student_list.reload()
                if view.selected:
                    selected_id = view.selected.id
                    student = await run.io_bound(self.students.get, selected_id)
                    if view.selected and view.selected.id == selected_id:
                        if student is None:
                            await view.select_student(None)
                        else:
                            view.selected = student
                            view.student_heading.text = f'{student.name} · {student.enrollment_label}'
            if self.group_view and self.group_view.selected:
                await self.group_view.select_group(self.group_view.selected.id)
            if self.calendar_view:
                await self.calendar_view.reload()
            if self.statistics_view:
                await self.statistics_view.load()
            self.student_revision = revision
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
        finally:
            self.refreshing_students = False

    async def open_search_page(self, query, scopes):
        if self.active_page == 'locked' or self.students.database.is_locked:
            return
        if not await self.navigate('search'):
            return
        with self.panels['search']:
            self.search_page.build(scopes, query)

    async def navigate(self, page: str) -> bool:
        """현재 페이지를 숨기기 전에만 변경 사항을 확인한다."""
        if self.active_page == 'locked' or self.confirming_navigation:
            return False
        if page not in self.panels:
            raise ValueError(f'지원하지 않는 화면: {page}')
        if page != self.active_page:
            editors = []
            if self.active_page == 'counseling':
                # 두 탭은 같은 페이지에 남아 있으므로 한 번에 확인한다.
                if self.counseling_view.report_open:
                    return False
                editors = [self.counseling_view, self.psychological_test_view]
            elif self.active_page == 'education_events':
                if self.education_event_view.deleting:
                    return False
                editors = [self.education_event_view]
            if any(editor.editor_saving for editor in editors):
                return False
            changed = [editor for editor in editors if editor.editor_open]
            if changed:
                self.confirming_navigation = True
                try:
                    if not await confirm_discard() or self.active_page == 'locked':
                        return False
                    for editor in changed:
                        editor.clear_editor()
                finally:
                    self.confirming_navigation = False
        self._show_page(page)
        return True

    def _show_page(self, page: str) -> None:
        """최초 진입 시 생성한 화면을 유지하며 전환한다."""
        invalidate_prints(self.panels['home'].client)
        if page == 'transcripts' and self.transcripts.table is None:
            self.transcripts.build()
        if page == 'students' and self.student_view is None:
            with self.panels['students']:
                self.student_view = StudentView(self.students, self.counseling, self.school, self.open_student_counseling)
                self.student_view.build()
        if page == 'counseling' and self.counseling_view is None:
            with self.panels['counseling']:
                with ui.row().classes('journal-heading w-full items-center justify-between'):
                    counseling_heading = ui.label('일지 관리').classes('text-3xl font-bold text-slate-800')
                    ui.button('학생 관리', icon='arrow_back', on_click=lambda: self.navigate('students')).props('outline')
                with ui.tabs().props('inline-label align=left').classes('w-full') as self.counseling_tabs:
                    ui.tab('logs', label='상담 일지', icon='edit_note')
                    ui.tab('tests', label='심리 검사', icon='psychology')
                self.counseling_tabs.on_value_change(lambda: invalidate_prints())
                self.psychological_test_view = PsychologicalTestView(self.students)
                self.counseling_view = CounselingView(
                    self.students, self.counseling, self.refresh_student_timeline,
                    self.psychological_test_view.select_student)
                self.counseling_view.transcripts = self.transcripts
                counseling_heading.bind_text_from(
                    self.counseling_view, 'selected',
                    backward=lambda student: (
                        f'{student.name} · {student.enrollment_label}'
                        if student else '일지 관리'
                    ),
                )
                with ui.tab_panels(self.counseling_tabs, value='logs').classes('w-full bg-transparent'):
                    with ui.tab_panel('logs').classes('p-0'):
                        self.counseling_view.build()
                        self.counseling_view.student_heading.set_visibility(False)
                    with ui.tab_panel('tests').classes('p-0'):
                        self.psychological_test_view.build(embedded=True)
        if page == 'groups' and self.group_view is None:
            with self.panels['groups']:
                self.group_view = GroupCounselingView(GroupCounselingRepository(self.counseling.database), self.refresh_group_timeline)
                self.group_view.transcripts = self.transcripts
                self.group_view.build()
        if page == 'special_education' and self.special_education_view is None:
            with self.panels['special_education']:
                self.special_education_view = SpecialEducationView(self.students, self.refresh_student_timeline)
                self.special_education_view.transcripts = self.transcripts
                self.special_education_view.build()
        if page == 'calendar' and self.calendar_view is None:
            with self.panels['calendar']:
                self.calendar_view = CalendarView(self.calendar_repository, self.open_schedule, self.open_linked_schedule,
                                                  window=self.calendar_window,
                                                  show_google_connect=self.show_google_connect,
                                                  is_active=lambda: self.active_page == 'calendar')
                self.calendar_view.build()
        elif page == 'calendar' and self.calendar_view is not None:
            with self.panels['calendar']:
                ui.timer(0, self.calendar_view.reload, once=True)
        if page == 'consultation' and self.consultation_view is None:
            with self.panels['consultation']:
                self.consultation_view = ConsultationView(TeacherRepository(self.students.database))
                self.consultation_view.transcripts = self.transcripts
                self.consultation_view.build()
        if page == 'education_events' and self.education_event_view is None:
            with self.panels['education_events']:
                self.education_event_view = EducationEventView(EducationEventRepository(self.students.database))
                self.education_event_view.build()
        if page == 'statistics' and self.statistics_view is None:
            with self.panels['statistics']:
                self.statistics_view = StatisticsView(self.reporting, self.display)
                self.statistics_view.build()
        if self.active_page == 'search':
            self.search_page.deactivate()
            self.panels['search'].clear()
        previous_page = self.active_page
        if previous_page == 'goal_list':
            self.panels['goal_list'].clear()
        self.active_page = page
        self.home_view.update_widgets()
        for name, panel in self.panels.items():
            panel.set_visibility(name == page)
        if page == 'settings' and previous_page != page:
            if self.refresh_settings is None:
                with self.panels['settings']:
                    self.refresh_settings = build_settings(
                        self.display, self.school, self.students.database, self.school_saved,
                        self.refresh_roster, auto_lock=self.auto_lock, is_active=lambda: self.active_page == 'settings',
                        search=self.search)
            else:
                background_tasks.create(self.refresh_settings(), context=self.panels['settings'])
        for name, button in self.buttons.items():
            if name == ('students' if page == 'counseling' else page):
                button.props('aria-current=page')
            else:
                button.props(remove='aria-current')

    async def open_goal_list(self, metric, day, ahead, gap):
        from maeumnarae.views.journals.case_management.goal_list import show_goals
        db = self.students.database
        if self.active_page != 'home' or db.is_locked or self.home_view.editing:
            return
        if await self.navigate('goal_list'):
            with self.panels['goal_list']:
                await show_goals(self, metric, day, ahead, gap)

    async def open_student_counseling(self, student_id: int) -> bool:
        """학생 관리에서 선택한 학생의 상담 사례와 심리검사를 함께 연다."""
        if not await self.navigate('counseling'):
            return False
        self.counseling_tabs.set_value('logs')
        await self.counseling_view.select_student(student_id)
        return True

    async def open_search_result(self, hit) -> None:
        if self.active_page == 'locked' or self.students.database.is_locked:
            return
        source, key = hit.source, hit.record_id
        journals = {'counseling': '개인상담', 'group_counseling_logs': '집단상담', 'consultations': '자문',
                    'special_education_logs': '특별교육', 'education_events': '교육/행사'}
        if source in journals:
            await self.open_journal(journals[source], key, hit.owner_id)
        elif source == 'students':
            if not await self.navigate('students'):
                return
            await self.student_view.load_profile(key)
        elif source == 'teachers':
            if not await self.navigate('consultation'):
                return
            await self.consultation_view.select_teacher(key)
        elif source == 'counseling_groups':
            if not await self.navigate('groups'):
                return
            await self.group_view.select_group(key)
        elif source in ('counseling_cases', 'special_educations'):
            if source == 'counseling_cases':
                if not await self.open_student_counseling(hit.owner_id):
                    return
                view = self.counseling_view
            else:
                if not await self.navigate('special_education'):
                    return
                view = self.special_education_view
                await view.select_student(hit.owner_id)
            case = view.case_options.get(key)
            if case is not None:
                await view.select_case(case)
            elif view.selected and view.selected.id == hit.owner_id:
                ui.notify('사례가 변경되었습니다. 다시 검색해 주세요.', type='warning')
        elif source == 'psychological_tests':
            if not await self.navigate('counseling'):
                return
            view = self.psychological_test_view
            entry = await run.io_bound(view.repository.get, key)
            if self.active_page != 'counseling' or self.students.database.is_locked:
                return
            if entry is None:
                ui.notify('심리검사 일지를 찾을 수 없습니다.', type='warning')
                return
            await self.counseling_view.select_student(entry.student_id)
            if view.selected and view.selected.id == entry.student_id:
                self.counseling_tabs.set_value('tests')
                await view.open_editor(entry)
        elif source == 'calendar_events':
            if not await self.navigate('calendar'):
                return
            entry = await run.io_bound(self.calendar_repository.custom_event, hit.owner_id, key)
            if self.active_page != 'calendar' or self.students.database.is_locked:
                return
            if entry is None:
                ui.notify('일정을 찾을 수 없습니다. 다시 검색해 주세요.', type='warning')
                return
            self.calendar_view.go_to_month(entry.starts_at.astimezone(KST).date())
            await self.calendar_view.open_event_editor(entry)
        elif source == 'transcripts':
            if not await self.navigate('transcripts'):
                return
            rows = await run.io_bound(self.transcripts.repo.overview, key)
            if self.active_page != 'transcripts' or self.students.database.is_locked:
                return
            if rows:
                await self.transcripts.open_row(rows[0])
            else:
                ui.notify('축어록을 찾을 수 없습니다.', type='warning')

    async def refresh_group_timeline(self) -> None:
        """참여자 변경과 일지 저장을 열려 있는 학생 타임라인에 반영한다."""
        if self.student_view and self.student_view.selected:
            await self.student_view.load_profile(self.student_view.selected.id)
        if self.calendar_view:
            await self.calendar_view.reload()

    async def refresh_student_timeline(self, student_id: int) -> None:
        """상담 저장 후 열려 있는 관련 뷰의 스냅샷도 갱신한다."""
        if self.student_view and self.student_view.selected and self.student_view.selected.id == student_id:
            await self.student_view.load_profile(student_id)
        if self.calendar_view:
            await self.calendar_view.reload()
        if self.statistics_view:
            await self.statistics_view.load()

    async def open_schedule(self, entry_id: int) -> None:
        """캘린더의 기존 일지를 공용 상담 편집기로 연다."""
        await self.open_journal('개인상담', entry_id)

    async def open_linked_schedule(self, entry) -> None:
        """연동 일정의 집단상담·자문·특별교육·교육/행사 일지를 연다."""
        kinds = {'group': '집단상담', 'consultation': '자문', 'special_education': '특별교육', 'education_event': '교육/행사'}
        if entry.source in kinds:
            await self.open_journal(kinds[entry.source], entry.id, entry.owner_id)

    async def open_journal(self, kind: str, entry_id: int, subject_id: int | None = None) -> None:
        if self.opening_schedule:
            return
        self.opening_schedule = True
        try:
            if kind == '개인상담':
                if not await self.navigate('counseling'):
                    return
                self.counseling_tabs.set_value('logs')
                await self.counseling_view.open_record(entry_id)
            elif kind == '집단상담':
                if not await self.navigate('groups'):
                    return
                await self.group_view.select_group(subject_id)
                await self.group_view.open_editor(log=True, log_id=entry_id)
            elif kind == '자문':
                if not await self.navigate('consultation'):
                    return
                await self.consultation_view.select_teacher(subject_id)
                await self.consultation_view.open_log_editor(entry_id)
            elif kind == '특별교육':
                if not await self.navigate('special_education'):
                    return
                await self.special_education_view.open_record(entry_id)
            elif kind == '교육/행사':
                if not await self.navigate('education_events'):
                    return
                await self.education_event_view.select_event(entry_id)
        finally:
            self.opening_schedule = False
