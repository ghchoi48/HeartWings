"""오프라인·구글 편집기의 한국 시간과 종일 날짜 표시를 공유한다."""

from datetime import date, timedelta

from nicegui import ui

from maeumnarae.views.shared.form_inputs import DateInput
from maeumnarae.views.shared.time_inputs import time_input


class EventTimeFields:
    def __init__(self, first, last, all_day):
        with ui.row().classes('w-full items-start gap-2') as self.row:
            self.all_day = ui.checkbox('종일', value=all_day).classes('shrink-0 self-center')
            width = 'flex-1 min-w-36'
            self.day = DateInput('* 시작 날짜', value=str(first.date())).props('outlined').classes(width)
            self.start = time_input('* 시작 시간', value=first.strftime('%H:%M')).props('outlined').classes(width)
            self.separator = ui.label('~').classes('self-center shrink-0 text-slate-500')
            self.end = time_input('* 종료 시간', value=last.strftime('%H:%M')).props('outlined').classes(width)
            end_date = (last - timedelta(microseconds=1)).date() if all_day else last.date()
            self.end_day = DateInput('* 종료 날짜', value=str(end_date)).props('outlined').classes(width)
        self.hint = ui.label('종일 일정은 시작 날짜부터 종료 날짜까지 포함합니다.').classes('text-xs text-slate-500')
        self.previous_day = self.day.value
        self.day.on_value_change(self.sync_end_day)

    def sync_end_day(self, event):
        try:
            new_day = date.fromisoformat(event.value or '').isoformat()
        except ValueError:
            return
        if self.end_day.value == self.previous_day:
            self.end_day.value = new_day
        self.previous_day = new_day
