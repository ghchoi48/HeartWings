"""전체 캘린더와 홈 위젯의 연월 선택 메뉴."""
from datetime import date

from nicegui import ui


def month_picker(current_date, on_select, *, heading_classes='font-bold'):
    current = current_date()
    with ui.button().props('flat dense no-caps icon-right=expand_more aria-haspopup=menu'):
        heading = ui.label(f'{current:%Y년 %m월}').classes(heading_classes)
        with ui.menu().classes('rounded-xl p-3 shadow-lg') as menu:
            def choose(month):
                menu.close()
                return on_select(date(year, month, 1))

            def show_year(value):
                nonlocal year
                year = value
                year_label.text = f'{year}년'
                previous.set_enabled(year > 2)
                following.set_enabled(year < 9998)
                active = current_date()
                for month, button in enumerate(months, 1):
                    selected = (year, month) == (active.year, active.month)
                    button.props.update(flat=not selected)
                    button.props(f'aria-pressed={str(selected).lower()}')

            year = current.year
            with ui.row().classes('w-full items-center justify-between mb-2'):
                previous = ui.button(icon='chevron_left', on_click=lambda: show_year(year - 1)).props(
                    'flat round dense aria-label="이전 연도"')
                year_label = ui.label().classes('font-bold')
                following = ui.button(icon='chevron_right', on_click=lambda: show_year(year + 1)).props(
                    'flat round dense aria-label="다음 연도"')
            with ui.grid(columns=3).classes('gap-1'):
                months = [ui.button(f'{month}월', on_click=lambda m=month: choose(m)).props('dense')
                          for month in range(1, 13)]
            show_year(year)
            menu.on('before-show', lambda: show_year(current_date().year), args=[])
    return heading
