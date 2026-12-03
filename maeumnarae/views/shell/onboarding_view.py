"""비밀번호 → 학교 → 자료 준비 → Welcome 최초 실행 흐름."""

from nicegui import run, ui
from pydantic import ValidationError

from maeumnarae.core.database import Database, DatabaseError, validate_new_password
from maeumnarae.core.models import SchoolSettings
from maeumnarae.repositories.settings.onboarding_repo import OnboardingRepository
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.services.school.neis import OFFICES
from maeumnarae.views.shared.school_picker import build_school_picker
from maeumnarae.views.data_management.legacy_import_view import LegacyImportView
from maeumnarae.views.students.roster_import_view import RosterImportView


class OnboardingView:
    def __init__(self, path, on_start, database=None, step='password', settings=None):
        self.path, self.on_start, self.database = path, on_start, database
        self.step = step
        self.settings = settings or SchoolSettings()
        self.busy = False
        self.controls, self.import_views = [], []
        self.import_hosts = {}
        self.import_next = {}
        self.built_imports = set()

    def button(self, text, callback, **kwargs):
        control = ui.button(text, on_click=callback, **kwargs)
        self.controls.append(control)
        return control

    def build(self):
        with ui.column().classes('w-full max-w-4xl mx-auto px-4 py-8 gap-5'):
            ui.label('마음나래 시작 준비').classes('text-2xl font-bold text-slate-800')
            self.progress = ui.label().classes('text-sm font-semibold text-primary')
            self.panels = ui.tab_panels(value=self.step, animated=True, keep_alive=True).props(
                'transition-prev=slide-right transition-next=slide-left'
            ).classes('w-full rounded-2xl shadow-sm')
            with self.panels:
                with ui.tab_panel('password'):
                    ui.icon('lock_outline', size='40px').classes('text-primary')
                    ui.label('학생들의 이야기를 안전하게').classes('text-xl font-bold')
                    ui.label('상담 자료를 보호할 DB 비밀번호를 4글자 이상으로 설정해 주세요.')
                    self.password = ui.input('DB 비밀번호', password=True, password_toggle_button=True).props('outlined').classes('w-full')
                    self.confirmation = ui.input('새 DB 비밀번호 확인', password=True, password_toggle_button=True).props('outlined').classes('w-full')
                    self.controls.extend([self.password, self.confirmation])
                    self.button('다음', self.create_database, icon='arrow_forward')
                    self.confirmation.on('keydown.enter', self.create_database)
                with ui.tab_panel('school'):
                    ui.label('학교 정보를 알려주세요').classes('text-xl font-bold')
                    self.fields = {}
                    self.fields['neis_office_code'] = ui.select(OFFICES, value=self.settings.neis_office_code or None, label='교육청')
                    self.fields['school_level'] = ui.select(
                        ['초등학교', '중학교', '고등학교', 'Wee센터'], label='학교급',
                        value=self.settings.school_level if self.settings.school_name else None)
                    self.controls.append(build_school_picker(self.fields, lambda: self.settings.neis_api_key))
                    self.fields['school_name'].value = self.settings.school_name
                    self.fields['neis_school_code'].value = self.settings.neis_school_code
                    self.fields['office_number'] = ui.input('사무실 전화번호', value=self.settings.office_number).props('maxlength=50')
                    self.fields['counselor_name'] = ui.input('상담교사 이름', value=self.settings.counselor_name).props(
                        'maxlength=100 hide-hint hint="실명으로 입력해주세요. 일지 인쇄시 작성자 이름으로 사용됩니다."')
                    for key in ('neis_office_code', 'school_level', 'office_number', 'counselor_name'):
                        field = self.fields[key]
                        field.props('outlined').classes('w-full')
                        self.controls.append(field)
                    for key in ('neis_office_code', 'school_level'):
                        self.fields[key].on_value_change(self.invalidate_school)
                    ui.label('학교는 학교 찾기에서 선택하고, Wee센터는 센터명을 직접 입력해 주세요. 사무실 전화번호는 선택 사항입니다.').classes('text-sm text-slate-500')
                    self.button('저장하고 다음', self.save_school, icon='arrow_forward')
                with ui.tab_panel('choice'):
                    ui.label('어떻게 자료를 준비할까요?').classes('text-xl font-bold')
                    ui.label('기존 자료를 가져오거나, 바로 시작할 수 있어요.')
                    with ui.element('div').classes('grid w-full grid-cols-1 md:grid-cols-3 gap-4'):
                        for title, description, icon, destination in [
                            ('울산형 상담 기록 가져오기', '울산형 엑셀 파일의 인적사항과 상담 기록을 함께 옮깁니다.', 'drive_folder_upload', 'legacy'),
                            ('학생·교사 명부 등록', '상담 기록 없이 학생과 교사 명단부터 준비합니다.', 'group_add', 'roster'),
                            ('자료 없이 시작하기', '먼저 둘러보고, 설정에서 나중에 자료를 가져올 수 있습니다.', 'arrow_forward', 'welcome'),
                        ]:
                            with ui.column().classes('min-w-0 rounded-xl border border-slate-200 p-5 gap-3'):
                                ui.icon(icon, size='30px').classes('text-primary')
                                ui.label(title).classes('text-base font-semibold text-slate-800')
                                ui.label(description).classes('text-sm text-slate-500')
                                async def choose(step=destination):
                                    await self.move(step)
                                self.button('선택하기', choose).props('outline').classes('w-full mt-auto')
                    self.button('학교 정보로 돌아가기', lambda: self.move('school')).props('flat')
                for step in ('legacy', 'roster'):
                    with ui.tab_panel(step):
                        self.import_hosts[step] = ui.column().classes('w-full')
                        with ui.row().classes('w-full justify-between'):
                            self.button('선택으로 돌아가기', lambda: self.move('choice')).props('flat')
                            self.import_next[step] = self.button(
                                '나중에 가져오기' if step == 'legacy' else '준비 완료 · 다음',
                                lambda: self.move('welcome'), icon='arrow_forward').props('flat' if step == 'legacy' else '')
                with ui.tab_panel('welcome'):
                    with ui.column().classes('w-full items-center text-center py-12 gap-6'):
                        ui.icon('favorite', size='64px').classes('text-primary')
                        ui.label('Welcome! 마음나래에 오신 것을 환영합니다').classes('text-2xl font-bold')
                        ui.label('학생들의 마음에 날개를 더하는 시간, 함께 시작해요.').classes('text-slate-600')
                        ui.label('학교 정보와 자료 가져오기는 설정에서 언제든 이어갈 수 있습니다.').classes('text-sm text-slate-500')
                        self.button('시작하기', self.finish, icon='arrow_forward').classes('px-10 py-2')
                        self.button('자료 준비로 돌아가기', lambda: self.move('choice')).props('flat')
            self.message = ui.label().classes('text-red-700 whitespace-pre-wrap').props('role=alert')
        self.show(self.step)

    def set_busy(self, value):
        self.busy = value
        for control in self.controls:
            control.set_enabled(not value)
        for view in self.import_views:
            view.apply_busy(value)

    def show(self, step):
        self.step = step
        if step in self.import_hosts and step not in self.built_imports:
            with self.import_hosts[step]:
                if step == 'legacy':
                    views = [LegacyImportView(self.database, lambda: self.busy, self.set_busy, self.imported,
                                              on_finished=lambda: self.move('welcome'))]
                else:
                    views = [RosterImportView(self.database, kind, lambda: self.busy, self.set_busy, self.imported)
                             for kind in ('teachers', 'students')]
                for view in views:
                    view.build()
                    self.import_views.append(view)
                    if step == 'legacy':
                        self.import_next[step].bind_visibility_from(view, 'completed', backward=lambda completed: not completed)
            self.built_imports.add(step)
        self.panels.set_value(step)
        number = {'password': 1, 'school': 2, 'choice': 3, 'legacy': 3, 'roster': 3, 'welcome': 4}[step]
        self.progress.set_text(f'{number} / 4 · ' + {1: 'DB 비밀번호 설정', 2: '학교 정보 입력', 3: '자료 준비', 4: 'Welcome'}[number])
        self.message.set_text('')

    async def move(self, step):
        if self.busy:
            return
        self.set_busy(True)
        try:
            await run.io_bound(OnboardingRepository(self.database).save, step)
            self.show(step)
        except (DatabaseError, ValueError) as error:
            self.message.set_text(str(error))
        finally:
            self.set_busy(False)

    async def create_database(self):
        if self.busy or self.database is not None:
            return
        secret = self.password.value or ''
        try:
            validate_new_password(secret)
        except ValueError as error:
            self.message.set_text(str(error))
            return
        if secret != self.confirmation.value:
            self.message.set_text('새 DB의 비밀번호를 다시 확인해 주세요.')
            return
        self.set_busy(True)
        try:
            def create():
                if self.path.exists():
                    raise DatabaseError('DB가 이미 존재합니다. 화면을 새로고침한 뒤 비밀번호로 열어 주세요.')
                database = Database(secret, self.path)
                database.initialize(self.settings, onboarding=True)
                return database
            self.database = await run.io_bound(create)
            self.password.value = self.confirmation.value = ''
            self.show('school')
        except (DatabaseError, ValueError) as error:
            self.message.set_text(str(error))
        finally:
            self.set_busy(False)

    def invalidate_school(self):
        self.fields['neis_school_code'].value = ''

    def school_settings(self):
        return SchoolSettings(neis_api_key=self.settings.neis_api_key,
                              **{key: field.value or '' for key, field in self.fields.items()})

    async def save_school(self):
        if self.busy:
            return
        if not self.fields['school_level'].value:
            self.message.set_text('학교급을 선택해 주세요.')
            return
        if any(not (self.fields[key].value or '').strip() for key in ('neis_office_code', 'school_name', 'counselor_name')):
            self.message.set_text('교육청, 학교명 또는 센터명, 상담교사 이름을 확인해 주세요.')
            return
        self.set_busy(True)
        try:
            self.settings = await run.io_bound(SchoolSettingsRepository(self.database).save, self.school_settings())
            await run.io_bound(OnboardingRepository(self.database).save, 'choice')
            self.show('choice')
        except ValidationError:
            self.message.set_text('학교 정보의 입력 길이와 나이스 번호를 확인해 주세요.')
        except DatabaseError as error:
            self.message.set_text(str(error))
        finally:
            self.set_busy(False)

    async def imported(self, kind):
        # 가져오기 완료 결과를 사용자가 확인한 뒤 다음 단계로 이동한다.
        # 교사와 학생 역시 각각 등록할 수 있도록 현재 단계에 머문다.
        pass

    async def finish(self):
        if self.busy:
            return
        self.set_busy(True)
        try:
            await run.io_bound(OnboardingRepository(self.database).save, 'complete')
        except DatabaseError as error:
            self.message.set_text(str(error))
            self.set_busy(False)
            return
        self.on_start(self.database)
