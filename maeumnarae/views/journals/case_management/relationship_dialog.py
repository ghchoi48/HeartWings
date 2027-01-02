"""학생 관리에서는 가계도를, 상담 사례에서는 생태도를 편집한다."""

from nicegui import run, ui
from pydantic import ValidationError

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.models import Student
from maeumnarae.core.relationship_maps import (
    CENTER, CENTERS, DIRECTION, KINSHIP, LIFE, QUALITY, RESOURCES, STRENGTH, SYMBOLS, TIES, TITLES,
    Ecomap, FamilyLink, Genogram, Member, Resource, ResourceLink,
)
from maeumnarae.repositories.journals.diagram_repo import DiagramRepository, StudentGenogramRepository
from maeumnarae.services.case_management.relationship_maps import (
    EMOTION_KEY, FAMILY_KEY, FLOW_KEY, PORTS, MapEditor, connection, details, joined, names, overlaps, positions, snap,
)
from maeumnarae.services.case_management.ecomap import resource_position
from maeumnarae.services.case_management.genogram import relative_position
from maeumnarae.views.journals.case_management.formulation_diagram import CSS as VIEW_CSS
from maeumnarae.views.journals.case_management.relationship_canvas import CSS as MAP_CSS, ECO_KEY
from maeumnarae.views.journals.case_management.relationship_x6 import RelationshipX6
from maeumnarae.views.shared.confirm_dialog import confirm_discard


RELATIVES = dict(parent='부모', married='배우자', child='자녀', sibling='형제자매')


def field(control):
    return control.props('outlined dense').classes('w-full min-w-0')


def choice(label, options, value):
    return field(ui.select(options, label=label, value=value))


def error_text(error):
    if isinstance(error, ValidationError):
        reason = error.errors(include_input=False)[0].get('ctx', {}).get('error')
        return str(reason) if reason else '입력 형식이나 도식 크기를 확인하세요. 구성원·자원은 100개, 연결은 400개까지입니다.'
    return str(error)


