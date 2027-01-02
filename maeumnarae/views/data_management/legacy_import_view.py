"""XLSB 이관 옵션, 미리보기 및 명시적 저장."""

from maeumnarae.core.dates import current_school_year
from maeumnarae.views.shared.settings_card import action_card
from maeumnarae.views.shared.time_inputs import storage_time, time_input

from maeumnarae.core.secure_upload import SecureUpload

from nicegui import run, ui

from maeumnarae.views.shared.data_table import data_table
from maeumnarae.views.shared.search_fields import search_select
import re

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.models import StudentInput, TeacherInput, ConsultationInput, CounselingInput, PsychologicalTestInput, EducationEventInput
from maeumnarae.repositories.data_management.legacy_import_repo import ALREADY_IMPORTED, LegacyImportRepository
from maeumnarae.services.data_management.legacy_import import MAX_BYTES, read_rows, destination, period_key, DESTINATIONS, SPECIAL_LAWS, text, excel_day


def correction_text(label, value):
    """날짜는 읽을 수 있게 표시하고 잘못된 원본 값은 수정할 수 있도록 남긴다."""
    if label in ('일자', '상담일자', '생년월일') and text(value):
        try:
            return excel_day(value).isoformat()
        except (ValueError, TypeError, OverflowError):
            pass
    return text(value)


