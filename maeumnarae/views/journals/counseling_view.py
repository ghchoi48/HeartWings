"""학생별 상담 일지 목록과 서식 편집/미리보기. SQL은 저장소에 위임한다."""

from collections.abc import Awaitable, Callable
from datetime import date, datetime
from functools import partial

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.views.shared.scroll_card import scroll_card, shadow_scroll
from maeumnarae.core.counseling_targets import TARGET_CATEGORIES, TARGET_LABELS, normalize_target
from maeumnarae.core.dates import KST
from maeumnarae.core.case_models import CaseSummary, HTML_FIELDS, WORK_LABELS
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog
from maeumnarae.views.journals.case_management.relationship_dialog import RelationshipDialog
from maeumnarae.views.journals.case_management.followup_dialog import FollowupDialog
from maeumnarae.views.journals.case_management.journal_goals import JournalGoals
from maeumnarae.views.journals.case_management.template_dialog import TemplateManager
from maeumnarae.views.journals.case_management.report_dialog import ReportDialog, open_document
from maeumnarae.views.journals.case_progress import FILTERS, OPTION, SELECTED, case_label, choose_state, transition
from maeumnarae.views.journals.journal_card import journal_card
from maeumnarae.views.journals.journal_list import JournalList

from nicegui import run, ui
from maeumnarae.views.shared.confirm_dialog import confirm_discard, dialog_host
from maeumnarae.views.journals.journal_draft import add_draft_action
from maeumnarae.views.shared.rich_text_editor import rich_text_editor
from maeumnarae.views.journals.journal_selection import JournalSelection
from maeumnarae.views.journals.journal_defaults import default_duration_minutes
from maeumnarae.views.reports.case_print_view import CasePrintDialog
from maeumnarae.views.reports.journal_print_view import list_print_tools

from maeumnarae.views.journals.attachment_view import attachment_button

from maeumnarae.views.shared.delete_action import delete_button
from pydantic import ValidationError

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.models import Counseling, CounselingInput, Student, GUARDIAN_COUNSELING_AREAS
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.views.journals.counseling_content import clean_html, editor_html
from maeumnarae.views.shared.time_inputs import parse_time, time_input

# NiceGUI 이벤트 루프에서 열린 문서 키만 공유한다. 학생 정보와 편집 객체는 각 화면에 둔다.
_OPEN_REPORTS = set()

COUNSELING_AREAS = ['학업', '진로', '성격', '성', '대인관계', '가정 및 가족관계', '일탈 및 비행',
                    '학교폭력 가해', '학교폭력 피해', '자해 및 자살', '정신건강',
                    '컴퓨터 및 스마트폰 과사용', '정보제공', '기타']
STATUSES = {'scheduled': '예약', 'completed': '완료', 'cancelled': '취소'}


def counseling_form_input(student_id: int, values: dict) -> CounselingInput:
    """화면의 한국 시각을 시간대가 포함된 모델로 바꾼다. HTML은 정화한다."""
    data = dict(values)
    if 'private_note_html' in data:
        data['private_note_html'] = clean_html(data['private_note_html'] or '')
    for key in ('counseling_method', 'counseling_target', 'counseling_area'):
        if key in data:
            data[key] = data[key] or ''
    if data.get('content_format') == 'html':
        data['content_markdown'] = clean_html(data.get('content_markdown') or '')
    if 'starts_on' in data or 'starts_time' in data:
        starts_at = datetime.combine(
            date.fromisoformat(data.pop('starts_on')),
            parse_time(data.pop('starts_time')),
        )
    else:
        starts_at = datetime.fromisoformat(data['starts_at'])
    if starts_at.tzinfo is not None:
        raise ValueError('상담 일시는 한국 시각으로 입력해 주세요.')
    data['starts_at'] = starts_at.replace(tzinfo=KST)
    if 'counseling_area' in data:
        data['title'] = data['counseling_area'] or '상담 분야 미지정'
    else:
        data.setdefault('title', '상담 분야 미지정')
    return CounselingInput(student_id=student_id, **data)


