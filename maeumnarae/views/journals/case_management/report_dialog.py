"""접수·개념화·종결 보고서에 공통인 작성 대화상자."""

from datetime import datetime

from nicegui import run, ui

from maeumnarae.core.case_models import ReportData, VersionNote
from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.core.report_forms import MAX_TEXT, FormData
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository, CaseTemplateRepository
from maeumnarae.repositories.journals.report_draft_repo import ReportDraftRepository
from maeumnarae.services.case_management.closing import COUNTS
from maeumnarae.services.case_management.report_import import append_rows, family_item, new_document, student_family
from maeumnarae.services.case_management.report_roles import BASIC_INFO, SUMMARY, roles_for
from maeumnarae.services.case_management.formulation_diagram import LAYOUTS, diagram_for
from maeumnarae.services.case_management.intake import detail_ids
from maeumnarae.services.case_management.report_ai import REPORTS as NAMES
from maeumnarae.services.case_management.report_editor import ReportEditor
from maeumnarae.services.case_management.templates import BUILTINS
from maeumnarae.services.language_models import INSTALL_NOTICE, installed_models, selected_model
from maeumnarae.views.journals.case_management.template_dialog import TemplateManager
from maeumnarae.views.journals.case_management.closing_tools import ClosingTools
from maeumnarae.views.journals.case_management.followup_dialog import FollowupDialog
from maeumnarae.views.journals.case_management.formulation_diagram import show_diagram
from maeumnarae.views.journals.case_management.hypotheses import Hypotheses
from maeumnarae.views.journals.case_management.references import ReferencePanel
from maeumnarae.views.journals.case_management.relationship_dialog import RelationshipDialog
from maeumnarae.views.journals.case_management.report_ai import ReportAI
from maeumnarae.views.journals.case_management.report_fields import ReportContent, ReportFields
from maeumnarae.views.journals.case_management.report_autosave import ReportAutosave
from maeumnarae.views.journals.case_management.report_history import ReportHistory
from maeumnarae.views.journals.case_management.report_import import ImportTools
from maeumnarae.views.journals.case_management.report_layout import CSS, Outline, jump, panel_button, writer_bar
from maeumnarae.views.journals.case_management.report_pdf import ReportPdfPreview
from maeumnarae.views.journals.case_management.report_review import ReviewTools
from maeumnarae.views.journals.case_management.report_position import read_position, remember, restore
from maeumnarae.views.journals.case_management.report_writing import CSS as WRITING_CSS, WRITING
from maeumnarae.views.shared.confirm_dialog import confirm_discard

MODES = {'legacy_html': '자유서식', 'structured': '항목별'}


_WRITER_KEYS = """({el}) => {
    const controller = new AbortController();
    el.writerKeys = controller;
    const options = {capture:true, signal:controller.signal};
    let composing = false, skipEscape = false;
""" + WRITING + """
    window.addEventListener('beforeunload', event => {
        if (el.hasAttribute('data-unsaved')) { event.preventDefault(); event.returnValue = ''; }
    }, options);
    window.addEventListener('compositionstart', () => composing = true, options);
    window.addEventListener('compositionend', () => composing = false, options);
    window.addEventListener('keyup', e => {
        if (e.key === 'Escape' && skipEscape) {
            skipEscape = false;
            e.stopImmediatePropagation();
        }
    }, options);
    window.addEventListener('keydown', e => {
        const save = (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey &&
            (e.code === 'KeyS' || e.key.toLowerCase() === 's');
        const escape = e.key === 'Escape';
        if ((!save && !escape) || !el.isConnected || e.defaultPrevented) return;
        if (save) e.preventDefault();
        if (composing || e.isComposing || e.keyCode === 229 || e.repeat) {
            if (escape) skipEscape = true;
            e.stopImmediatePropagation();
            return;
        }
        // Quasar의 하위 대화상자, 메뉴, 편집기 링크 입력 및 전체 화면이 먼저 처리한다.
        const top = [...document.querySelectorAll('.q-dialog')].filter(d => d.offsetWidth).at(-1);
        if (top !== el.closest('.q-dialog') || el.inert || document.fullscreenElement ||
            document.querySelector('.q-menu, .q-editor--fullscreen, .q-editor__link-editor')) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        if (save) {
            el.querySelector('.writer-save:not([disabled])')?.click();
            return;
        }
        skipEscape = true;
        if (el.exitWriting()) return;
        const pane = el.querySelector('.open-pane');
        if (pane) pane.classList.remove('open-pane');
        else el.querySelector('.writer-close')?.click();
    }, options);
}"""


