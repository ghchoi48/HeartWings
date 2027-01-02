"""현재 사례의 자료를 탐색하고 원본을 재확인한 뒤 선택한 문구를 삽입한다."""

from html import escape

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.report_forms import EVIDENCE_ROLES
from maeumnarae.core.rich_text import editor_text
from maeumnarae.repositories.journals.case_reference_repo import CaseReferenceRepository
from maeumnarae.services.case_management.report_render import render_html
from maeumnarae.services.case_management.report_roles import is_builtin_form
from maeumnarae.views.journals.case_management.hypotheses import Hypotheses
from maeumnarae.views.journals.case_management.report_scores import ScoreEditor
from maeumnarae.views.journals.case_management.reference_insert import FOCUS, TRACK, edit_at_position
from maeumnarae.views.journals.case_management.report_fields import RepeatedRows, ReportFields
from maeumnarae.views.journals.counseling_content import editor_html

CATEGORIES = {
    'intake': ('접수 면접', 'assignment_ind'),
    'formulation': ('사례 개념화 보고서', 'description'),
    'journal': ('상담 일지', 'edit_note'),
    'test': ('심리검사 결과', 'fact_check'),
    'goal': ('상담 목표·평가', 'flag'),
    'followup': ('후속 조치·추수 상담', 'event_note'),
    'family': ('가족 정보', 'family_restroom'),
    'early': ('상담 일지 · 첫 회기부터', 'history'),
    'hypothesis': ('저장된 상담 가설', 'psychology'),
    'search': ('검색 결과', 'search'),
    'unlinked_test': ('학생의 미연결 검사', 'add_link'),
}
SOURCES = ('intake', 'formulation', 'journal', 'test', 'goal', 'followup', 'family')
RELATED = {
    role: categories
    for roles, categories in (
        (('presenting_problem', 'initial_concern', 'current', 'referral', 'referral_route'), ('intake', 'early')),
        (('family_members', 'family_events', 'environment'), ('family', 'journal')),
        (('emotion', 'feelings', 'emotion_before', 'emotion_after'), ('test', 'journal')),
        (('maintenance', 'perpetuating', 'cycle', 'interpretation'), ('journal', 'hypothesis')),
        (('hypotheses', 'facts', 'confirmed'), ('journal', 'intake', 'test')),
        (('goals', 'goals_plan', 'plan', 'plans', 'intervention', 'action_plan', 'practice'), ('goal', 'journal')),
        (('outcomes', 'events', 'opinion', 'ending'), ('goal', 'test')),
        (('follow_up', 'support_plan', 'future_plan', 'initial_plan', 'difficulties'), ('followup', 'journal')),
    )
    for role in roles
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
        self.active = active
        self.base_targets = targets
        self.fields = None
        self.context = {}
        self.request = 0
        self.target = None
        self.add = None
        self.region = ui.column().classes('w-full gap-2')
        self.reset(database, case)

    def reset(self, database, case):
        self.generation = database.session_generation
        self.repo = CaseReferenceRepository(database, case) if case else None
        self.recent = []
        self.query, self.category = '', 'all'
        self.preferred = None
        self.suggestion = None
        self.home()

    def watch(self, region):
        self.editor_region = region
        region.on('vnodeMounted', js_handler=TRACK)
        region.on('focusin', self.focused, js_handler=FOCUS)

    def set_fields(self, view):
        self.fields = view if isinstance(view, ReportFields) else None
        self.preferred = None
        self.suggestion = None
        self.context = {}
        if self.fields:
            roles = {key: role for role, key in view.roles.items()}
            builtin = is_builtin_form(view.form)
            for field in view.form.fields():
                role = field.id if builtin else roles.get(field.id)
                self.context[f'c{view.groups[field.id].id}'] = (field.label, RELATED.get(role, ()))
        self.show_suggestions()

    def targets(self):
        # 표와 가설의 글 입력란은 참고자료에서만 추가한다. AI 작성 대상은 그대로 유지한다.
        targets = self.base_targets()
        view = self.fields
        if not view:
            return targets
        for key, control in view.controls.items():
            if not view.groups[key].visible:
                continue
            if isinstance(control, RepeatedRows):
                for i, row in enumerate(control.rows.values(), 1):
                    cells = row.values() if isinstance(row, dict) else [row]
                    for cell in cells:
                        if isinstance(cell, ScoreEditor):
                            if not cell.raw.visible:
                                continue
                            cell = cell.raw
                        label = f'{control.field.label} {i}행 · {cell.label or "내용"}'
                        targets[f'cell:{cell.id}'] = label, cell, 'multiline'
            elif isinstance(control, Hypotheses):
                for row in control.rows:
                    for cell in row.inputs.values():
                        if isinstance(cell, ui.textarea):
                            label = f'{row.heading.text} · {cell.label}'
                            targets[f'cell:{cell.id}'] = label, cell, 'multiline'
        return targets

    def focused(self, event):
        if not self.active():
            return
        suggestion = self.context.get(event.args.get('group'))
        if suggestion != self.suggestion:
            self.suggestion = suggestion
            self.show_suggestions()
        for key, (_, control, _) in self.targets().items():
            if f'c{control.id}' == event.args.get('control'):
                self.preferred = key
                if self.target is not None:
                    self.target.value = key
                break

    def clear(self):
        self.request += 1
        self.target = self.add = self.link_box = self.suggestions = None
        self.region.clear()
        return self.request

    def show_suggestions(self):
        if self.suggestions is None:
            return
        self.suggestions.clear()
        label, categories = self.suggestion or ('', ())
        self.suggestions.set_visibility(bool(categories))
        with self.suggestions:
            ui.label(f'{label} · 추천 자료').classes('text-sm font-semibold')
            for key in categories:
                self.category_button(key)
            ui.separator()

    def category_button(self, key):
        name, icon = CATEGORIES[key]
        ui.button(name, icon=icon, color=None, on_click=lambda: self.page(key)).props(
            'flat dense align=left').classes('w-full')

    def home(self):
        self.clear()
        with self.region:
            ui.label('참고자료').classes('font-bold text-lg')
            if not self.repo:
                ui.label('사례를 저장한 후 연결된 자료를 볼 수 있습니다.').classes('text-sm')
                return
            ui.label('현재 사례만 검색합니다. 비공개 메모는 제외됩니다.').classes('text-sm text-slate-500')
            query = ui.input('키워드', value=self.query).props('outlined dense clearable maxlength=120').classes('w-full')
            options = {'all': '전체 자료', **{k: CATEGORIES[k][0] for k in SOURCES}}
            category = ui.select(options, value=self.category, label='자료 종류').props('outlined dense').classes('w-full')

            async def search():
                self.query, self.category = (query.value or '').strip(), category.value
                await self.page('search')

            query.on('keydown.enter', search, js_handler='(e) => { if (!e.isComposing) emit(); }')
            ui.button('검색', icon='search', on_click=search).props('outline dense').classes('w-full')
            self.suggestions = ui.column().classes('w-full gap-1')
            self.show_suggestions()
            if self.recent:
                with ui.expansion('최근 확인한 자료', icon='history').classes('w-full'):
                    for key, item in self.recent:
                        ui.button(f'{CATEGORIES[key][0]} · {item.caption}', color=None,
                                  on_click=lambda k=key, i=item: self.detail(k, 0, i, back=self.home)).props(
                            'flat dense align=left').classes('w-full break-all')
            ui.label('모든 자료').classes('text-sm font-semibold')
            for key in SOURCES:
                self.category_button(key)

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
            if category == 'search':
                ui.label(self.query or CATEGORIES.get(self.category, ('전체 자료',))[0]).classes('text-sm break-all')
            if category == 'test' and self.hypotheses:
                ui.button('검사 연결하기', icon='add_link', on_click=lambda: self.page('unlinked_test')).props('flat dense')
            if category == 'unlinked_test':
                ui.label('학생과 보호자의 검사입니다. 선택하면 이 사례에 즉시 연결되며 보고서를 닫아도 유지됩니다.').classes('text-sm')
            message = ui.label('불러오는 중…').classes('text-sm text-slate-500')
        try:
            if category == 'search':
                categories = SOURCES if self.category == 'all' else (self.category,)
                items = await run.io_bound(self.repo.search, categories, self.query, display_text,
                                           offset=offset, limit=PAGE_SIZE + 1)
            else:
                page = await run.io_bound(self.repo.page, category, offset=offset, limit=PAGE_SIZE + 1)
                items = [(category, item) for item in page]
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '자료를 불러오지 못했습니다. 목록을 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        message.text = '' if items else '조건에 맞는 자료가 없습니다.'
        with self.region:
            for kind, item in items[:PAGE_SIZE]:
                if category == 'unlinked_test':
                    ui.button(item.title, icon='add_link', on_click=lambda i=item: self.connect(ticket, i, message)).props(
                        'outline align=left').classes('w-full text-left break-all')
                    continue
                caption = f'{CATEGORIES[kind][0]} · {item.caption}' if category == 'search' else item.caption
                ui.button(caption, color=None, on_click=lambda k=kind, i=item: self.detail(
                    k, offset, i, back=lambda: self.page(category, offset))).props(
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

    async def detail(self, category, offset, item, *, back=None):
        if not self.active():
            return
        ticket = self.clear()
        self.back('목록으로', back or (lambda: self.page(category, offset)))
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
                                category, offset, i, back=back)).props('flat align=left').classes('w-full text-left break-all')
                    return
            snapshot = await run.io_bound(self.repo.snapshot, item)
            if not self.current(ticket):
                return
            heading.text = snapshot.item.caption
            original = display_text(snapshot.value, snapshot.kind)
        except (DatabaseError, ValueError):
            if self.current(ticket):
                message.text = '자료를 확인할 수 없습니다. 목록을 다시 열어 주세요.'
            return
        if not self.current(ticket):
            return
        if not original.strip() and not (self.hypotheses and item.source == 'journal'):
            message.text = '저장된 내용이 없습니다.'
            return
        entry = (category, snapshot.item)
        self.recent = [entry] + [prev for prev in self.recent if prev != entry][:4]
        message.text = '필요한 문구만 남겨 주세요. 원자료는 바뀌지 않습니다.'
        with self.region:
            self.target = ui.select({}, label='* 삽입 대상').props('outlined dense').classes('w-full')
            self.target.on_value_change(self.choose)
            with ui.expansion('원문 보기', icon='article').classes('w-full'):
                ui.label(original).classes('whitespace-pre-wrap break-all select-text max-h-64 overflow-auto')
            if self.hypotheses and item.source in ('journal', 'test', 'intake'):
                with ui.expansion('가설에 근거만 연결', icon='add_link').classes('w-full') as self.link_box:
                    self.link_target = ui.select({}, label='* 가설 선택').props('outlined dense').classes('w-full')
                    self.role = ui.select(EVIDENCE_ROLES, label='* 기록의 관계', value='related').props(
                        'outlined dense').classes('w-full')
                    self.link_button = ui.button('근거 연결', icon='add_link',
                                                 on_click=lambda: self.attach(ticket, snapshot, message))
                    ui.label('아래 문구는 복사하지 않고 원본 위치를 연결합니다.').classes('text-sm')
                    ui.separator()
            excerpt = ui.textarea('* 삽입할 문구', value=original).props('outlined rows=5').classes('w-full')
            self.method = ui.select({'append': '항목 끝에 추가', 'cursor': '커서 위치에 삽입', 'replace': '선택한 문장 교체'},
                                    value='append', label='* 삽입 방법').props('outlined dense').classes('w-full')
            self.add = ui.button('본문에 삽입', icon='add', on_click=lambda: self.insert(
                ticket, snapshot.item, original, excerpt, message, snapshot=snapshot, action=self.method.value))
            self.feedback = ui.label().classes('text-sm empty:hidden').props('role=status')
            ui.label('삽입한 문장은 원자료를 삭제해도 남습니다. 실행 취소는 본문에서 Ctrl+Z를 누르세요.').classes('text-sm text-slate-500')
            self.refresh_targets()

    def choose(self, event):
        if event.sender is self.target and event.value is not None:
            self.preferred = event.value
            self.feedback.text = ''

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
            selected = next(iter(options), None) if self.preferred is None else self.preferred
            if selected not in options:
                selected = None
            self.target.set_options(options, value=selected)
        self.target.set_visibility(bool(options))
        self.add.set_visibility(bool(options))
        self.method.set_visibility(bool(options))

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

    async def insert(self, ticket, item, original, excerpt, message, *, snapshot=None, action='append'):
        if not self.current(ticket) or not self.add.enabled:
            return
        if not (excerpt.value or '').strip():
            self.feedback.text = '삽입할 문구를 입력해 주세요.'
            return
        key = self.target.value
        target = self.targets().get(key)
        if not target:
            self.feedback.text = '삽입할 항목을 선택해 주세요.'
            return
        before = target[1].value or ''
        selected_text = excerpt.value
        method = self.method.value
        self.add.disable()
        try:
            fresh = await run.io_bound(self.repo.snapshot, item)
            if not self.current(ticket):
                return
            current = display_text(fresh.value, fresh.kind)
            if current != original or (snapshot and fresh != snapshot):
                raise ValueError
            if (self.target.value != key or self.targets().get(key) != target or (target[1].value or '') != before
                    or selected_text != excerpt.value or self.method.value != method):
                self.feedback.text = '삽입 대상과 문구를 다시 확인해 주세요.'
                return
            label, control, kind = target
            text = excerpt.value
            if action == 'append' and self.hypotheses and item.source in ('intake', 'journal', 'test'):
                title = item.title if item.field_id else f'{CATEGORIES[item.source][0]} · {item.title}'
                text = f'[{title}]\n{text}'
            if self.region.client.has_socket_connection:
                if action == 'append':
                    previous = editor_text(before) if kind == 'rich_text' else before
                    plain_kind = 'text' if kind == 'text' else 'multiline'
                    text = appended_text(previous, plain_kind, text)[len(previous):]
                else:
                    text = appended_text('', 'text' if kind == 'text' else 'multiline', text)
                problem = await edit_at_position(self.editor_region, control, action, text,
                                                 None if kind == 'rich_text' else before)
                if not self.current(ticket):
                    return
                if problem:
                    self.feedback.text = problem
                    return
            elif action == 'append':
                append_text(control, kind, text)
            else:
                message.text = '본문에서 위치를 다시 지정해 주세요.'
                return
            self.feedback.text = f'‘{label}’에 반영했습니다.'
        except TimeoutError:
            if self.current(ticket):
                self.feedback.text = '삽입 결과를 본문에서 확인해 주세요.'
        except (DatabaseError, ValueError):
            if self.current(ticket):
                self.recent = [(key, old) for key, old in self.recent
                               if (old.source, old.key) != (item.source, item.key)]
                self.home()
                ui.notify('자료가 변경되었거나 연결이 해제되었습니다. 다시 확인해 주세요.', type='warning')
        finally:
            if self.current(ticket):
                self.add.enable()
