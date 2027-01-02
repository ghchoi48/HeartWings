"""일지 내보내기 양식별 기간과 상태 입력."""
from datetime import date

from nicegui import ui

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.core.dates import current_school_year, school_year, today_kst
from maeumnarae.views.shared.search_fields import search_select


def journal_period_inputs(*, start_label: str, end_label: str):
    today = today_kst()
    width = 'flex-1 min-w-[200px]'
    with ui.row().classes('w-full items-end flex-nowrap overflow-x-auto'):
        period = ui.select({'year': '학년도', 'custom': '기간 직접 입력'},
                           value='year', label='내보낼 기간').props('outlined').classes(width)
        year = search_select({}, label='* 학년도', with_input=True).props('outlined').classes(width)
        year.bind_visibility_from(period, 'value', backward=lambda value: value == 'year')
        start = DateInput(f'* {start_label}', value=date(school_year(today), 3, 1).isoformat()).props('outlined').classes(width)
        end = DateInput(f'* {end_label}', value=today.isoformat()).props('outlined').classes(width)
        for field in (start, end):
            field.bind_visibility_from(period, 'value', backward=lambda value: value == 'custom')
        status = ui.select({'completed': '완료만', 'completed_scheduled': '완료 및 예약'},
                           value='completed', label='내보낼 일지 상태').props('outlined').classes(width)
    return period, year, start, end, status


def apply_year_options(year: ui.select, message: ui.label, years: list[int] | None):
    """각 양식의 유효한 선택을 유지하고 조회 실패와 빈 목록을 구분한다."""
    error = '학년도 목록을 불러오지 못했습니다.'
    empty = '내보낼 일지 기록이 없습니다.'
    if years is None:
        message.text = error
        return
    current = current_school_year()
    selected = year.value if year.value in years else (
        current if current in years else (years[0] if years else None))
    options = {value: f'{value}학년도' for value in years}
    if year.options != options or year.value != selected:
        year.set_options(options, value=selected)
    if not years:
        message.text = empty
    elif message.text in (empty, error):
        message.text = ''
