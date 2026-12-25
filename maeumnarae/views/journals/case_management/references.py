"""현재 사례의 자료를 선택한 뒤 필요한 문구만 본문에 덧붙인다."""

from html import escape

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.report_forms import EVIDENCE_ROLES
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
    return display_text(*repo.read(item))


def display_text(value, kind):
    if kind == 'text':
        return value
    return editor_text(render_html(value) if kind == 'form' else editor_html(value, kind))


def appended_text(previous, kind, excerpt):
    text = excerpt.strip()
    if not text:
        return previous
    if kind == 'rich_text':
        lines = '<br>'.join(escape(line) for line in text.splitlines())
        return previous + f'<div>{lines}</div>'
    if kind == 'text':
        text = ' '.join(text.splitlines())
    separator = ' ' if kind == 'text' else '\n'
    return previous + (separator if previous else '') + text


def append_text(control, kind, excerpt):
    control.value = appended_text(control.value or '', kind, excerpt)


class ReferencePanel:
    def __init__(self, database, case, active, targets, *, hypotheses=None):
        self.hypotheses = hypotheses
        self.generation = database.session_generation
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
        self.target = self.add = self.link_box = None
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
            ui.label('학생의 미연결 검사' if category == 'unlinked_test' else CATEGORIES[category][0]).classes('font-bold')
            if category == 'test' and self.hypotheses:
                ui.button('검사 연결하기', icon='add_link', on_click=lambda: self.page('unlinked_test')).props('flat dense')
            if category == 'unlinked_test':
                ui.label('학생과 보호자의 검사입니다. 선택하면 이 사례에 즉시 연결되며 보고서를 닫아도 유지됩니다.').classes('text-sm')
            message = ui.label('불러오는 중…').classes('text-sm text-slate-500')
        try:
            items = await run.io_bound(self.repo.page, category, offset=offset, limit=PAGE_SIZE + 1)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '자료를 불러오지 못했습니다. 목록을 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        if not items:
            message.text = '미연결 검사가 없습니다.' if category == 'unlinked_test' else '이 사례에 연결된 자료가 없습니다.'
        else:
            message.text = ''
        with self.region:
            for item in items[:PAGE_SIZE]:
                if category == 'unlinked_test':
                    ui.button(item.title, icon='add_link', on_click=lambda i=item: self.connect(ticket, i, message)).props(
                        'outline align=left').classes('w-full text-left break-all')
                    continue
                ui.button(item.title, color=None, on_click=lambda i=item: self.detail(category, offset, i)).props(
                    'flat align=left').classes('w-full text-left break-all')
            with ui.row():
                if offset:
                    ui.button('이전', on_click=lambda: self.page(category, offset - PAGE_SIZE)).props('flat')
                if len(items) > PAGE_SIZE:
                    ui.button('다음', on_click=lambda: self.page(category, offset + PAGE_SIZE)).props('flat')

    async def connect(self, ticket, item, message):
        if not self.current(ticket):
            return
        try:
            await run.io_bound(self.repo.connect_test, item, self.generation)
            if self.current(ticket):
                await self.page('test')
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '검사를 연결하지 못했습니다. 목록을 다시 확인해 주세요.'

    async def detail(self, category, offset, item):
        if not self.active():
            return
        ticket = self.clear()
        self.back(CATEGORIES[category][0], lambda: self.page(category, offset))
        with self.region:
            heading = ui.label(item.title).classes('font-semibold break-all')
            message = ui.label('불러오는 중…').classes('text-sm')
        try:
            if self.hypotheses and category == 'intake' and item.key == 'structured' and not item.field_id:
                items = await run.io_bound(self.repo.intake_items)
                if not self.current(ticket):
                    return
                if items is not None:
                    message.text = '확인할 항목을 선택하세요.' if items else '저장된 항목이 없습니다.'
                    with self.region:
                        for entry in items:
                            ui.button(entry.title, color=None, on_click=lambda i=entry: self.detail(
                                category, offset, i)).props('flat align=left').classes('w-full text-left break-all')
                    return
            snapshot = await run.io_bound(self.repo.snapshot, item)
            if not self.current(ticket):
                return
            heading.text = snapshot.item.title
            original = display_text(snapshot.value, snapshot.kind)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '자료를 확인할 수 없습니다. 목록을 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        if not original.strip() and not (self.hypotheses and category == 'journal'):
            message.text = '저장된 내용이 없습니다.'
            return
        message.text = '필요한 문구만 남겨 주세요. 원자료는 바뀌지 않습니다.'
        with self.region:
            if self.hypotheses and category in ('journal', 'test', 'intake'):
                with ui.column().classes('w-full gap-2') as self.link_box:
                    ui.label('가설에 원본 연결').classes('font-semibold')
                    self.link_target = ui.select({}, label='가설 선택').props('outlined dense').classes('w-full')
                    self.role = ui.select(EVIDENCE_ROLES, label='기록의 관계', value='related').props(
                        'outlined dense').classes('w-full')
                    self.link_button = ui.button('근거 연결', icon='add_link',
                                                 on_click=lambda: self.attach(ticket, snapshot, message))
                    ui.label('아래 문구는 복사하지 않고 원본 위치를 연결합니다.').classes('text-sm')
                    ui.separator()
            excerpt = ui.textarea('삽입할 문구', value=original).props('outlined rows=9').classes('w-full')
            self.target = ui.select({}, label='삽입 위치').props('outlined dense').classes('w-full')
            self.add = ui.button('본문에 삽입', icon='add', on_click=lambda: self.insert(
                ticket, snapshot.item, original, excerpt, message, snapshot=snapshot))
            ui.label('저장한 문장은 원자료를 삭제해도 보고서에 남습니다.').classes('text-sm text-slate-500')
            self.refresh_targets()

    def refresh_targets(self):
        if self.target is None:
            return
        if self.link_box is not None:
            rows = self.hypotheses()
            options = {key: row.heading.text for key, row in rows.items()}
            if options != self.link_target.options:
                selected = self.link_target.value if self.link_target.value in options else None
                self.link_target.set_options(options, value=selected)
            self.link_box.set_visibility(bool(options))
        options = {key: label for key, (label, _, _) in self.targets().items()}
        if options != self.target.options:
            selected = self.target.value if self.target.value in options else next(iter(options), None)
            self.target.set_options(options, value=selected)
        self.target.set_visibility(bool(options))
        self.add.set_visibility(bool(options))

    async def attach(self, ticket, snapshot, message):
        if not self.current(ticket) or not self.link_button.enabled:
            return
        key, role = self.link_target.value, self.role.value
        row = self.hypotheses().get(key)
        if not row:
            message.text = '먼저 연결할 가설을 선택하세요.'
            return
        self.link_button.disable()
        try:
            current = await run.io_bound(self.repo.snapshot, snapshot.item)
            if not self.current(ticket):
                return
            if current != snapshot:
                raise ValueError
            if (self.link_target.value, self.role.value, self.hypotheses().get(key)) != (key, role, row):
                message.text = '연결할 가설과 관계를 다시 확인하세요.'
                return
            link = current.link(role)
            if row.attach(link):
                message.text = f'{row.heading.text}에 연결했습니다.'
            else:
                message.text = '이미 같은 기록을 연결했습니다.'
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '원본이 변경되었거나 삭제되었습니다. 목록에서 다시 확인하세요.'
        finally:
            if self.current(ticket):
                self.link_button.enable()

    async def check_links(self):
        if not self.active() or not self.repo:
            return
        labels = [(link, status) for row in self.hypotheses().values()
                  for link, (_, status) in row.links.items() if status.text == '원본 확인 전']
        if not labels:
            return
        statuses = await run.io_bound(self.repo.link_statuses, {link for link, _ in labels})
        if self.active():
            for link, label in labels:
                if not label.is_deleted and label.text == '원본 확인 전':
                    label.text = statuses[link]

    async def open_source(self, row, link):
        if not self.active() or link not in row.links:
            return
        ticket = self.clear()
        self.back('참고자료', self.home)
        ui.run_javascript(f"""(() => {{
            const pane = document.getElementById('c{self.region.id}')?.closest('.reference-pane');
            if (!pane) return;
            pane.closest('.case-writer').querySelector('.outline-pane').classList.remove('open-pane');
            pane.classList.remove('closed-pane');
            if (window.matchMedia('(max-width:1100px)').matches) pane.classList.add('open-pane');
            pane.scrollTop = 0;
        }})()""")
        with self.region:
            ui.label(link.title).classes('font-semibold break-all')
            state = ui.label('원본 확인 중…').props('role=status')
        status, current = await run.io_bound(self.repo.inspect_link, link)
        if not self.current(ticket):
            return
        if row.region.is_deleted or link not in row.links:
            self.home()
            return
        row.links[link][1].text = state.text = status
        if current:
            with self.region:
                if current.item.title != link.title:
                    ui.label('현재 · ' + current.item.title).classes('font-semibold')
                text = display_text(current.value, current.kind)
                ui.label(text or '현재 표시할 내용이 없습니다.').classes('whitespace-pre-wrap break-all')

    async def insert(self, ticket, item, original, excerpt, message, *, snapshot=None):
        if not self.current(ticket) or not self.add.enabled or not excerpt.value.strip():
            return
        key = self.target.value
        target = self.targets().get(key)
        if not target:
            return
        self.add.disable()
        try:
            fresh = await run.io_bound(self.repo.snapshot, item)
            if not self.current(ticket):
                return
            current = display_text(fresh.value, fresh.kind)
            if current != original or (snapshot and fresh != snapshot):
                raise ValueError
            if self.target.value != key or self.targets().get(key) != target:
                message.text = '삽입 위치를 다시 선택해 주세요.'
                return
            label, control, kind = target
            text = excerpt.value
            if self.hypotheses and item.source in ('intake', 'journal', 'test'):
                title = item.title if item.field_id else f'{CATEGORIES[item.source][0]} · {item.title}'
                text = f'[{title}]\n{text}'
            append_text(control, kind, text)
            message.text = f'‘{label}’ 끝에 추가했습니다.'
        except (DatabaseError, ValueError):
            if self.current(ticket):
                self.home()
                ui.notify('자료가 변경되었거나 연결이 해제되었습니다. 다시 확인해 주세요.', type='warning')
        finally:
            if self.current(ticket):
                self.add.enable()
