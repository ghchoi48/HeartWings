"""학교 설정을 이용하는 날짜별 나이스 급식 위젯."""

from datetime import datetime, timedelta, timezone

from nicegui import run, ui

from maeumnarae.widgets.base import BuiltinWidget

from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.services.school.neis import MEALS, SOURCE_URL, NeisError, fetch_meals, fetch_meal_week, text_lines


class Meal(BuiltinWidget):
    kind = 'meal'
    title = '급식'
    icon = 'restaurant'

    size = (8, 13)
    topics = ('school',)
    initial_load = 'reload'
    refresh_seconds = 3600

    def __init__(self, context):
        super().__init__(context)
        self.school = SchoolSettingsRepository(context.home.database)
        self.day = datetime.now(timezone(timedelta(hours=9))).date()
        self.meal = '2'
        self.generation = 0
        self.large = False

    def set_large(self, large):
        if self.large != large:
            self.large = large
            self.generation += 1

    def build_header_actions(self):
        ui.button(icon='refresh', on_click=self.reload).props(
            'flat round dense aria-label="급식 새로고침"').classes('shrink-0').tooltip('새로고침')

    def build(self):
        with ui.row().classes('w-full items-center justify-between flex-nowrap gap-1'):
            ui.button(icon='chevron_left', on_click=lambda: self.move(-1)).props('flat round aria-label="이전 날짜 급식"')
            self.date_label = ui.label().classes('font-semibold text-slate-700')
            ui.button(icon='chevron_right', on_click=lambda: self.move(1)).props('flat round aria-label="다음 날짜 급식"')
        with ui.row().classes('w-full items-center gap-2'):
            ui.select(MEALS, value='2', label='식사 구분', on_change=self.select).props('outlined dense').classes('flex-1')
            ui.button('오늘', on_click=self.today).props('flat dense')
        self.results = ui.column().classes('w-full gap-2')
        ui.link('출처: 나이스 교육정보 개방 포털', SOURCE_URL, new_tab=True).classes('home-secondary text-xs text-slate-400')

    async def move(self, delta):
        self.day += timedelta(days=delta)
        await self.reload()

    async def today(self):
        self.day = datetime.now(timezone(timedelta(hours=9))).date()
        await self.reload()

    async def select(self, event):
        self.meal = event.value
        await self.reload()

    async def reload(self):
        if self.results.is_deleted:
            return
        self.generation += 1
        generation = self.generation
        day, meal = self.day, self.meal
        self.date_label.text = f'{day:%Y.%m.%d} ({"월화수목금토일"[day.weekday()]})'
        self.results.clear()
        with self.results:
            ui.label('급식 정보를 불러오는 중입니다…').classes('text-sm text-slate-400')
        try:
            settings = await run.io_bound(self.school.get)
            if generation != self.generation or self.results.is_deleted:
                return
            start = day - timedelta(days=day.weekday()) if self.large else day
            operation = fetch_meal_week if self.large else fetch_meals
            rows = await self.context.fetch(operation, settings.neis_office_code,
                                            settings.neis_school_code, start, meal, settings.neis_api_key)
        except (DatabaseError, NeisError) as error:
            if generation != self.generation or self.results.is_deleted:
                return
            self.results.clear()
            with self.results:
                ui.label(str(error)).classes('text-sm text-slate-500')
            return
        if generation != self.generation or self.results.is_deleted:
            return
        self.results.clear()
        with self.results:
            if not rows:
                ui.label(f'{day:%m월 %d일} {MEALS[meal]} 급식 정보가 없습니다.').classes('text-sm text-slate-500')
            for row in rows:
                if self.large:
                    ui.label(datetime.strptime(row["MLSV_YMD"], "%Y%m%d").strftime("%m월 %d일")).classes("font-bold")
                ui.label(row.get('SCHUL_NM') or settings.school_name).classes('text-sm text-primary font-semibold')
                for dish in text_lines(row.get('DDISH_NM', '')):
                    ui.label(dish).classes('text-sm text-slate-700 break-words')
                if row.get('CAL_INFO'):
                    ui.label(row['CAL_INFO']).classes('text-xs text-slate-500')
            if rows:
                ui.label('메뉴 옆 숫자는 나이스 알레르기 식재료 번호입니다.').classes('text-xs text-slate-400')
