"""선택한 사례의 저장본을 미리 본 뒤 같은 PDF만 인쇄하거나 내려받는다."""

from threading import Event

from nicegui import run, ui

from maeumnarae.core.case_models import HTML_FIELDS
from maeumnarae.core.relationship_maps import TITLES
from maeumnarae.repositories.reports.case_print_repo import CasePrintRepository
from maeumnarae.services.reports.case_pdf import build_case_pdf
from maeumnarae.services.reports.case_print_models import CasePrintRequest, FORMATS, SECTIONS, TARGETS
from maeumnarae.views.journals.attachment_preview import DocumentPreview
from maeumnarae.views.reports.journal_print_view import check_database, live


class _Dialog(ui.dialog):
    def _handle_delete(self):
        self.discard()
        super()._handle_delete()


class CasePrintDialog:
    def __init__(self, database, case, active):
        self.database, self.active = database, active
        self.repo = CasePrintRepository(database, case)
        self.dialog = _Dialog()
        self.dialog.discard = self.discard
        self.epoch = getattr(self.dialog.client, '_journal_print_epoch', 0)
        self.viewer = self.job = None
        self.busy = False
        with self.dialog, ui.card().style('width: 780px; max-width: 96vw; max-height: 92vh').classes(
                'p-0 gap-0 flex-nowrap'):
            with ui.row().classes('w-full items-center px-5 pt-4'):
                ui.label('사례 PDF 출력').classes('text-xl font-bold')
                ui.label(case.title).classes('grow min-w-0 truncate text-sm')
            with ui.column().classes('w-full p-5 gap-3 overflow-auto'):
                self.target = ui.select(TARGETS, value='combined', label='출력 대상').props(
                    'outlined dense').classes('w-full')
                with ui.column().classes('w-full gap-1') as self.selection:
                    ui.label('출력 항목').classes('font-bold')
                    with ui.element('div').classes('grid grid-cols-2 md:grid-cols-3 w-full gap-2'):
                        self.sections = {key: ui.checkbox(label, value=True).props('dense')
                                         for key, label in SECTIONS.items()}
                with ui.row().classes('w-full gap-2'):
                    self.formats = {k: ui.select(FORMATS, label=SECTIONS[k], value='legacy_html')
                                    .props('dense outlined').classes('grow min-w-44') for k in HTML_FIELDS}
                ui.label('정식 저장본과 완료 회기, 이 사례에 연결된 검사만 사용합니다. '
                         '다른 문서에 복사한 내용은 항목을 해제해도 남습니다. '
                         '비공개 메모·임시본·과거 버전·첨부파일은 제외합니다.').classes('text-sm')
                ui.separator()
                ui.label('표시 설정').classes('font-bold')
                defaults = CasePrintRequest()
                with ui.element('div').classes('grid grid-cols-2 md:grid-cols-3 w-full gap-2'):
                    self.options = {key: ui.checkbox(label, value=getattr(defaults, key)).props('dense')
                                    for key, label in dict(skip_empty='미작성 항목 제외', mask_personal='개인정보 가림',
                                        mask_name='학생 이름 가림', school='학교명 표시', counselor='상담자 표시',
                                        approval='결재란 표시', page_numbers='페이지 번호', print_date='출력일 표시',
                                        page_breaks='문서별 새 페이지', include_diagram='사례개념화 도식 포함',
                                        include_genogram='가계도 포함', include_ecomap='생태도 포함').items()}
                self.diagram_note = ui.label(
                    '기본 제공 서식의 5P·인지행동치료·통합적 사례개념화에서 작성한 항목만 도식으로 표시합니다.'
                ).classes('text-sm')
                self.map_note = ui.label('도식의 메모는 출력하지 않습니다. 개인정보 가림을 켜면 구성원·자원 이름과 '
                                         '자유 입력 문구, 접수 면접의 가족 구성원 표를 숨깁니다.').classes('text-sm')
                self.warning = ui.label(
                    '개인정보 가림은 학생 이름·학적·사례명·학교명·상담자를 숨깁니다. 이름 가림은 학생 이름과 '
                    '저장된 학생 정보 칸을 숨깁니다. 본문·표·사용자 서식에 식별정보가 남을 수 있으니 '
                    '미리보기에서 모든 페이지를 검토해 주세요.').classes('text-sm font-semibold')
                ui.label('인쇄하거나 다운로드하면 암호화된 DB 밖에 사본이 남을 수 있습니다.').classes('text-sm')
            ui.separator()
            with ui.row().classes('w-full items-center p-4 gap-2'):
                self.message = ui.label().classes('grow basis-40 text-sm')
                ui.button('닫기', on_click=self.dialog.close).props('flat')
                self.preview = ui.button('미리보기', icon='preview', on_click=self.create)
            for control in (self.target, *self.sections.values(), *self.formats.values(), *self.options.values()):
                control.on_value_change(self.update)
            self.dialog.on('hide', self.discard)
            ui.timer(.3, self.watch)
        self.update()

    async def load(self):
        try:
            kinds = await run.io_bound(self.repo.structured_kinds)
        except Exception:
            if self.active():
                self.message.text = '사례를 다시 선택해 주세요.'
                self.preview.disable()
            return
        if self.active():
            for key in kinds:
                self.formats[key].value = 'structured'

    def request(self):
        sections = (self.target.value,)
        if self.target.value == 'combined':
            sections = tuple(k for k, v in self.sections.items() if v.value)
            sections += tuple(k for k in TITLES if self.options['include_' + k].value)
        return CasePrintRequest(target=self.target.value,
            sections=sections,
            legacy=tuple(k for k, v in self.formats.items() if v.value == 'legacy_html'),
            **{k: v.value for k, v in self.options.items()})

    def update(self):
        self.discard()
        options = self.request()
        combined = options.target == 'combined'
        self.selection.set_visibility(combined)
        for key, select in self.formats.items():
            select.set_visibility(key in options.sections)
        for name in ('school', 'counselor', 'mask_name'):
            self.options[name].set_enabled(not options.mask_personal)
        self.options['page_breaks'].set_enabled(combined)
        diagram = self.options['include_diagram']
        available = 'formulation' in options.sections and 'formulation' not in options.legacy
        diagram.set_visibility(available)
        if not available:
            diagram.value = False
        self.diagram_note.set_visibility(available and diagram.value)
        for key in TITLES:
            control = self.options['include_' + key]
            control.set_visibility(options.target in ('combined', 'formulation'))
            if not control.visible:
                control.value = False
        self.map_note.set_visibility(options.target in TITLES or options.include_genogram or options.include_ecomap)
        self.warning.set_visibility(options.hide_name)
        self.preview.set_enabled(bool(options.sections) and not self.busy)
        self.message.text = '본문의 식별정보를 직접 검토하세요.' if options.hide_name else ''
        if not options.sections:
            self.message.text = '출력 항목을 선택하세요.'

    def discard(self):
        if self.job is not None:
            self.job.set()
            self.job = None
        if self.viewer is not None:
            self.viewer.close()
            self.viewer = None

    def valid(self):
        return self.active() and live(self.dialog, self.epoch) and self.dialog.value

    def current(self, job):
        return (self.valid() and job is self.job and not job.is_set()
                and self.revision == self.database.shared_write_revision and self.options_at_start == self.request())

    def watch(self):
        if not self.active() or not live(self.dialog, self.epoch):
            self.discard()
            if not self.dialog.is_deleted:
                self.dialog.close()
        elif self.job is not None and not self.current(self.job):
            self.discard()
            self.message.text = '자료가 변경되었습니다. 미리보기를 다시 확인하세요.'

    async def create(self):
        if self.busy or not self.valid() or not self.request().sections:
            return
        self.discard()
        self.busy = True
        self.preview.disable()
        self.message.text = 'PDF를 만드는 중입니다. 닫으면 취소됩니다.'
        self.job = job = Event()
        self.revision = self.database.shared_write_revision
        self.options_at_start = options = self.request()
        try:
            snapshot = await run.io_bound(self.repo.snapshot, options, cancelled=job)
            if not self.current(job):
                return
            if not snapshot.documents:
                self.message.text = '선택한 항목에 출력할 내용이 없습니다. 문서 형식을 확인하세요.'
                return
            for key in options.selected():
                if key in TITLES and not any(d.key == key and d.relationship_map for d in snapshot.documents):
                    self.message.text = TITLES[key] + '에 출력할 저장 내용이 없습니다. 도식 선택을 확인하세요.'
                    return
            if options.include_diagram and not any(doc.diagram for doc in snapshot.documents):
                self.message.text = '도식에 표시할 저장 내용이 없습니다. 서식을 확인하거나 도식 포함을 해제하세요.'
                return
            content = await run.io_bound(build_case_pdf, snapshot, cancelled=job)
            if not self.current(job):
                return
            await run.io_bound(check_database, self.database)
            if not self.current(job):
                return
            with self.dialog.client.content:
                self.viewer = DocumentPreview(f'마음나래_{TARGETS[options.target]}.pdf',
                                              lambda: self.current(job), on_export=self.export)
            self.message.text = '내용을 검토한 뒤 미리보기에서 인쇄하거나 다운로드하세요.'
            await self.viewer.load(content)
        except Exception:
            if self.current(job):
                self.discard()
                self.message.text = 'PDF를 만들지 못했습니다. 저장된 문서와 서식을 확인하세요.'
        finally:
            self.busy = False
            if self.valid():
                self.watch()
                self.preview.set_enabled(bool(self.request().sections))

    async def export(self, action, source):
        if source is None or source is not self.viewer or not source.alive() or not source.content:
            return
        try:
            await run.io_bound(check_database, self.database)
        except Exception:
            if source is self.viewer:
                self.discard()
                self.message.text = 'DB 연결을 확인한 뒤 다시 시도하세요.'
            return
        if source is not self.viewer or not source.alive():
            return
        if action == 'print':
            source.print_frame.print_pdf(source.content)
        elif action == 'download':
            ui.download.content(source.content, source.filename, media_type='application/pdf')
