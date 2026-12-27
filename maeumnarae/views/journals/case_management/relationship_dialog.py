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
    LEGENDS, PORTS, MapEditor, connection, details, display_copy, joined, names, overlaps, positions, snap,
)
from maeumnarae.views.journals.case_management.formulation_diagram import mount_viewport, zoom_controls
from maeumnarae.views.journals.case_management.relationship_canvas import canvas, svg
from maeumnarae.views.shared.confirm_dialog import confirm_discard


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
        self.busy = self.masked = False
        self.editor = self.popup = None
        self.dialog = ui.dialog().props('persistent')
        with self.dialog, ui.card().classes('formulation-map relationship-map') as self.card:
            mount_viewport(self.card)
            self.card.on('vnodeMounted', js_handler='''({el}) => {
                el.leave = e => {
                    if (el.hasAttribute('data-unsaved')) { e.preventDefault(); e.returnValue=''; }
                };
                window.addEventListener('beforeunload',el.leave);
            }''')
            self.card.on('vnodeBeforeUnmount', js_handler='({el}) => window.removeEventListener("beforeunload",el.leave)')
            with ui.row().classes('map-bar'):
                ui.label(TITLES[self.kind]).classes('text-lg font-bold')
                self.title = ui.label(owner.name if self.student else owner.title).classes('grow min-w-0 max-w-52 truncate')
                ui.space()
                self.state = ui.label().classes('text-sm').props('role=status')
                self.privacy = ui.button('개인정보 가림', icon='visibility_off', on_click=self.toggle_mask).props('flat dense')
                self.save_button = ui.button('도식 저장', icon='save', on_click=self.save)
                ui.button('닫기', on_click=self.close, color=None).props('flat')
            with ui.row().classes('map-bar') as self.tools:
                self.add = ui.button('구성원 추가', icon='add', on_click=self.node).props('outline dense')
                self.connect = ui.button('관계 연결', icon='link', on_click=self.link).props('outline dense')
                ui.button('가족 정보 불러오기', icon='file_download', on_click=self.import_family).props('flat dense')
                self.center_button = ui.button('중심 변경', on_click=self.center).props('flat dense')
                ui.space()
                self.undo = ui.button(icon='undo', on_click=lambda: self.history(False)).props(
                    'flat round dense aria-label="실행 취소"').tooltip('실행 취소')
                self.redo = ui.button(icon='redo', on_click=lambda: self.history(True)).props(
                    'flat round dense aria-label="다시 실행"').tooltip('다시 실행')
                ui.button('자동 배치', icon='auto_awesome_motion', on_click=self.arrange).props('flat dense')
            self.message = ui.label().classes('px-4 text-negative empty:hidden').props('role=alert')
            self.view, self.tree = canvas(self.interact)
            self.listing = ui.column().classes('map-list w-full flex-nowrap px-6 py-4 gap-3')
            self.listing.set_visibility(False)
            with ui.row().classes('map-bar'):
                self.toggle = ui.button('글 목록', icon='list', on_click=self.toggle_list).props('flat dense')
                self.hint = ui.label().classes('grow text-sm')
                with ui.row().classes('items-center gap-1') as self.zoom:
                    zoom_controls()
            self.legend = ui.label().classes('map-legend px-4 py-2 w-full')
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
        return self.editor and self.editor.data != self.editor.saved

    def ready(self, *, viewing=False):
        return (self.live() and not self.busy and self.popup is None and self.editor is not None
                and (viewing or not self.masked))

    async def discard(self):
        if not self.dirty:
            return True
        return await confirm_discard(f'{TITLES[self.kind]}에 저장하지 않은 변경을 버릴까요?')

    async def close(self):
        if self.busy or not self.live() or self.popup:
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
        if not self.ready() or not self.dirty:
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

    def toggle_mask(self):
        if self.ready(viewing=True):
            self.masked = not self.masked
            self.refresh()

    def refresh(self):
        data = display_copy(self.editor.data, mask_personal=True) if self.masked else self.editor.data
        self.title.set_visibility(not self.masked)
        self.tools.set_visibility(not self.masked)
        self.save_button.set_visibility(not self.masked)
        self.privacy.text = '가림 해제' if self.masked else '개인정보 가림'
        self.privacy.set_icon('visibility' if self.masked else 'visibility_off')
        self.view.props.set_bool('data-masked', self.masked)
        self.card.props.set_bool('data-masked', self.masked)
        self.tree.props.set_bool('inert', self.masked)
        self.hint.text = ('가림 보기에서는 편집할 수 없습니다.' if self.masked else
                          '빈 곳 더블클릭으로 추가 · 점을 끌어 연결 · 클릭하여 편집 · 드래그로 이동')
        family = isinstance(data, Genogram)
        self.add.text = '구성원 추가' if family else '자원 추가'
        self.center_button.set_visibility(not family)
        self.connect.set_enabled(len(data.nodes) >= (2 if family else 1))
        self.undo.set_enabled(bool(self.editor.past))
        self.redo.set_enabled(bool(self.editor.future))
        self.save_button.set_enabled(self.dirty)
        self.card.props.set_bool('data-unsaved', self.dirty)
        self.state.text = '미저장' if self.dirty else (f'저장됨 · {self.revision}판' if self.revision else '새 도식')
        self.message.text = ''
        self.legend.text = LEGENDS[self.kind] + '   ·   보고서와 별도로 저장합니다.'
        self.tree.content = svg(data)
        self.listing.clear()
        if self.listing.visible:
            self.render_list(data)

    def toggle_list(self):
        if not self.ready(viewing=True):
            return
        show = not self.listing.visible
        self.listing.set_visibility(show)
        for control in (self.view, self.hint, self.zoom):
            control.set_visibility(not show)
        self.toggle.text = '그림 보기' if show else '글 목록'
        self.toggle.set_icon('account_tree' if show else 'list')
        self.refresh()

    def render_list(self, data):
        labels = names(data)
        with self.listing:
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
                    if not self.masked:
                        ui.button('편집', on_click=lambda n=node: self.node(n)).props('flat dense')
            ui.separator()
            ui.label(f'관계 {len(data.links)}').classes('font-bold')
            for edge in data.links:
                with ui.row().classes('w-full items-center flex-nowrap'):
                    ui.label(joined('시작 ' + labels[edge.start], '끝 ' + labels[edge.end],
                                    connection(edge))).classes('grow min-w-0')
                    if not self.masked:
                        ui.button('편집', on_click=lambda e=edge: self.link(e)).props('flat dense')

    def history(self, forward):
        if self.ready():
            (self.editor.redo if forward else self.editor.undo)()
            self.refresh()

    def arrange(self):
        if self.ready():
            self.editor.arrange()
            self.refresh()

    def interact(self, event):
        if not self.ready() or not isinstance(event.args, dict):
            return
        key = event.args.get('key')
        data = self.editor.data
        if 'x' in event.args:
            point = event.args['x'], event.args.get('y')
            if not all(type(n) is int and abs(n) <= 30000 for n in point):
                self.message.text = '도식의 배치 범위를 벗어났습니다.'
                return
            point = snap(point)
            if overlaps(point, positions(data).values()):
                self.message.text = '다른 항목과 겹칩니다. 조금 더 떨어진 위치를 선택하세요.'
            else:
                self.node(position=point)
            return
        if 'start' in event.args:
            start, end = event.args['start'], event.args.get('end')
            sides = event.args.get('start_side'), event.args.get('end_side')
            labels = names(data)
            if (not all(isinstance(k, str) and k in labels for k in (start, end)) or start == end
                    or not all(isinstance(s, str) and s in PORTS for s in sides)):
                return
            for edge in data.links:
                if {edge.start, edge.end} == {start, end}:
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
                dx, dy = event.args.get('dx'), event.args.get('dy')
                if type(dx) is int and type(dy) is int:
                    try:
                        self.editor.move(key, dx, dy)
                        self.refresh()
                        if event.args.get('focus'):
                            # 식별자는 검증한 모델에서만 읽는다.
                            ui.run_javascript(f'''document.getElementById("{self.tree.html_id}")?.querySelector(
                                '[data-key="{item.id}"]')?.focus()''')
                    except ValueError as error:
                        ui.run_javascript(f'document.getElementById("{self.tree.html_id}")?.querySelector("svg")?.restoreMove?.()')
                        self.message.text = error_text(error)
                else:
                    self.node(item)
            else:
                self.link(item)
            return

    def form(self, title, build, original=None, *, action='적용'):
        with self.card, ui.dialog().props('persistent') as popup, ui.card().classes('flex-nowrap gap-4').style(
                'width:540px;max-width:94vw;max-height:90dvh'):
            self.popup = popup
            ui.label(title).classes('text-lg font-bold')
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

    def node(self, original=None, *, position=None):
        if not self.ready():
            return
        family = self.kind == 'genogram'
        node = original or (Member(position=position) if family else Resource(category='other', position=position))

        def build():
            if node.source:
                ui.label('접수 면접 %d판 · %d행에서 복사한 항목입니다. 원본과 자동 동기화하지 않습니다.' % node.source)
            controls = {'name': field(ui.textarea('표시 이름', value=node.name)).props('rows=1 autogrow')}
            if family:
                client = ui.checkbox('내담자로 지정', value=self.editor.data.client == node.id)
                if self.editor.data.client not in (None, node.id):
                    ui.label('지정하면 이전 내담자의 지정이 해제됩니다.').classes('text-sm')
                with ui.element('div').classes('w-full grid grid-cols-2 gap-3'):
                    controls.update(
                        symbol=choice('기호', SYMBOLS, node.symbol),
                        life=choice('생존 여부', LIFE, node.life))
                    controls['cohabitation'] = field(ui.textarea('동거 여부', value=node.cohabitation,
                                                                  placeholder='동거, 비동거, 미상')).props('rows=1 autogrow')
                controls['relationship'] = field(ui.textarea('관계', value=node.relationship)).props('rows=1 autogrow')
                controls['characteristics'] = field(ui.textarea('관계 특성', value=node.characteristics)).props('rows=1 autogrow')
            else:
                controls['category'] = choice('자원 종류', RESOURCES, node.category)
            controls['memo'] = field(ui.textarea('메모 (PDF 제외)', value=node.memo)).props('rows=2 autogrow')

            def apply():
                values = {k: c.value for k, c in controls.items()}
                if not original and not (values['name'] or '').strip():
                    raise ValueError('이름 대신 사용할 별칭도 입력할 수 있습니다. 표시 이름을 입력하세요.')
                self.editor.put(type(node).model_validate({**node.model_dump(), **values}),
                                client=client.value if family else None)
            return apply
        self.form(('구성원' if family else '자원') + (' 편집' if original else ' 추가'), build, original)

    def link(self, original=None, *, endpoints=None, sides=(None, None)):
        if not self.ready():
            return
        family = self.kind == 'genogram'
        labels = {k: v[:80] for k, v in names(self.editor.data).items()}
        if original:
            endpoints = original.start, original.end
            sides = original.start_side, original.end_side
        elif not endpoints:
            endpoints = (None if family else CENTER), None

        def build():
            start = choice('시작', labels, endpoints[0])
            end = choice('끝', labels, endpoints[1])
            kind = choice('관계', KINSHIP if family else TIES, original.kind if original else 'unknown')
            if family:
                ui.label('부모·자녀 관계는 시작에 부모, 끝에 자녀를 지정하세요.').classes('text-sm')
                quality = choice('관계 특성', QUALITY, original.quality if original else 'unknown')
            else:
                strength = choice('관계 강도', STRENGTH, original.strength if original else 'unknown')
                direction = choice('관계 방향', DIRECTION, original.direction if original else 'unknown')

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
                text = joined(row.name, row.relationship, row.cohabitation)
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
