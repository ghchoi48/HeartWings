"""학생 선택과 독립적인 개인 서식 목록, 편집 및 가져오기 검토."""

from functools import partial

from nicegui import run, ui

from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.report_forms import FormData, ReportSection
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.repositories.journals.case_report_repo import CaseTemplateRepository
from maeumnarae.services.case_management.formulation_diagram import diagram_for
from maeumnarae.services.case_management.intake import detail_ids
from maeumnarae.services.case_management.report_roles import CATALOG, roles_for
from maeumnarae.services.case_management.templates import (
    BUILTINS, KINDS, MAX_BYTES, TYPES, BlankTemplate, TemplateDraft, TemplateError, available_name, export_json, import_json,
)
from maeumnarae.views.journals.case_management.formulation_diagram import show_diagram
from maeumnarae.views.journals.case_management.report_fields import ReportFields
from maeumnarae.views.journals.case_management.template_editor import CSS, TemplateEditor
from maeumnarae.views.shared.confirm_dialog import confirm_discard


def summary(form):
    fields = {f.id: f for f in form.fields()}
    roles = {fid: role for role, fid in roles_for(form).items()}

    def condition(rule):
        source = fields[rule.field_id]
        answer = ({True: '예', False: '아니요'} if source.type == 'checkbox' else source.options)[rule.equals]
        return f'‘{source.label}’에서 ‘{answer}’ 선택 시 표시'

    ui.label(f'{KINDS[form.kind]} · 섹션 {len(form.sections)}개 · 항목 {len(fields)}개').classes('text-sm')
    for section, items in form.ordered():
        ui.separator()
        ui.label(section.title).classes('font-semibold')
        if section.description:
            ui.label(section.description).classes('text-sm')
        if section.detailed:
            ui.label('상세 접수에서만 표시').classes('text-sm')
        if section.show_when:
            ui.label(condition(section.show_when)).classes('text-sm')
        for field in items:
            notes = [TYPES[field.type]]
            if field.type == 'single':
                notes.append('드롭다운' if field.dropdown else '라디오 버튼')
            if field.required:
                notes.append('필수')
            if not field.printable:
                notes.append('출력 제외')
            if field.searchable:
                notes.append('검색 포함')
            if rule := field.show_when:
                notes.append(condition(rule))
            if field.id in roles:
                notes.append('역할 · ' + CATALOG[form.kind][roles[field.id]].label)
            if field.type == 'single' and (initial := field.initial_choice or field.default):
                notes.append('기본 선택 · ' + field.options[initial])
            if field.minimum is not None or field.maximum is not None:
                notes.append(f'{field.minimum if field.minimum is not None else "제한 없음"} ~ '
                             f'{field.maximum if field.maximum is not None else "제한 없음"}')
            if field.type == 'scale':
                notes.append(f'간격 {field.step}')
            with ui.column().classes('gap-1 pl-3 w-full'):
                ui.label(field.label + ' · ' + ' · '.join(notes))
                if field.hint:
                    ui.label(field.hint).classes('text-sm opacity-80')
                if options := field.columns or field.choices:
                    ui.label(' / '.join(o.label for o in options)).classes('text-sm')