def open_document(database, case, kind, student):
    reports = CaseReportRepository(database, case) if case else None
    if case and case.student_id != student.id:
        raise ValueError('학생과 상담 사례가 일치하지 않습니다.')
    editor = ReportEditor(reports, kind)
    if not editor.original and not editor.notice:
        try:
            default = CaseTemplateRepository(database).default(kind)
            form = default.form() if default else BUILTINS[kind]
            editor.data, editor.notice = new_document(database, case, form, student)
        except ValueError:
            editor.data, _ = new_document(database, case, BUILTINS[kind], student)
            editor.notice = '기본 지정을 확인할 수 없어 기본 제공 서식을 열었습니다.'
    if not reports:
        editor.draft_count = ReportDraftRepository(database, None, student=student).draft_count(kind)
    return editor


class ReportDialog:
    def __init__(self, cases, student, case, editor, active, *, on_created=None):
        self.on_created = on_created
        self.cases = cases
        self.student = student
        self.case = case
        self.editor = editor
        self.active = active
        self.generation = cases.database.session_generation
        self.saved_case = None
        self.saved_times = {}
        self.failed_source = None
        self.followups_changed = self.managing_followups = self.managing_maps = False
        self.conflict = False
        self.saving = self.confirming = False
        self.ai_open = False
        self.ai_changes = []
        self.field_error = None
        self.viewer = None
        self.baseline = {'legacy_html': editor.html, 'structured': editor.data}
        self.kind = editor.legacy.kind
        self.configure_form()
        personal = isinstance(editor.data, FormData) and editor.data.definition.template_id.startswith('user.')
        if ((self.formulation or self.closing or personal) and (editor.original or not editor.html.strip())):
            notice = editor.notice
            editor.switch('structured')
            editor.notice = notice
        position = read_position(self)
        if position:
            notice = editor.notice
            editor.switch(position['mode'])
            editor.notice = notice
            self.detailed = bool(self.detail_ids and position['detail'])
        self.initial_title = case.title if case else ''
        self.dialog = ui.dialog().props('persistent maximized')
        with self.dialog, ui.card().classes('case-writer bg-white') as self.card:
            ui.add_css(CSS + WRITING_CSS)
            # 상단 여백만 창 이동에 사용하고 입력란과 버튼은 드래그 영역 밖에 둔다.
            ui.element('div').classes('writer-top-drag pywebview-drag-region').props('aria-hidden=true')
            self.toolbar()
            self.error = ui.label().props('role=alert').classes('px-4 empty:hidden')
            with ui.element('div').classes('writer-grid'):
                with ui.element('aside').classes('outline-pane bg-white'):
                    menu = ui.column().classes('w-full gap-3')
                with ui.element('div').classes('writer-main bg-slate-50'):
                    with ui.column().classes('writer-paper w-full gap-3'):
                        self.other_changes = ui.label().classes('text-sm font-medium').props('role=status')
                        self.scope_note = ui.label(
                            '간편·상세 접수는 한 문서이며 상세 내용도 함께 저장됩니다.'
                        ).classes('text-sm text-slate-600')
                        self.imports = ImportTools(self)
                        self.body = ReportContent(editor)
                        self.body.region.classes('bg-white rounded-2xl p-5 border border-slate-200')
                with ui.element('aside').classes('reference-pane bg-white'):
                    self.references = ReferencePanel(cases.database, case, self.live, self.targets,
                                                     hypotheses=self.hypotheses if self.has_hypotheses else None)
            self.references.watch(self.body.region)
            self.outline = Outline(menu, self.body, self.input_changed)
            self.card.on('vnodeMounted', js_handler=_WRITER_KEYS)
            self.card.on('vnodeBeforeUnmount', js_handler='({el}) => el.writerKeys?.abort()')
            self.title.on_value_change(self.input_changed)
            self.show_mode()
            if position:
                restore(self, position)

    def live(self):
        return (self.active() and not self.dialog.is_deleted and not self.dialog.submitted.is_set()
                and not self.cases.database.is_locked and self.generation == self.cases.database.session_generation)

    def clear_field_error(self):
        if self.field_error is not None:
            if not self.field_error.is_deleted:
                self.field_error.delete()
            self.field_error = None
            self.error.text = ''

    def input_changed(self):
        if self.imports.writing:
            return
        self.clear_field_error()
        self.refresh()
        self.autosave.changed()

    def toolbar(self):
        with writer_bar().classes('writer-header'):
            name = NAMES[self.kind]
            student = f'{self.student.name} · {self.student.enrollment_label}'
            with ui.column().classes('writer-identity gap-0 select-none pywebview-drag-region'):
                self.heading = ui.label(name if self.case else f'새 상담 사례 · {name}').classes(
                    'text-lg font-bold truncate w-full')
                with self.heading:
                    ui.tooltip().bind_text_from(self.heading, 'text')
                ui.label(student).classes('text-sm truncate w-full text-slate-600').tooltip(student)
            self.title = ui.input(value=self.initial_title).props(
                'outlined dense prefix="* 사례명" aria-label="사례명" maxlength=200'
            ).classes('widget-field flex-1 min-w-0')
            with ui.column().classes('writer-status gap-0 text-slate-600'):
                self.state = ui.label().classes('text-sm').props('role=status')
                self.autosave = ReportAutosave(self)
                for label in (self.state, self.autosave.label):
                    label.classes('w-full truncate empty:hidden')
                    with label:
                        ui.tooltip().bind_text_from(label, 'text')
            self.preview_button = ui.button('PDF 미리보기', icon='picture_as_pdf', on_click=self.toggle_preview).props('flat')
            with ui.element('div'):
                self.save_button = ui.button('저장', icon='save', on_click=self.save).props(
                    'unelevated aria-keyshortcuts="Control+s Meta+s"').classes('writer-save')
                self.save_hint = ui.tooltip()
            self.close_button = ui.button('닫기', icon='close', color=None, on_click=self.close).props(
                'flat').classes('writer-close')
        with writer_bar():
            panel_button('목차', 'format_list_bulleted', 'outline-pane')
            self.mode_bar = ui.row().classes('writer-modes gap-1 items-center no-wrap')
            self.mode_buttons()
            self.review = ReviewTools(self)
            ui.space().classes('pywebview-drag-region')
            self.undo_ai_button = ui.button('AI 적용 취소', icon='undo', on_click=self.undo_ai).props('flat dense')
            if self.kind == 'formulation':
                self.diagram_button = ui.button('도식 보기', icon='account_tree', on_click=self.open_diagram).props(
                    'flat dense')
            with ui.element('div'):
                if self.kind == 'closing':
                    self.followup_button = tool = ui.button('추수 상담 관리', icon='event_repeat',
                                                            on_click=self.open_followups)
                else:
                    self.maps_button = tool = ui.button('생태도', icon='hub', on_click=self.open_maps)
                tool.props('flat dense').set_enabled(self.case is not None)
                ui.tooltip('사례를 먼저 저장해 주세요.').bind_visibility_from(tool, 'enabled', backward=lambda v: not v)
            with ui.button('더보기', icon='more_horiz', color=None).props('flat dense'):
                with ui.menu().props('auto-close anchor="bottom right" self="top right"').classes(
                        'writer-more column no-wrap p-2 gap-1') as self.more:
                    ui.button('서식 관리', icon='tune', on_click=self.templates).props('flat align=left')
                    with ui.element('div'):
                        self.ai_button = ui.button('로컬 AI 초안', icon='auto_awesome', on_click=self.open_ai).props(
                            'flat align=left').classes('w-full')
                        self.ai_hint = ui.tooltip()
                    ui.separator()
                    self.history = ReportHistory(self, MODES)
                ui.badge('임시본').props('floating').bind_visibility_from(self.history.recovery, 'visible')
            panel_button('참고자료', 'library_books', 'reference-pane')

    def configure_form(self):
        data = self.editor.data
        form = data.definition if isinstance(data, FormData) else None
        self.roles = roles_for(form)
        self.formulation = 'approach' in self.roles
        self.closing = bool(form and form.kind == 'closing' and self.roles)
        self.has_hypotheses = bool(form and form.kind == 'formulation'
                                   and any(f.type == 'hypotheses' for f in form.fields()))
        self.automatic = {key: data.values[key] for role, key in self.roles.items()
                          if not self.editor.original and role in BASIC_INFO | SUMMARY | {'family_members'}
                          and key in data.values}
        self.detail_ids = detail_ids(data)
        self.detailed = bool(self.detail_ids and self.detail_ids.intersection(data.values))

    def mode_buttons(self):
        self.mode_bar.clear()
        with self.mode_bar:
            self.modes = {}
            modes = MODES
            if self.detail_ids:
                modes = {'legacy_html': '자유 서술', 'simple': '간편 접수', 'detail': '상세 접수'}
            elif self.formulation or self.closing:
                modes = {'legacy_html': '자유 서술', 'structured': '종결보고서 서식' if self.closing else '사례개념화 서식'}
            elif isinstance(self.editor.data, FormData):
                form = self.editor.data.definition
                modes = {'legacy_html': '자유서식', 'structured': f'{form.name} · v{form.template_version}'}
            for key, name in modes.items():
                with ui.element('div').classes('min-w-0 max-w-64'):
                    self.modes[key] = ui.button(name, on_click=lambda k=key: self.switch(k)).props(
                        'dense flat no-caps').classes('max-w-full')
                    unavailable = key == 'structured' and self.editor.data is None
                    ui.tooltip('항목별 서식을 불러올 수 없습니다.' if unavailable else name)

    def can_select(self):
        return (not self.editor.original and isinstance(self.editor.data, FormData)
                and not self.changed('structured') and 'structured' not in self.autosave.drafts)

    async def templates(self):
        if not self.live() or self.saving or self.confirming:
            return
        with self.card:
            manager = TemplateManager(self.cases.database, kind=self.kind, selectable=self.can_select(), active=self.live)
        form = await manager.open()
        if form and self.live():
            await self.select_form(form)

    async def select_form(self, form):
        if (not self.live() or self.saving or self.confirming or form.kind != self.kind
                or not self.can_select() or not self.body.capture()):
            return
        self.confirming = True
        try:
            async with self.autosave.lock:
                data, notice = await run.io_bound(new_document, self.cases.database, self.case, form, self.student)
                if self.live() and self.can_select() and self.body.capture():
                    self.baseline['structured'] = data
                    self.editor.switch('structured')
                    self.editor.notice = notice
                    self.replace_form(data)
                    self.body.show()
                    self.show_mode()
        except (DatabaseError, ValueError):
            if self.live():
                self.error.text = '서식을 열지 못했습니다. 작성한 내용은 유지됩니다.'
        finally:
            self.confirming = False

    def replace_form(self, data):
        self.editor.data = data
        self.configure_form()
        self.mode_buttons()
        self.references.hypotheses = self.hypotheses if self.has_hypotheses else None
        self.references.home()

    def apply_ai(self, values):
        targets = self.targets()
        if self.editor.mode == 'structured':
            self.editor.data.updated({**self.body.content.changes(), **values})
        elif len(values['body']) > MAX_TEXT:
            raise ValueError
        batch = {key: (targets[key][1], targets[key][1].value, value) for key, value in values.items()}
        for control, _, value in batch.values():
            control.value = value
        self.ai_changes.append(batch)
        del self.ai_changes[:-10]
        self.refresh()

    def undo_ai(self):
        if not self.live() or self.saving or self.confirming or self.ai_open or not self.ai_changes:
            return
        targets = self.targets()
        batch = self.ai_changes[-1]
        if any(key not in targets or targets[key][1] is not control or control.value != after
               for key, (control, _, after) in batch.items()):
            ui.notify('적용 후 수정했거나 편집 화면이 바뀌어 내용을 유지했습니다.', type='warning')
            return
        self.ai_changes.pop()
        for control, before, _ in batch.values():
            control.value = before
        self.refresh()

    async def open_ai(self):
        if not self.live() or not self.case or self.saving or self.confirming or self.ai_open or not self.targets():
            return
        self.ai_open = True
        try:
            try:
                ready = await run.io_bound(lambda: installed_models().get(selected_model(), False))
            except OSError:
                ready = False
            if not self.live() or not self.targets():
                return
            if not ready:
                ui.notify(INSTALL_NOTICE, type='warning')
                return
            with self.card:
                screen = ReportAI(self)
            try:
                screen.dialog.open()
                await screen.page()
                await screen.dialog.submitted.wait()
            finally:
                screen.close()
                if not screen.dialog.is_deleted:
                    screen.dialog.delete()
        finally:
            self.ai_open = False

    async def open_maps(self):
        if not self.live() or not self.case or self.saving or self.confirming or self.managing_maps:
            return
        self.managing_maps = True
        with self.card:
            screen = RelationshipDialog(self.cases.database, self.case, self.live)
        try:
            await screen.load()
            if self.live():
                await screen.dialog
        finally:
            self.managing_maps = False
            if not screen.dialog.is_deleted:
                screen.dialog.delete()

    async def open_followups(self):
        if not self.live() or not self.case or self.managing_followups or self.saving or self.confirming:
            return
        self.managing_followups = True
        with self.card:
            screen = FollowupDialog(self.cases.database, self.case, self.live)
        try:
            await screen.load()
            if self.live() and await screen.dialog and self.live():
                self.followups_changed = True
        finally:
            self.managing_followups = False
            if not screen.dialog.is_deleted:
                screen.dialog.delete()

    def changed(self, source):
        current = self.editor.html if source == 'legacy_html' else self.editor.data
        return (current != self.baseline[source] or self.editor.reviews[source] != self.editor.saved_review(source) or
                (source == self.editor.source and self.body.pending()))

    def unsaved(self):
        names = ['사례명'] if self.title.value != self.initial_title else []
        for key, name in MODES.items():
            if self.changed(key):
                names.append(name)
        return names

    def refresh(self):
        if not self.live():
            return
        if self.editor.review.state == 'complete' and self.body.pending():
            self.editor.recheck()
            with self.card:
                ui.notify('완료한 보고서의 내용이 바뀌어 검토 필요로 변경했습니다.', type='info')
        dirty = self.unsaved()
        source = self.editor.source
        self.review.refresh(MODES[source] in dirty)
        other = 'structured' if source == 'legacy_html' else 'legacy_html'
        other_dirty = MODES[other] in dirty
        self.other_changes.set_visibility(other_dirty)
        self.other_changes.text = f'{MODES[other]}에 저장하지 않은 내용이 있습니다.'
        for key, button in self.modes.items():
            pending = other_dirty and (key == 'legacy_html') == (other == 'legacy_html')
            if pending != ('data-pending' in button.props):
                button.props.set_bool('data-pending', pending)
        if self.failed_source == source and not self.error.text:
            self.failed_source = None
        if self.failed_source == source:
            self.state.text = '저장 실패'
        elif MODES[source] in dirty and other_dirty:
            self.state.text = '두 서식 모두 미저장'
        elif MODES[source] in dirty or '사례명' in dirty:
            self.state.text = '미저장 변경사항'
        elif source in self.saved_times:
            self.state.text = f'{self.saved_times[source]:%H:%M} 저장됨'
        elif other_dirty:
            self.state.text = f'{MODES[other]} 미저장'
        else:
            self.state.text = '변경사항 없음'
        # 같은 값을 다시 지정하면 단축키 스크립트를 포함한 카드 전체가 매번 전송된다.
        if bool(dirty) != ('data-unsaved' in self.card.props):
            self.card.props.set_bool('data-unsaved', bool(dirty))
        self.history.keep.set_visibility(bool(dirty))
        if self.kind == 'formulation':
            supported = self.formulation and self.editor.source == 'structured'
            if supported:
                view = self.body.content
                approach = (view.controls[self.roles['approach']].value if isinstance(view, ReportFields)
                            else self.editor.data.values.get(self.roles['approach']))
                supported = approach in LAYOUTS
            self.diagram_button.set_visibility(supported)
        self.outline.refresh()
        self.imports.tracker.refresh()
        self.references.refresh_targets()
        if self.ai_changes and any(c.is_deleted for c, _, _ in self.ai_changes[-1].values()):
            self.ai_changes.clear()
        self.undo_ai_button.set_visibility(bool(self.ai_changes))
        self.ai_button.set_enabled(self.case is not None and bool(self.targets()))
        if not self.case:
            self.ai_hint.text = '사례를 먼저 저장해 주세요.'
        elif not self.ai_button.enabled:
            self.ai_hint.text = '작성 화면에서 글을 입력할 수 있는 항목이 필요합니다.'
        else:
            self.ai_hint.text = '작성할 항목과 참고할 자료를 직접 선택합니다.'

    def show_mode(self, *, rebuild=True):
        self.clear_field_error()
        mode = self.editor.mode
        readonly = mode == 'preview' or (mode == 'structured' and isinstance(self.editor.data, ReportData))
        active = self.editor.source
        self.scope_note.set_visibility(bool(self.detail_ids and active == 'structured'))
        if self.detail_ids:
            if active == 'structured':
                active = 'detail' if self.detailed else 'simple'
        for key, button in self.modes.items():
            selected = active == key
            button.classes(remove='app-primary-soft')
            if selected:
                button.classes(add='app-primary-soft')
            button.props(f'aria-pressed={str(selected).lower()}')
            button.set_enabled(key != 'structured' or self.editor.data is not None)
        preview = mode == 'preview'
        self.preview_button.text = '작성 화면' if preview else 'PDF 미리보기'
        self.preview_button.props('icon=edit' if preview else 'icon=picture_as_pdf')
        if readonly:
            self.save_hint.text = '작성 화면에서 저장해 주세요.' if preview else '읽기 전용 서식입니다.'
        else:
            self.save_hint.text = '현재 서식 저장 (Ctrl+S 또는 ⌘S)'
        for control in (self.title, self.save_button):
            control.set_enabled(not readonly)
        if self.detail_ids and isinstance(self.body.content, ReportFields):
            self.body.content.hidden_ids = set() if self.detailed else self.detail_ids
            self.body.content.refresh_visibility()
        self.imports.bind(self.body.content)
        if rebuild:
            self.outline.build()
            self.review.bind()
            self.references.set_fields(self.body.content)
            if isinstance(self.body.content, ReportFields):
                if 'family_members' in self.roles:
                    with self.body.content.groups[self.roles['family_members']]:
                        ui.button('학생 가족 정보 불러오기', icon='file_download', on_click=self.import_family).props(
                            'flat dense').tooltip('이름과 관계가 같은 구성원은 유지하고 새 구성원만 추가합니다.')
                if self.closing:
                    if 'outcomes' in self.roles:
                        self.body.content.controls[self.roles['outcomes']].sessions = self.history.load_sessions
                    self.tools = ClosingTools(self, self.body.content)
                for control in self.body.content.controls.values():
                    if isinstance(control, Hypotheses):
                        control.open_source = self.references.open_source
                if self.formulation:
                    self.body.content.controls[self.roles['approach']].on_value_change(self.references.check_links)
                if self.has_hypotheses and any(row.links for row in self.hypotheses().values()):
                    ui.timer(0.1, self.references.check_links, once=True)
        self.refresh()

    async def import_family(self):
        view = self.body.content
        if not self.live() or self.saving or self.confirming or not isinstance(view, ReportFields) or 'family_members' not in self.roles:
            return
        try:
            student = await run.io_bound(student_family, self.cases.database, self.student)
        except DatabaseError as error:
            if self.live() and self.body.content is view:
                self.error.text = str(error)
            return
        if not self.live() or self.body.content is not view or self.saving or self.confirming:
            return
        table = view.controls[self.roles['family_members']]
        key = self.roles['family_members']
        item = family_item(student)
        rows = append_rows('family_members', table.value, item.value)
        count = len(rows) - len(table.value)
        if not count:
            ui.notify('추가할 가족 구성원이 없습니다. 학생 관리에서 가족 정보를 확인해 주세요.')
            return
        try:
            self.imports.write({key: rows}, items={key: item}, append={key})
        except ValueError:
            self.error.text = '가족 정보가 표의 입력 한도를 초과했습니다. 열과 글자 수 설정을 확인하세요.'
            return
        ui.notify(f'가족 구성원 {count}명을 추가했습니다.')

    def open_diagram(self):
        if not self.live() or self.saving or self.confirming or self.editor.source != 'structured':
            return
        try:
            data = self.body.snapshot('structured').data
        except ValueError:
            self.error.text = '입력 형식과 길이를 확인해 주세요. 작성한 내용은 유지됩니다.'
            return
        diagram = diagram_for(data)
        if diagram:
            with self.card:
                show_diagram(diagram, self.live)
        else:
            ui.notify('도식에 표시할 내용을 먼저 작성해 주세요.')

    def toggle_preview(self):
        if self.viewer:
            self.viewer.close()
            return
        if not self.live() or self.saving or self.confirming:
            return
        if not self.body.capture():
            self.error.text = self.body.message.text
            return
        # 이전 읽기 전용 서식은 저장용 모델로 변환하지 않는다.
        readonly = self.editor.source == 'structured' and isinstance(self.editor.data, ReportData)
        report = self.editor.original if readonly else self.editor.for_save()
        with self.card:
            self.viewer = ReportPdfPreview(self, report)
        self.error.text = ''
        self.editor.switch('preview')
        self.show_mode(rebuild=False)

    def switch(self, mode):
        if not self.live() or self.saving or self.confirming or self.editor.mode == mode:
            return
        if mode == 'preview':
            self.toggle_preview()
            return
        if self.viewer:
            self.viewer.close()
            if self.editor.mode == mode:
                return
        if mode in ('simple', 'detail'):
            rebuild = self.editor.mode != 'structured'
            if rebuild and not self.body.switch('structured'):
                self.error.text = self.body.message.text
                return
            self.detailed = mode == 'detail'
            self.error.text = ''
            self.show_mode(rebuild=rebuild)
            return
        if self.body.switch(mode):
            self.error.text = ''
            self.show_mode()
        else:
            self.error.text = self.body.message.text

    def hypotheses(self):
        view = self.body.content
        if not isinstance(view, ReportFields):
            return {}
        return {row.region.id: row for key, control in view.controls.items()
                if isinstance(control, Hypotheses) and view.groups[key].visible for row in control.rows}

    def targets(self):
        if self.editor.mode == 'preview':
            return {}
        if self.editor.mode == 'legacy_html':
            return {'body': ('보고서 본문', self.body.content, 'rich_text')}
        view = self.body.content
        if not isinstance(view, ReportFields):
            return {}
        targets = {f.id: (f.label, view.controls[f.id], f.type) for _, fields in view.form.ordered() for f in fields
                   if view.groups[f.id].visible and f.type in ('text', 'multiline', 'rich_text')}
        primary = self.roles.get('presenting_problem')
        if self.detail_ids and primary in targets:
            return {primary: targets[primary], **targets}
        if self.closing:
            return {key: item for key, item in targets.items() if item[2] == 'multiline'}
        return targets

    async def finish(self):
        self.card.props('inert')
        await remember(self)
        if self.live():
            self.dialog.submit(self.saved_case)

    async def close(self):
        if not self.live() or self.saving or self.confirming:
            return
        self.confirming = True
        try:
            names = self.unsaved()
            if names and not await confirm_discard(f'{", ".join(names)}의 저장하지 않은 변경 내용을 버릴까요?'):
                return
            if self.live():
                await self.autosave.discard()
                if self.live():
                    await self.finish()
        except (DatabaseError, OSError):
            if self.live():
                self.error.text = '임시본을 폐기하지 못했습니다. 변경 내용을 확인해 주세요.'
        finally:
            self.confirming = False

    async def keep_and_close(self):
        if not self.live() or self.saving or self.confirming:
            return
        self.confirming = True
        self.card.props('inert')
        try:
            if await self.autosave.flush() and self.live() and self.autosave.first is None:
                await self.finish()
        finally:
            self.confirming = False
            if self.live():
                self.card.props(remove='inert')

    async def save(self):
        if not self.live() or self.saving or self.confirming or not self.save_button.enabled:
            return
        self.saving = True
        self.failed_source = None
        self.clear_field_error()
        self.card.props('inert')
        target = None
        try:
            async with self.autosave.lock:
                if self.live():
                    target = await self._save()
                    if self.live() and self.error.text:
                        self.failed_source = self.editor.source
        finally:
            self.saving = False
            if self.live():
                self.card.props(remove='inert')
                self.refresh()
                if target is not None:
                    jump(target)

    def show_field_error(self, key, reason):
        self.error.text = reason
        group = self.body.content.groups[key]
        with group:
            self.field_error = ui.label(reason).props('role=alert').classes('text-sm')
            self.field_error.move(group, 1)
        return group

    async def _save(self):
        self.error.text = ''
        if isinstance(self.body.content, ReportFields):
            problem = self.body.content.score_problem(self.baseline['structured'])
            if problem:
                return self.show_field_error(*problem)
        if not self.body.capture():
            self.error.text = self.body.message.text
            if isinstance(self.body.content, ReportFields):
                problem = self.body.content.first_error()
                if problem:
                    self.body.message.text = self.editor.notice
                    return self.show_field_error(*problem)
            return
        source = self.editor.source
        title = self.title.value or ''
        if not title.strip() or len(title) > 200:
            self.error.text = '사례명을 1~200자로 입력해 주세요.'
            return self.title
        if self.closing and source == 'structured':
            values = {k: self.editor.data.values[fid] for k, fid in self.roles.items() if fid in self.editor.data.values}
            if values.get('started_on') and values.get('closed_on') and values['started_on'] > values['closed_on']:
                return self.show_field_error(self.roles['closed_on'], '상담 종결일은 시작일과 같거나 이후여야 합니다.')
            for key in COUNTS:
                if isinstance(values.get(key), float) and not values[key].is_integer():
                    return self.show_field_error(self.roles[key], '상담 시간과 횟수는 정수로 입력하세요.')
            if not self.editor.original and 'case_title' in self.roles and 'case_title' not in values:
                self.body.content.controls[self.roles['case_title']].value = title.strip()
                if not self.body.capture():
                    self.error.text = self.body.message.text
                    return
        drafts = self.autosave.drafts
        other = next((d for mode, d in drafts.items() if mode != source), None)
        drop_other = bool(other and not self.changed(other.format))
        if (source not in drafts and not drop_other and self.case and self.initial_title == title and not self.changed(source)
                and (source == 'legacy_html' or self.editor.original)):
            self.refresh()
            ui.notify('현재 문서에 저장할 변경 내용이 없습니다.')
            return
        self.state.text = '저장 중…'
        try:
            value = self.editor.for_save()
            saved, report = await run.io_bound(self.cases.save_document, self.student, title, value,
                                               expected=self.case, revision=self.editor.revision,
                                               generation=self.generation, draft=drafts.get(source),
                                               other_draft=other, drop_other=drop_other,
                                               note=VersionNote(change_reason=self.history.reason.value or '',
                                                                counseling_id=self.history.session.value))
            if not self.live():
                return
            first_save = self.case is None
            self.case = self.saved_case = saved
            self.saved_times[source] = datetime.now(KST)
            self.initial_title = saved.title
            if self.title.value == title:
                self.title.value = saved.title
            self.editor.saved(report)
            if source == 'structured':
                self.automatic.clear()
                self.imports.forget()
            self.baseline[source] = self.editor.html if source == 'legacy_html' else report.data
            self.autosave.committed(source, first_save, drop_other)
            self.history.committed()
            if first_save:
                self.heading.text = NAMES[self.kind]
                if self.kind == 'closing':
                    self.followup_button.enable()
                if self.kind in ('intake', 'formulation'):
                    self.maps_button.enable()
                if self.on_created:
                    self.on_created(saved)
                self.references.reset(self.cases.database, saved)
                self.imports.bind(self.body.content)
                if self.closing and source == 'structured':
                    for region in self.body.content.actions.values():
                        region.clear()
                    self.tools = ClosingTools(self, self.body.content)
        except DatabaseError as error:
            if self.live():
                self.conflict = isinstance(error, ConflictError)
                self.error.text = f'{error} 작성한 내용은 유지됩니다.'
        except (ValueError, OSError):
            if self.live():
                self.error.text = '저장하지 못했습니다. 입력 형식과 길이, 저장 공간을 확인해 주세요. 작성한 내용은 유지됩니다.'
