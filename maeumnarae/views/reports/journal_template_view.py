"""내보내기 설정의 HWPX 서식 관리와 가상 자료 미리보기."""
import json
from functools import partial
from threading import Event

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.core.secure_upload import SecureUpload
from maeumnarae.repositories.reports.journal_templates_repo import JournalTemplates, validate_file
from maeumnarae.services.reports.journal_fields import field_names, sample_snapshot
from maeumnarae.services.reports.journal_hwpx import MAX_BYTES, TemplateError
from maeumnarae.services.reports.journal_print_models import KINDS, PrintRequest
from maeumnarae.views.journals.attachment_preview import DocumentPreview
from maeumnarae.views.reports.journal_print_view import live
from maeumnarae.views.shared.settings_card import settings_card

EXAMPLES = RESOURCE_ROOT / 'templates' / 'journals'


def _sample_pdf(template, long, cancelled):
    from maeumnarae.services.reports.journal_pdf import build_pdf
    return build_pdf(sample_snapshot(template.kind, long), PrintRequest(all_records=True),
                     {template.kind: template}, cancelled=cancelled)


async def _copy(token):
    try:
        copied = await ui.run_javascript(
            f'return navigator.clipboard?.writeText({json.dumps(token)}).then(() => true).catch(() => false)')
    except TimeoutError:
        copied = False
    if copied:
        ui.notify(f'{token} 복사됨')
    else:
        ui.notify(f'{token} 을 직접 복사해 주세요.', type='warning')


class TemplateSettings:
    def __init__(self, database):
        self.repo = JournalTemplates(database)
        self.labels = {}
        self.items = {}
        self.serial = 0
        with settings_card('일지 PDF 서식 관리', 'description',
                           '한글에서 편집한 HWPX 서식을 일지 종류별로 하나씩 등록합니다.',
                           collapsible=True) as self.expansion:
            self.expansion.on_value_change(self.refresh)
            for kind, name in KINDS.items():
                with ui.row().classes('w-full items-center'):
                    ui.label(name).classes('w-24 font-semibold')
                    self.labels[kind] = ui.label().classes('flex-1 min-w-0 break-all text-slate-600')
                    ui.button('관리', on_click=partial(self.manage, kind)).props('outline dense')
            self.message = ui.label().classes('text-sm text-slate-600 empty:hidden')

    async def refresh(self):
        self.serial += 1
        serial = self.serial
        if self.expansion.is_deleted or not self.expansion.value:
            return False
        self.message.text = '서식을 확인하고 있습니다…'
        try:
            items = await run.io_bound(self.repo.list)
        except DatabaseError:
            if serial == self.serial and not self.message.is_deleted:
                self.message.text = '서식을 조회할 수 없습니다. DB 잠금 상태를 확인해 주세요.'
            return False
        if serial != self.serial or self.expansion.is_deleted or self.repo.database.is_locked:
            return False
        self.items = items
        for kind, label in self.labels.items():
            item = items.get(kind)
            applied = '사용자 서식' if item and item.is_default else '기본 서식'
            label.text = f'{applied} · {item.filename if item else "미등록"}'
        self.message.text = '서식과 기본값은 현재 DB에 저장되며 전체 백업과 개인 데이터 백업에 포함됩니다.'
        return True

    async def manage(self, kind):
        epoch = getattr(self.expansion.client, '_journal_print_epoch', 0)
        if await self.refresh() and live(self.expansion, epoch):
            with self.expansion.client.content:
                TemplateDialog(self, kind)


