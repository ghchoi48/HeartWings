"""상담목표 서식 미리보기와 개인 서식 관리."""

from nicegui import run, ui

from maeumnarae.core.case_models import GOAL_AREAS, GoalTemplate, GoalTemplateInput
from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.journals.case_report_repo import GoalTemplateRepository
from maeumnarae.services.case_management.goal_templates import examples, matches
from maeumnarae.services.case_management.goals import DIRECTIONS, METHODS
from maeumnarae.views.journals.case_management.goal_fields import COUNT_DIRECTIONS, GRID, SCORE_DIRECTIONS, field
from maeumnarae.views.shared.confirm_dialog import confirm_discard


_TEXT = {'goal': '상담 목표', 'indicator': '구체적인 행동 지표', 'intervention': '개입 방법'}


class GoalTemplates:
    def __init__(self, owner):
        self.owner, self.ticket, self.source = owner, owner.ticket, owner.editor
        self.repo = GoalTemplateRepository(owner.repo.database)
        self.busy = False
        self.dialog = ui.dialog().props('persistent')
        with self.dialog, ui.card().style('width: 720px; max-width: 96vw; max-height: 90vh').classes(
                'p-4 sm:p-6 flex-nowrap gap-3'):
            self.title = ui.label('상담목표 서식').classes('text-xl font-bold shrink-0')
            with ui.column().classes('w-full flex-nowrap min-h-0 overflow-auto p-1'):
                self.body = ui.column().classes('w-full shrink-0 gap-3')
            self.error = ui.label().classes('text-sm text-negative empty:hidden shrink-0').props('role=alert')
            self.actions = ui.row().classes('w-full justify-end items-center gap-2 shrink-0')

    def current(self):
        return (not self.dialog.is_deleted and self.owner.current(self.ticket) and self.owner.editor is self.source
                and self.repo.database.session_generation == self.owner.repo.generation)

    async def open(self, create):
        self.direct = create
        try:
            if create:
                self.edit()
            else:
                try:
                    self.items = [*await run.io_bound(self.repo.list), *examples()]
                except (DatabaseError, ValueError, OSError):
                    if not self.current():
                        return
                    self.error.text = '서식을 읽지 못했습니다. 닫고 다시 열어 주세요.'
                    with self.actions:
                        ui.button('닫기', on_click=self.dialog.close).props('flat')
                else:
                    if self.current():
                        self.library()
            if self.current():
                await self.dialog
        finally:
            if not self.dialog.is_deleted:
                self.dialog.delete()

    def reset(self, title):
        self.title.text = title
        self.body.clear()
        self.actions.clear()
        self.error.text = ''

    def library(self, selected=None):
        self.reset('상담목표 서식')
        with self.body:
            self.kind = ui.toggle({'all': '전체', 'default': '기본 제공', 'mine': '내 서식'},
                                  value='mine' if selected else 'all').props('no-caps unelevated')
            with ui.element('div').classes(GRID):
                self.area = field(ui.select(['전체 영역', *GOAL_AREAS], label='영역', value='전체 영역'))
                self.search = field(ui.input('서식 검색', placeholder='목표, 행동 지표, 개입 방법')).props('clearable')
            self.choice = field(ui.select({}, label='서식 선택'))
            self.preview = ui.column().classes('w-full gap-2 shrink-0')
        with self.actions:
            ui.button('닫기', on_click=self.dialog.close).props('flat')
            self.load_button = ui.button('불러오기', icon='file_open', on_click=self.apply).props('unelevated')
        for control in (self.kind, self.area, self.search):
            control.on_value_change(self.filter)
        self.choice.on_value_change(self.show_preview)
        self.filter(selected=selected)

    def filter(self, *, selected=None):
        area = self.area.value if self.area.value != '전체 영역' else None
        options = {}
        for i, item in enumerate(self.items):
            if matches(item, self.kind.value, area, self.search.value or ''):
                label = '내 서식' if isinstance(item, GoalTemplate) else '기본 제공'
                options[i] = f'{label} · {item.area} · {item.name}'
        current = self.items.index(selected) if selected else self.choice.value
        value = current if current in options else next(iter(options), None)
        unchanged = value == self.choice.value
        self.choice.set_options(options, value=value)
        if unchanged:
            self.show_preview()

    def show_preview(self):
        self.preview.clear()
        self.error.text = ''
        self.load_button.set_enabled(self.choice.value is not None)
        with self.preview:
            if self.choice.value is None:
                ui.label('조건에 맞는 서식이 없습니다. 영역이나 검색어를 바꿔 보세요.').classes('text-sm')
                return
            item = self.items[self.choice.value]
            with ui.card().props('flat bordered').classes('w-full gap-2 p-3 break-all'):
                ui.label(item.goal).classes('font-semibold')
                method = METHODS[item.evaluation]
                if item.direction:
                    method += ' · ' + DIRECTIONS[item.direction]
                ui.label('권장 평가 방식 · ' + method).classes('text-sm')
                for name in ('indicator', 'intervention'):
                    ui.label(f'{_TEXT[name]} · {getattr(item, name) or "미설정"}').classes('whitespace-pre-wrap')
            f = self.source.fields
            # 방식이 달라 기존 범위나 달성 여부가 가려지면 사용자가 직접 전환하도록 한다.
            hide_values = (item.evaluation != f['evaluation'].value and (
                self.source.binary.value is not None or (item.evaluation == 'binary' and f['target'].value)
                or f['scale_min'].value or f['scale_max'].value))
            self.use_method = ui.checkbox('권장 평가 방식과 개선 방향도 적용', value=not hide_values)
            if hide_values:
                ui.label('평가 방식을 바꾸면 기존 목표 수준이나 척도 범위가 적용되지 않을 수 있습니다.').classes('text-sm')
            ui.label('불러온 내용은 수정할 수 있습니다. 시작·목표 수준, 범위, 날짜는 직접 정하세요.').classes('text-sm')
            with ui.row().classes('gap-2'):
                ui.button('복제', icon='content_copy', on_click=lambda: self.edit(item, copy=True)).props('flat dense')
                if isinstance(item, GoalTemplate):
                    ui.button('수정', icon='edit', on_click=lambda: self.edit(item)).props('flat dense')
                    ui.button('삭제', icon='delete', on_click=lambda: self.delete(item)).props('flat dense color=negative')

    async def apply(self):
        if self.busy or not self.current() or self.choice.value is None:
            return
        item = self.items[self.choice.value]
        use_method = self.use_method.value
        self.busy = True
        try:
            if self.source.goal or self.source.input_state() != self.source.initial:
                fields = '상담 목표, 행동 지표, 개입 방법' + (', 평가 방식과 개선 방향' if use_method else '')
                if not await confirm_discard(
                        f'{fields}을 서식 내용으로 바꿉니다. '
                        '평가 방식이 달라지면 기존 수준과 범위를 다시 확인하세요.',
                        title='입력한 내용을 바꿀까요?', confirm_text='서식 불러오기', cancel_text='취소'):
                    return
            if self.current():
                self.source.apply_template(item, use_method=use_method)
                self.dialog.submit(True)
        finally:
            self.busy = False

    async def delete(self, item):
        if self.busy or not self.current():
            return
        self.busy = True
        try:
            if not await confirm_discard('등록한 상담목표는 그대로 유지됩니다.', title='이 서식을 삭제할까요?',
                                         confirm_text='서식 삭제', cancel_text='취소') or not self.current():
                return
            await run.io_bound(self.repo.delete, item)
            if self.current():
                self.items.remove(item)
                self.library()
        except DatabaseError as error:
            if self.current():
                self.error.text = str(error)
        finally:
            self.busy = False

    def edit(self, item=None, *, copy=False):
        if not self.current() or self.busy:
            return
        self.original = None if copy else item
        self.reset('서식 수정' if self.original else '내 서식으로 저장')
        self.fields = f = {}
        # 사례에서 자유 입력 문구는 자동으로 가져오지 않는다. 각 문구는 사용자가 따로 선택한다.
        method = item.evaluation if item else self.source.fields['evaluation'].value
        direction = item.direction if item else self.source.fields['direction'].value
        name = item.name if item else ''
        if copy:
            name = name[:95] + ' 복사본'
        with self.body:
            ui.label('아래 항목만 내 서식에 저장합니다. 다른 학생에게도 쓸 수 있는 표현으로 작성하세요.').classes('text-sm')
            with ui.element('div').classes(GRID):
                f['name'] = field(ui.input('* 서식 이름', value=name)).props('maxlength=100')
                f['area'] = field(ui.select(list(GOAL_AREAS), label='* 영역', value=item.area if item else '기타'))
            for key, label in _TEXT.items():
                text = getattr(item, key) if item else ''
                if key == 'goal':
                    f[key] = field(ui.input('* 상담 목표', value=text)).props('maxlength=2000')
                else:
                    f[key] = field(ui.textarea(label, value=text)).props('rows=2 maxlength=2000')
                if not item and self.source.fields[key].value:
                    ui.button(label + ' 가져오기', on_click=lambda k=key: self.take(k)).props('flat dense').bind_enabled_from(
                        f[key], 'value', lambda value: not value)
            with ui.element('div').classes(GRID):
                f['evaluation'] = field(ui.select(METHODS, label='권장 평가 방식',
                                                   value=method if method in METHODS else 'narrative'))
                f['direction'] = field(ui.select(SCORE_DIRECTIONS, label='개선 방향', value=direction)).props('clearable')
            f['evaluation'].on_value_change(self.method_changed)
            self.method_changed()
            self.checked = ui.checkbox('이름, 학번, 개인 사정 등 학생을 알아볼 정보가 없음을 확인했습니다.')
            for control in f.values():
                control.on_value_change(self.uncheck)
        with self.actions:
            ui.button('취소', on_click=self.dialog.close if self.direct else self.library).props('flat')
            self.save_button = ui.button('서식 저장', icon='save', on_click=self.save).props('unelevated')
            self.save_button.bind_enabled_from(self.checked, 'value')

    def uncheck(self):
        self.checked.value = False
        self.error.text = ''

    def method_changed(self):
        method = self.fields['evaluation'].value
        direction = self.fields['direction']
        direction.set_options(COUNT_DIRECTIONS if method == 'frequency' else SCORE_DIRECTIONS, value=direction.value)
        direction.set_visibility(method in ('ten', 'custom', 'frequency'))

    def take(self, key):
        if key in _TEXT and self.current() and not self.fields[key].value:
            self.fields[key].value = self.source.fields[key].value

    async def save(self):
        if self.busy or not self.current() or not self.checked.value:
            return
        data = {key: control.value for key, control in self.fields.items()}
        if not self.fields['direction'].visible:
            data['direction'] = None
        self.busy = True
        self.body.props('inert')
        self.actions.props('inert')
        try:
            value = GoalTemplateInput(**data)
            saved = await run.io_bound(self.repo.save, value, self.original)
            if not self.current():
                return
            ui.notify('내 서식에 저장했습니다.', type='positive')
            if self.direct:
                self.dialog.submit(True)
            else:
                if self.original:
                    self.items.remove(self.original)
                self.items.insert(0, saved)
                self.library(selected=saved)
        except ValueError:
            self.error.text = '서식 이름과 상담 목표를 입력하고 항목별 글자 수를 확인하세요.'
        except DatabaseError as error:
            if self.current():
                self.error.text = str(error)
        finally:
            self.busy = False
            if not self.dialog.is_deleted:
                self.body.props(remove='inert')
                self.actions.props(remove='inert')
