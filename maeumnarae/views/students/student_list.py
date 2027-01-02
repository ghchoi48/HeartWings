"""다른 화면에서 재사용하는 학생 목록 카드, 검색 및 페이지 이동."""

from collections.abc import Awaitable, Callable
from inspect import isawaitable

from nicegui import events, run, ui

from maeumnarae.views.shared.data_table import data_table
from maeumnarae.views.shared.scroll_card import scroll_card
from maeumnarae.views.shared.search_fields import search_input

from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.students.student_repo import StudentRepository


class StudentList:
    """페이지/클라이언트마다 생성하며 선택한 학생 ID를 콜백에 전달한다."""

    def __init__(self, students: StudentRepository,
                 on_select: Callable[[int], Awaitable[None] | None] | None = None,
                 *, page_size: int = 10):
        self.students = students
        self.on_select = on_select
        self.page_size = page_size
        self.list_request = 0
        self.has_special_education_logs = False
        self.has_risk_group = False

    def build(self, *, autoload: bool = True,
              special_education_filter: bool = False,
              risk_group_filter: bool = False,
              show_reset: bool = True,
              on_add: Callable[[], Awaitable[None] | None] | None = None) -> None:
        """현재 컨테이너에 목록 카드를 만들고 기본적으로 최초 조회를 예약한다."""
        with scroll_card(card_classes='student-list h-full'):
            with ui.row().classes('w-full items-center justify-between'):
                ui.label('학생 목록').classes('text-xl font-bold')
                if on_add is not None:
                    ui.button('학생 추가', icon='person_add', on_click=on_add)
            with ui.row().classes('table-load-error items-center justify-between gap-2') as self.retry:
                ui.label('학생 목록을 불러오지 못했습니다.')
                ui.button('다시 시도', on_click=self.reload).props('outline dense')
            self.retry.set_visibility(False)
            columns = [
                {'name': name, 'label': label, 'field': name, 'align': 'left', 'sortable': True}
                for name, label in [('name', '이름'), ('nickname', '별명'), ('gender', '성별'), ('grade', '학년'), ('classroom', '반')]
            ]
            self.table = data_table(columns=columns, rows=[], row_key='id', pagination={
                'rowsPerPage': self.page_size, 'sortBy': None, 'descending': False, 'page': 1,
            }).props(
                'loading-label="학생 목록을 불러오는 중입니다." '
                'no-data-label="등록된 학생이 없습니다" no-results-label="검색 결과가 없습니다"')
            self.table.props['rows-per-page-options'] = sorted({10, 20, 30, self.page_size})
            with self.table.add_slot('top'):
                search = search_input('학생 검색', with_icon=False, placeholder='이름, 별명, 성별, 학년, 반').props(
                    'outlined dense clearable').classes('table-search').bind_value(self.table, 'filter')
                filters = []
                if risk_group_filter or special_education_filter:
                    with search.add_slot('append'):
                        if risk_group_filter:
                            risk = ui.checkbox('위험관리군', on_change=self._change_risk_group_filter)
                            risk.tooltip('위험군, 고위험군, 관심군(일반·우선) 학생만 표시합니다.')
                            filters.append(risk)
                        if special_education_filter:
                            filters.append(ui.checkbox('일지 있음', on_change=self._change_special_education_filter))
                        for checkbox in filters:
                            checkbox.props('dense').classes('field-filter')

                def reset_filters():
                    search.value = ''
                    for checkbox in filters:
                        checkbox.value = False
                    self.table.pagination = {**self.table.pagination, 'page': 1}

                if show_reset:
                    ui.button('필터 초기화', on_click=reset_filters).props('flat dense').classes('table-reset')
            self.table.on('rowClick', self._select_student,
                          js_handler='(event, row) => emit(row.id)')
        if autoload:
            ui.timer(0.01, self.reload, once=True)

    async def reload(self) -> None:
        """전체 목록을 적재하고 검색과 페이지 이동은 표에 맡긴다. 늦은 응답은 무시한다."""
        self.list_request += 1
        request = self.list_request
        self.table.rows = []
        self.retry.set_visibility(False)
        self.table.props(remove='hide-no-data')
        self.table.props('loading')
        try:
            students = []
            while True:
                batch = await run.io_bound(
                    self.students.list_summaries, limit=1000, offset=len(students),
                    has_special_education_logs=self.has_special_education_logs, has_risk_group=self.has_risk_group)
                if request != self.list_request:
                    return
                students.extend(batch)
                if len(batch) < 1000:
                    break
        except DatabaseError as error:
            if request == self.list_request:
                self.table.props('hide-no-data')
                self.retry.set_visibility(True)
                ui.notify(str(error), type='negative')
            return
        finally:
            if request == self.list_request:
                self.table.props(remove='loading')
        if request != self.list_request:
            return
        self.table.rows = [dict(id=s.id, name=s.name, nickname=s.nickname or '—',
                                gender=s.gender or '—', grade=s.grade if s.status == '재학' else s.status, classroom=s.classroom) for s in students]
        self.table.update()

    async def _change_special_education_filter(self, event: events.ValueChangeEventArguments) -> None:
        self.has_special_education_logs = bool(event.value)
        await self._apply_filters()

    async def _change_risk_group_filter(self, event: events.ValueChangeEventArguments) -> None:
        self.has_risk_group = bool(event.value)
        await self._apply_filters()

    async def _apply_filters(self) -> None:
        filtered = self.has_special_education_logs or self.has_risk_group
        self.table.pagination['page'] = 1
        self.table.props('no-data-label="조건에 맞는 학생이 없습니다"' if filtered
                         else 'no-data-label="등록된 학생이 없습니다"')
        await self.reload()

    async def _select_student(self, event: events.GenericEventArguments) -> None:
        if self.on_select is not None:
            result = self.on_select(event.args)
            if isawaitable(result):
                await result
