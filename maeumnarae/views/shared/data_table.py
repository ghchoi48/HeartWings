"""마음나래 표와 페이지 이동."""

from nicegui import ui


def data_table(*, columns: list[dict], rows: list[dict], row_key: str,
               pagination: int | dict | None = None) -> ui.table:
    table = ui.table(columns=columns, rows=rows, row_key=row_key, pagination=pagination)
    table.props('flat separator=none').classes('w-full')
    if pagination is not None:
        table.add_slot('pagination', '''
            <div class="table-pages">
                <span aria-live="polite">{{ props.pagination.page }} / {{ props.pagesNumber }} 페이지</span>
                <q-btn flat round dense icon="chevron_left" aria-label="이전 페이지"
                       :disable="props.isFirstPage" @click="props.prevPage()" />
                <q-btn flat round dense icon="chevron_right" aria-label="다음 페이지"
                       :disable="props.isLastPage" @click="props.nextPage()" />
            </div>
        ''')
    return table


def person_page_size(table: ui.table, label: str) -> ui.select:
    """학생·교사 검색 옆에 페이지당 인원 선택을 표시한다."""
    def resize(event):
        table.pagination = {**table.pagination, 'page': 1, 'rowsPerPage': event.value}

    table.props(':rows-per-page-options="[]"')
    size = table.pagination['rowsPerPage']
    options = {n: f'{n}명' for n in sorted({10, 20, 30, size})}
    return ui.select(options, value=size, label=label, on_change=resize).props('outlined dense').classes('table-size')
