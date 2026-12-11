"""비밀번호 → 학교 → 자료 준비 → Welcome 최초 실행 흐름."""

from functools import partial

from nicegui import run, ui
from pydantic import ValidationError

from maeumnarae.core.database import Database, DatabaseError, validate_new_password
from maeumnarae.core.key_manager import MAX_FILE_BYTES
from maeumnarae.core.live_database import issue_recovery_material, open_live_database
from maeumnarae.core.models import SchoolSettings
from maeumnarae.core.settings_store import SettingsStore
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.views.shell.auto_lock import AutoLock
from maeumnarae.services.data_management.database_maintenance import initialize_app_database
from maeumnarae.repositories.settings.onboarding_repo import OnboardingRepository
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.services.school.neis import OFFICES
from maeumnarae.views.shared.school_picker import build_school_picker
from maeumnarae.views.data_management.legacy_import_view import LegacyImportView
from maeumnarae.views.students.roster_import_view import RosterImportView
from maeumnarae.views.data_management.backup_restore_view import BackupRestoreView


class OnboardingView:
    def __init__(self, path, on_start, database=None, step='password', settings=None, *, keyslots=False):
        self.path, self.on_start, self.database = path, on_start, database
        self.step = step
        self.settings = settings or SchoolSettings()
        self.busy = False
        self.controls, self.import_views = [], []
        self.import_hosts = {}
        self.built_imports = set()
        self.recovery_view = None
        self.keyslots = keyslots
        self.issued_slots = self.saved_recovery = None
        self.auto_lock = None

    def button(self, text, callback, **kwargs):
        control = ui.button(text, on_click=callback, **kwargs)
        self.controls.append(control)
        return control

    def build(self):
        ui.add_css('''
            .prep-options {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr));
                gap: 14px;
                width: 100%;
            }
            .prep-options .prep-option {
                padding: 20px;
                border-radius: 6px 16px 16px 16px;
                letter-spacing: normal;
                word-break: keep-all;
                overflow-wrap: anywhere;
            }
            .prep-option .q-btn__content {
                width: 100%;
                align-content: flex-start;
                justify-content: flex-start;
                text-align: left;
            }
            .prep-option .prep-tab {
                display: grid;
                place-items: center;
                width: 54px;
                height: 40px;
                margin: 4px 0 8px;
                border-radius: 0 6px 6px 6px;
                position: relative;
            }
            .prep-tab::before {
                content: "";
                position: absolute;
                bottom: 100%;
                left: 0;
                width: 22px;
                height: 5px;
                background: inherit;
                border-radius: 4px 5px 0 0;
            }
            .prep-option:hover { border-color: var(--q-primary); }
            .prep-option:focus-visible { outline: 3px solid var(--q-primary); outline-offset: 2px; }
        ''')
        with ui.column().classes('w-full max-w-4xl mx-auto px-4 py-8 gap-5'):
            ui.label('마음나래 시작 준비').classes('text-2xl font-bold text-slate-800')
            self.progress = ui.label().classes('text-sm font-semibold text-primary')
            self.lock_button = ui.button('잠금', icon='lock', on_click=self.lock_database).props('flat')
            self.lock_button.set_visibility(False)
            self.panels = ui.tab_panels(value=self.step, animated=True, keep_alive=True).props(
                'transition-prev=slide-right transition-next=slide-left'
            ).classes('w-full rounded-2xl shadow-sm')
            with self.panels:
                with ui.tab_panel('password'):
                    ui.icon('lock_outline', size='40px').classes('text-primary')
                    ui.label('학생들의 이야기를 안전하게').classes('text-xl font-bold')
                    ui.label(f'상담 자료를 보호할 DB 비밀번호를 {12 if self.keyslots else 4}글자 이상으로 설정해 주세요.')
                    self.password = ui.input('DB 비밀번호', password=True, password_toggle_button=True).props('outlined').classes('w-full')
                    self.confirmation = ui.input('새 DB 비밀번호 확인', password=True, password_toggle_button=True).props('outlined').classes('w-full')
                    self.controls.extend([self.password, self.confirmation])
                    if self.keyslots:
                        self.want_recovery = ui.checkbox('비밀번호 분실에 대비해 복구 키 보관')
                        ui.label('복구 키 보관을 권장합니다. 이 단계를 건너뛰고 비밀번호를 잊으면 데이터를 복구할 수 없습니다.')
                        self.controls.append(self.want_recovery)
                        with ui.column().classes('w-full').bind_visibility_from(self.want_recovery, 'value'):
                            ui.label('비밀번호 입력 후 복구 파일을 저장하고, 복구 키는 다른 장소에 기록해 주세요.')
                            self.button('복구 파일 받기', self.issue_recovery)
                            self.code_display = ui.label().classes('break-all select-all')
                            self.recovery_input = ui.input('기록한 복구 키', password=True).props('outlined')
                            self.upload = SecureUpload(label='저장한 복구 파일 확인', auto_upload=True,
                                max_file_size=MAX_FILE_BYTES, on_upload=self.read_recovery)
                            self.controls.extend([self.recovery_input, self.upload])
                    self.button('다음', self.create_database, icon='arrow_forward')
                    self.confirmation.on('keydown.enter', self.create_database)
                    if self.database is None and not self.keyslots:
                        ui.separator()
                        self.recovery_view = BackupRestoreView(
                            Database('restore-context', self.path), 'full', lambda: self.busy, self.set_busy, initial=True)
                        self.recovery_view.build()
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
                    with ui.row().classes('w-full justify-end'):
                        self.button('저장하고 다음', self.save_school, icon='arrow_forward')
                with ui.tab_panel('choice'):
                    ui.label('어떻게 자료를 준비할까요?').classes('text-xl font-bold')
                    with ui.element('div').classes('prep-options'):
                        for step, title, icon, tab_color, description in (
                            ('legacy', '울산형 상담 기록 가져오기', 'inventory_2', 'bg-emerald-100 text-emerald-900',
                             '울산형 엑셀 파일의 인적사항과 상담 기록을 가져옵니다.'),
                            ('roster', '학생·교사 일괄 등록', 'groups', 'bg-sky-100 text-sky-900',
                             '엑셀 명부로 학생과 교사를 등록합니다.'),
                            ('welcome', '자료 없이 시작하기', 'note_add', 'bg-amber-100 text-amber-900',
                             '나중에 설정에서 자료를 가져올 수 있습니다.'),
                        ):
                            with self.button('', partial(self.move, step), color=None).props('flat no-caps').classes(
                                'prep-option bg-white border border-slate-200'
                            ):
                                with ui.column().classes('w-full gap-2'):
                                    with ui.element('span').classes(f'prep-tab {tab_color}').props('aria-hidden=true'):
                                        ui.icon(icon, size='25px')
                                    ui.label(title).classes('text-lg font-bold leading-snug text-slate-800')
                                    ui.label(description).classes('text-sm font-normal leading-relaxed text-slate-600')
                    self.button('학교 정보로 돌아가기', lambda: self.move('school')).props('flat')
                for step in ('legacy', 'roster'):
                    with ui.tab_panel(step):
                        self.import_hosts[step] = ui.column().classes('w-full')
                with ui.tab_panel('welcome'):
                    with ui.column().classes('w-full items-center text-center py-12 gap-6'):
                        ui.icon('favorite', size='64px').classes('text-primary')
                        ui.label('Welcome! 마음나래에 오신 것을 환영합니다').classes('text-2xl font-bold')
                        ui.label('학생들의 마음에 날개를 더하는 시간, 함께 시작해요.').classes('text-slate-600')
                        ui.label('학교 정보와 자료 가져오기는 설정에서 언제든 이어갈 수 있습니다.').classes('text-sm text-slate-500')
                        self.button('시작하기', self.finish, icon='arrow_forward').classes('px-10 py-2')
            self.message = ui.label().classes('text-red-700 whitespace-pre-wrap').props('role=alert')
        self.show(self.step)
        if self.database and self.database.uses_keyslots:
            self.install_auto_lock()

    async def lock_database(self):
        await run.io_bound(self.database.lock)
        ui.navigate.to('/')

    def install_auto_lock(self):
        store = SettingsStore(self.path.parent / 'display-settings.json')
        self.auto_lock = AutoLock(store, self.lock_database)
        self.lock_button.set_visibility(True)
        with self.lock_button.parent_slot:
            self.auto_lock.install(self.lock_button)

    def set_busy(self, value):
        self.busy = value
        if self.recovery_view:
            self.recovery_view.apply_busy(value)
        for control in self.controls:
            control.set_enabled(not value)
        for view in self.import_views:
            view.apply_busy(value)

    def show(self, step):
        if step == 'year':  # 이전 버전에서 새 학년도 준비 중이던 경우
            step = 'choice'
        self.step = step
        if step in self.import_hosts and step not in self.built_imports:
            with self.import_hosts[step]:
                if step == 'legacy':
                    view = LegacyImportView(self.database, lambda: self.busy, self.set_busy, self.imported,
                                            on_finished=lambda: self.move('welcome'))
                    view.build()
                    completion = view.completion
                else:
                    view = RosterImportView(self.database, lambda: self.busy, self.set_busy, self.imported)
                    view.build(on_finished=lambda: self.move('welcome'))
                    completion = view.workspace.completion
                self.button('선택으로 돌아가기', lambda: self.move('choice')).props('flat').bind_visibility_from(
                    completion, 'visible', backward=lambda visible: not visible)
                self.import_views.append(view)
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

    async def issue_recovery(self):
        if self.busy:
            return
        self.set_busy(True)
        try:
            if self.password.value != self.confirmation.value:
                raise ValueError('새 DB의 비밀번호를 다시 확인해 주세요.')
            data, document, code = await run.io_bound(issue_recovery_material, self.password.value)
            self.issued_slots = data
            self.saved_recovery = None
            self.recovery_input.value = ''
            self.code_display.set_text(code)
            self.upload.reset()
            ui.download.content(document, '마음나래-복구.json')
            self.message.set_text('')
        except ValueError as error:
            self.message.set_text(str(error))
        finally:
            self.set_busy(False)

    async def read_recovery(self, event):
        self.saved_recovery = await event.file.read()
        self.upload.reset()
        self.code_display.set_text('')

    async def create_database(self):
        if self.busy or self.database is not None:
            return
        secret = self.password.value or ''
        try:
            if self.keyslots and len(secret) < 12:
                raise ValueError('새 비밀번호를 12자 이상 입력해 주세요.')
            validate_new_password(secret)
        except ValueError as error:
            self.message.set_text(str(error))
            return
        if secret != self.confirmation.value:
            self.message.set_text('새 DB의 비밀번호를 다시 확인해 주세요.')
            return
        self.set_busy(True)
        try:
            material = None
            if self.keyslots and self.want_recovery.value:
                if not self.issued_slots or not self.saved_recovery:
                    raise ValueError('복구 파일을 받은 뒤 저장한 파일을 선택해 주세요.')
                material = self.issued_slots, self.saved_recovery, self.recovery_input.value
            def create():
                return open_live_database(secret, self.path, create=True, legacy=not self.keyslots,
                    school=self.settings, onboarding=True, recovery_material=material,
                    initialize=initialize_app_database)
            self.database = await run.io_bound(create)
            ui.context.client.on_delete(self.database.lock)
            self.password.value = self.confirmation.value = ''
            if self.keyslots:
                self.issued_slots = self.saved_recovery = None
                self.code_display.set_text('')
                self.recovery_input.value = ''
                self.install_auto_lock()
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
        if self.auto_lock:
            self.auto_lock.timer.deactivate()
            self.auto_lock.locked = True
        self.on_start(self.database)
