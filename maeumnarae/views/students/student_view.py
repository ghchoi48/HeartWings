"""학생 목록, 편집 모달, 상세 프로필 및 상담 타임라인."""

from collections.abc import Awaitable, Callable
from typing import get_args

from nicegui import run, ui

from maeumnarae.views.shared.data_table import data_table

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.views.shared.profile_fields import profile_fields
from maeumnarae.views.shared.scroll_card import scroll_card
from maeumnarae.core.dates import KST, current_school_year
from maeumnarae.views.shared.table_selection import bind_current_row
from maeumnarae.views.shared.delete_action import delete_button
from pydantic import ValidationError

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.models import (
    ENROLLMENT_STATUSES, ExternalReferral, FamilyInput, FamilyMember, SchoolSettings, Student, StudentInput, StudentRiskGroup, is_grade_applicable,
)
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.views.students.enrollment_fields import bind_grade_state
from maeumnarae.views.students.student_list import StudentList
from maeumnarae.views.journals.case_management.relationship_dialog import RelationshipDialog
from maeumnarae.views.journals.counseling_view import TARGET_LABELS, normalize_target
from maeumnarae.services.reports.journal_print_models import PrintRequest
from maeumnarae.views.reports.journal_print_view import print_dialog

PAGE_SIZE = 10
STATUS_LABELS = {'scheduled': '예약', 'completed': '완료', 'cancelled': '취소'}
FIELD_LABELS = {
    'school_year': '학년도', 'gender': '성별', 'risk_group': '위험·관심군',
    'name': '이름', 'student_number': '번호', 'grade': '학년', 'classroom': '반', 'birth_date': '생년월일', 'student_contact': '학생 연락처', 'guardian_contact': '보호자 연락처', 'notes': '학생 메모', 'nickname': '별명',
}


def student_form_input(values: dict) -> StudentInput:
    """선택 항목의 빈 문자열을 정규화하고 모델에서 입력을 검증한다."""
    data = dict(values)
    for field in ('student_number', 'birth_date', 'gender'):
        data[field] = data.get(field) or None
        if isinstance(data[field], str):
            data[field] = data[field].strip() or None
    if data.get('status', '재학') != '재학':
        data.update(classroom='', student_number=None)
    return StudentInput(**data)