class TemplateDialog:
    def __init__(self, settings, kind):
        self.settings, self.kind = settings, kind
        self.repo = settings.repo
        self.original = settings.items.get(kind)
        self.client = ui.context.client
        self.epoch = getattr(self.client, '_journal_print_epoch', 0)
        self.generation = self.repo.database.session_generation
        self.cancelled = Event()
        self.busy = self.reviewed = False
        self.content = self.template = self.viewer = None
        self.filename = self.original.filename if self.original else ''
        with ui.dialog() as self.dialog, ui.card().classes('w-full max-w-2xl p-6 gap-4'):
            ui.label(f'{KINDS[kind]} 일지 PDF 서식').classes('text-xl font-bold')
            ui.label('예제 파일을 편집하거나 기존 문서에 항목을 넣어 A4 세로 HWPX로 저장하세요. '
                     '기관명과 쪽번호는 자동으로 들어갑니다.').classes('text-sm text-slate-600')
            with ui.row().classes('items-center'):
                ui.button('예제 HWPX 다운로드', icon='download', on_click=self.example).props('outline')
                if self.original:
                    ui.button('등록 원본 다운로드', icon='download', on_click=self.download).props('flat')
            with ui.expansion('사용 가능한 항목 · 눌러서 복사', icon='content_copy').classes('w-full'):
                with ui.row().classes('gap-1'):
                    for name in field_names(kind):
                        token = '{{' + name + '}}'
                        ui.button(token, on_click=partial(_copy, token)).props('dense flat no-caps')
            ui.label('{{본문}}은 독립된 문단에 한 번만 넣어 주세요. 표와 문단을 지원하며 글꼴은 내장 글꼴로 바뀝니다. '
                     '그림·도형·중첩 표는 지원하지 않습니다.').classes('text-sm')
            ui.label('서식에 직접 쓴 이름은 가려지지 않습니다. 개인정보가 없는 빈 서식을 등록하세요.').classes(
                'text-sm text-amber-800')
            self.file_label = ui.label(self.filename or '등록한 서식 없음').classes('font-semibold break-all')
            self.upload = SecureUpload(label='사용자 서식 선택 · HWPX 5MB 이하', auto_upload=True,
                                       max_file_size=MAX_BYTES, on_upload=self.receive,
                                       on_rejected=lambda: ui.notify('5MB 이하의 HWPX 한 개를 선택해 주세요.',
                                                                     type='warning')).props('accept=.hwpx').classes('w-full')
            self.message = ui.label().classes('text-sm break-words')
            self.omitted = ui.label().classes('text-sm text-slate-500 break-words')
            self.enable = ui.checkbox('이 종류의 PDF 출력에 사용자 서식을 기본으로 사용',
                                      value=self.original.is_default if self.original else True)
            with ui.row().classes('items-center'):
                self.preview = ui.button('가상 일지 미리보기', icon='preview', on_click=self.show).props('outline')
                self.long = ui.checkbox('긴 본문')
            if self.original:
                with ui.expansion('등록한 서식 삭제', icon='delete_outline').classes('w-full'):
                    ui.label('등록된 파일을 삭제하고 기본 서식으로 돌아갑니다.')
                    self.remove = ui.button('삭제 확인', color='negative', on_click=self.delete)
            with ui.row().classes('w-full justify-end'):
                self.cancel = ui.button('취소', on_click=self.close).props('flat')
                self.save = ui.button('저장', on_click=self.commit)
            self.controls()
            self.timer = ui.timer(0.4, self.watch)
        self.dialog.on('hide', self.close)
        self.dialog.open()

    def valid(self):
        db = self.repo.database
        return (not self.cancelled.is_set() and live(self.dialog, self.epoch)
                and not db.is_locked and self.generation == db.session_generation)

    def watch(self):
        if not self.valid():
            self.close()

    def close(self):
        self.cancelled.set()
        self.content = self.template = None
        self.timer.cancel()
        if self.viewer:
            self.viewer.close()
        if not self.dialog.is_deleted:
            self.dialog.close()
            self.dialog.delete()

    def controls(self):
        ready = self.content is not None or self.original is not None
        self.upload.set_enabled(not self.busy)
        self.long.set_enabled(not self.busy and ready)
        self.enable.set_enabled(not self.busy and ready)
        self.preview.set_enabled(not self.busy and ready)
        self.save.set_enabled(not self.busy and (self.reviewed or self.content is None and ready))
        if self.original:
            self.remove.set_enabled(not self.busy)

    async def act(self, action):
        if self.busy or not self.valid():
            return
        self.busy = True
        self.controls()
        try:
            await action()
        except (TemplateError, DatabaseError) as error:
            if self.valid():
                self.message.text = str(error)
        except Exception:
            if self.valid():
                self.message.text = '서식을 처리할 수 없습니다. 문서 구성과 표 크기를 확인해 주세요.'
        finally:
            self.busy = False
            if self.valid():
                self.controls()

    async def example(self):
        content = await run.io_bound((EXAMPLES / f'{self.kind}.hwpx').read_bytes)
        if self.valid():
            name = KINDS[self.kind].replace('/', '_')
            ui.download.content(content, f'{name}_일지_예제.hwpx', media_type='application/hwp+zip')

    async def download(self):
        async def original():
            content = await run.io_bound(self.repo.read, self.kind, self.original)
            if self.valid():
                ui.download.content(content, self.original.filename, media_type='application/hwp+zip')
        await self.act(original)

    async def receive(self, event):
        async def validate():
            self.content = self.template = None
            self.reviewed = False
            self.filename = self.original.filename if self.original else ''
            self.file_label.text = self.filename or '등록한 서식 없음'
            self.message.text = '서식을 검사하고 있습니다…'
            self.omitted.text = ''
            try:
                content = await event.file.read()
                template = await run.io_bound(validate_file, self.kind, event.file.name, content)
                if not self.valid():
                    return
                self.content, self.template, self.filename = content, template, event.file.name
                self.file_label.text = f'저장 예정 · {self.filename}'
                self.message.text = '가상 일지 미리보기에서 출력 결과를 확인한 뒤 저장하세요.'
                self.missing_fields()
            finally:
                if self.valid():
                    self.upload.reset()
        await self.act(validate)

    def missing_fields(self):
        self.omitted.text = ('생략한 항목 · ' + ', '.join(self.template.omitted)) if self.template.omitted else ''

    async def show(self):
        async def preview():
            if self.template is None:
                templates = await run.io_bound(self.repo.load, {self.kind: self.original})
                if not self.valid():
                    return
                self.template = templates[self.kind]
                self.missing_fields()
            pdf = await run.io_bound(_sample_pdf, self.template, self.long.value, self.cancelled)
            if not self.valid():
                return
            with self.client.content:
                self.viewer = DocumentPreview('서식 미리보기 · 가상 자료.pdf', self.valid)
            await self.viewer.load(pdf)
            if self.valid() and self.viewer.images:
                self.reviewed = True
                self.message.text = '저장을 누르면 이 서식과 기본 사용 설정이 적용됩니다.'
        await self.act(preview)

    async def finish(self, delete):
        async def apply():
            if delete:
                await run.io_bound(self.repo.delete, self.kind, self.original, cancelled=self.cancelled)
            elif self.content is None:
                await run.io_bound(self.repo.set_default, self.kind, self.original, self.enable.value,
                                   cancelled=self.cancelled)
            else:
                await run.io_bound(self.repo.save, self.kind, self.original, self.filename, self.content,
                                   self.enable.value, cancelled=self.cancelled)
            if self.valid():
                self.close()
                await self.settings.refresh()
        await self.act(apply)

    async def delete(self):
        await self.finish(True)

    async def commit(self):
        if self.reviewed or self.original and self.content is None:
            await self.finish(False)
