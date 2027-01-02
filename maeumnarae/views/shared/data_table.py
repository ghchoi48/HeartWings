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