class StudentView:
    """클라이언트별 상태를 유지한다. DB 호출은 작업 스레드에서 수행한다."""

    def __init__(self, students: StudentRepository, counseling: CounselingRepository,
                 school: SchoolSettingsRepository | None = None,
                 on_counseling: Callable[[int], Awaitable[None]] | None = None):
        self.students = students
        self.counseling = counseling
        self.school = school
        self.on_counseling = on_counseling
        self.selected: Student | None = None
        self.detail_request = 0
        self.timeline_offset = 0
        self.timeline_busy = False
        self.timeline_more = False
        self.editor_open = False

    def build(self) -> None:
        """화면을 생성한다. 인스턴스 하나를 여러 클라이언트에서 공유하지 않는다."""
        ui.add_css('''
            .student-timeline .q-timeline__subtitle { display: none; }
            .student-timeline .q-timeline__title { margin: 0; }
            .student-timeline .nicegui-timeline-entry .q-timeline__content {
                gap: 8px;
                padding-bottom: 32px;
            }
        ''')
        with ui.column().classes('w-full gap-5 p-4 md:p-8'):
            ui.label('학생 관리').classes('text-3xl font-bold text-slate-800')
            with ui.element('div').classes('w-full grid grid-cols-1 lg:grid-cols-[3fr_7fr] items-stretch gap-6'):
                self.student_list = StudentList(self.students, on_select=self.load_profile, page_size=PAGE_SIZE)
                self.student_list.build(autoload=False, risk_group_filter=True, on_add=lambda: self.open_editor())
                bind_current_row(self.student_list.table, self)
                self.detail = ui.column().classes('w-full min-w-0 gap-4')
                self.show_empty_detail()
        ui.timer(0.01, self.student_list.reload, once=True)

    def show_empty_detail(self) -> None:
        """선택이 없거나 조회 중일 때 이전 학생의 민감 정보를 화면에서 제거한다."""
        self.detail.clear()
        with self.detail:
            with scroll_card('items-center p-8'):
                ui.icon('person_outline', size='36px').classes('text-slate-400')
                ui.label('목록에서 학생을 선택해 주세요.').classes('text-slate-500')

    async def load_students(self) -> None:
        """상세 표시를 초기화하고 학생 목록을 다시 조회한다."""
        self.detail_request += 1
        self.selected = None
        self.show_empty_detail()
        await self.student_list.reload()

    async def load_profile(self, student_id: int | None) -> None:
        """다른 학생의 지연 응답이 현재 선택을 덮어쓰지 않도록 요청 번호를 검사한다."""
        self.detail_request += 1
        request = self.detail_request
        self.selected = None
        self.show_empty_detail()
        if student_id is None:
            return
        try:
            student = await run.io_bound(self.students.get, student_id)
            enrollments = await run.io_bound(self.students.enrollments, student_id) if student else []
        except DatabaseError as error:
            if request == self.detail_request:
                ui.notify(str(error), type='negative')
            return
        if request != self.detail_request:
            return
        if student is None:
            ui.notify('학생이 삭제되었거나 존재하지 않습니다. 목록을 다시 검색해 주세요.', type='warning')
            return
        self.selected = student
        self.detail.clear()
        with self.detail:
            with ui.element('div').classes('w-full grid grid-cols-1 xl:grid-cols-2 items-start gap-4 flex-1'):
                with ui.column().classes('w-full min-w-0 self-stretch gap-4'):
                    with scroll_card('p-6', card_classes='flex-1'):
                        with ui.row().classes('w-full items-center justify-between gap-2'):
                            with ui.row().classes('items-center min-w-0 gap-2'):
                                ui.label(student.name).classes('text-2xl font-bold break-all')
                                if student.risk_group:
                                    urgent = student.risk_group in ('고위험군', '관심군(우선)')
                                    colors = 'bg-red-100 text-red-800' if urgent else 'bg-orange-100 text-orange-800'
                                    ui.label(student.risk_group).classes(
                                        f'rounded-full px-2.5 py-1 text-sm font-semibold whitespace-nowrap {colors}')
                            with ui.row().classes('items-center flex-nowrap gap-2'):
                                delete_button(self.students.database, 'student', lambda: student, self.load_students,
                                              blocked=lambda: self.editor_open, icon_only=True)
                                ui.button('학생 정보 수정', icon='edit', on_click=lambda: self.open_editor(student)).props('outline')
                        ui.label(f'{student.school_year}학년도 · {student.enrollment_label}').classes('text-slate-500')
                        with ui.expansion('학년도별 학적·연계 이력', icon='history').classes('w-full rounded-lg bg-slate-50'):
                            for enrollment in enrollments:
                                with ui.column().classes('w-full gap-1 border-b border-slate-100 py-2'):
                                    with ui.row().classes('w-full items-center flex-nowrap gap-2'):
                                        with ui.row().classes('flex-1 min-w-0 items-center flex-nowrap gap-2 whitespace-nowrap overflow-x-auto'):
                                            ui.label(f'{enrollment.school_year}학년도').classes('font-semibold')
                                            ui.label(enrollment.enrollment_label).classes('text-sm text-slate-500')
                                        delete = ui.button(icon='delete_outline',
                                            on_click=lambda year=enrollment.school_year: self.delete_enrollment(student.id, year)).props(
                                                f'flat round color=negative aria-label="{enrollment.school_year}학년도 학적 이력 삭제"')
                                        delete.set_enabled(len(enrollments) > 1)
                                        delete.tooltip('학적 이력 삭제' if len(enrollments) > 1 else '마지막 학적 이력은 삭제할 수 없습니다.')
                                    if enrollment.external_referrals:
                                        with ui.row().classes('w-full gap-1'):
                                            for referral in enrollment.external_referrals:
                                                ui.chip(referral, color='app-primary-soft', text_color='primary').props('dense').classes('m-0')
                        ui.separator()
                        profile_fields(('별명', student.nickname), ('성별', student.gender),
                                       ('생년월일', student.birth_date), ('학생 연락처', student.student_contact))
                        with ui.column().classes('w-full rounded-lg bg-slate-50 p-3 gap-2'):
                            ui.label('학생 메모').classes('text-sm text-slate-600')
                            with ui.row().classes('w-full flex-nowrap items-start gap-2'):
                                ui.icon('sticky_note_2', size='20px')
                                ui.label(student.notes or '등록된 메모가 없습니다.').classes(
                                    'flex-1 min-w-0 whitespace-pre-wrap break-words')
                        ui.separator()
                        with ui.row().classes('w-full items-center justify-between'):
                            ui.label('가족 정보').classes('text-xl font-bold')
                            with ui.row().classes('items-center gap-2'):
                                ui.button('가계도', icon='account_tree',
                                          on_click=lambda: self.open_genogram(student)).props('outline')
                                ui.button('가족 정보 수정', icon='edit',
                                          on_click=lambda: self.open_family_editor(student)).props('outline')
                        profile_fields(('가족 유형', student.family_type), ('가족 복지 유형', student.family_welfare_type))
                        if student.family_members:
                            data_table(columns=[
                                {'name': key, 'label': label, 'field': key, 'align': 'left'}
                                for key, label in [('lives_together', '동거'), ('relationship', '관계'),
                                                   ('name', '이름'), ('age', '나이'),
                                                   ('occupation', '직업'), ('contact', '연락처')]
                            ], rows=[dict(member.model_dump(), id=index,
                                          lives_together='동거' if member.lives_together else '비동거',
                                          age=member.age if member.age is not None else '미입력')
                                     for index, member in enumerate(student.family_members)],
                                     row_key='id')
                        else:
                            with ui.column().classes(
                                    'w-full items-center gap-2 rounded-lg border border-dashed border-slate-300 bg-slate-50 p-4'):
                                ui.icon('group', size='22px').classes('text-slate-400')
                                ui.label('등록된 가족 구성원이 없습니다. 가족 정보 수정에서 구성원을 추가해 주세요.').classes(
                                    'text-center text-sm text-slate-600')
                with scroll_card('p-6'):
                    with ui.row().classes('w-full items-center justify-between'):
                        ui.label('상담 이력').classes('text-xl font-bold')
                        with ui.row().classes('items-center gap-2'):
                            pdf_button = ui.button('PDF', icon='picture_as_pdf', on_click=lambda: print_dialog(
                                self.counseling.database, PrintRequest(student_id=student.id), pdf_button,
                                blocked=lambda: self.editor_open)).props('outline')
                            pdf_button.tooltip('이 학생의 모든 개인상담·특별교육·심리검사 일지를 PDF로 내보내기')
                            if self.on_counseling:
                                ui.button('상담 일지', icon='edit_note',
                                          on_click=lambda: self.on_counseling(student.id))
                    self.timeline = ui.timeline(side='right', layout='dense', color='primary').classes('w-full student-timeline')
                    self.timeline_message = ui.label().classes('text-sm text-slate-500')
                    self.more = ui.button('이력 더 보기', on_click=self.load_timeline).props('flat')
        self.timeline_offset = 0
        self.timeline_busy = False
        self.timeline_more = True
        await self.load_timeline()

    async def delete_enrollment(self, student_id: int, school_year: int) -> None:
        """학적 삭제 중 중복 실행을 막고 학생 목록과 현재 프로필을 갱신한다."""
        if self.editor_open or self.selected is None or self.selected.id != student_id:
            return
        self.editor_open = True
        request = self.detail_request
        try:
            await run.io_bound(self.students.delete_enrollment, student_id, school_year)
            ui.notify(f'{school_year}학년도 학적 이력을 삭제했습니다.', type='positive')
            await self.student_list.reload()
            if request == self.detail_request and self.selected is not None and self.selected.id == student_id:
                await self.load_profile(student_id)
        except DatabaseError as error:
            ui.notify(str(error), type='negative')
        finally:
            self.editor_open = False

    async def load_timeline(self) -> None:
        """상담 이력을 페이지 단위로 추가하고 요약 항목만 표시한다."""
        if self.selected is None or self.timeline_busy or not self.timeline_more:
            return
        request, student_id = self.detail_request, self.selected.id
        self.timeline_busy = True
        self.more.disable()
        self.timeline_message.text = '상담 이력을 불러오는 중입니다…'
        try:
            entries = await run.io_bound(self.counseling.list_timeline, student_id=student_id,
                                         limit=PAGE_SIZE + 1, offset=self.timeline_offset)
            if request != self.detail_request:
                return
            with self.timeline:
                for entry in entries[:PAGE_SIZE]:
                    date_label = entry.starts_at.astimezone(KST).strftime('%Y.%m.%d %H:%M')
                    target = normalize_target(entry.counseling_target)
                    target_label = TARGET_LABELS.get(target, target) or '미입력'
                    with ui.timeline_entry(title=date_label,
                                           icon={'group': 'groups', 'special_education': 'menu_book'}.get(
                                               entry.kind, 'chat_bubble_outline')).classes(f'history-{entry.kind}'):
                        if entry.kind == 'group':
                            ui.label(f'집단상담 · {entry.group_name} · {entry.duration_minutes}분').classes('text-sm text-slate-500')
                            ui.label(entry.title).classes('text-sm text-slate-500')
                        elif entry.kind == 'special_education':
                            ui.label(f'특별교육 · {entry.education_name} · {entry.duration_minutes}분').classes('text-sm text-slate-500')
                            ui.label(f'교육 대상: {target_label}').classes('text-sm text-slate-500')
                        else:
                            ui.label(
                                f'{entry.counseling_area or "미지정"} · {entry.category} · {entry.duration_minutes}분'
                            ).classes('text-sm text-slate-500')
                            ui.label(
                                f'{entry.counseling_method or "미입력"} · {target_label}'
                            ).classes('text-sm text-slate-500')
            self.timeline_offset += min(len(entries), PAGE_SIZE)
            self.timeline_more = len(entries) > PAGE_SIZE
            self.timeline_message.text = f'{self.timeline_offset}건 표시' if self.timeline_offset else '아직 등록된 상담 이력이 없습니다.'
            self.more.set_visibility(self.timeline_more)
        except DatabaseError as error:
            if request == self.detail_request:
                self.timeline_message.text = str(error)
                self.more.text = '다시 시도'
        finally:
            if request == self.detail_request:
                self.timeline_busy = False
                self.more.enable()

    async def open_genogram(self, student: Student) -> None:
        if self.editor_open or self.selected is not student:
            return
        client = self.detail.client
        request = self.detail_request

        def active():
            return not client.is_deleted and self.detail_request == request and self.selected is student

        self.editor_open = True
        try:
            with client.content:
                screen = RelationshipDialog(self.students.database, student, active)
            try:
                await screen.load()
                if screen.live():
                    await screen.dialog
            finally:
                if not screen.dialog.is_deleted:
                    screen.dialog.delete()
        finally:
            self.editor_open = False

    async def open_family_editor(self, student: Student) -> None:
        """가족 정보 전용 모달. 실패 시 입력을 보존하고 재시도를 허용한다."""
        if self.editor_open:
            return
        self.editor_open = True
        saving = False
        with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-6xl p-6'):
            ui.label('가족 정보 수정').classes('text-2xl font-bold')
            with ui.row().classes('w-full'):
                family_options = ['양부모 가정', '한부모 가정', '조손 가정', '재혼 가정', '다문화 가정', '위탁 가정', '기타']
                welfare_options = ['해당 없음', '기초생활수급', '차상위계층', '한부모가족 지원', '기타']
                if student.family_type and student.family_type not in family_options:
                    family_options.append(student.family_type)
                if student.family_welfare_type and student.family_welfare_type not in welfare_options:
                    welfare_options.append(student.family_welfare_type)
                family_type = ui.select(family_options, label='가족 유형',
                                        value=student.family_type or None).props('outlined clearable').classes('grow')
                welfare_type = ui.select(welfare_options, label='가족 복지 유형',
                                         value=student.family_welfare_type or None).props('outlined clearable').classes('grow')
            ui.label('가족 구성원 목록').classes('text-lg font-semibold')
            member_rows = []
            empty_members_message = ui.label(
                '등록된 가족 구성원이 없습니다. 아래 구성원 추가 버튼을 눌러 가족 정보를 입력해 주세요.'
            ).classes('text-sm text-slate-500')
            with ui.element('div').classes('w-full overflow-x-auto'):
                members_container = ui.column().classes('w-full min-w-[850px] gap-2')

            def add_member(member: FamilyMember | None = None) -> None:
                if saving:
                    return
                member = member or FamilyMember()
                with members_container:
                    row = ui.element('div').classes(
                        'w-full grid grid-cols-[90px_1fr_1fr_80px_1fr_1.5fr_48px] items-center gap-2')
                    with row:
                        fields = {
                            'lives_together': ui.checkbox('동거', value=member.lives_together),
                            'relationship': ui.input('관계', value=member.relationship).props('outlined dense maxlength=100'),
                            'name': ui.input('이름', value=member.name).props('outlined dense maxlength=100'),
                            'age': ui.number('나이', value=member.age, min=0, max=150, step=1).props('outlined dense'),
                            'occupation': ui.input('직업', value=member.occupation).props('outlined dense maxlength=200'),
                            'contact': ui.input('연락처', value=member.contact).props(
                                'outlined dense mask="###-####-####" inputmode="numeric" type=tel'),
                        }
                        for field in fields.values():
                            field.classes('w-full min-w-0')

                        def remove_member() -> None:
                            if not saving:
                                member_rows.remove(fields)
                                row.delete()
                                empty_members_message.set_visibility(not member_rows)

                        ui.button(icon='delete_outline', on_click=remove_member).props(
                            'flat round color=negative aria-label="가족 구성원 삭제"').tooltip('구성원 삭제')
                member_rows.append(fields)
                empty_members_message.set_visibility(False)

            for member in student.family_members:
                add_member(member)
            ui.button('구성원 추가', icon='person_add', on_click=lambda: add_member()).props('outline')
            error_label = ui.label().classes('text-red-700 text-sm whitespace-pre-wrap')

            async def save() -> None:
                nonlocal saving
                if saving:
                    return
                try:
                    family = FamilyInput(
                        guardian_contact=student.guardian_contact,
                        family_type=family_type.value or '',
                        family_welfare_type=welfare_type.value or '',
                        family_members=[{key: field.value for key, field in fields.items()}
                                        for fields in member_rows],
                    )
                except ValidationError:
                    error_label.text = '입력 길이와 나이를 확인해 주세요. 나이는 0~150의 정수 또는 빈칸이어야 합니다.'
                    return
                saving = True
                save_button.disable()
                cancel.disable()
                error_label.text = '저장 중입니다…'
                try:
                    saved = await run.io_bound(self.students.update_family, student.id, family)
                except DatabaseError as error:
                    error_label.text = str(error)
                else:
                    dialog.submit(saved)
                finally:
                    saving = False
                    save_button.enable()
                    cancel.enable()

            with ui.row().classes('w-full justify-end'):
                cancel = ui.button('취소', on_click=lambda: dialog.submit(None)).props('flat')
                save_button = ui.button('저장', icon='save', on_click=save)
        try:
            saved = await dialog
            if saved is not None:
                ui.notify('가족 정보를 저장했습니다.', type='positive')
                if self.selected is not None and self.selected.id == saved.id:
                    await self.load_profile(saved.id)
        finally:
            self.editor_open = False
            if not dialog.is_deleted:
                dialog.delete()

    async def open_editor(self, student: Student | None = None) -> None:
        """학생 추가/수정 공통 모달. 저장 실패 시 입력을 유지하며 중복 저장을 막는다."""
        if self.editor_open:
            return
        self.editor_open = True
        try:
            school = await run.io_bound(self.school.get) if self.school is not None else SchoolSettings()
            enrollments = await run.io_bound(self.students.enrollments, student.id) if student else []
        except DatabaseError as error:
            self.editor_open = False
            ui.notify(str(error), type='negative')
            return
        by_year = {e.school_year: e for e in enrollments}
        grade_options = school.grade_options
        initial = student.model_dump() if student else {}
        fields = {}
        saving = False
        with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-2xl p-6'):
            ui.label('학생 정보 수정' if student else '새 학생 등록').classes('text-2xl font-bold')
            ui.label('학년도를 바꾸어 저장하면 해당 학년도의 학적을 추가하거나 수정합니다. 다른 학년도 이력은 유지됩니다.').classes('text-sm text-slate-500')
            with ui.column().classes('w-full gap-3'):
                with ui.row().classes('w-full flex-nowrap items-start'):
                    fields['name'] = ui.input('이름 (필수)', value=initial.get('name') or '').props('outlined aria-required=true').classes('flex-1 min-w-0')
                    fields['nickname'] = ui.input('별명', value=initial.get('nickname') or '').props('outlined').classes('flex-1 min-w-0')
                    fields['gender'] = ui.select(['남', '여', '기타'], label='성별',
                                                 value=initial.get('gender')).props('outlined clearable').classes('flex-1 min-w-0')
                with ui.row().classes('w-full flex-nowrap items-start'):
                    fields['school_year'] = ui.number('학년도 (필수)', value=initial.get('school_year', current_school_year()),
                                                      min=1900, max=9999, step=1, precision=0).props('outlined aria-required=true').classes('flex-1 min-w-0')
                    grade = initial.get('grade', 1)
                    fields['grade'] = ui.select(grade_options, label='학년',
                                                value=grade if grade in grade_options else None).props('outlined').classes('flex-1 min-w-0')
                    fields['classroom'] = ui.input('반', value=initial.get('classroom', '')).props('outlined').classes('flex-1 min-w-0')
                    fields['student_number'] = ui.input('번호', value=initial.get('student_number') or '').props('outlined').classes('flex-1 min-w-0')
                if grade not in grade_options and is_grade_applicable(initial.get('status')):
                    ui.label(f'기존 학년은 {grade}학년입니다. 현재 학교급에 맞는 학년을 선택해야 저장할 수 있습니다.').classes('text-sm text-amber-700')
                with ui.row().classes('w-full flex-nowrap items-start'):
                    fields['birth_date'] = DateInput('생년월일', value=str(initial.get('birth_date') or '')).props('outlined').classes('flex-1 min-w-0')
                    fields['student_contact'] = ui.input('학생 연락처', value=initial.get('student_contact', '')).props('outlined mask="###-####-####" inputmode="numeric"').classes('flex-1 min-w-0')
                    fields['risk_group'] = ui.select(list(get_args(StudentRiskGroup)), label='위험·관심군',
                                                     value=initial.get('risk_group')).props('outlined clearable').classes('flex-1 min-w-0')
                fields['notes'] = ui.textarea('학생 메모', value=initial.get('notes', '')).props('outlined rows=2').classes('w-full')
                current = by_year.get(fields['school_year'].value)
                referrals = ui.select(
                    list(get_args(ExternalReferral)), label='외부 연계', multiple=True,
                    value=list(current.external_referrals) if current else [],
                ).props('outlined use-chips clearable').classes('w-full')

                def load_year(event):
                    enrollment = by_year.get(event.value)
                    referrals.value = list(enrollment.external_referrals) if enrollment else []
                    if enrollment:
                        for key in ('grade', 'classroom', 'student_number', 'status'):
                            fields[key].value = getattr(enrollment, key)

                fields['school_year'].on_value_change(load_year)
            error_label = ui.label().classes('text-red-700 text-sm whitespace-pre-wrap')
            error_label.bind_visibility_from(error_label, 'text', backward=bool)

            async def save() -> None:
                nonlocal saving
                if saving:
                    return
                try:
                    value = student_form_input(dict(
                        {key: element.value for key, element in fields.items()},
                        guardian_contact=student.guardian_contact if student else ''))
                except ValidationError as error:
                    invalid = {e['loc'][0] for e in error.errors() if e['loc']}
                    status = fields['status'].value
                    if is_grade_applicable(status) and fields['grade'].value is None:
                        invalid.add('grade')
                    if status == '재학' and not (fields['classroom'].value or '').strip():
                        invalid.add('classroom')
                    messages = {
                        'name': '이름을 1~100자로 입력하세요.',
                        'school_year': '1900~9999 사이의 학년도를 입력하세요.',
                        'grade': '학년을 선택하세요.',
                        'classroom': '반을 1~30자로 입력하세요.',
                        'birth_date': 'YYYY.MM.DD 형식으로 입력하세요.',
                    }
                    invalid.intersection_update(fields)
                    for key in invalid:
                        fields[key].error = messages.get(key, '입력 형식과 길이를 확인하세요.')
                    error_label.text = '' if invalid else '학적 정보를 확인하세요.'
                    if invalid:
                        next(control for key, control in fields.items() if key in invalid).run_method('focus')
                    return
                saving = True
                save_button.disable()
                cancel.disable()
                error_label.text = '저장 중입니다…'
                try:
                    if student:
                        saved = await run.io_bound(self.students.update, student.id, value,
                                                   external_referrals=list(referrals.value or []))
                    else:
                        saved = await run.io_bound(self.students.create, value,
                                                   external_referrals=list(referrals.value or []))
                except DatabaseError as error:
                    error_label.text = str(error)
                else:
                    dialog.submit(saved)
                finally:
                    saving = False
                    save_button.enable()
                    cancel.enable()

            with ui.row().classes('w-full flex-nowrap items-end justify-end'):
                fields['status'] = ui.select(ENROLLMENT_STATUSES, label='학적 상태',
                                             value=initial.get('status', '재학')).props('outlined').classes('w-32 mr-auto')
                bind_grade_state(fields['status'], fields['grade'])

                def update_required():
                    status = fields['status'].value
                    for key, required in [('grade', is_grade_applicable(status)), ('classroom', status == '재학')]:
                        control = fields[key]
                        control.label = FIELD_LABELS[key] + (' (필수)' if required else '')
                        control.props['aria-required'] = str(required).lower()
                        if not required:
                            control.error = None

                fields['status'].on_value_change(update_required)
                update_required()
                for control in fields.values():
                    control.on_value_change(lambda event: setattr(event.sender, 'error', None))
                cancel = ui.button('취소', on_click=lambda: dialog.submit(None)).props('flat')
                save_button = ui.button('저장', icon='save', on_click=save)
        try:
            saved = await dialog
            if saved is not None:
                ui.notify('학생 정보를 저장했습니다.', type='positive')
                await self.load_students()
                await self.load_profile(saved.id)
        finally:
            self.editor_open = False
            # 수정 후 프로필을 다시 그리면 그 안에서 열린 모달도 이미 제거될 수 있다.
            if not dialog.is_deleted:
                dialog.delete()