class TemplateManager:
    def __init__(self, database, *, kind=None, selectable=False, active=lambda: True):
        self.repo = CaseTemplateRepository(database)
        self.active = active
        self.kind = kind or 'intake'
        self.fixed = kind is not None
        self.selectable = selectable
        self.busy = False
        self.records = []
        self.dialog = ui.dialog().props('persistent')
        with self.dialog:
            ui.add_css(CSS)
            self.card = ui.card().classes('template-book p-0 gap-3 flex-nowrap overflow-hidden').style(
                'width:68rem; max-width:96vw; height:90dvh; max-height:96dvh')

    def live(self):
        return (not self.dialog.is_deleted and not self.dialog.submitted.is_set() and self.active()
                and not self.repo.database.is_locked and self.repo.generation == self.repo.database.session_generation)

    async def open(self):
        try:
            self.records = await run.io_bound(self.repo.list)
            if self.live():
                self.listing()
                return await self.dialog
        except (ValueError, DatabaseError, OSError):
            if self.live():
                ui.notify('서식을 불러올 수 없습니다. 다시 열어 주세요.', type='warning')
        finally:
            if not self.dialog.is_deleted:
                self.dialog.delete()

    def header(self, title, *, back=None):
        self.card.clear()
        self.card.style('width:68rem; height:90dvh')
        self.editor = None
        with self.card:
            with ui.row().classes('form-header w-full px-5 pt-4 items-center gap-2'):
                if back:
                    ui.button('목록', icon='arrow_back', on_click=back).props('flat dense')
                ui.label(title).classes('text-xl font-bold')
                ui.space()
                if back is None:
                    ui.button('닫기', icon='close', color=None, on_click=self.dialog.close).props('flat dense')
                self.actions = ui.row().classes('items-center gap-2')
            self.message = ui.label().classes('px-5 text-negative empty:hidden').props('role=alert')

    def names(self, kind):
        return [BUILTINS[kind].name, *(r.name for r in self.records if r.kind == kind)]

    def listing(self):
        self.header('사례 서식 관리')
        with self.card, ui.column().classes('w-full overflow-auto flex-1 px-5 pb-5 gap-4'):
            with ui.row().classes('w-full items-center gap-2'):
                ui.select(KINDS, value=self.kind, label='문서 종류', on_change=self.change_kind).props(
                    'outlined dense').classes('min-w-48 flex-1').set_enabled(not self.fixed)
                ui.button('새 서식 만들기', icon='add', on_click=lambda: self.edit()).props('dense')
                ui.button('서식 가져오기', icon='file_upload', on_click=self.upload).props('outline dense')
            ui.label('기본 지정은 새 항목별 문서에 적용됩니다. 저장된 보고서는 작성 당시 서식을 유지합니다.').classes('text-sm')
            if self.fixed and not self.selectable:
                ui.label('이 문서는 이미 저장했거나 작성 중이어서 서식을 바꿀 수 없습니다.').classes('text-sm')
            records = [r for r in self.records if r.kind == self.kind]
            ui.label('기본 제공 서식').classes('text-lg font-semibold')
            self.row(None, not any(r.is_default for r in records))
            ui.label('내 서식').classes('text-lg font-semibold')
            if not records:
                ui.label('기본 제공 서식을 복제하거나 빈 서식에서 시작하세요.')
            for item in records:
                self.row(item, item.is_default)

    def change_kind(self, event):
        self.kind = event.value
        self.listing()

    def row(self, record, default):
        ui.separator()
        if record and (not record.definition or not isinstance(record.definition[0], ReportSection)):
            with ui.row().classes('items-center'):
                ui.label(f'{record.name} · 이전 형식 (읽기 전용)')
                ui.button('삭제', on_click=partial(self.delete, record)).props('flat dense')
            return
        form = record.form() if record else BUILTINS[self.kind]
        with ui.row().classes('w-full items-center gap-2'):
            ui.label(form.name).classes('font-semibold')
            if default:
                ui.badge('기본 서식')
            ui.label(f'버전 {form.template_version} · 항목 {len(list(form.fields()))}개').classes('text-sm opacity-80')
            ui.space()
            if self.selectable:
                ui.button('이 서식으로 작성', on_click=lambda: self.dialog.submit(form)).props('dense')
        if record and record.description:
            ui.label(record.description).classes('text-sm whitespace-pre-wrap')
        with ui.row().classes('w-full gap-2'):
            ui.button('미리보기', icon='visibility', on_click=partial(self.preview, form)).props('flat dense')
            ui.button('복제', icon='content_copy', on_click=partial(self.edit, record, True)).props('flat dense')
            if record:
                ui.button('편집', icon='edit', on_click=partial(self.edit, record)).props('flat dense')
            if not default:
                ui.button('기본으로 지정', icon='star_outline',
                          on_click=partial(self.write, self.repo.set_default, self.kind, record)).props('flat dense')
            ui.button('서식 내보내기', icon='file_download',
                      on_click=partial(self.download, form, record)).props('flat dense')
            if record:
                ui.button('삭제', icon='delete_outline', color='negative',
                          on_click=partial(self.delete, record)).props('flat dense')

    async def write(self, callback, *args, **kwargs):
        if not self.live() or self.busy:
            return
        self.busy = True
        self.card.props('inert')
        try:
            await run.io_bound(callback, *args, **kwargs)
            self.records = await run.io_bound(self.repo.list)
            if self.live():
                self.listing()
                with self.card:
                    ui.notify('서식 목록을 갱신했습니다.')
        except (DatabaseError, OSError, ValueError) as error:
            if self.live():
                self.message.text = (str(error) if isinstance(error, ConflictError)
                                     else '서식을 저장하지 못했습니다. 입력과 DB 상태를 확인하세요.')
        finally:
            self.busy = False
            if self.live():
                self.card.props(remove='inert')

    async def delete(self, record):
        if await confirm_discard(f'‘{record.name}’ 서식을 삭제할까요? 작성된 보고서와 임시본은 유지됩니다.',
                                 confirm_text='삭제', cancel_text='취소'):
            await self.write(self.repo.delete, record.template_id, record.template_version)

    def edit(self, record=None, clone=False):
        template = None
        if record or clone:
            form = record.form() if record else BUILTINS[self.kind]
            try:
                template = BlankTemplate.from_form(form, record.description if record else '', include_initial=True)
            except ValueError:
                self.message.text = '이 서식은 편집할 수 없습니다. 기존 보고서는 유지됩니다.'
                return
        draft = TemplateDraft(self.kind, template)
        if clone:
            draft.data['name'] = available_name(template.name, self.names(self.kind))
            record = None
        self.header('서식 편집' if record else '새 서식', back=self.cancel_edit)
        self.card.style('width:100rem; height:calc(100dvh - 3rem)')
        with self.card:
            note = '학생 정보와 상담 내용은 이름, 설명, 항목, 안내, 선택지에 쓰지 마세요.'
            if self.kind == 'closing':
                note += ' 기본 정보와 상담 진행 현황은 고정 섹션입니다.'
            elif self.kind == 'intake':
                note += ' 기본 정보는 고정 섹션입니다.'
            ui.label(note).classes('px-5 text-sm')
            self.editor = TemplateEditor(draft, self.message)
        with self.actions:
            self.editor.history_buttons()
            ui.button('전체 미리보기', icon='visibility', on_click=partial(self.review_edit, record, False)).props('flat dense')
            ui.button('서식 저장', icon='save', on_click=partial(self.review_edit, record, True)).props('dense')

    async def cancel_edit(self):
        if await confirm_discard('저장하지 않은 서식 변경을 버릴까요?') and self.live():
            self.listing()

    async def review_edit(self, record, save):
        try:
            template = self.editor.draft.validate()
        except TemplateError as error:
            self.message.text = str(error)
            return
        if not save:
            await self.preview(template.form())
        elif template.name == BUILTINS[self.kind].name:
            self.message.text = '기본 제공 서식과 다른 이름을 입력하세요.'
        else:
            await self.write(self.repo.save, template.as_input(record.template_id if record else None),
                             version=record.template_version if record else 0)

    async def preview(self, form):
        with self.card:
            dialog = ui.dialog()
        try:
            with dialog, ui.card().classes('template-book flex-nowrap').style('width:52rem;max-width:95vw;max-height:90dvh'):
                with ui.row().classes('w-full items-center'):
                    ui.label(form.name).classes('text-lg font-bold flex-1')
                    ui.button('닫기', icon='close', on_click=dialog.close).props('flat')
                ui.label('선택과 입력을 시험해 보세요. 미리보기 내용은 저장되지 않습니다.').classes('text-sm')
                with ui.column().classes('overflow-auto w-full flex-nowrap'):
                    with ui.expansion('전체 항목과 표시 조건').classes('w-full'):
                        summary(form)
                    data = FormData.new(form)
                    details = detail_ids(data)
                    if details:
                        def toggle(event):
                            view.hidden_ids = set() if event.value else details
                            view.refresh_visibility()
                        ui.switch('상세 접수', value=True, on_change=toggle)
                    if 'approach' in roles_for(form):
                        def preview_diagram():
                            try:
                                diagram = diagram_for(data.updated(view.changes()))
                            except ValueError:
                                ui.notify('입력 형식과 길이를 확인하세요.', type='warning')
                                return
                            if diagram:
                                show_diagram(diagram, lambda: not dialog.is_deleted)
                            else:
                                ui.notify('도식에 연결한 상담 접근 방식을 선택하고 항목을 작성하세요.')
                        ui.button('도식 미리보기', icon='account_tree', on_click=preview_diagram).props('flat')
                    view = ReportFields(data)
                await dialog
        finally:
            if not dialog.is_deleted:
                dialog.delete()

    async def download(self, form, record):
        try:
            content = export_json(BlankTemplate.from_form(form, record.description if record else '', include_initial=True))
        except ValueError:
            self.message.text = '이 서식의 문자 또는 크기를 확인하세요. 빈 서식만 내보낼 수 있습니다.'
            return
        if await confirm_discard('서식 이름, 설명, 항목, 선택지, 안내 문구를 파일로 저장합니다. 직접 쓴 문구에 학생 정보나 '
                                 '상담 내용이 없는지 확인하셨나요?', confirm_text='확인 후 내보내기', cancel_text='취소'):
            if self.live():
                ui.download.content(content, f'maeumnarae-{form.kind}.json', media_type='application/json')

    def upload(self):
        self.header('서식 가져오기', back=self.listing)
        with self.card, ui.column().classes('w-full px-5 pb-5 overflow-auto flex-1'):
            ui.label('파일을 검사한 뒤 내용을 확인하고 가져오세요. 기존 서식과 기본 지정은 유지됩니다.')
            self.uploader = SecureUpload(label='* 서식 파일 선택 (256KB 이하)', auto_upload=True,
                                         max_file_size=MAX_BYTES, on_upload=self.receive,
                                         on_rejected=self.reject).props('accept=.json').classes('w-full')
            self.review = ui.column().classes('w-full gap-2')

    def reject(self):
        self.review.clear()
        self.message.text = '256KB 이하의 서식 파일 하나를 선택하세요.'

    async def receive(self, event):
        content = await event.file.read()
        if not self.live() or event.sender is not self.uploader or self.review.is_deleted:
            return
        self.uploader.reset()
        self.review.clear()
        self.message.text = ''
        try:
            template = import_json(content)
            draft = TemplateDraft(template.kind, template)
            draft.pin_sections()
            template = draft.validate()
        except TemplateError as error:
            self.message.text = str(error)
            return
        if self.fixed and template.kind != self.kind:
            self.message.text = f'이 파일은 {KINDS[template.kind]} 서식입니다. 해당 문서나 상담 일지의 서식 관리에서 가져오세요.'
            return
        name = available_name(template.name, self.names(template.kind))
        with self.review:
            ui.label('검증 완료 · 가져오기 전 미리보기').classes('text-lg font-bold')
            ui.label(template.name).classes('font-semibold')
            if template.description:
                ui.label(template.description)
            if name != template.name:
                ui.label('같은 이름이 있어 사본으로 저장합니다.')
            title = ui.input('* 저장할 이름', value=name).props('outlined dense maxlength=200').classes('w-full')
            summary(template.form())
            ui.button('내 서식으로 가져오기', icon='file_download',
                      on_click=partial(self.accept, template, title)).props('dense')

    async def accept(self, template, title):
        if title.is_deleted or not self.live():
            return
        draft = TemplateDraft(template.kind, template)
        draft.pin_sections()
        draft.data['name'] = title.value
        try:
            value = draft.validate()
        except TemplateError as error:
            self.message.text = str(error)
            return
        if value.name in self.names(value.kind):
            self.message.text = '다른 서식 이름을 입력하세요.'
            return
        if not self.fixed:
            self.kind = value.kind
        await self.write(self.repo.save, value.as_input())