class CounselingView:
    """학생과 사례 선택, 상담 일지 목록과 인라인 편집 상태를 관리한다."""

    log_name = '상담 일지'

    def set_case_actions_enabled(self, enabled: bool) -> None:
        if self.case_filter is not None:
            self.state_button.set_enabled(enabled)
            self.goal_button.set_enabled(enabled)
            self.followup_button.set_enabled(enabled)
            self.case_pdf.set_enabled(enabled)
            self.relationships.set_enabled(enabled)
        for button in self.report_buttons:
            button.set_enabled(enabled)
        self.update_report_labels(self.selected_case if enabled else None)

    def update_report_labels(self, case):
        for kind, (button, label) in getattr(self, 'report_labels', {}).items():
            if not isinstance(case, CaseSummary):
                button.text = label
                continue
            states = case.report_states.get(kind, {})
            status = case.report_label(kind)
            if len(states) == 2:
                status = f"자유 {WORK_LABELS[states['legacy_html']]} · 항목별 {WORK_LABELS[states['structured']]}"
            button.text = f'{label} · {status}'

    def __init__(self, students: StudentRepository, counseling: CounselingRepository,
                 on_saved: Callable[[int], Awaitable[None]] | None = None,
                 on_selected: Callable[[int | None], Awaitable[None]] | None = None):
        self.students = students
        self.counseling = counseling
        self.cases = CaseRepository(counseling.database)
        self.selected_case: CaseSummary | None = None
        self.case_request = 0
        self.case_filter = None
        self.filter_value = 'all'
        self.case_options: dict[int, CaseSummary] = {}
        self.on_saved = on_saved
        self.on_selected = on_selected
        self.selected: Student | None = None
        self.student_request = 0
        self.report_open = False
        self.report_dialog = None
        self.report_request = 0
        self.journal_selection = JournalSelection()
        self.editor_saving = False
        self.editor_request = 0
        self.editor_fields = {}
        self.editor_original = {}
        self.journal_goals = None
        self.editor_attachments = None
        self.transcripts = None
        self.logs = JournalList(
            self.load_logs, self.render_logs,
            loading=f'{self.log_name}를 불러오는 중입니다…',
            empty=f'등록된 {self.log_name}가 없습니다. 새 {self.log_name}를 작성해 보세요.',
            selection=self.journal_selection,
        )

    @property
    def editor_open(self) -> bool:
        return self.report_open or self.editor_saving or self.editor_dirty()

    def editor_dirty(self) -> bool:
        return (bool(self.editor_attachments and self.editor_attachments.pending)
                or bool(self.journal_goals and self.journal_goals.changed())
                or self.editor_original != {key: field.value for key, field in self.editor_fields.items()})

    async def confirm_editor_discard(self) -> bool:
        if self.editor_saving or self.report_open:
            return False
        if not self.editor_dirty():
            return True
        return await confirm_discard()

    def clear_editor(self) -> None:
        self.journal_selection.select(None)
        self.editor_request += 1
        self.editor_fields = {}
        self.editor_original = {}
        self.journal_goals = None
        self.editor_attachments = None
        self.editor_footer.clear()
        self.editor_container.clear()
        with self.editor_container:
            ui.label('새 상담 일지를 작성하거나 왼쪽 목록에서 일지를 선택하세요.').classes('text-slate-500')

    def build(self) -> None:
        """선택 학생의 상담 사례 목록과 사례별 일지를 구성한다."""
        with ui.column().classes('journal-workspace w-full gap-3'):
            self.student_heading = ui.label('학생 관리에서 상담 대상 학생을 선택해 주세요.').classes('text-xl font-bold')
            with ui.element('div').classes('journal-layout w-full grid grid-cols-1 lg:grid-cols-[3fr_7fr] items-stretch'):
                with scroll_card(card_classes='case-list'):
                    with ui.row().classes('w-full items-center justify-between'):
                        ui.label('상담 사례').classes('text-lg font-bold')
                        with ui.row().classes('items-center flex-nowrap gap-2'):
                            delete_button(self.students.database, 'case', lambda: self.selected_case,
                                          self.after_case_deleted, blocked=lambda: self.editor_open, icon_only=True)
                            self.add_case = ui.button('새 사례', icon='add',
                                                      on_click=lambda: self.open_case_editor(report_field='intake_html'))
                            self.add_case.props('flat dense aria-label="새 상담 사례"').disable()
                    with ui.row().classes('w-full items-center justify-between gap-1'):
                        self.case_filter = ui.toggle(FILTERS, value='all', on_change=self.filter_cases).props('dense no-caps')
                        self.state_button = ui.button('상태 변경', icon='sync_alt', on_click=self.open_state_menu).props('flat dense')
                        with self.state_button:
                            self.state_menu = ui.menu().props('no-parent-event anchor="bottom right" self="top right"')
                        self.state_button.disable()
                    self.case_select = ui.select({}, label='상담 사례', on_change=self.change_case).props('outlined').classes('w-full')
                    self.case_select.add_slot('option', OPTION)
                    self.case_select.add_slot('selected-item', SELECTED)
                    self.case_select.disable()
                    self.case_message = ui.label().classes('text-sm text-slate-500')
                    ui.separator()
                    with ui.row().classes('w-full items-center justify-between'):
                        self.log_heading = ui.label('상담 일지').classes('text-lg font-bold')
                        self.add = ui.button('새 일지', icon='add', on_click=lambda: self.open_editor()).props(
                            'flat dense aria-label="새 상담 일지"')
                        self.add.disable()
                    self.logs.build()
                with ui.card().classes('counseling-editor-card w-full min-w-0 rounded-2xl p-0 gap-0'):
                    with ui.row().classes('journal-tools w-full items-center'):
                        self.report_menu = ui.dropdown_button('사례 보고서', icon='description', auto_close=True).props('flat dense')
                        self.report_buttons = []
                        self.report_labels = {}
                        with self.report_menu, ui.column().classes('gap-0 items-stretch w-max'):
                            for label, icon, field in (
                                ('접수 면접', 'assignment_ind', 'intake_html'),
                                ('사례 개념화 보고서', 'description', 'report_html'),
                                ('종결 보고서', 'task_alt', 'closing_html'),
                            ):
                                button = ui.button(
                                    label, icon=icon,
                                    on_click=lambda field=field: self.open_case_editor(self.selected_case, field),
                                ).props('flat align=left no-wrap')
                                button.disable()
                                self.report_buttons.append(button)
                                kind = next(k for k, column in HTML_FIELDS.items() if column == field)
                                self.report_labels[kind] = button, label
                            ui.separator()
                            ui.button('서식 관리', icon='tune', on_click=self.manage_templates).props('flat align=left no-wrap')
                        self.relationships = ui.button('생태도', icon='hub',
                                                       on_click=lambda: self.open_case_tool(RelationshipDialog)).props('flat dense')
                        self.relationships.disable()
                        self.goal_button = ui.button('상담 목표', icon='flag', on_click=self.open_goals).props('flat dense')
                        self.goal_button.disable()
                        self.followup_button = ui.button('추수 상담', icon='event_repeat',
                                                         on_click=self.open_followups).props('flat dense')
                        self.followup_button.disable()
                        self.case_pdf = ui.button('사례 PDF', icon='picture_as_pdf',
                                                  on_click=lambda: self.open_case_tool(CasePrintDialog)).props('flat dense')
                        self.case_pdf.disable()
                    ui.separator()
                    with ui.element('div').classes('scroll-frame grid w-full min-w-0'), shadow_scroll():
                        self.editor_container = ui.column().classes('w-full min-w-0 gap-4')
                    self.editor_footer = ui.column().classes('journal-footer w-full gap-2')
                    self.clear_editor()

    async def select_student(self, student_id: int | None, *, preferred_case=None) -> None:
        """상담 대상의 최신 프로필을 읽고 다른 학생의 이전 일지를 즉시 숨긴다."""
        if not await self.confirm_editor_discard():
            return
        self.clear_editor()
        if self.case_filter is not None:
            self.set_filter('all')
        self.student_request += 1
        request = self.student_request
        self.selected = None
        if hasattr(self, 'pdf_tools'):
            self.pdf_tools.set_scope(None)
        self.selected_case = None
        self.case_request += 1
        self.case_options = {}
        self.case_select.set_options({}, value=None)
        self.case_select.disable()
        self.set_case_actions_enabled(False)
        self.case_message.text = ''
        self.add_case.disable()
        self.logs.reset()
        self.student_heading.text = '상담 대상 학생을 선택해 주세요.'
        self.add.disable()
        if self.on_selected:
            await self.on_selected(student_id)
            if request != self.student_request:
                return
        if student_id is None:
            return
        try:
            student = await run.io_bound(self.students.get, student_id)
        except DatabaseError as error:
            if request == self.student_request:
                self.logs.message.text = str(error)
            return
        if request != self.student_request:
            return
        if student is None:
            self.logs.message.text = '학생이 존재하지 않습니다. 학생 목록을 새로고침해 주세요.'
            return
        self.selected = student
        self.student_heading.text = f'{student.name} · {student.enrollment_label}'
        self.add_case.enable()
        await self.load_cases(preferred_id=preferred_case)

    async def after_case_deleted(self):
        self.clear_editor()
        await self.load_cases()
        if self.on_saved and self.selected:
            await self.on_saved(self.selected.id)

    async def after_log_deleted(self):
        self.clear_editor()
        await self.load_logs(self.logs.offset)
        await self.refresh_summaries()
        if self.on_saved and self.selected:
            await self.on_saved(self.selected.id)

    async def load_cases(self, preferred_id: int | None = None) -> None:
        if self.selected is None:
            return
        if not await self.confirm_editor_discard():
            return
        self.clear_editor()
        await self.load_counseling_options(preferred_id)

    async def load_counseling_options(self, preferred_id=None):
        await self._load_case_options(
            preferred_id, loading='상담 사례를 불러오는 중입니다…',
            loaded='상담 사례 {count}건',
            empty='등록된 사례가 없습니다. 새 상담 사례를 만들어 주세요.')

    async def _load_case_options(self, preferred_id: int | None, *, loading: str, loaded: str, empty: str) -> None:
        if self.selected is None:
            return
        self.case_request += 1
        request = self.case_request
        student_id = self.selected.id
        previous_id = preferred_id or (self.selected_case.id if self.selected_case else None)
        self.selected_case = None
        self.add.disable()
        self.logs.reset()
        self.case_options = {}
        self.case_select.set_options({}, value=None)
        self.case_select.disable()
        self.set_case_actions_enabled(False)
        self.case_message.text = loading
        try:
            loader = self.cases.summaries if self.case_filter is not None else self.cases.list
            cases = await run.io_bound(loader, student_id)
        except DatabaseError as error:
            if request == self.case_request:
                self.case_message.text = str(error)
            return
        if request != self.case_request:
            return
        if self.case_filter is not None:
            cases = self.filtered_cases(cases, preferred_id)
            if self.filter_value != 'all':
                empty = '선택한 상태의 사례가 없습니다.'
        self.case_options = {case.id: case for case in cases}
        self.case_select.set_options({case.id: case_label(case) if isinstance(case, CaseSummary) else case.title
                                      for case in cases})
        self.case_select.set_enabled(bool(cases))
        self.case_message.text = loaded.format(count=len(cases)) if cases else empty
        if cases:
            await self.select_case(self.case_options.get(previous_id, cases[0]))

    def filtered_cases(self, cases: list[CaseSummary], preferred_id: int | None):
        if self.filter_value == 'all':
            return cases
        # 새 사례, 재개한 사례, 캘린더에서 연 사례가 필터에 가려지지 않게 한다.
        if any(c.id == preferred_id and c.status != self.filter_value for c in cases):
            self.set_filter('all')
            return cases
        return [c for c in cases if c.status == self.filter_value]

    def set_filter(self, value):
        self.filter_value = value
        self.case_filter.set_value(value)

    async def filter_cases(self):
        value = self.case_filter.value
        if value == self.filter_value:
            return
        if not await self.confirm_editor_discard():
            self.set_filter(self.filter_value)
            return
        self.set_filter(value)
        self.clear_editor()
        await self.load_counseling_options()

    async def refresh_summaries(self):
        """일지 편집과 첨부를 유지한 채 선택 목록만 갱신한다."""
        case = self.selected_case
        if not isinstance(case, CaseSummary):
            return
        self.case_request += 1
        request = self.case_request
        try:
            cases = await run.io_bound(self.cases.summaries, case.student_id)
        except DatabaseError as error:
            if request == self.case_request:
                self.case_message.text = str(error)
            return
        if request != self.case_request or self.selected_case != case:
            return
        current = next((c for c in cases if c.id == case.id and c.created_at == case.created_at), None)
        if current is None:
            self.case_message.text = '사례가 삭제되었습니다. 학생을 다시 선택하세요.'
            return
        self.selected_case = current
        self.update_report_labels(current)
        self.case_options = {c.id: c for c in self.filtered_cases(cases, current.id)}
        self.case_select.set_options({key: case_label(c) for key, c in self.case_options.items()}, value=current.id)
        self.case_message.text = f'상담 사례 {len(self.case_options)}건'

    def open_state_menu(self):
        case = self.selected_case
        if not case or self.report_open or self.editor_saving:
            return
        choose_state(self.state_menu, case, self.change_state)

    async def change_state(self, case: CaseSummary, status: str):
        if self.selected_case != case or self.report_open or self.editor_saving or status == case.status:
            return
        self.report_open = True
        try:
            repo = CaseDataRepository(self.cases.database, case)
            await run.io_bound(repo.save_state, transition(case, status), revision=case.revision)
        except DatabaseError as error:
            ui.notify(str(error), type='warning')
        except ValueError:
            ui.notify('사례 시작일과 종결일을 확인해 주세요.', type='warning')
        finally:
            self.report_open = False
        await self.refresh_summaries()

    async def change_case(self) -> None:
        case = self.case_options.get(self.case_select.value)
        if case is not None and case != self.selected_case:
            await self.select_case(case)

    async def select_case(self, case: CaseSummary) -> None:
        if self.selected is None or case.student_id != self.selected.id:
            return
        if not await self.confirm_editor_discard():
            self.case_select.set_value(self.selected_case.id if self.selected_case else None)
            return
        self.clear_editor()
        self.selected_case = case
        if case.id in self.case_options:
            self.case_select.set_value(case.id)
        self.set_case_actions_enabled(True)
        self.add.enable()
        await self.load_logs()

    def close_reports(self):
        """잠금 직후 이전 창의 읽기·쓰기 응답이 다시 나타나지 않게 한다."""
        self.report_request += 1
        if self.report_dialog and not self.report_dialog.dialog.is_deleted:
            self.report_dialog.dialog.delete()
        self.report_dialog = None

    async def open_goals(self):
        await self.open_case_tool(GoalDialog)

    async def open_followups(self):
        await self.open_case_tool(FollowupDialog)

    async def open_case_tool(self, tool, *, add_goal=False, goal_id=None):
        case = self.selected_case
        if not case or self.report_open or self.editor_saving or not self.selected or case.student_id != self.selected.id:
            return
        database = self.cases.database
        generation = database.session_generation
        client = ui.context.client
        self.report_request += 1
        request = self.report_request
        self.report_open = True

        def active():
            return (self.report_request == request and not client.is_deleted and not database.is_locked
                    and generation == database.session_generation and self.selected_case == case
                    and self.selected is not None and self.selected.id == case.student_id)

        followups_changed = False
        try:
            with dialog_host(client.content):
                screen = self.report_dialog = tool(database, case, active)
                if add_goal:
                    screen.add_only = True
                    await screen.edit()
                elif tool is GoalDialog and goal_id is not None:
                    await screen.load(selected=goal_id)
                else:
                    await screen.load()
                result = await screen.dialog if active() else None
                if result and active():
                    if tool is FollowupDialog:
                        followups_changed = True
                    else:
                        panel = self.journal_goals
                        if panel and (panel.loaded or panel.loading):
                            await panel.reload(added_id=result if add_goal else None)
        finally:
            self.report_open = False
            if self.report_dialog and not self.report_dialog.dialog.is_deleted:
                self.report_dialog.dialog.delete()
            self.report_dialog = None
        if followups_changed and active():
            await self.refresh_followups()

    async def manage_templates(self):
        await TemplateManager(self.cases.database).open()

    async def open_case_editor(self, case: CaseSummary | None = None, report_field: str = 'report_html') -> None:
        if self.report_open or self.editor_saving or self.selected is None:
            return
        if case and (case.student_id != self.selected.id or case != self.selected_case):
            return
        kind = next(k for k, field in HTML_FIELDS.items() if field == report_field)
        client = ui.context.client
        database = self.cases.database
        generation = database.session_generation
        student, selected_case = self.selected, self.selected_case
        key = None

        def reserve(target):
            nonlocal key
            candidate = (database.path, generation, target.id, target.created_at, kind)
            if candidate in _OPEN_REPORTS:
                return False
            key = candidate
            _OPEN_REPORTS.add(key)
            return True

        if case and not reserve(case):
            ui.notify('다른 창에서 이미 작성 중인 보고서입니다.', type='warning')
            return
        self.report_request += 1
        request = self.report_request
        self.report_open = True

        def active():
            return (self.report_request == request and not client.is_deleted and not database.is_locked
                    and generation == database.session_generation and self.selected == student
                    and self.selected_case == selected_case)

        saved = None
        conflict = followups_changed = False
        try:
            editor = await run.io_bound(open_document, database, case, kind, student)
            if not active():
                return
            with client.content:
                self.report_dialog = ReportDialog(self.cases, student, case, editor, active, on_created=reserve)
            saved = await self.report_dialog.dialog
            conflict = self.report_dialog is not None and self.report_dialog.conflict
            followups_changed = self.report_dialog is not None and self.report_dialog.followups_changed
        except DatabaseError as error:
            if active():
                ui.notify(str(error), type='warning')
        finally:
            if key is not None:
                _OPEN_REPORTS.discard(key)
            self.report_open = False
            if self.report_dialog and not self.report_dialog.dialog.is_deleted:
                self.report_dialog.dialog.delete()
            self.report_dialog = None
        if (saved or conflict or followups_changed) and active():
            if case or not saved or self.editor_dirty():
                if followups_changed:
                    await self.refresh_followups()
                else:
                    await self.refresh_summaries()
            else:
                await self.load_cases(preferred_id=saved.id)

    async def refresh_followups(self):
        await self.refresh_summaries()
        await self.load_logs()
        # 일정 편집 직전의 값으로 다시 저장하지 않도록 깨끗한 편집기만 갱신한다.
        selected = self.journal_selection.selected_id
        if selected and not self.editor_open:
            await self.open_editor(selected)

    def _list_logs(self, **kwargs):
        return self.counseling.list_case_summaries(**kwargs)

    async def load_logs(self, offset: int = 0) -> None:
        """선택 학생의 상담 목록을 최신순으로 읽는다."""
        if self.selected is None or self.selected_case is None:
            return
        await self.logs.load(
            offset, self._list_logs, self.counseling.count,
            student_id=self.selected.id, case_id=self.selected_case.id)

    def render_logs(self, entries) -> None:
        pdf = list_print_tools(self, self.students.database, 'individual', (self.selected.id, self.selected_case.id))
        for entry in entries:
            title = entry.counseling_area or '상담 분야 미지정'
            if entry.is_followup:
                title = f'추수 상담 · {entry.counseling_area}' if entry.counseling_area else '추수 상담'
            with journal_card(
                title=f'{entry.starts_at.astimezone(KST):%Y.%m.%d  %H:%M}',
                details=f'{STATUSES[entry.status]} · {entry.duration_minutes}분 · {title}',
                on_open=lambda entry_id=entry.id: self.open_editor(entry_id),
            ) as row:
                self.journal_selection.register(entry.id, row)
                pdf.row(entry.id)
                delete_button(self.students.database, 'counseling', lambda entry=entry: entry, self.after_log_deleted, blocked=lambda: self.editor_open, icon_only=True)

    async def open_editor(self, entry_id: int | None = None) -> None:
        """오른쪽 카드에서 일지를 편집하며 저장 실패 시 입력을 보존한다."""
        if self.selected is None or self.selected_case is None:
            return
        if not await self.confirm_editor_discard():
            return
        self.editor_request += 1
        request = self.editor_request
        student, case = self.selected, self.selected_case
        entry = None
        if entry_id is not None:
            try:
                entry = await run.io_bound(self.counseling.get, entry_id)
            except DatabaseError as error:
                if request == self.editor_request:
                    ui.notify(str(error), type='negative')
                return
            if request != self.editor_request:
                return
            if entry is None or entry.student_id != student.id or entry.case_id != case.id:
                ui.notify('상담 일지를 찾을 수 없습니다. 목록을 새로고침해 주세요.', type='warning')
                return
        self.journal_selection.select(entry.id if entry else None)
        self.editor_footer.clear()
        self.editor_container.clear()
        with self.editor_container:
            _, fields, message, save_button = self.build_editor(entry)
        goals = self.journal_goals
        self.editor_fields = fields
        self.editor_attachments = save_button.attachments
        self.editor_original = {key: field.value for key, field in fields.items()}

        async def save() -> None:
            nonlocal entry
            if self.editor_saving or self.report_open or request != self.editor_request or not goals.active():
                return
            minutes = fields['duration_minutes']
            if not minutes.value or not 1 <= minutes.value <= 1440 or int(minutes.value) != minutes.value:
                minutes.error = '1~1,440분 중 정수만 입력하세요.'
                minutes.run_method('focus')
                return
            target = fields['counseling_target'].value
            if target not in TARGET_CATEGORIES:
                message.text = '상담 대상을 학생 또는 학부모 중에서 선택해 주세요.'
                return
            fields['category'].value = TARGET_CATEGORIES[target]
            try:
                value = counseling_form_input(student.id, dict(
                    {key: field.value for key, field in fields.items()}, content_format='html', case_id=case.id))
            except (ValueError, ValidationError, TypeError):
                message.text = '상담 유형, 날짜·시각, 상담 시간(1~1440분)을 확인해 주세요. 입력 길이 제한도 확인해 주세요.'
                return
            try:
                batch = goals.batch(fields['starts_on'].value)
            except (ValueError, TypeError) as error:
                message.text = (str(error) if type(error) is ValueError
                                else '목표 평가일과 정수 점수, 입력 길이를 확인하세요.')
                goals.panel.value = True
                return
            self.editor_saving = True
            goals.freeze(True)
            for field in (*fields.values(), save_button):
                field.disable()
            save_button.props('loading')
            message.text = '저장 중입니다…'
            try:
                save_record = partial(self.counseling.update, expected=entry) if entry else self.counseling.create
                if batch:
                    save_record = partial(save_record, reviews=batch)
                args = (entry.id, value) if entry else (value,)
                entry = await save_button.attachments.save_record(save_record, *args)
            except DatabaseError as error:
                if goals.active():
                    message.text = str(error)
            except ValueError:
                if goals.active():
                    message.text = '평가 기준과 입력값을 확인하세요.'
            else:
                if not goals.active():
                    return
                await goals.saved(entry)
                if not goals.active():
                    return
                self.journal_selection.select(entry.id)
                self.editor_original = {key: field.value for key, field in fields.items()}
                message.text = ''
                ui.notify(f'{self.log_name}를 저장했습니다.', type='positive')
                await self.load_logs()
                await self.refresh_summaries()
                if self.on_saved:
                    await self.on_saved(student.id)
            finally:
                self.editor_saving = False
                save_button.props(remove='loading')
                if goals.active():
                    goals.freeze(False)
                for field in (*fields.values(), save_button):
                    field.enable()

        save_button.on_click(save)
        await goals.reload()

    async def open_record(self, entry_id: int) -> None:
        """캘린더에서 전달받은 일지의 학생을 선택하고 기존 편집기를 연다."""
        if not await self.confirm_editor_discard():
            return
        self.clear_editor()
        if self.case_filter is not None:
            self.set_filter('all')
        self.student_request += 1
        # 조회에 실패하면 기존 페이지를 유지하고, 성공하면 load_cases에서 초기화한다.
        request = self.student_request
        try:
            entry = await run.io_bound(self.counseling.get, entry_id)
            student = await run.io_bound(self.students.get, entry.student_id) if entry else None
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
            return
        if request != self.student_request:
            return
        if entry is None or student is None:
            ui.notify('상담 일지 또는 학생이 존재하지 않습니다.', type='warning')
            return
        if self.on_selected:
            await self.on_selected(student.id)
            if request != self.student_request:
                return
        self.selected = student
        self.student_heading.text = f'{student.name} · {student.enrollment_label}'
        self.add_case.enable()
        await self.load_cases(preferred_id=entry.case_id)
        if request == self.student_request:
            await self.open_editor(entry_id)

    def build_editor(self, entry: Counseling | None):
        """상담 입력 필드와 WYSIWYG 에디터를 구성한다."""
        initial = entry.model_dump() if entry else dict(title='', category='개인상담', status='scheduled',
            duration_minutes=default_duration_minutes(self.counseling.database, fallback=50), content_markdown='', follow_up='', starts_at=datetime.now(KST).replace(second=0, microsecond=0))
        fields = {}
        local_start = initial['starts_at'].astimezone(KST)
        target = normalize_target(initial.get('counseling_target') or '학생본인')
        previous_target = target
        if target not in TARGET_CATEGORIES:
            target = None
        with ui.column().classes('w-full min-w-0 gap-4') as panel:
            fields['category'] = ui.input('상담 유형', value=TARGET_CATEGORIES.get(target, initial['category']))
            fields['category'].set_visibility(False)
            with ui.grid(columns=4).classes('journal-fields w-full items-start'):
                fields['starts_on'] = DateInput('* 상담 날짜', value=local_start.date().isoformat()).props('outlined').classes('w-full min-w-0')
                fields['starts_time'] = time_input('* 시작 시각', value=local_start.time().isoformat()).props('outlined').classes('w-full min-w-0')
                fields['duration_minutes'] = ui.number('* 상담 시간 (분)', value=initial['duration_minutes'], step=1).props('outlined').classes('w-full min-w-0')
                fields['duration_minutes'].on_value_change(lambda: setattr(fields['duration_minutes'], 'error', None))
                fields['status'] = ui.select(STATUSES, label='* 상담 상태', value=initial['status']).props('outlined').classes('w-full min-w-0')
            field_warnings = []
            with ui.grid(columns=3).classes('journal-fields w-full items-start'):
                method = initial.get('counseling_method', '')
                methods = ['면담', '전화상담', '사이버상담']
                if method and method not in methods:
                    methods.append(method)
                fields['counseling_method'] = ui.select(
                    methods, label='상담 방법', value=method or None,
                ).props('outlined clearable').classes('w-full min-w-0')
                fields['counseling_target'] = ui.select(
                    TARGET_LABELS, label='* 상담 대상', value=target,
                ).props('outlined').classes('w-full min-w-0')
                if target is None:
                    field_warnings.append(f'기존 상담 대상: {previous_target}. 상담 대상을 다시 선택해 주세요.')
                areas = list(GUARDIAN_COUNSELING_AREAS if target == '보호자(가족)' else COUNSELING_AREAS)
                area = initial.get('counseling_area') or None
                if area and area not in areas:
                    if target == '보호자(가족)':
                        field_warnings.append(f'기존 상담 분야: {area}. 보호자 상담 분야를 다시 선택하세요.')
                        area = None
                    else:
                        areas.append(area)
                fields['counseling_area'] = ui.select(
                    areas, label='상담 분야', value=area,
                ).props('outlined clearable').classes('w-full min-w-0')

                def update_areas(event):
                    if event.value in TARGET_CATEGORIES:
                        fields['category'].value = TARGET_CATEGORIES[event.value]
                    options = list(GUARDIAN_COUNSELING_AREAS if event.value == '보호자(가족)' else COUNSELING_AREAS)
                    selected = fields['counseling_area'].value
                    fields['counseling_area'].set_options(options, value=selected if selected in options else None)

                fields['counseling_target'].on_value_change(update_areas)
            for warning in field_warnings:
                ui.label(warning).classes('text-sm text-amber-700')
            continuation = ui.column().classes('w-full min-w-0 gap-1')
            continuation.set_visibility(False)
            with ui.grid(columns='minmax(0, 2fr) minmax(0, 1fr)').classes('w-full items-stretch gap-4'):
                with ui.column().classes('w-full min-w-0 gap-3'):
                    ui.label('상담 내용').classes('min-h-[32px] flex items-center font-semibold')
                    fields['content_markdown'] = rich_text_editor(
                        value=editor_html(initial['content_markdown'], initial.get('content_format', 'markdown')),
                        placeholder='상담 내용을 입력하세요.',
                    ).classes('w-full grow').props('min-height=142px')
                with ui.column().classes('w-full min-w-0 gap-3'):
                    with ui.row().classes('min-h-[32px] items-center gap-2 font-semibold'):
                        ui.icon('lock_outline')
                        ui.label('비밀 메모')
                    fields['private_note_html'] = rich_text_editor(
                        value=clean_html(initial.get('private_note_html', '')),
                        placeholder='비밀 메모를 입력하세요.',
                    ).classes('w-full grow app-primary-soft').props("""min-height=142px :toolbar='[["bold", "italic", "underline", "strike"], ["unordered", "ordered"], ["indent", "outdent"], ["link"], ["left", "center", "right"], ["undo", "redo"]]'""")
            fields['follow_up'] = ui.textarea('후속 조치', value=initial['follow_up']).props('outlined rows=2 maxlength=20000').classes('w-full')
            case = self.selected_case
            request = self.editor_request

            def current():
                selected = self.selected_case
                return (request == self.editor_request and selected is not None and self.selected is not None
                        and self.selected.id == case.student_id == selected.student_id
                        and selected.id == case.id and selected.created_at == case.created_at)

            self.journal_goals = JournalGoals(self.counseling.database, case, entry, fields, continuation,
                                              current=current,
                                              register=partial(self.open_case_tool, GoalDialog, add_goal=True))
            with ui.row().classes('w-full items-center gap-2'):
                files = attachment_button(self.counseling.database, 'counseling', entry.id if entry else None)
                add_draft_action(fields['content_markdown'], '개인상담', files)
                if self.transcripts:
                    self.transcripts.journal_buttons('개인상담', files)

        async def cancel():
            if current() and await self.confirm_editor_discard() and current():
                self.clear_editor()

        with self.editor_footer:
            message = ui.label().classes('journal-feedback text-sm').props('role=status')
            for field in fields.values():
                field.on_value_change(lambda: message.set_text(''))
            with ui.row().classes('w-full items-center gap-2'):
                ui.label('완료로 저장한 일지만 통계에 반영됩니다.').classes('text-sm text-slate-500 flex-1')
                ui.button('취소', on_click=cancel).props('outline')
                save = ui.button('일지 저장', icon='save')
                save.attachments = files
        return panel, fields, message, save