class RelationshipDialog:
    def __init__(self, database, owner, active):
        self.student = owner if isinstance(owner, Student) else None
        if self.student:
            self.kind = 'genogram'
            self.repo = StudentGenogramRepository(database, owner)
        else:
            self.kind = 'ecomap'
            self.repo = DiagramRepository(database, owner)
        self.active = active
        self.busy = False
        self.editor = self.popup = self.graph = None
        self.checking = False
        self.selected = self.keys = ()
        self.draft = self.collapsed = False
        self.panel_apply = None
        self.dialog = ui.dialog().props('persistent')
        with self.dialog, ui.card().classes('formulation-map relationship-map p-0') as self.card:
            self.card.classes('diagram-dialog')
            ui.add_css(VIEW_CSS + MAP_CSS)
            self.card.on('vnodeMounted', js_handler='''({el}) => {
                el.leave = e => {
                    if (el.hasAttribute('data-unsaved') || el.querySelector('[data-pending]')) {
                        e.preventDefault(); e.returnValue='';
                    }
                };
                window.addEventListener('beforeunload',el.leave);
            }''')
            self.card.on('vnodeBeforeUnmount', js_handler='({el}) => window.removeEventListener("beforeunload",el.leave)')
            with ui.row().classes('map-bar map-head'):
                ui.label(TITLES[self.kind]).classes('diagram-title')
                ui.label(owner.name if self.student else owner.title).classes('grow min-w-0 max-w-52 truncate')
                ui.space()
                self.state = ui.label().classes('text-sm').props('role=status')
                self.save_button = ui.button('도식 저장', icon='save', on_click=self.save)
                ui.button('닫기', on_click=self.close, color=None).props('flat')
            with ui.row().classes('map-bar map-tools') as self.tools:
                self.add = ui.button('구성원 추가', icon='add', on_click=self.node).props('outline dense')
                self.connect = ui.button('관계 연결', icon='link', on_click=self.connect_selected).props('outline dense')
                self.import_button = ui.button('가족 정보 불러오기', icon='file_download', on_click=self.import_family).props('flat dense')
                self.center_button = ui.button('중심 변경', on_click=self.center).props('flat dense')
                ui.space()
                self.undo = ui.button(icon='undo', on_click=lambda: self.history(False)).props(
                    'flat round dense aria-label="실행 취소"').tooltip('실행 취소')
                self.redo = ui.button(icon='redo', on_click=lambda: self.history(True)).props(
                    'flat round dense aria-label="다시 실행"').tooltip('다시 실행')
                if not self.student:
                    self.group_resources = ui.checkbox('유형별로 모으기', value=True).props('dense').tooltip(
                        '자동 정렬할 때 같은 종류의 자원을 가까이 놓습니다. 거리는 관계 강도를 뜻하지 않습니다.')
                self.arrange_button = ui.button('자동 정렬', icon='auto_awesome_motion', on_click=self.arrange).props('flat dense').tooltip(
                    '모든 위치를 다시 정렬합니다. 실행 취소로 이전 위치로 돌아갈 수 있습니다.')
                self.panel_button = ui.button('속성', icon='view_sidebar', on_click=self.toggle_panel).props('flat dense')
            self.message = ui.label().classes('px-4 text-negative empty:hidden').props('role=alert')
            with ui.element('div').classes('map-workspace flex flex-nowrap flex-1 w-full') as self.workspace:
                self.view = ui.element('div').classes('map-stage flex flex-1 min-w-0')
                with ui.element('aside').classes('map-side').props('aria-label="선택 항목 속성"') as self.side:
                    with ui.row().classes('items-center flex-nowrap w-full px-4 py-2'):
                        self.side_title = ui.label().classes('font-bold text-lg grow truncate')
                        self.fold = ui.button(icon='chevron_right', on_click=self.toggle_panel).props(
                            'flat round dense aria-label="속성 접기"').tooltip('속성 접기')
                    with ui.column().classes('map-scroll'):
                        if self.student:
                            with ui.row().classes('map-context') as self.family_tools:
                                self.selection_name = ui.label().classes('w-full font-bold truncate')
                                self.quick = [ui.button(title+' 추가', on_click=lambda r=role: self.add_relative(r)).props(
                                    'flat dense') for role, title in RELATIVES.items()]
                                self.emotion_button = ui.button('정서 관계', on_click=self.emotion_form).props('outline dense')
                                self.group_button = ui.button('동거 집단', on_click=self.household_form).props('outline dense')
                        else:
                            with ui.row().classes('map-context') as self.flow_tools:
                                self.flow_label = ui.label().classes('text-sm font-bold w-full break-words')
                                self.reverse = ui.button('방향 반전', icon='swap_horiz',
                                                         on_click=self.reverse_flow).props('outline dense')
                        self.properties = ui.column().classes('w-full flex-nowrap gap-3')
                    self.panel_footer = ui.row().classes('map-footer')
                self.side.set_visibility(False)
            if not self.student:
                with ui.row().classes('map-bar map-presets') as self.resource_tools:
                    ui.label('빠른 추가').classes('text-sm font-bold')
                    for category in ('family', 'school', 'friend', 'teacher', 'counseling', 'leisure'):
                        ui.button(RESOURCES[category], icon='add', on_click=lambda c=category: self.quick_resource(c)).props(
                            'flat dense')
                self.resource_tools.set_visibility(False)
            self.listing = ui.column().classes('map-list w-full flex-nowrap px-6 py-4 gap-3')
            self.listing.set_visibility(False)
            with ui.row().classes('map-bar map-bottom'):
                self.toggle = ui.button('글 목록', icon='list', on_click=self.toggle_list).props('flat dense')
                self.legend_button = ui.button('범례', icon='expand_less', on_click=self.toggle_legend).props(
                    'flat dense aria-expanded=false')
                self.hint = ui.label().classes('grow text-sm map-hint')
                with ui.row().classes('items-center gap-2 flex-nowrap') as self.graph_tools:
                    self.grid = ui.checkbox('격자', value=True, on_change=lambda e: self.graph.run_method(
                        'showGrid', e.value)).props('dense')
                    self.locate = ui.button(icon='center_focus_strong', on_click=lambda: self.graph.run_method(
                        'command', 'center')).props('flat round dense aria-label="선택 항목 중심으로 이동"').tooltip('선택 항목 중심으로 이동')
                    for icon, delta, label in [('remove', -.2, '축소'), ('add', .2, '확대')]:
                        ui.button(icon=icon, on_click=lambda d=delta: self.graph.zoom(d)).props(
                            f'flat round dense aria-label="{label}"').tooltip(label)
                    ui.button('전체 보기', icon='fit_screen', on_click=lambda: self.graph.fit()).props('flat dense')
                self.graph_tools.set_visibility(False)
            with ui.element('div').classes('map-legend px-4 py-2 w-full') as self.legend:
                self.legend.set_visibility(False)
                if self.student:
                    legend = FAMILY_KEY + '\n' + EMOTION_KEY
                else:
                    ui.html(ECO_KEY)
                    legend = FLOW_KEY
                ui.label(legend + '   ·   보고서와 별도로 저장합니다.')
            ui.timer(.3, self.watch)

    def live(self):
        return (not self.dialog.is_deleted and not self.dialog.submitted.is_set() and self.active()
                and self.repo.generation == self.repo.database.session_generation and not self.repo.database.is_locked)

    def watch(self):
        if not self.live() and not self.dialog.is_deleted:
            if self.popup and not self.popup.is_deleted:
                self.popup.delete()
            self.dialog.submit(False)

    @property
    def dirty(self):
        return self.draft or (self.editor and self.editor.data != self.editor.saved)

    def ready(self):
        return self.live() and not self.busy and self.popup is None and self.editor is not None

    async def discard(self):
        if not self.dirty:
            return True
        return await confirm_discard(f'{TITLES[self.kind]}에 저장하지 않은 변경을 버릴까요?')

    async def settled(self):
        if self.checking or self.busy or not self.live() or self.popup:
            return False
        if not self.graph or not self.dialog.value or not self.graph.visible or self.listing.visible:
            return True
        self.checking = True
        self.card.props('inert')
        try:
            if not await self.graph.settled():
                if self.live():
                    self.message.text = '도식 변경을 확인한 뒤 다시 시도하세요.'
                return False
            return self.ready()
        finally:
            self.checking = False
            if self.live():
                self.card.props(remove='inert')

    async def close(self):
        if not await self.settled():
            return
        self.busy = True
        try:
            if await self.discard() and self.live():
                self.dialog.submit(False)
        finally:
            self.busy = False

    async def load(self):
        if self.busy or not self.live() or self.popup or self.editor:
            return
        self.busy = True
        try:
            record = await run.io_bound(self.repo.get, self.kind)
            if self.live():
                self.revision = record.revision if record else 0
                self.editor = MapEditor(record.data if record else (Genogram() if self.student else Ecomap()))
                with self.view:
                    self.graph = RelationshipX6(self.editor, editable=True, ready=self.graph_ready,
                                                on_selection=self.selection_changed,
                                                on_move=lambda *_: self.refresh(), on_action=self.graph_action)
                    self.graph.on('failed', self.show_list_on_failure)
                self.graph_tools.set_visibility(True)
                self.refresh()
        except DatabaseError as error:
            if self.live():
                if not self.editor:
                    self.save_button.disable()
                    self.tools.set_visibility(False)
                self.message.text = str(error)
        finally:
            self.busy = False

    async def save(self):
        if not self.ready() or not await self.settled() or not self.dirty:
            return
        if self.draft and not self.commit_panel():
            return
        if not self.dirty:
            return
        self.busy = True
        self.card.props('inert')
        try:
            saved = await run.io_bound(self.repo.save, self.editor.data, revision=self.revision)
            if self.live():
                self.editor.saved = saved.data
                self.revision = saved.revision
                self.refresh()
        except (DatabaseError, ValueError, OSError) as error:
            if self.live():
                self.message.text = str(error) if isinstance(error, DatabaseError) else '저장하지 못했습니다. 입력과 저장 공간을 확인하세요.'
        finally:
            self.busy = False
            if self.live():
                self.card.props(remove='inert')

    def refresh(self, *, fit=False):
        data = self.editor.data
        family = isinstance(data, Genogram)
        self.add.text = '구성원 추가' if family else '자원 추가'
        self.connect.set_enabled(len(data.nodes) >= (2 if family else 1))
        self.undo.set_enabled(bool(self.editor.past))
        self.redo.set_enabled(bool(self.editor.future))
        self.save_button.set_enabled(self.dirty)
        self.card.props.set_bool('data-unsaved', self.dirty)
        self.state.text = '미저장' if self.dirty else (f'저장됨 · {self.revision}판' if self.revision else '새 도식')
        self.message.text = ''
        self.selection_changed(self.keys)
        self.hint.text = '연결점을 끌어 관계 만들기  ·  Shift+클릭으로 여러 항목 선택'
        if self.graph:
            self.graph.sync(fit=fit)
        self.listing.clear()
        if self.listing.visible:
            self.render_list(data)

    def toggle_list(self):
        if not self.ready():
            return
        show = not self.listing.visible
        self.listing.set_visibility(show)
        if show:
            self.graph.run_method('selectKey', None)
        for control in (self.workspace, self.view, self.hint):
            control.set_visibility(not show)
        self.graph_tools.set_visibility(not show and self.graph.visible)
        self.toggle.text = '그림 보기' if show else '글 목록'
        self.toggle.set_icon('account_tree' if show else 'list')
        self.refresh()

    def show_list_on_failure(self):
        if self.graph_ready():
            self.toggle_list()
            self.toggle.set_visibility(False)
            self.message.text = '그림을 열 수 없어 글 목록으로 전환했습니다.'

    def quick_resource(self, category):
        if not self.graph_ready():
            return
        try:
            point = resource_position(self.editor.data)
        except ValueError as error:
            self.message.text = str(error)
            return
        self.node(position=point, category=category)

    def toggle_legend(self):
        show = not self.legend.visible
        self.legend.set_visibility(show)
        self.legend_button.set_icon('expand_more' if show else 'expand_less')
        self.legend_button.props(f'aria-expanded={str(show).lower()}')

    def toggle_panel(self):
        self.collapsed = not self.collapsed
        self.show_panel()

    def show_panel(self):
        show = bool(self.keys) and not self.listing.visible
        self.panel_button.set_visibility(show)
        self.panel_button.props(f'aria-expanded={str(not self.collapsed).lower()}')
        self.panel_button.text = '속성 열기' if self.collapsed else '속성 접기'
        self.side.set_visibility(show and not self.collapsed)

    def connect_selected(self):
        labels = names(self.editor.data)
        keys = [k for k in self.keys if k in labels]
        if len(keys) == 2:
            for edge in self.editor.data.links:
                if {edge.start, edge.end} == set(keys):
                    self.graph.run_method('selectKey', edge.id)
                    self.selection_changed((edge.id,))
                    return
        self.link(endpoints=(keys[0], keys[1] if len(keys) == 2 else None) if keys else None)

    def selection_changed(self, keys):
        if self.draft:
            return
        data = self.editor.data
        records = {item.id: item for item in (*data.nodes, *data.links)}
        labels = names(data)
        self.keys = tuple(k for k in keys if k in records or k in labels)
        if self.listing.visible:
            self.keys = ()
        single = self.keys[0] if len(self.keys) == 1 else None
        self.show_panel()
        self.locate.set_visibility(bool(self.keys))
        self.add.set_visibility(not self.keys)
        self.import_button.set_visibility(not self.keys)
        self.arrange_button.set_visibility(not self.keys)
        self.connect.set_visibility(len(labels) > 1 and len(self.keys) <= 2 and all(k in labels for k in self.keys))
        self.center_button.set_visibility(not self.student and not self.keys)
        if self.student:
            self.select_members(self.keys)
        else:
            self.group_resources.set_visibility(not self.keys)
            self.select_flow(self.keys)
        self.properties.clear()
        self.panel_footer.clear()
        self.panel_apply = None
        if not self.keys:
            return
        if single == CENTER:
            self.side_title.text = '생태도 중심'
            with self.properties:
                ui.label(labels[CENTER]).classes('text-lg font-bold')
                ui.button('중심 변경', on_click=self.center).props('outline')
        elif single:
            self.handle_input({'key': single})
        else:
            self.side_title.text = f'{len(self.keys)}개 선택'
            with self.properties:
                ui.label('선택한 항목을 함께 이동할 수 있습니다.').classes('text-sm')
            with self.panel_footer:
                ui.button('선택 삭제', color='negative', on_click=lambda: self.graph.run_method(
                    'command', 'delete')).props('flat')

    def set_draft(self, changed):
        self.draft = changed
        self.panel_delete.set_enabled(not changed)
        self.panel_warning.text = '수정 후 적용하거나 도식을 저장하세요.' if changed else ''
        context = self.family_tools if self.student else self.flow_tools
        for element in (self.tools, self.view, self.toggle, context, self.fold, self.graph_tools):
            if changed:
                element.props('inert')
            else:
                element.props(remove='inert')
        self.save_button.set_enabled(self.dirty)
        self.card.props.set_bool('data-unsaved', self.dirty)
        if changed:
            self.state.text = '수정 중'

    def commit_panel(self):
        if not self.live() or self.busy or not self.panel_apply:
            return False
        try:
            self.panel_apply()
        except ValueError as error:
            self.panel_warning.text = error_text(error)
            return False
        self.set_draft(False)
        self.refresh()
        return True

    def panel_form(self, title, build, original):
        self.side_title.text = title
        self.properties.clear()
        self.panel_footer.clear()
        with self.properties:
            self.panel_apply = build()
            active = self.panel_apply
            for control in self.properties.descendants():
                if isinstance(control, (ui.input, ui.textarea, ui.checkbox, ui.select)):
                    control.on_value_change(lambda: self.panel_apply is active and self.set_draft(True))

        def cancel():
            self.set_draft(False)
            self.refresh()

        async def delete():
            if not self.draft:
                await self.graph_action('delete', {'keys': [original.id]})

        with self.panel_footer:
            self.panel_warning = ui.label().classes('w-full text-sm empty:hidden').props('role=alert')
            self.panel_delete = ui.button('삭제', color='negative', on_click=delete).props('flat')
            ui.space()
            ui.button('취소', on_click=cancel).props('flat')
            ui.button('적용', on_click=self.commit_panel)

    def select_flow(self, keys):
        data = self.editor.data
        edge = next((e for e in data.links if (e.id,) == keys), None)
        self.selected = (edge.id,) if edge else ()
        self.resource_tools.set_visibility(not self.listing.visible and not self.keys)
        self.flow_tools.set_visibility(not self.listing.visible and bool(edge))
        if edge:
            labels = names(data)
            start, end = labels[edge.start][:24], labels[edge.end][:24]
            marker = dict(forward='→', reverse='←', both='↔', unknown='· 방향 미상 ·')[edge.direction]
            self.flow_label.text = joined(f'{start} {marker} {end}', TIES[edge.kind], '강도 ' + STRENGTH[edge.strength])
            self.reverse.set_enabled(edge.direction in ('forward', 'reverse'))

    def reverse_flow(self):
        if self.graph_ready() and self.selected:
            self.editor.reverse_flow(self.selected[0])
            self.refresh()

    def graph_ready(self):
        return self.ready() and not self.draft and self.graph.visible and not self.listing.visible

    def select_members(self, keys):
        labels = names(self.editor.data)
        self.selected = tuple(k for k in keys if k in labels)
        count = len(self.selected)
        self.selection_name.text = (labels[self.selected[0]] if count == 1 else
                                    f'{count}명 선택' if count else '구성원을 선택하세요')
        self.family_tools.set_visibility(bool(count))
        for button in self.quick:
            button.set_visibility(count == 1)
        self.emotion_button.set_enabled(count in (1, 2) and len(labels) > 1)
        self.group_button.set_enabled(len(labels) >= 2)

    def add_relative(self, role):
        if not self.graph_ready() or len(self.selected) != 1:
            return
        anchor = self.selected[0]
        try:
            point = relative_position(self.editor.data, anchor, role)
        except ValueError as error:
            self.message.text = str(error)
            return
        self.node(position=point, relative=(anchor, role))

    def emotion_form(self):
        if not self.graph_ready() or not self.selected:
            return
        start = self.selected[0]
        data = self.editor.data
        labels = names(data)

        def build():
            ui.label(labels.pop(start)).classes('font-semibold')
            ui.label('상대를 선택하면 기존 정서 관계가 표시됩니다. 가족 구조는 그대로 유지됩니다.').classes('text-sm')
            end = choice('상대 구성원', labels, self.selected[1] if len(self.selected) == 2 else None)
            quality = choice('정서 관계', QUALITY, None)

            def show_previous():
                quality.value = next((e.quality for e in data.links if {e.start, e.end} == {start, end.value}), None)

            end.on_value_change(show_previous)
            show_previous()

            def apply():
                if not end.value or not quality.value:
                    raise ValueError('상대 구성원과 정서 관계를 선택하세요.')
                self.editor.emotional(start, end.value, quality.value)
            return apply
        self.form('정서 관계 연결', build)

    def household_form(self):
        if not self.graph_ready():
            return
        data = self.editor.data
        labels = names(data)

        def build():
            options = {-1: '새 집단 만들기'}
            options.update({i: f'동거 {i+1} · {len(group)}명' for i, group in enumerate(data.households)})
            group = choice('동거 집단', options, -1)
            people = field(ui.select(labels, label='함께 사는 구성원', multiple=True,
                                     value=list(self.selected))).props('use-chips')
            remove = ui.checkbox('이 집단의 경계 해제').bind_visibility_from(group, 'value', backward=lambda v: v >= 0)
            people.bind_enabled_from(remove, 'value', backward=lambda v: not v)
            ui.label('집단을 바꿔도 구성원의 동거 여부와 가족 관계는 바뀌지 않습니다.').classes('text-sm')

            def select_group():
                remove.value = False
                people.value = list(self.selected if group.value < 0 else data.households[group.value])

            group.on_value_change(select_group)
            return lambda: self.editor.household(None if remove.value else people.value,
                                                 index=None if group.value < 0 else group.value)
        self.form('동거 집단 관리', build)

    async def graph_action(self, action, args):
        if not self.graph_ready():
            return
        if action == 'create':
            self.node()
        elif action == 'import':
            await self.import_family()
        elif action == 'link':
            self.connect_selected()
        elif action == 'edit':
            self.collapsed = False
            self.selection_changed((args['key'],))
            if args['key'] == CENTER:
                self.center()
            else:
                first = next((c for c in self.properties.descendants()
                              if isinstance(c, (ui.textarea, ui.select))), None)
                if first:
                    first.run_method('focus')
        elif action in ('undo', 'redo'):
            self.history(action == 'redo')
        elif action == 'delete':
            keys = set(args['keys'])
            data = self.editor.data
            count = sum(n.id in keys for n in data.nodes)
            links = sum(not keys.isdisjoint((e.id, e.start, e.end)) for e in data.links)
            label = f'구성원 {count}명' if self.student else f'자원 {count}개'
            note = joined(label if count else '', f'연결 {links}개' if links else '')
            if not count and links == 1 and self.student:
                edge = next(e for e in data.links if e.id in keys)
                labels = names(data)
                note = joined(labels[edge.start], labels[edge.end], connection(edge))
            self.busy = True
            try:
                if (await confirm_discard(f'이 도식에서 삭제할까요?  {note}', confirm_text='삭제', cancel_text='취소')
                        and self.live() and self.editor.data is data):
                    self.editor.remove_many(keys)
                    self.refresh()
            finally:
                self.busy = False
        else:
            self.handle_input(args)

    def render_list(self, data):
        labels = names(data)
        with self.listing:
            if isinstance(data, Genogram):
                for i, group in enumerate(data.households, 1):
                    ui.label(f'동거 {i} · ' + ', '.join(labels[k] for k in group))
            if CENTER in labels:
                ui.label('중심 · ' + labels[CENTER]).classes('font-bold')
            ui.label(f'{self.add.text.split()[0]} {len(data.nodes)}').classes('font-bold')
            for node in data.nodes:
                with ui.row().classes('w-full items-start flex-nowrap'):
                    with ui.column().classes('grow min-w-0 gap-1 whitespace-pre-wrap'):
                        ui.label(labels[node.id]).classes('font-semibold')
                        ui.label(details(node))
                        if node.memo:
                            ui.label(node.memo)
                    ui.button('편집', on_click=lambda n=node: self.node(n)).props('flat dense')
            ui.separator()
            ui.label(f'관계 {len(data.links)}').classes('font-bold')
            for edge in data.links:
                with ui.row().classes('w-full items-center flex-nowrap'):
                    ui.label(joined('시작 ' + labels[edge.start], '끝 ' + labels[edge.end],
                                    connection(edge))).classes('grow min-w-0')
                    ui.button('편집', on_click=lambda e=edge: self.link(e)).props('flat dense')

    def history(self, forward):
        if self.ready():
            (self.editor.redo if forward else self.editor.undo)()
            self.refresh()

    async def arrange(self):
        if not self.ready() or not await self.settled():
            return
        try:
            self.editor.arrange(group_resources=bool(self.student) or self.group_resources.value)
            self.refresh(fit=True)
        except ValueError as error:
            self.message.text = error_text(error)

    def handle_input(self, args):
        key = args.get('key')
        data = self.editor.data
        if 'x' in args:
            point = args['x'], args.get('y')
            if not all(type(n) is int and abs(n) <= 30000 for n in point):
                self.message.text = '도식의 배치 범위를 벗어났습니다.'
                return
            point = snap(point)
            if overlaps(point, positions(data).values()):
                self.message.text = '다른 항목과 겹칩니다. 조금 더 떨어진 위치를 선택하세요.'
            else:
                self.node(position=point)
            return
        if 'start' in args:
            start, end = args['start'], args.get('end')
            sides = args.get('start_side'), args.get('end_side')
            labels = names(data)
            if (not all(isinstance(k, str) and k in labels for k in (start, end)) or start == end
                    or not all(isinstance(s, str) and s in PORTS for s in sides)):
                return
            for edge in data.links:
                if {edge.start, edge.end} == {start, end}:
                    self.collapsed = False
                    self.graph.run_method('selectKey', edge.id)
                    self.link(edge)
                    return
            self.link(endpoints=(start, end), sides=sides)
            return
        if key == CENTER and isinstance(data, Ecomap):
            self.center()
            return
        for item in (*data.nodes, *data.links):
            if item.id != key:
                continue
            if isinstance(item, (Member, Resource)):
                self.node(item)
            else:
                self.link(item)
            return

    def form(self, title, build, original=None, *, action='적용'):
        if original and not self.listing.visible:
            self.panel_form(title, build, original)
            return
        classes = 'flex-nowrap gap-4 diagram-dialog'
        with self.card, ui.dialog().props('persistent') as popup, ui.card().classes(classes).style(
                'width:540px;max-width:94vw;max-height:90dvh'):
            self.popup = popup
            ui.label(title).classes('diagram-title')
            with ui.column().classes('w-full overflow-auto flex-nowrap p-1 gap-3'):
                apply = build()
            warning = ui.label().classes('text-negative empty:hidden').props('role=alert')

            def cancel():
                self.popup = None
                popup.close()

            def submit():
                if not self.live() or self.popup is not popup or self.busy:
                    return
                try:
                    apply()
                    cancel()
                    self.refresh()
                except ValueError as error:
                    warning.text = error_text(error)

            async def delete():
                if self.busy or not self.live() or self.popup is not popup:
                    return
                count = sum(original.id in (e.start, e.end) for e in self.editor.data.links)
                self.busy = True
                try:
                    note = f'연결 {count}개도 함께 삭제됩니다. ' if count else ''
                    if await confirm_discard(note+'이 도식에서만 삭제할까요?', confirm_text='삭제', cancel_text='취소') and self.live():
                        self.editor.remove(original.id)
                        cancel()
                        self.refresh()
                finally:
                    self.busy = False

            with ui.row().classes('w-full items-center'):
                if original:
                    ui.button('삭제', color='negative', on_click=delete).props('flat')
                ui.space()
                ui.button('취소', on_click=cancel).props('flat')
                ui.button(action, on_click=submit)
            popup.on('hide', popup.delete)
        popup.open()

    def center(self):
        if not self.ready() or self.kind != 'ecomap':
            return

        def build():
            target = choice('생태도 중심', CENTERS, self.editor.data.center)
            ui.label('기존 연결의 중심이 함께 바뀝니다. 가계도에는 영향을 주지 않습니다.')
            return lambda: self.editor.change(center=target.value)
        self.form('중심 변경', build)

    def node(self, original=None, *, position=None, relative=None, category=None):
        if not original and not self.ready():
            return
        family = self.kind == 'genogram'
        node = original or (Member(position=position) if family else Resource(
            category=category or 'other', name=RESOURCES[category] if category else '', position=position))

        def build():
            if relative:
                anchor, role = relative
                ui.label(f'{names(self.editor.data)[anchor]}의 {RELATIVES[role]}로 연결합니다.')
            if node.source:
                ui.label('접수 면접 %d판 · %d행에서 복사한 항목입니다. 원본과 자동 동기화하지 않습니다.' % node.source)
            controls = {'name': field(ui.textarea('표시 이름' if original else '* 표시 이름', value=node.name)).props('rows=1 autogrow')}
            if family:
                client = ui.checkbox('내담자로 지정', value=self.editor.data.client == node.id)
                if self.editor.data.client not in (None, node.id):
                    ui.label('지정하면 이전 내담자의 지정이 해제됩니다.').classes('text-sm')
                with ui.element('div').classes('w-full grid grid-cols-2 gap-3'):
                    age = field(ui.input('나이 (선택, 0~150세)', value='' if node.age is None else str(node.age))).props(
                        'inputmode=numeric maxlength=3')
                    order = field(ui.input('출생 순서 (선택, 첫째는 1)', value=str(node.birth_order or ''))).props(
                        'inputmode=numeric maxlength=3').tooltip('확인된 형제자매 순서만 입력하세요. 자동 정렬에 사용됩니다.')
                    controls.update(
                        symbol=choice('기호', SYMBOLS, node.symbol),
                        life=choice('생존 여부', LIFE, node.life))
                    controls['cohabitation'] = field(ui.textarea('동거 여부', value=node.cohabitation,
                                                                  placeholder='동거, 비동거, 미상')).props('rows=1 autogrow')
                controls['relationship'] = field(ui.textarea('관계', value=node.relationship)).props('rows=1 autogrow')
                controls['characteristics'] = field(ui.textarea('관계 특성', value=node.characteristics)).props('rows=1 autogrow')
            else:
                controls['category'] = choice('자원 종류', RESOURCES, node.category)
                controls['characteristics'] = field(ui.textarea('관계 특성', value=node.characteristics)).props(
                    'rows=2 autogrow')
            controls['memo'] = field(ui.textarea('메모 (PDF 제외)', value=node.memo)).props('rows=2 autogrow')

            def apply():
                values = {k: c.value for k, c in controls.items()}
                if family:
                    text = (age.value or '').strip()
                    if text and (not text.isdecimal() or len(text) > 3 or int(text) > 150):
                        raise ValueError('나이는 0~150 사이의 정수로 입력하거나 비워 두세요.')
                    values['age'] = int(text) if text else None
                    text = (order.value or '').strip()
                    if text and (not text.isdecimal() or len(text) > 3 or not 1 <= int(text) <= 100):
                        raise ValueError('출생 순서는 1~100 사이의 정수로 입력하거나 비워 두세요.')
                    values['birth_order'] = int(text) if text else None
                if not original and not (values['name'] or '').strip():
                    raise ValueError('이름 대신 사용할 별칭도 입력할 수 있습니다. 표시 이름을 입력하세요.')
                self.editor.put(type(node).model_validate({**node.model_dump(), **values}),
                                client=client.value if family else None, relative=relative)
            return apply
        title = RELATIVES[relative[1]] if relative else ('구성원' if family else '자원')
        self.form(title + (' 편집' if original else ' 추가'), build, original)

    def link(self, original=None, *, endpoints=None, sides=(None, None)):
        if not original and not self.ready():
            return
        family = self.kind == 'genogram'
        labels = {k: v[:80] for k, v in names(self.editor.data).items()}
        if original:
            endpoints = original.start, original.end
            sides = original.start_side, original.end_side
        elif not endpoints:
            endpoints = (None if family else CENTER), None

        def build():
            start = choice('* 시작', labels, endpoints[0])
            end = choice('* 끝', labels, endpoints[1])
            kind = choice('가족 구조' if family else '관계', KINSHIP if family else TIES, original.kind if original else 'unknown')
            if family:
                ui.label('부모·입양 관계는 부모에서 자녀 순으로 연결하세요. 부부 양쪽에 자녀를 연결하면 자녀선이 합쳐집니다.').classes('text-sm')
                quality = choice('정서 관계', QUALITY, original.quality if original else 'none')
                ui.label('한 관계만 남기려면 다른 쪽을 ‘없음’으로 바꾸세요. 삭제하면 두 관계가 함께 사라집니다.').classes('text-sm')
            else:
                strength = choice('관계 강도', STRENGTH, original.strength if original else 'unknown')
                direction = choice('에너지·자원의 흐름', DIRECTION, original.direction if original else 'unknown')

                def update_flows():
                    a = labels.get(start.value, '시작')[:24]
                    b = labels.get(end.value, '끝')[:24]
                    direction.set_options(dict(forward=f'{a} → {b}', reverse=f'{b} → {a}',
                                               both=f'{a} ↔ {b}', unknown='미상'), value=direction.value)

                start.on_value_change(update_flows)
                end.on_value_change(update_flows)
                update_flows()

            def apply():
                if not start.value or not end.value:
                    raise ValueError('시작과 끝을 모두 선택하세요.')
                values = dict(start=start.value, end=end.value, kind=kind.value)
                if (start.value, end.value) == endpoints:
                    values.update(start_side=sides[0], end_side=sides[1])
                elif (end.value, start.value) == endpoints:
                    values.update(start_side=sides[1], end_side=sides[0])
                if original:
                    values['id'] = original.id
                edge = (FamilyLink(**values, quality=quality.value) if family else
                        ResourceLink(**values, strength=strength.value, direction=direction.value))
                self.editor.put(edge)
            return apply
        self.form('관계 편집' if original else '관계 연결', build, original)

    async def import_family(self):
        if not self.ready():
            return
        self.busy = True
        try:
            rows = await run.io_bound(self.repo.family_members)
            if not self.live():
                return
            if not rows:
                self.message.text = '학생 관리의 가족 정보 수정에서 가족 구성원을 먼저 등록하세요.'
                return
        except (DatabaseError, ValueError):
            if self.live():
                self.message.text = '저장된 가족 정보를 확인할 수 없습니다.'
            return
        finally:
            self.busy = False

        def build():
            ui.label('선택한 구성원을 복사합니다. 원본과 자동 동기화되지 않으므로 중복을 확인하세요.')
            checks = []
            for index, row in enumerate(rows, 1):
                text = joined(row.name, f'{row.age}세' if self.student and row.age is not None else '',
                              row.relationship, row.cohabitation)
                box = ui.checkbox(f'{index}. {text}').classes('w-full break-all')
                checks.append((box, row))

            def apply():
                selected = [row for box, row in checks if box.value]
                if not selected:
                    raise ValueError('복사할 행을 선택하세요.')
                self.editor.append_rows(selected)
            return apply
        action = '구성원으로 추가' if self.kind == 'genogram' else '가족 자원으로 추가'
        self.form('학생 가족 정보', build, action=action)