class LegacyImportView:
    def __init__(self, database, is_busy, set_busy, on_imported, *, on_finished=None):
        self.repository = LegacyImportRepository(database)
        self.is_busy, self.set_busy, self.on_imported = is_busy, set_busy, on_imported
        self.on_finished = on_finished
        self.completed = False
        self.stage = 1
        self.filename = ''
        self.batch = None
        self.content = None
        self.period_inputs = {}
        self.rows = {}
        self.corrections, self.destinations, self.excluded = {}, {}, set()
        self.special_laws = {}
        self.saved_periods = self.repository.load_period_times() if database is not None else {}

    def build(self, *, as_dialog: bool = False):
        if as_dialog:
            self.open_button = action_card('울산형 상담 기록 가져오기', 'drive_folder_upload',
                                           '기존 울산형 엑셀 파일의 인적사항과 상담 기록을 마음나래에 추가합니다.',
                                           self.open_workspace).props('aria-haspopup=dialog')
            with ui.dialog().props('persistent') as self.workspace_dialog:
                with ui.card().classes('w-full !max-w-6xl max-h-[90vh] overflow-auto p-0 gap-0'):
                    with ui.row().classes('w-full items-center justify-between px-6 pt-5'):
                        ui.label('울산형 상담 기록 가져오기').classes('text-xl font-bold text-slate-800')
                        self.close_button = ui.button(icon='close', on_click=self.workspace_dialog.close).props('flat round aria-label="가져오기 창 닫기"')
                    with ui.column().classes('w-full min-w-0 p-6 gap-5'):
                        self.build_workspace()
        else:
            with ui.column().classes('w-full min-w-0 gap-5'):
                ui.label('울산형 상담 기록 가져오기').classes('text-xl font-bold text-slate-800')
                ui.label('기존에 사용하던 울산형 엑셀 파일의 인적사항과 상담 기록을 옮깁니다.').classes('text-sm text-slate-500')
                self.build_workspace()
        self.update_stage()

    def open_workspace(self):
        if not self.is_busy():
            self.workspace_dialog.open()

    def build_workspace(self):
        self.steps = []
        with ui.row().classes('w-full items-center gap-2'):
            for number, title in enumerate(('파일 선택', '확인·수정', '완료'), 1):
                self.steps.append(ui.label(title).classes('rounded-full px-4 py-2 text-sm font-medium'))
                if number < 3:
                    ui.icon('chevron_right', size='18px').classes('text-slate-400')
        self.work_status = ui.label().classes('text-sm text-slate-600').props('role=status aria-live=polite')
        self.loading = ui.linear_progress().props('indeterminate').classes('w-full')
        self.loading.set_visibility(False)
        with ui.column().classes('w-full gap-4') as self.file_section:
            self.year = ui.number('* 자료의 학년도', value=current_school_year(), min=1900, max=9999, step=1).props('outlined').classes('w-full max-w-xs')
            with ui.column().classes('w-full items-center rounded-xl border-2 border-dashed border-slate-200 bg-slate-50 p-6 gap-3'):
                ui.icon('upload_file', size='36px').classes('text-primary')
                ui.label('울산형 엑셀 파일을 선택해 주세요').classes('text-base font-semibold')
                ui.label('XLSB 파일 1개 · 최대 10MB').classes('text-sm text-slate-500')
                self.upload = SecureUpload(label='* 파일 선택', auto_upload=True, max_files=1,
                    max_file_size=MAX_BYTES, on_upload=self.receive,
                    on_rejected=lambda: ui.notify('10MB 이하의 XLSB 파일 하나를 선택하세요.', type='warning')).props('accept=.xlsb flat bordered').classes('w-full max-w-lg')
                self.upload.on('removed', self.remove_file)
            with ui.expansion('어떤 자료를 가져오나요?', icon='info_outline').classes('w-full'):
                ui.label('인적사항등록·상담대장 시트를 읽어 개인·집단 상담, 교사 자문, 심리검사, 특별교육, 교육/행사 기록으로 분류합니다.').classes('text-sm text-slate-600')
                ui.label('사례번호로 인적사항과 일지를 연결합니다. 기존 대상과 식별 정보가 맞으면 새로 만들지 않고 연결하며, 자문 대상은 교사로 등록합니다.').classes('text-sm text-slate-600')
        with ui.column().classes('w-full min-w-0 gap-4') as self.review_section:
            with ui.row().classes('w-full items-center justify-between gap-3 rounded-xl bg-slate-50 p-4'):
                with ui.column().classes('min-w-0 gap-1'):
                    self.file_label = ui.label().classes('font-semibold text-slate-800 break-all')
                    self.year_label = ui.label().classes('text-sm text-slate-500')
                self.cancel_upload = ui.button('파일·학년도 다시 선택', icon='arrow_back', on_click=self.cancel_file).props('flat')
            with ui.column().classes('w-full gap-3 rounded-xl border border-slate-200 p-4') as self.period_section:
                ui.label('상담 시간을 확인해 주세요').classes('font-semibold text-slate-800')
                ui.label('파일에 사용된 교시만 표시합니다. 비어 있는 시작 시간을 입력해 주세요. 입력한 시간은 다음 가져오기에도 사용합니다.').classes('text-sm text-slate-500')
                self.period_fields = ui.element('div').classes('grid w-full grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3')
            self.preview = ui.column().classes('w-full min-w-0 gap-3')
        with ui.row().classes('w-full items-center justify-end gap-3 border-t border-slate-200 pt-4') as self.actions:
            self.recheck = ui.button('다시 검사', icon='fact_check', on_click=self.check)
            self.save_button = ui.button('기록 가져오기', icon='file_download', on_click=self.save)
        self.completion = ui.column().classes('w-full gap-5')
        self.year.on_value_change(self.clear)

    def update_stage(self):
        for number, label in enumerate(self.steps, 1):
            label.classes(remove='bg-primary text-white bg-slate-100 text-slate-500 app-primary-soft text-primary')
            label.classes(add='bg-primary text-white' if number == self.stage else
                          'app-primary-soft text-primary' if number < self.stage else 'bg-slate-100 text-slate-500')
        self.file_section.set_visibility(self.stage == 1)
        self.review_section.set_visibility(self.stage == 2)
        self.completion.set_visibility(self.stage == 3)
        self.actions.set_visibility(self.stage == 2)
        self.file_label.text = self.filename
        self.year_label.text = f'{text(self.year.value)}학년도 자료' if self.year.value else '학년도를 선택해 주세요'
        self.period_section.set_visibility(bool(self.period_inputs))
        self.apply_busy(self.is_busy())

    def add_periods(self, periods):
        display_order = ('1', '2', '3', '4', '5', '6', '7', '점심시간', '방과후', '쉬는시간')
        priority = {key: index for index, key in enumerate(display_order)}
        with self.period_fields:
            for key in sorted(periods, key=lambda key: priority.get(key, len(display_order))):
                if key and key not in self.period_inputs:
                    label = f'{key} 교시' if key.isdigit() else key
                    control = time_input(f'* {label} 시작 시간', value=self.saved_periods.get(key, '')).props('outlined').classes('w-full')
                    control.on_value_change(self.period_changed)
                    self.period_inputs[key] = control

    def period_changed(self, *_):
        self.clear()
        if self.repository.database is None:
            return
        try:
            periods = self.saved_periods | {key: storage_time(control.value) for key, control in self.period_inputs.items()}
            self.repository.save_period_times(periods)
            self.saved_periods = periods
        except (ValueError, DatabaseError, OSError) as error:
            ui.notify(f'교시 시간 저장 실패: {error}', type='warning')

    def cancel_file(self):
        if self.is_busy():
            return
        self.completed = False
        self.upload.reset()
        self.remove_file()

    def remove_file(self, *_):
        if self.is_busy() or self.completed:
            return
        self.content = None
        self.filename = ''
        self.rows = {}
        self.period_fields.clear()
        self.period_inputs.clear()
        self.completed = False
        self.stage = 1
        self.corrections, self.destinations, self.excluded = {}, {}, set()
        self.special_laws = {}
        self.cancel_upload.disable()
        self.clear()
        self.recheck.disable()
        self.work_status.text = ''
        self.update_stage()

    def clear(self, *_):
        self.batch = None
        self.preview.clear()
        self.save_button.disable()
        if self.content is not None:
            self.work_status.text = '설정이 변경되었습니다. 다시 검사해 주세요.'
        self.update_stage()

    def apply_busy(self, busy):
        for control in (self.year, self.upload, *self.period_inputs.values()):
            control.set_enabled(not busy)
        for name in ('open_button', 'close_button'):
            if hasattr(self, name):
                getattr(self, name).set_enabled(not busy)
        self.cancel_upload.set_enabled(not busy)
        self.recheck.set_enabled(not busy and self.content is not None)
        valid = self.batch is not None and not self.batch.errors and bool(self.batch.people or self.batch.logs)
        self.recheck.set_visibility(not valid)
        self.save_button.set_visibility(valid)
        self.save_button.set_enabled(not busy and valid)
        self.loading.set_visibility(busy)

    async def receive(self, event):
        if self.is_busy():
            return
        self.remove_file()
        self.set_busy(True)
        self.work_status.text = '파일을 읽는 중입니다…'
        try:
            if not event.file.name.lower().endswith('.xlsb'):
                raise ValueError('XLSB 파일을 선택하세요.')
            content = await event.file.read()
            rows = await run.io_bound(read_rows, content)
            self.add_periods(dict.fromkeys(period_key(row['교시']) for _, row in rows['상담대장']))
            self.rows = rows
            self.content = content
            self.filename = event.file.name
            self.stage = 2
            self.update_stage()
        except (ValueError, TypeError, DatabaseError, OSError) as error:
            self.work_status.text = str(error)
        finally:
            self.set_busy(False)
        if self.content is not None:
            await self.check()

    async def check(self):
        if self.is_busy() or self.content is None:
            return
        self.clear()
        self.set_busy(True)
        self.work_status.text = '자료를 검사하고 기존 기록과 비교하는 중입니다…'
        try:
            periods = {key: storage_time(control.value) for key, control in self.period_inputs.items()}
            self.batch = await run.io_bound(self.repository.preview, self.content, self.year.value, periods,
                corrections=self.corrections, destinations=self.destinations, excluded=self.excluded, special_laws=self.special_laws)
            self.render_results()
            self.work_status.text = ('확인이 필요한 항목을 수정한 뒤 다시 검사해 주세요.' if self.batch.errors else
                                     '검사가 끝났습니다. 내용을 확인하고 기록 가져오기를 눌러 주세요.' if self.batch.people or self.batch.logs else
                                     '가져올 기록이 없습니다. 제외한 행을 복원하거나 다른 파일을 선택해 주세요.')
        except (ValueError, TypeError, DatabaseError, OSError) as error:
            self.batch = None
            self.work_status.text = str(error)
        finally:
            self.set_busy(False)

    def render_results(self):
        batch = self.batch
        people = {person.key: person.value for person in batch.people}
        action_labels = {'신규 등록': '새로 등록', '기존 DB 대상 연결': '기존 정보에 연결',
                         '파일 내 동일 대상 연결': '같은 파일의 대상에 연결'}
        actions = {key: action_labels.get(action, action) for key, action in batch.actions}
        errors = []
        for index, error in enumerate(batch.errors):
            match = re.match(r'^(인적사항등록|상담대장) (\d+)행: (.*)$', error, re.DOTALL)
            errors.append(dict(id=index, sheet=match[1] if match else '파일/DB',
                               row=int(match[2]) if match else None, message=match[3] if match else error))
        issue_count = len(self.row_errors()) + sum(error['row'] is None for error in errors)

        def table(title, columns, rows):
            ui.label(f'{title} ({len(rows):,}건)').classes('text-base font-semibold')
            return data_table(columns=[dict(name=key, field=key, label=label, align='left', sortable=True)
                              for key, label in columns], rows=rows, row_key='id', pagination=10
                     ).props('wrap-cells')

        with self.preview:
            with ui.row().classes('w-full gap-3 flex-wrap'):
                for label, count in [('일지', len(batch.logs)), ('인적사항', len(batch.people)), ('확인 필요', issue_count)]:
                    with ui.column().classes('flex-1 min-w-24 rounded-xl bg-slate-50 p-4 gap-1'):
                        ui.label(label).classes('text-sm text-slate-500')
                        ui.label(f'{count:,}건').classes('text-2xl font-bold ' + ('text-amber-700' if label == '확인 필요' and count else 'text-slate-800'))
            ui.label('아직 기록을 추가하지 않았습니다. 확인을 마친 뒤 아래의 기록 가져오기를 눌러 주세요.').classes('text-sm text-slate-500')
            if ALREADY_IMPORTED in batch.errors:
                ui.label('이미 가져온 파일입니다. 같은 파일을 다시 등록하지 않습니다. 다른 파일을 선택해 주세요.').classes('rounded-xl bg-amber-50 p-4 text-amber-800 w-full')
                return
            if self.excluded:
                with ui.row().classes('items-center gap-2'):
                    ui.label(f'가져오기에서 제외한 행 {len(self.excluded)}건').classes('text-sm text-slate-500')
                    ui.button('제외한 행 복원', on_click=self.restore_excluded).props('flat dense')
            with ui.tabs().props('align=left').classes('w-full') as tabs:
                ui.tab('issues', label=f'확인 필요한 항목 {issue_count}')
                ui.tab('logs', label=f'가져올 일지 {len(batch.logs)}')
                ui.tab('people', label=f'인적사항 {len(batch.people)}')
            with ui.tab_panels(tabs, value='issues' if errors else 'logs').classes('w-full bg-transparent'):
                with ui.tab_panel('issues').classes('p-0'):
                    if errors:
                        ui.label('오류가 남아 있으면 기록을 추가하지 않습니다. 교시 시작 시간이 비어 있다면 위에서 입력해 주세요.').classes('text-sm text-amber-800')
                        error_table = table('확인이 필요한 항목', [('sheet', '시트'), ('row', '원본 행'),
                                            ('message', '확인할 내용'), ('action', '')], errors).classes('review-errors')
                        error_table.add_slot('body-cell-message', '<q-td :props="props" class="review-message">{{ props.value }}</q-td>')
                        error_table.add_slot('body-cell-action', '''<q-td :props="props">
                            <q-btn v-if="props.row.row !== null" flat dense color="primary" label="수정"
                              @click="$parent.$emit('correct', props.row)" />
                            </q-td>''')
                        error_table.on('correct', lambda event: self.open_corrections((event.args['sheet'], event.args['row'])))
                    else:
                        ui.label('확인이 필요한 항목이 없습니다.').classes('text-sm text-slate-600')
                with ui.tab_panel('logs').classes('p-0'):
                    table('일지 등록 대상', [('row', '원본 행'), ('key', '사례번호'), ('kind', '등록 유형'),
                          ('name', '대상'), ('starts', '시작 시각 (한국)'), ('duration', '소요 시간 (분)'),
                          ('target', '상담/검사 대상'), ('area', '상담 분야'),
                          ('title', '제목'), ('author', '원본 상담자')],
                          [dict(id=log.row, row=log.row, key=log.key,
                                kind='특별교육' if log.special_law else '교육/행사' if isinstance(log.value, EducationEventInput) else '심리검사' if isinstance(log.value, PsychologicalTestInput) else '교사 자문' if isinstance(log.value, ConsultationInput) else '개인 상담' if isinstance(log.value, CounselingInput) else '집단 상담',
                                name=people[log.key].name if log.key in people else '',
                                starts=f'{log.value.event_date} {log.value.event_time}' if isinstance(log.value, EducationEventInput) else f'{log.value.test_date} {log.value.test_time}' if isinstance(log.value, PsychologicalTestInput) else log.value.starts_at.strftime('%Y-%m-%d %H:%M'),
                                target=getattr(log.value, 'counseling_target', getattr(log.value, 'target', '')),
                                area=getattr(log.value, 'consultation_area', getattr(log.value, 'counseling_area', '')),
                                duration=log.value.duration_minutes, title=log.value.title, author=log.author) for log in batch.logs])
                with ui.tab_panel('people').classes('p-0'):
                    ui.label('새로 등록할 대상과 기존 정보에 연결할 대상을 확인해 주세요.').classes('text-sm text-slate-500')
                    table('인적사항 등록 대상', [('row', '원본 행'), ('key', '사례번호'), ('kind', '등록 유형'),
                          ('name', '성명 / 집단명'), ('year', '학년도'), ('grade', '학년'), ('classroom', '반'), ('action', '처리 방법')],
                          [dict(id=p.row, row=p.row, key=p.key,
                                kind='학생' if isinstance(p.value, StudentInput) else '교사' if isinstance(p.value, TeacherInput) else '집단',
                                action=actions.get(p.key, '확인 필요'), name=p.value.name, year=getattr(p.value, 'school_year', ''),
                                grade=getattr(p.value, 'grade', ''), classroom=getattr(p.value, 'classroom', '')) for p in batch.people])
            ui.label('열 제목을 누르면 정렬할 수 있습니다.').classes('text-xs text-slate-500')

    def row_errors(self):
        errors = {}
        for error in self.batch.errors if self.batch is not None else ():
            match = re.match(r'^(인적사항등록|상담대장) (\d+)행: (.*)$', error, re.DOTALL)
            if match:
                errors.setdefault((match[1], int(match[2])), []).append(match[3])
        return errors

    async def restore_excluded(self):
        if self.is_busy():
            return
        self.excluded.clear()
        await self.check()

    def open_corrections(self, target=None):
        if self.is_busy():
            return
        records = {(sheet, number): row for sheet, rows in self.rows.items() for number, row in rows}
        errors = self.row_errors()
        if not any(key in errors for key in records):
            return
        with self.preview.parent_slot, ui.dialog().props('persistent') as dialog, ui.card().classes('w-full max-w-3xl max-h-[85vh] overflow-auto'):
            ui.label('확인 필요한 기록 수정').classes('text-lg font-bold')
            ui.label('수정 내용을 적용해 다시 검사합니다. 실제 기록 추가는 검사 화면의 기록 가져오기를 눌러야 완료됩니다.')
            progress = ui.label()
            choices = {f'{sheet}:{number}': f'{sheet} {number}행 · {text(row.get("성명/집단명"))}'
                       for (sheet, number), row in records.items() if (sheet, number) in errors}
            selected = f'{target[0]}:{target[1]}' if target else None
            selector = search_select(choices, label='수정할 행', value=selected if selected in choices else next(iter(choices))).classes('w-full').props('use-input')
            fields = ui.column().classes('w-full')
            controls = {}
            state = {"saving": False}

            def show():
                fields.clear()
                controls.clear()
                state['excluded'] = state['route'] = state['law'] = None
                if not selector.value:
                    return
                sheet, number = selector.value.rsplit(':', 1)
                key = (sheet, int(number))
                state['key'] = key
                controls.clear()
                row = records[key] | self.corrections.get(key, {})
                with fields:
                    for message in errors.get(key, []):
                        ui.label(message).classes('text-red-700')
                    state['excluded'] = ui.checkbox('이 행 제외', value=key in self.excluded)
                    state['route'] = (ui.select(['자동'] + DESTINATIONS, label='* 등록할 일지',
                        value=self.destinations.get(key[1], '자동')).classes('w-full') if sheet == '상담대장' else None)
                    if state['route'] is not None:
                        state['law'] = ui.select(SPECIAL_LAWS, label='* 특별교육 근거 법률',
                            value=self.special_laws.get(key[1])).classes('w-full')
                        state['law'].bind_visibility_from(state['route'], 'value', lambda value: value == '특별교육')
                    messages = ' '.join(errors.get(key, []))
                    important = [label for label in row if label in messages]
                    if not important:
                        important = [label for label in ('사례번호', '성명/집단명', '일자', '교시') if label in row]

                    def inputs(labels):
                        with ui.element('div').classes('grid w-full grid-cols-1 sm:grid-cols-2 gap-3'):
                            for label in labels:
                                display = correction_text(label, row[label])
                                control = (ui.textarea(label, value=display) if label in ('상담내용', '비고')
                                           else ui.input(label, value=display)).props('outlined').classes('w-full')
                                if label in ('일자', '상담일자', '생년월일'):
                                    control.props('placeholder=YYYY-MM-DD')
                                controls[label] = control
                    ui.label('먼저 확인할 항목').classes('font-semibold text-slate-700')
                    inputs(important)
                    with ui.expansion('그 밖의 원본 항목', icon='unfold_more').classes('w-full'):
                        inputs([label for label in row if label not in important])

                    teacher_keys = set()
                    if sheet == '인적사항등록':
                        for number, log in self.rows['상담대장']:
                            log_key = ('상담대장', number)
                            if log_key in self.excluded:
                                continue
                            values = log | self.corrections.get(log_key, {})
                            if destination(values, self.destinations.get(number)) == '교사 자문':
                                teacher_keys.add(text(values['사례번호']))

                    def mark_required():
                        if sheet == '인적사항등록':
                            required = {'사례번호', '성명/집단명'}
                            if text(controls['사례번호'].value) not in teacher_keys:
                                required.add('성별/인원')
                                if text(controls['성별/인원'].value) in ('남', '여', '남자', '여자', '기타'):
                                    required.update(('학년', '반'))
                        else:
                            values = {key: control.value for key, control in controls.items()}
                            route = state['route'].value
                            if route == '자동':
                                route = destination(values)
                            required = {'교시'}
                            if route != '교육/행사':
                                required.add('사례번호')
                        for label, control in controls.items():
                            control.set_label(f'* {label}' if label in required else label)

                    if state['route'] is not None:
                        state['route'].on_value_change(mark_required)
                    for label in ('사례번호', '성별/인원', '대분류', '중분류', '상담구분'):
                        if label in controls:
                            controls[label].on_value_change(mark_required)
                    mark_required()

            async def apply():
                nonlocal errors
                if self.is_busy() or state['saving'] or not selector.value:
                    return
                key = state['key']
                original = records[key]
                # 변경하지 않은 Excel 날짜/숫자는 원래 타입을 유지한다.
                self.corrections[key] = {label: control.value for label, control in controls.items()
                                         if control.value != correction_text(label, original[label])}
                if state['excluded'].value:
                    self.excluded.add(key)
                else:
                    self.excluded.discard(key)
                if state['route'] is not None:
                    route = state['route'].value
                    if route == '자동':
                        self.destinations.pop(key[1], None)
                    else:
                        self.destinations[key[1]] = route
                    if route == '특별교육' and state['law'].value:
                        self.special_laws[key[1]] = state['law'].value
                    else:
                        self.special_laws.pop(key[1], None)
                self.add_periods([period_key(self.corrections[key].get('교시', original.get('교시', '')))])
                state['saving'] = True
                for control in (selector, save, close, *controls.values(), state['excluded'], state['route'], state['law']):
                    if control is not None:
                        control.disable()
                try:
                    await self.check()
                    if self.batch is None:
                        progress.set_text('재검사하지 못했습니다. 설정이나 DB 상태를 확인한 뒤 다시 검사해 주세요.')
                        return
                    errors = self.row_errors()
                    choices = {f'{sheet}:{number}': f'{sheet} {number}행 · {text(row.get("성명/집단명"))}'
                               for (sheet, number), row in records.items() if (sheet, number) in errors}
                    current = f'{key[0]}:{key[1]}'
                    selector.set_options(choices, value=current if current in choices else next(iter(choices), None))
                    show()
                    close.set_text('취소' if choices else '닫기')
                    if choices:
                        progress.set_text(f'수정 적용 완료 · 남은 오류 행 {len(choices)}건')
                    elif self.batch.errors:
                        progress.set_text('행 오류 처리가 완료되었습니다. 검사 결과의 파일/DB 오류를 확인하세요.')
                    else:
                        progress.set_text('모든 오류가 해결되었습니다. 창을 닫고 기록 가져오기를 눌러 주세요.')
                finally:
                    state['saving'] = False
                    for control in (selector, close, *controls.values(), state['excluded'], state['route'], state['law']):
                        if control is not None:
                            control.enable()
                    save.set_enabled(bool(selector.value))

            selector.on_value_change(show)
            show()
            with ui.row().classes('w-full justify-end gap-2'):
                close = ui.button('취소', on_click=dialog.close).props('flat')
                save = ui.button('수정 적용 후 다음 항목으로', on_click=apply)
        dialog.open()

    async def save(self):
        if self.is_busy() or self.batch is None or self.batch.errors:
            return
        self.set_busy(True)
        self.work_status.text = '검사한 기록을 가져오는 중입니다…'
        succeeded = False
        batch = self.batch
        excluded_count = len(self.excluded)
        try:
            people, logs = await run.io_bound(self.repository.save, batch)
            linked = len(batch.people) - people
            self.content = None
            self.batch = None
            self.rows = {}
            self.corrections, self.destinations, self.excluded = {}, {}, set()
            self.special_laws = {}
            self.upload.reset()
            self.preview.clear()
            self.completed = True
            self.stage = 3
            self.work_status.text = ''
            self.completion.clear()
            with self.completion:
                with ui.column().classes('w-full items-center text-center rounded-xl bg-slate-50 p-6 gap-3'):
                    ui.icon('check_circle', size='48px').classes('text-primary')
                    ui.label('상담 기록을 가져왔습니다').classes('text-xl font-bold text-slate-800')
                    ui.label(self.filename).classes('text-sm text-slate-500 break-all')
                with ui.element('div').classes('grid w-full grid-cols-1 sm:grid-cols-2 gap-3'):
                    for label, count in [('새로 등록한 인적사항', people), ('기존·같은 파일 대상에 연결한 인적사항', linked),
                                         ('가져온 일지', logs), ('가져오지 않은 행', excluded_count)]:
                        with ui.column().classes('rounded-xl border border-slate-200 p-4 gap-1'):
                            ui.label(label).classes('text-sm text-slate-500')
                            ui.label(f'{count:,}건').classes('text-xl font-semibold text-slate-800')
                with ui.row().classes('w-full justify-end gap-3'):
                    ui.button('다른 파일 가져오기', on_click=self.cancel_file).props('outline')
                    if self.on_finished is not None:
                        ui.button('완료하고 다음', icon='arrow_forward', on_click=self.on_finished)
                    elif hasattr(self, 'workspace_dialog'):
                        ui.button('닫기', on_click=self.workspace_dialog.close)
            self.update_stage()
            succeeded = True
        except (ValueError, DatabaseError, OSError) as error:
            self.batch = None
            self.work_status.text = f'기록을 가져오지 못했습니다. {error}'
        finally:
            self.set_busy(False)
        if succeeded:
            await self.on_imported('legacy')
