"""XLSX 명부 서식 다운로드, 업로드 미리보기와 일괄 등록 컨트롤."""

from maeumnarae.core.secure_upload import SecureUpload

from nicegui import binding, events, run, ui

from maeumnarae.views.shared.data_table import data_table

from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.students.roster_import_repo import RosterImportRepository
from maeumnarae.services.students.roster_import import COLUMNS, MAX_FILE_BYTES, TITLES, XLSX_MIME, import_template
from maeumnarae.views.students.roster_workspace import RosterWorkspace


class RosterImportView:
    def __init__(self, database, is_busy, set_busy, on_imported):
        self.repository = RosterImportRepository(database)
        self.is_busy = is_busy
        self.set_busy = set_busy
        self.on_imported = on_imported
        self.batch = None

    @property
    def kind(self):
        return 'students' if self.workspace.stage <= 3 else 'teachers'

    def build(self, *, on_finished=None, on_cancel=None):
        self.workspace = RosterWorkspace(
            '학생·교사 일괄 등록', reset_file=self.reset_file, on_finished=on_finished, on_cancel=on_cancel,
            card_description='XLSX 파일로 새 명부를 추가합니다. 기존 정보는 변경하지 않으며 오류가 있으면 전체 등록을 중단합니다.')
        with self.workspace.instructions:
            ui.label().classes('roster-title').bind_text_from(self, 'kind', lambda k: f'{TITLES[k]} 일괄 등록')
            ui.label('서식에 새로 등록할 명단을 작성해 주세요.').classes('roster-lead')
            ui.label('기존 정보는 변경되지 않습니다. 오류가 있으면 명단 전체가 등록되지 않습니다.')
        with self.workspace.file_picker:
            with ui.element('div').classes('roster-heading'):
                ui.label().classes('roster-title').bind_text_from(self, 'kind', lambda k: f'{TITLES[k]} 명단')
                self.download = ui.button(on_click=self.download_template).props('outline')
            self.upload = SecureUpload(auto_upload=True, max_files=1, max_file_size=MAX_FILE_BYTES,
                                       on_upload=self.receive).props('accept=.xlsx')
        with self.workspace.file_actions:
            ui.label('파일을 선택하면 바로 검토를 시작합니다. 등록 전에는 저장되지 않습니다.')
        self.workspace.file_button(self.upload, self.skip)
        with self.workspace.review, ui.element('div').classes('bulk-review'):
            with ui.element('div').classes('bulk-list'):
                self.filename = ui.label().classes('roster-title')
                self.preview = ui.element('div').classes('bulk-preview')
            with ui.element('div').classes('bulk-result'):
                with ui.element('div').classes('roster-heading'):
                    ui.label('검토 결과').classes('roster-title')
                    self.total = ui.label()
                with ui.element('div').classes('roster-heading bulk-counts'):
                    self.valid = ui.label()
                    self.invalid = ui.label()
                self.notice = ui.element('div').props('role=status').classes('bulk-notice')
                self.workspace.skip_button(self.skip)
                with ui.element('div').classes('bulk-buttons'):
                    self.reset = ui.button('파일 다시 선택', on_click=self.clear).props('flat')
                    self.workspace.cancel_button()
                    self.register = ui.button(on_click=self.save)
                self.register.disable()
        self.download.bind_text_from(self, 'kind', lambda kind: f'{TITLES[kind]} 서식 다운로드')
        self.upload.bind_label_from(self, 'kind', lambda kind: f'* {TITLES[kind]} 명단 선택')
        binding.bind_from(self.upload, ('props', 'format-hint'), self, 'kind',
                          lambda kind: f'{TITLES[kind]} 명단은 XLSX 파일로 선택하세요.')
        self.register.bind_text_from(self, 'kind', lambda kind: f'{TITLES[kind]} 등록')

    def show_notice(self, title, message, *, error=False):
        self.notice.clear()
        self.notice.classes(remove='has-error', add='has-error' if error else '')
        with self.notice:
            ui.label(title).classes('roster-lead')
            ui.label(message)

    def show_preview(self):
        batch = self.batch
        errors = {}
        for error in batch.errors:
            prefix, _, message = error.partition('행: ')
            errors[int(prefix)] = message
        # 파일 순서를 유지한다. DB와 중복된 행은 검증을 통과한 rows에도 들어 있다.
        students = self.kind == 'students'
        fields = ('name', 'nickname', 'gender', 'grade', 'classroom') if students else tuple(
            key for key, _, _ in COLUMNS['teachers'])
        labels = {key: label for key, label, _ in COLUMNS[self.kind]}
        labels['gender'] = '성별'
        # 기존 미리보기의 학년도와 번호는 이름에 마우스를 올릴 때 확인한다.
        detail_fields = ('school_year', 'student_number') if students else ()
        values = {row.number: {key: getattr(row.value, key) for key in fields + detail_fields} for row in batch.rows}
        values.update(batch.invalid_rows)
        rows = []
        for number, value in sorted(values.items()):
            cells = []
            for key in fields:
                text = str(value.get(key) or '—')
                unit = {'grade': '학년', 'classroom': '반'}.get(key)
                if unit and text != '—' and not text.endswith(unit):
                    text += unit
                cells.append(text)
            detail = f'파일 {number}행'
            if students and value.get('school_year'):
                detail += f" · {value['school_year']}학년도 · 번호 {value.get('student_number') or '미입력'}"
            rows.append(dict(number=number, cells=cells, detail=detail, error=errors.get(number, '')))
        self.total.text = f'전체 {len(rows):,}명'
        self.valid.text = f'정상 {len(rows) - len(errors):,}명'
        self.invalid.text = f'오류 {len(errors):,}건'
        self.invalid.classes(remove='has-error', add='has-error' if errors else '')
        if errors:
            self.show_notice('파일을 수정해 주세요',
                             f'오류가 있으면 명부 전체가 등록되지 않습니다.\n엑셀 파일 {min(errors)}행부터 오류를 수정하고 저장한 뒤 파일을 다시 선택하세요.',
                             error=True)
        else:
            self.show_notice('등록할 수 있습니다', f'등록 대상 {len(rows):,}명    ·    오류 0건\n명단을 확인한 뒤 {TITLES[self.kind]} 등록을 눌러 주세요.')
        with self.preview:
            table = data_table(columns=[dict(name=k, field=k, label=labels[k], align='left') for k in fields],
                               rows=rows, row_key='number', pagination=20 if len(rows) > 20 else None)
            table.props('rows-per-page-label="페이지당 인원"')
            table.classes('bulk-students' if students else 'bulk-teachers')
            table.add_slot('body', """
                <q-tr :props="props" :class="{'review-error': props.row.error}">
                  <q-td :colspan="props.cols.length" :title="props.row.detail" :aria-description="props.row.detail">
                    <div class="bulk-cells">
                      <span v-for="(cell, i) in props.row.cells" :key="i"
                            :class="{'bad-value': props.row.error.includes(props.cols[i].label)}">{{ cell }}</span>
                    </div>
                    <div v-if="props.row.error" class="bulk-error">
                      파일 {{ props.row.number }}행　·　{{ props.row.error }}
                    </div>
                  </q-td>
                </q-tr>
            """)

    def apply_busy(self, value):
        self.workspace.apply_busy(value)
        for control in (self.download, self.upload, self.reset):
            control.set_enabled(not value)
        self.register.set_enabled(not value and self.batch is not None and not self.batch.errors)

    def reset_file(self):
        self.batch = None
        self.preview.clear()
        self.notice.clear()
        self.filename.text = self.total.text = self.valid.text = self.invalid.text = ''
        self.register.disable()
        self.upload.reset()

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
            self.workspace.result.text = '교사 등록을 건너뛰고 일괄 등록을 완료했습니다.'
            self.workspace.show(6)

    async def download_template(self):
        if self.is_busy():
            return
        self.set_busy(True)
        self.download.props('loading')
        try:
            content = await run.io_bound(import_template, self.kind)
            ui.download.content(content, f'{TITLES[self.kind]}_일괄등록_서식.xlsx', media_type=XLSX_MIME)
        except (OSError, ValueError):
            ui.notify('서식 파일을 만들지 못했습니다. 다시 시도해 주세요.', type='negative')
        finally:
            self.download.props(remove='loading')
            self.set_busy(False)

    async def receive(self, event: events.UploadEventArguments):
        if self.is_busy() or self.workspace.stage not in (1, 4):
            return
        self.batch = None
        self.preview.clear()
        self.filename.text = event.file.name
        self.workspace.show(self.workspace.stage + 1)
        self.total.text = self.valid.text = self.invalid.text = ''
        self.show_notice('파일을 검사하는 중입니다…', '')
        self.set_busy(True)
        try:
            if not event.file.name.lower().endswith('.xlsx'):
                raise ValueError('XLSX 서식 파일을 선택해 주세요.')
            content = await event.file.read()
            self.batch = await run.io_bound(self.repository.preview, content, self.kind)
            self.show_preview()
        except (DatabaseError, ValueError, OSError) as error:
            self.batch = None
            self.show_notice('파일을 읽을 수 없습니다', str(error), error=True)
        finally:
            self.set_busy(False)

    async def save(self):
        if self.is_busy() or self.batch is None or self.batch.errors:
            return
        kind = self.batch.kind
        self.set_busy(True)
        self.register.props('loading')
        succeeded = False
        try:
            count = await run.io_bound(self.repository.save, self.batch)
            self.reset_file()
            self.workspace.finish(f'{TITLES[kind]} {count:,}명을 등록했습니다.')
            succeeded = True
        except (DatabaseError, ValueError) as error:
            self.show_notice('등록하지 못했습니다', str(error), error=True)
            # 저장 시 중복이 추가되었거나 DB가 잠겼다면 파일을 다시 검사해야 한다.
            self.batch = None
        finally:
            self.register.props(remove='loading')
            self.set_busy(False)
        if succeeded:
            await self.on_imported(kind)
