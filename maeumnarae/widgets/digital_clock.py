"""한국 표준시 디지털 시계 위젯."""

from datetime import datetime, timedelta, timezone

from nicegui import ui

from maeumnarae.widgets.base import BuiltinWidget


class DigitalClock(BuiltinWidget):
    kind = 'clock'
    title = '디지털 시계'
    icon = 'schedule'

    size = (8, 8)

    def build(self) -> None:
        with ui.column().classes('w-full items-center justify-center flex-1 gap-3 py-8'):
            date = ui.label().classes('home-secondary text-slate-500')
            clock = ui.label().classes('text-5xl font-bold text-primary tabular-nums')
            ui.label('한국 표준시 · KST').classes('home-secondary text-xs text-slate-400')

            def tick():
                now = datetime.now(timezone(timedelta(hours=9)))
                date.text = f'{now:%Y년 %m월 %d일} ({"월화수목금토일"[now.weekday()]})'
                clock.text = now.strftime('%H:%M:%S')

            tick()
            self.timer = ui.timer(1, tick)
