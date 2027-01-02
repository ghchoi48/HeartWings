"""전체 명부의 동일인 확인, 누락 처리 및 편집 가능한 최종 검토."""
from collections import Counter
from copy import deepcopy

from nicegui import run, ui

from maeumnarae.views.shared.data_table import data_table
from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.core.dates import current_school_year
from maeumnarae.views.shared.search_fields import search_input, search_select

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.models import ENROLLMENT_STATUSES, format_enrollment
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.repositories.students.year_preparation_repo import YearPreparationRepository
from maeumnarae.services.students.roster_import import COLUMNS, MAX_FILE_BYTES, TITLES, XLSX_MIME, import_template
from maeumnarae.views.students.enrollment_fields import bind_grade_state
from maeumnarae.views.students.roster_workspace import RosterWorkspace


class YearPreparationView:
    def __init__(self, database, is_busy, set_busy, on_imported):
        self.repository = YearPreparationRepository(database)
        self.is_busy, self.set_busy = is_busy, set_busy
        self.on_imported = on_imported
        self.draft = None
        self._review_entries = []
        self._error_count = 0
        self.fix_errors_button = None
        self.review_editor = None
        self.review_card = None

    @property
    def kind(self):
        return 'students' if self.workspace.stage <= 3 else 'teachers'

    def build(self, *, on_finished=None):
        self.workspace = RosterWorkspace(
            '새 학년도 준비', reset_file=self.reset_file, on_finished=on_finished,
            card_description='전체 명단으로 학생 진급과 교사 갱신을 검토하고 확정합니다.',
            icon='school', skip_labels=('학생 진급 건너뛰기', '교사 명부 갱신 건너뛰기'))
        with self.workspace.instructions:
            ui.label().classes('roster-title').bind_text_from(
                self, 'kind', lambda k: '진급할 학년도' if k == 'students' else '교사 명부를 갱신할 학년도')
            current_year = current_school_year()
            with ui.element('div').classes('roster-years'):
                self.year = search_select({current_year: f'{current_year}학년도'}, value=current_year,
                                          label='기준 학년도', with_input=True).props('outlined')
                ui.label('→').classes('roster-arrow')
                with ui.element('div'):
                    ui.label('대상 학년도').classes('roster-caption')
                    self.target = ui.label().classes('roster-target').props('aria-live=polite')
                    self.target.bind_text_from(self.year, 'value', lambda y: f'{y + 1}학년도' if y else '기준 학년도를 선택하세요')
            ui.label().classes('roster-lead').bind_text_from(self, 'kind', lambda k: (
                '기준 학년도를 선택해 주세요.' if not self.year.value else
                f'{self.year.value + 1}학년도에 재학할 학생을 모두 포함해 주세요.' if k == 'students' else
                f'{self.year.value + 1}학년도에 근무할 교사를 모두 포함해 주세요.'))
            ui.label().bind_text_from(self, 'kind', lambda k: (
                '명단에 없는 기존 학생도 다음 단계에서 확인할 수 있습니다.' if k == 'students'
                else '명단에 없는 기존 교사는 전출로 표시됩니다. 확정 전에 확인해 주세요.'))
        with self.workspace.file_picker:
            with ui.element('div').classes('roster-heading'):
                ui.label().classes('roster-title').bind_text_from(self, 'kind', lambda k: f'{TITLES[k]} 전체 명단')
                self.download = ui.button(on_click=self.download_template).props('outline')
                self.download.bind_text_from(self, 'kind', lambda k: f'{TITLES[k]} 서식 다운로드')
            self.upload = SecureUpload(auto_upload=True, max_files=1, max_file_size=MAX_FILE_BYTES,
                                       on_upload=self.receive).props('accept=.xlsx label="파일 선택 또는 끌어놓기"')
            self.message = ui.label().classes('roster-error').props('role=status')
        with self.workspace.file_actions:
            ui.label('파일을 선택하면 바로 검토를 시작합니다. 최종 확정 전에는 저장되지 않습니다.')
        self.workspace.file_button(self.upload, self.skip)
        with self.workspace.review:
            with ui.element('div').classes('roster-heading year-heading'):
                self.filename = ui.label().classes('roster-title')
                self.summary = ui.label()
                self.error_count = ui.label().classes('year-count').props('aria-live=polite')
            with ui.element('div').classes('year-filters'):
                self.search = search_input('이름 검색', on_change=lambda _: self.refresh())
                self.action = ui.select(['전체'], value='전체', label='처리 종류', on_change=lambda _: self.refresh())
                self.unresolved = ui.checkbox('오류·미해결만', on_change=lambda _: self.refresh()).props('dense')
                self.fix_errors_button = ui.button('오류 수정', on_click=self.edit_first_error)
                self.fix_errors_button.disable()
            self.table = data_table(columns=[], rows=[], row_key='key', pagination=25).classes('year-table')
            self.table.props('rows-per-page-label="페이지당 인원" no-data-label="조건에 맞는 항목이 없습니다."')
            self.table.props[':table-row-class-fn'] = "row => row.error ? 'review-error' : ''"
            self.table.add_slot('body-cell-action', """
                <q-td :props="props"><span class="year-tag" :data-action="props.value">{{ props.value }}</span></q-td>
            """)
            self.table.add_slot('body-cell-error', """
                <q-td :props="props" :class="{'has-error': props.value, 'contact-removed': props.row.removed}">
                    {{ props.value || props.row.contact || '—' }}
                </q-td>
            """)
            self.table.add_slot('body-cell-edit', """
                <q-td :props="props"><q-btn flat color="primary" label="확인·수정"
                    @click="$parent.$emit('edit', props.row.key)" /></q-td>
            """)
            self.table.on('edit', lambda e: self.edit(e.args))
            self.error = ui.label().classes('roster-error').props('role=alert')
            with ui.element('div').classes('roster-actions year-actions'):
                self.reselect = ui.button('학년도·파일 다시 선택', on_click=self.clear).props('outline')
                self.workspace.skip_button(self.skip)
                self.condition = ui.label().props('role=status')
                self.workspace.cancel_button()
                self.save_button = ui.button('최종 확정', on_click=self.save)
                self.save_button.disable()
        ui.timer(0.01, self.load_school_years, once=True)

    async def load_school_years(self):
        try:
            years = await run.io_bound(self.repository.school_years)
        except (DatabaseError, ValueError):
            self.message.text = '학년도 목록을 불러오지 못했습니다.'
            return
        current_year = current_school_year()
        years = sorted({current_year, *(year for year in years if 1900 <= year <= 9998)}, reverse=True)
        self.year.set_options({year: f'{year}학년도' for year in years}, value=self.year.value)

    def apply_busy(self, value):
        self.workspace.apply_busy(value)
        for control in (self.year, self.download, self.upload, self.reselect):
            control.set_enabled(not value)
        self._update_review_buttons(value)

    def _update_review_buttons(self, busy):
        self.save_button.set_enabled(not busy and self.draft is not None and not self._error_count)
        self.fix_errors_button.set_enabled(not busy and bool(self._error_count))

    def clear(self):
        if self.is_busy() or not self.workspace.review.visible:
            return
        self.reset_file()
        self.workspace.show(self.workspace.stage - 1)

    def skip(self, kind):
        if self.is_busy() or self.kind != kind or self.workspace.completion.visible:
            return
        self.reset_file()
        self.workspace.skipped.add(kind)
        if kind == 'students':
            self.workspace.show(4)
        else:
            self.workspace.result.text = '교사 명부 갱신을 건너뛰고 새 학년도 준비를 완료했습니다.'
            self.workspace.show(6)

    def reset_file(self):
        self.draft = None
        self._review_entries = []
        self._error_count = 0
        self.summary.text = ''
        self.error_count.text = ''
        self.condition.text = ''
        self.filename.text = ''
        self.error.text = ''
        self.table.rows = []
        self._update_review_buttons(self.is_busy())
        self.upload.reset()
        self.message.text = ''

    async def download_template(self):
        if self.is_busy():
            return
        self.set_busy(True)
        try:
            content = await run.io_bound(import_template, self.kind)
            ui.download.content(content, f'{TITLES[self.kind]}_일괄등록_서식.xlsx', media_type=XLSX_MIME)
        finally:
            self.set_busy(False)

    async def receive(self, event):
        if self.is_busy() or self.workspace.stage not in (1, 4):
            return
        self.message.text = ''
        self.set_busy(True)
        try:
            if not event.file.name.lower().endswith('.xlsx'):
                raise ValueError('XLSX 파일을 업로드하세요.')
            if self.year.value is None or self.year.value != int(self.year.value):
                raise ValueError('기준 학년도를 정수로 입력하세요.')
            content = await event.file.read()
            draft = await run.io_bound(self.repository.preview, content, self.kind, int(self.year.value))
            entries = draft.validate()
            actions = {e['action'] for e in entries} | set(ENROLLMENT_STATUSES) | {'신규', '진급', '갱신', '전출', '미해결'}
            if self.kind == 'students':
                actions.add('유예')
            self.action.set_options(['전체', *sorted(actions)], value='전체')
            self.search.value = ''
            self.unresolved.value = False
            self.error.text = ''
            self._set_review(draft, entries)
            self.message.text = ''
            self.filename.text = event.file.name
            self.workspace.show(self.workspace.stage + 1)
        except (DatabaseError, ValueError, OSError) as error:
            self.reset_file()
            self.message.text = f'{error} 파일을 확인한 뒤 다시 선택해 주세요.'
        finally:
            self.set_busy(False)

    def describe(self, value):
        if not value:
            return '신규'
        name = f"{value.get('name', '')} / "
        if self.kind == 'teachers':
            return f"{name}{value.get('contact', '')} / {value.get('extension', '')} / {value.get('responsibilities', '')}"
        enrollment = format_enrollment(value.get('grade'), value.get('classroom'), value.get('student_number'))
        return f"{name}{value.get('school_year', '')}년 {enrollment or '학년 없음'} / {value.get('status', '')} / 생년월일 {value.get('birth_date') or '미입력'}"

    def _set_review(self, draft, entries):
        self.draft = draft
        self._review_entries = entries
        counts = Counter(e['action'] for e in entries)
        self._error_count = sum(bool(e['error']) for e in entries)
        students = self.kind == 'students'
        labels = ['파일 행 / 기존 ID', '이름',
                  f'{draft.base_year}학년도 학적' if students else '기존 업무 · 내선',
                  f'{draft.target_year}학년도 학적' if students else '새 업무 · 내선',
                  '처리', '확인 필요' if students or self._error_count else '연락처 대조', '수정']
        keys = ('source', 'name', 'before', 'after', 'action', 'error', 'edit')
        self.table.columns = [dict(name=key, field=key, label=label, align='center' if key == 'edit' else 'left')
                              for key, label in zip(keys, labels)]
        self.search.props['placeholder'] = f'{TITLES[self.kind]} 이름 입력'
        actions = sorted(counts, key=lambda action: action == '미해결')
        self.summary.text = '　·　'.join([f'전체 {len(entries):,}명', *(f'{k} {counts[k]:,}명' for k in actions)])
        self.error_count.text = f'오류·미해결  {self._error_count:,}명'
        for element in (self.error_count, self.condition):
            element.classes(remove='has-error', add='has-error' if self._error_count else '')
        if self._error_count and counts['미해결'] == self._error_count:
            self.condition.text = f'미해결 학생 {self._error_count:,}명의 학적 상태를 정해 주세요.'
        elif self._error_count:
            self.condition.text = f'오류·미해결 {self._error_count:,}명의 정보를 확인해 주세요.'
        else:
            self.condition.text = f'최종 확정하면 {TITLES[self.kind]} {len(entries):,}명의 변경 사항이 저장됩니다.'
        self._update_review_buttons(self.is_busy())
        self.refresh()

    def review_row(self, entry):
        before, after = entry['before'], entry['value']
        key = entry['key']
        origin, number = key.split(':')
        row = dict(key=key, source=f'파일 {number}행' if origin == 'file' else f'ID {number.zfill(3)}',
                   name=after['name'], action=entry['action'], error=entry['error'])
        if self.kind == 'students':
            def enrollment(value):
                if not value:
                    return '—'
                if not value.get('status'):
                    return '상태 미지정'
                return format_enrollment(value.get('grade'), value.get('classroom'),
                                         value.get('student_number'), value['status']).replace(' · ', ' ')

            row.update(before=enrollment(before), after=enrollment(after))
            if before and before.get('school_year') != self.draft.base_year:
                row['before'] = f"{before.get('school_year')}학년도 {row['before']}"
            if entry['action'] == '미해결' and origin == 'old':
                row['error'] = '새 명단에 학생이 없습니다.'
        else:
            def job(value):
                return '  ·  '.join(filter(None, (value.get('responsibilities'), value.get('extension')))) or '—'

            old, new = before.get('contact'), after.get('contact')
            if not new:
                contact = '연락처 삭제 예정' if old else '미입력'
            elif old == new:
                digits = ''.join(c for c in new if c.isdigit())
                contact = '일치' + (f'  ·  {digits[:3]}-••••-{digits[-4:]}' if len(digits) == 11 else '')
            else:
                contact = '연락처 변경' if old else '새 연락처 등록'
            row.update(before=job(before), after=job(after), contact=contact, removed=bool(old and not new))
        return row

    def refresh(self):
        if self.draft is None:
            return
        query = (self.search.value or '').strip()
        self.table.rows = [self.review_row(e) for e in self._review_entries
                           if (not query or query in e['value']['name'] or query in e['before'].get('name', ''))
                           and (self.action.value == '전체' or self.action.value == e['action'])
                           and (not self.unresolved.value or e['error'])]
        self.table.props['hide-bottom'] = 0 < len(self.table.rows) <= self.table.pagination['rowsPerPage']

    def edit_first_error(self):
        if self.is_busy() or self.draft is None:
            return
        first = next((entry for entry in self._review_entries if entry['error']), None)
        if first is not None:
            self.edit(first['key'])

    def edit(self, key):
        if self.is_busy() or self.draft is None:
            return
        entry = next(e for e in self._review_entries if e['key'] == key)
        row = next((r for r in self.draft.rows if r.key == key), None)
        if self.kind == 'students' and row and not row.confirmed:
            linked = {r.person_id for r in self.draft.rows}
            base_candidate = next((pid for pid in row.candidates if pid not in linked
                                   and (pid, self.draft.base_year) in self.draft.enrollments), None)
            if base_candidate is not None:
                self.edit(f'old:{base_candidate}')
                return
        reverse = self.kind == 'students' and row is None and (entry['person_id'], self.draft.base_year) in self.draft.enrollments
        side_by_side = reverse or self.kind == 'teachers'
        teacher_before_fields = {}
        selected = replacement = target = None
        next_key = None
        width = 'max-w-6xl' if side_by_side else 'max-w-2xl'
        continuing = self.review_editor is not None and not self.review_editor.is_deleted
        self.table.selected = [{'key': key}]
        if continuing:
            editor = self.review_editor
            self.review_card.clear()
            self.review_card.classes(remove='max-w-6xl max-w-2xl', add=width)
        else:
            with self.workspace.review:
                self.review_editor = editor = ui.dialog().props('persistent')
            with editor:
                self.review_card = ui.card().classes(f'roster-editor w-full {width} p-6 max-h-[85vh] overflow-auto')

            def on_hide():
                if self.review_editor is editor:
                    self.table.selected = []
                    self.review_editor = None
                    self.review_card = None
                editor.delete()

            editor.on('hide', on_hide)

        def advance():
            if next_key is not None:
                self.edit(next_key)
            else:
                editor.close()

        with self.review_card, ui.column().classes('w-full gap-4 shrink-0' + (' year-review-slide-up' if continuing else '')):
            ui.label('동일인 확인 및 정보 수정').classes('text-xl font-bold')
            if side_by_side:
                with ui.element('div').classes('w-full overflow-x-auto'):
                    with ui.element('div').classes('w-full min-w-[940px] grid grid-cols-[minmax(0,1fr)_30px_minmax(0,1fr)] items-start gap-4'):
                        connection_area = ui.column().classes('col-start-3 w-full gap-3')
                        with ui.column().classes('col-start-1 row-start-2 min-w-0 rounded-lg border bg-slate-50 p-4 gap-3').props('data-testid=promotion-before') as before_panel:
                            with ui.row().classes('w-full min-h-[56px] items-center'):
                                ui.label(f'기준 학년도 · {self.draft.base_year}학년도' if reverse else '기존 교사 명부').classes('text-lg font-bold')
                            ui.label('기존 학생 정보' if reverse else '기존 교사 정보 · 읽기 전용').classes('text-sm text-slate-500')
                        ui.label('→').classes('col-start-2 row-start-2 text-3xl text-slate-400 self-center').props('aria-label="변경 방향"')
                        with ui.column().classes('col-start-3 row-start-2 min-w-0 rounded-lg border p-4 gap-3').props('data-testid=promotion-after') as after_panel:
                            with ui.element('div').classes('w-full min-h-[56px] grid grid-cols-3 gap-4 items-center'):
                                ui.label(f'진급 학년도 · {self.draft.target_year}학년도' if reverse else f'갱신 학년도 · {self.draft.target_year}학년도').classes('col-span-2 text-lg font-bold')
                                status_slot = ui.column().classes('w-full min-w-0')
                            ui.label('연결할 학생을 선택하고 정보를 확인하세요.' if reverse else '업로드한 교사 정보를 확인하고 수정하세요.').classes('text-sm text-slate-500')
            with ui.column().classes('w-full gap-3') as before_info:
                if reverse:
                    before = {**entry['before'], **self.draft.enrollments[(entry['person_id'], self.draft.base_year)]}
                    for group in [
                        [('name', '이름'), ('nickname', '별명'), ('gender', '성별')],
                        [('school_year', '학년도'), ('grade', '학년'), ('classroom', '반'), ('student_number', '번호')],
                        [('birth_date', '생년월일'), ('student_contact', '학생 연락처')],
                    ]:
                        with ui.row().classes('w-full flex-nowrap items-start'):
                            for field, label in group:
                                ui.input(label, value=str(before.get(field) or '')).props('outlined readonly').classes('flex-1 min-w-0')
                    ui.textarea('학생 메모', value=before.get('notes') or '').props('outlined readonly rows=1 input-style="resize: none"').classes('w-full')
                    ui.input('보호자 연락처', value=before.get('guardian_contact') or '').props('outlined readonly').classes('w-full')
                elif self.kind == 'teachers':
                    before = self.draft.previous(row.replacement_id) if row and row.replacement_id else entry['before']
                    for group in [COLUMNS['teachers'][:2], COLUMNS['teachers'][2:]]:
                        with ui.row().classes('w-full flex-nowrap items-start'):
                            for field, label, _ in group:
                                teacher_before_fields[field] = ui.input(label, value=str(before.get(field) or '')).props('outlined readonly').classes('flex-1 min-w-0')
                else:
                    ui.label('변경 전: ' + self.describe(entry['before'])).classes('text-sm whitespace-pre-wrap')
                    if entry['before']:
                        with ui.expansion('변경 전 상세 정보', value=reverse).classes('w-full'):
                            for field, label, _ in COLUMNS[self.kind]:
                                ui.label(f"{label}: {entry['before'].get(field) or '미입력'}").classes('whitespace-pre-wrap break-all')
            if side_by_side:
                before_info.move(before_panel)
            error_label = ui.label().classes('text-red-700 whitespace-pre-wrap')
            with ui.column().classes('w-full gap-3') as after_info:
                with ui.column().classes('w-full gap-3') as connection_controls:
                    if reverse:
                        candidates = sorted((r for r in self.draft.rows if r.person_id is None),
                                            key=lambda r: (entry['person_id'] not in r.candidates,
                                                           r.source['name'] != entry['before']['name']))
                        options = {'': '명부 연결 없음 (누락 상태 지정)'}
                        options.update({r.key: f'{r.key} · ' + self.describe(r.source) for r in candidates})
                        with ui.row().classes('w-full flex-nowrap items-center') as connection_row:
                            target = search_select(options, value='', label='진급 학년도 명부 검색·연결', with_input=True).props('filled').classes('flex-1 min-w-0')
                        ui.label('왼쪽 기준 학년도 학생과 동일한 학생을 진급 명부에서 선택한 뒤 편집 반영을 누르세요.').classes('text-sm')
                    elif row:
                        candidates = list(row.candidates) + [pid for pid in self.draft.people if pid not in row.candidates]
                        options = {0: '신규 학생' if self.kind == 'students' else '새 교사 (연결 없음)'}
                        options.update({pid: f'ID {pid} · ' + self.describe(self.draft.previous(pid)) for pid in candidates})
                        selected = search_select(options, value=row.person_id or 0, label='기존 교사 연결' if self.kind == 'teachers' else '기존 학생 연결', with_input=True).classes('w-full')
                        replacement = None
                        if self.kind == 'teachers':
                            replacement = search_select(options, value=row.replacement_id or 0, label='교체할 교사 (다른 사람인 경우)', with_input=True).classes('w-full')

                    if row is None and self.kind == 'students':
                        def retain():
                            nonlocal next_key
                            self.draft.retain(entry['person_id'])
                            entries = self.draft.validate()
                            self._set_review(self.draft, entries)
                            index = next((i for i, item in enumerate(entries) if item['key'] == key), -1)
                            next_key = next((item['key'] for item in entries[index + 1:] + entries[:index + 1]
                                             if item['error']), None)
                            linked = any(r.person_id == entry['person_id'] for r in self.draft.rows)
                            ui.notify('재학 상태를 유지하고 동일 학년 학생을 연결했습니다.' if linked else
                                      '재학 상태를 유지합니다. 동명이인을 확인하여 명부를 연결하거나 학년·반을 입력하세요.')
                            advance()
                        retain_button = ui.button('유예 처리', on_click=retain).props('outline').classes('shrink-0')
                        if reverse:
                            retain_button.move(connection_row)
                if side_by_side:
                    connection_controls.move(connection_area)
                fields = {}
                if self.kind == 'students':
                    value = entry['value']
                    with ui.column().classes('w-full gap-3'):
                        with ui.row().classes('w-full flex-nowrap items-start'):
                            fields['name'] = ui.input('* 이름', value=value.get('name') or '').props('outlined').classes('flex-1 min-w-0')
                            fields['nickname'] = ui.input('별명', value=value.get('nickname') or '').props('outlined').classes('flex-1 min-w-0')
                            fields['gender'] = ui.select(['남', '여', '기타'], label='성별',
                                                        value=value.get('gender')).props('outlined clearable').classes('flex-1 min-w-0')
                        with ui.row().classes('w-full flex-nowrap items-start'):
                            ui.number('학년도', value=self.draft.target_year, precision=0).props('outlined readonly').classes('flex-1 min-w-0')
                            grade_options = list(range(1, self.draft.max_grade + 1))
                            fields['grade'] = ui.select(grade_options, label='학년',
                                                       value=value.get('grade') if value.get('grade') in grade_options else None).props('outlined').classes('flex-1 min-w-0')
                            fields['classroom'] = ui.input('반', value=value.get('classroom') or '').props('outlined').classes('flex-1 min-w-0')
                            fields['student_number'] = ui.input('번호', value=value.get('student_number') or '').props('outlined').classes('flex-1 min-w-0')
                        with ui.row().classes('w-full flex-nowrap items-start'):
                            fields['birth_date'] = DateInput('생년월일', value=str(value.get('birth_date') or '')).props('outlined').classes('flex-1 min-w-0')
                            fields['student_contact'] = ui.input('학생 연락처', value=value.get('student_contact') or '').props('outlined mask="###-####-####" inputmode="numeric"').classes('flex-1 min-w-0')
                        fields['notes'] = ui.textarea('학생 메모', value=value.get('notes') or '').props('outlined').classes('w-full')
                        if reverse:
                            fields['notes'].props('rows=1 input-style="resize: none"')
                        fields['guardian_contact'] = ui.input('보호자 연락처', value=value.get('guardian_contact') or '').props('outlined mask="###-####-####" inputmode="numeric"').classes('w-full')
                    fields['status'] = ui.select(ENROLLMENT_STATUSES, value=value.get('status') or None, label='* 학적 상태').props('outlined')
                    update_grade_state = bind_grade_state(fields['status'], fields['grade'], fields['classroom'])
                else:
                    for group in [COLUMNS['teachers'][:2], COLUMNS['teachers'][2:]]:
                        with ui.row().classes('w-full flex-nowrap items-start'):
                            for field, label, required in group:
                                fields[field] = ui.input(f'* {label}' if required else label, value=str(entry['value'].get(field) or '')).props('outlined').classes('flex-1 min-w-0')

            if side_by_side:
                after_info.move(after_panel)

            def staged_link():
                draft = deepcopy(self.draft)
                edit_key = key
                if target is not None and target.value:
                    edit_key = target.value
                    draft.link(edit_key, entry['person_id'])
                elif row:
                    person_id = selected.value or None
                    replacement_id = replacement.value or None if replacement is not None else None
                    if not row.confirmed or (person_id, replacement_id) != (row.person_id, row.replacement_id):
                        draft.link(key, person_id, replacement_id)
                return draft, edit_key

            def preview_link():
                try:
                    draft, edit_key = staged_link()
                    preview = next(e['value'] for e in draft.entries() if e['key'] == edit_key)
                    for field, control in fields.items():
                        value = preview.get(field)
                        if field == 'birth_date':
                            value = str(value or '')
                        elif field not in ('grade', 'gender', 'status'):
                            value = value or ''
                        control.value = value
                    if self.kind == 'students':
                        update_grade_state()
                    elif teacher_before_fields:
                        person_id = (selected.value or replacement.value) if selected is not None else entry['person_id']
                        before = draft.previous(person_id) if person_id else {}
                        for field, control in teacher_before_fields.items():
                            control.value = str(before.get(field) or '')
                    error_label.text = ''
                except ValueError as error:
                    error_label.text = str(error)

            for control in (target, selected, replacement):
                if control is not None:
                    control.on_value_change(preview_link)

            def apply():
                nonlocal next_key
                try:
                    draft, edit_key = staged_link()
                except ValueError as error:
                    error_label.text = str(error)
                    return
                changes = {k: control.value for k, control in fields.items()}
                if self.kind == 'students':
                    changes['student_number'] = changes['student_number'] or None
                    changes['birth_date'] = changes['birth_date'] or None
                    if changes.get('status') != '재학':
                        changes.update(classroom='', student_number=None)
                edited_row = next((r for r in draft.rows if r.key == edit_key), None)
                if edited_row:
                    edited_row.edits.update(changes)
                else:
                    draft.missing_edits.setdefault(entry['person_id'], {}).update(changes)
                entries = draft.validate()
                current = next((e for e in entries if e['key'] == edit_key), None)
                if current and current['error']:
                    error_label.text = current['error']
                    return
                self._set_review(draft, entries)
                index = next((i for i, e in enumerate(entries) if e['key'] == edit_key), -1)
                next_key = next((e['key'] for e in entries[index + 1:] + entries[:index + 1] if e['error']), None)
                advance()
            with ui.row().classes('w-full flex-nowrap items-center justify-end') as actions:
                if self.kind == 'students':
                    if reverse:
                        fields['status'].classes('w-full min-w-0').move(status_slot)
                    else:
                        fields['status'].classes('w-32 mr-auto').move(actions)
                ui.button('취소', on_click=editor.close).props('outline')
                ui.button('편집 반영', on_click=apply)
        if not continuing:
            editor.open()

    async def save(self):
        if self.is_busy() or self.draft is None:
            return
        self.set_busy(True)
        succeeded = False
        try:
            count = await run.io_bound(self.repository.save, self.draft)
            target_year = self.draft.target_year
            self.reset_file()
            subject = '학적을' if self.kind == 'students' else '명부를'
            self.workspace.finish(f'{target_year}학년도 {TITLES[self.kind]} {count:,}명의 {subject} 확정했습니다.')
            succeeded = True
        except (DatabaseError, ValueError) as error:
            self.error.text = str(error)
        finally:
            self.set_busy(False)
        if succeeded:
            await self.on_imported(self.kind)
