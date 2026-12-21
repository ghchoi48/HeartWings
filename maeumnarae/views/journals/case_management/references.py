"""현재 사례의 자료를 선택한 뒤 필요한 문구만 본문에 덧붙인다."""

from html import escape

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.rich_text import editor_text
from maeumnarae.repositories.journals.case_reference_repo import CaseReferenceRepository
from maeumnarae.services.case_management.report_render import render_html
from maeumnarae.views.journals.counseling_content import editor_html

CATEGORIES = {
    'intake': ('접수 면접', 'assignment_ind'),
    'formulation': ('사례 개념화 보고서', 'description'),
    'journal': ('상담 일지', 'edit_note'),
    'test': ('심리검사 결과', 'fact_check'),
    'goal': ('상담 목표', 'flag'),
    'followup': ('후속 조치', 'event_note'),
}
PAGE_SIZE = 8


def reference_text(repo, item):
    value, kind = repo.read(item)
    if kind == 'text':
        return value
    return editor_text(render_html(value) if kind == 'form' else editor_html(value, kind))


def append_text(control, kind, excerpt):
    text = excerpt.strip()
    if not text:
        return
    previous = control.value or ''
    if kind == 'rich_text':
        lines = '<br>'.join(escape(line) for line in text.splitlines())
        control.value = previous + f'<div>{lines}</div>'
    else:
        if kind == 'text':
            text = ' '.join(text.splitlines())
        separator = ' ' if kind == 'text' else '\n'
        control.value = previous + (separator if previous else '') + text


class ReferencePanel:
    def __init__(self, database, case, active, targets):
        self.active = active
        self.targets = targets
        self.request = 0
        self.target = None
        self.add = None
        self.region = ui.column().classes('w-full gap-2')
        self.reset(database, case)

    def reset(self, database, case):
        self.repo = CaseReferenceRepository(database, case) if case else None
        self.home()

    def clear(self):
        self.request += 1
        self.target = self.add = None
        self.region.clear()
        return self.request

    def home(self):
        self.clear()
        with self.region:
            ui.label('참고자료').classes('font-bold text-lg')
            if not self.repo:
                ui.label('사례를 저장한 후 연결된 자료를 볼 수 있습니다.').classes('text-sm')
                return
            ui.label('현재 사례에 저장된 자료만 표시합니다.').classes('text-sm text-slate-500')
            for key, (name, icon) in CATEGORIES.items():
                ui.button(name, icon=icon, color=None, on_click=lambda k=key: self.page(k)).props(
                    'flat align=left').classes('w-full')
            ui.separator()
            ui.label('비공개 메모는 제외됩니다.').classes('text-sm text-slate-500')

    def current(self, ticket):
        return ticket == self.request and self.active() and not self.region.is_deleted

    def back(self, title, callback):
        with self.region:
            ui.button(title, icon='arrow_back', on_click=callback).props('flat dense')

    async def page(self, category, offset=0):
        if not self.active():
            return
        ticket = self.clear()
        self.back('참고자료', self.home)
        with self.region:
            ui.label(CATEGORIES[category][0]).classes('font-bold')
            message = ui.label('불러오는 중…').classes('text-sm text-slate-500')
        try:
            items = await run.io_bound(self.repo.page, category, offset=offset, limit=PAGE_SIZE + 1)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '자료를 불러오지 못했습니다. 목록을 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        message.text = '' if items else '이 사례에 연결된 자료가 없습니다.'
        with self.region:
            for item in items[:PAGE_SIZE]:
                ui.button(item.title, color=None, on_click=lambda i=item: self.detail(category, offset, i)).props(
                    'flat align=left').classes('w-full text-left break-all')
            with ui.row():
                if offset:
                    ui.button('이전', on_click=lambda: self.page(category, offset - PAGE_SIZE)).props('flat')
                if len(items) > PAGE_SIZE:
                    ui.button('다음', on_click=lambda: self.page(category, offset + PAGE_SIZE)).props('flat')

    async def detail(self, category, offset, item):
        if not self.active():
            return
        ticket = self.clear()
        self.back(CATEGORIES[category][0], lambda: self.page(category, offset))
        with self.region:
            ui.label(item.title).classes('font-semibold break-all')
            message = ui.label('불러오는 중…').classes('text-sm')
        try:
            original = await run.io_bound(reference_text, self.repo, item)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '자료를 확인할 수 없습니다. 목록을 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        if not original.strip():
            message.text = '저장된 내용이 없습니다.'
            return
        message.text = '필요한 문구만 남겨 주세요. 원자료는 바뀌지 않습니다.'
        with self.region:
            excerpt = ui.textarea('삽입할 문구', value=original).props('outlined rows=9').classes('w-full')
            self.target = ui.select({}, label='삽입 위치').props('outlined dense').classes('w-full')
            self.add = ui.button('본문에 삽입', icon='add', on_click=lambda: self.insert(
                ticket, item, original, excerpt, message))
            ui.label('저장한 문장은 원자료를 삭제해도 보고서에 남습니다.').classes('text-sm text-slate-500')
            self.refresh_targets()

    def refresh_targets(self):
        if self.target is None:
            return
        options = {key: label for key, (label, _, _) in self.targets().items()}
        if options != self.target.options:
            selected = self.target.value if self.target.value in options else next(iter(options), None)
            self.target.set_options(options, value=selected)
        self.target.set_visibility(bool(options))
        self.add.set_visibility(bool(options))

    async def insert(self, ticket, item, original, excerpt, message):
        if not self.current(ticket) or not self.add.enabled or not excerpt.value.strip():
            return
        key = self.target.value
        target = self.targets().get(key)
        if not target:
            return
        self.add.disable()
        try:
            current = await run.io_bound(reference_text, self.repo, item)
            if not self.current(ticket):
                return
            if current != original:
                raise ValueError
            if self.target.value != key or self.targets().get(key) != target:
                message.text = '삽입 위치를 다시 선택해 주세요.'
                return
            label, control, kind = target
            append_text(control, kind, excerpt.value)
            message.text = f'‘{label}’ 끝에 추가했습니다.'
        except (DatabaseError, ValueError):
            if self.current(ticket):
                self.home()
                ui.notify('자료가 변경되었거나 연결이 해제되었습니다. 다시 확인해 주세요.', type='warning')
        finally:
            if self.current(ticket):
                self.add.enable()
