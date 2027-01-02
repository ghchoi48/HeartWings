"""홈에서 선택한 조건의 상세 자료는 일반 상담자 페이지에서만 조회한다."""

from datetime import datetime
from functools import partial

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.repositories.home.goal_summary import PAGE_SIZE
from maeumnarae.views.journals.case_management.goal_dialog import GoalDialog
from maeumnarae.widgets.goals import labels


async def show_goals(shell, metric, day, ahead, gap):
    home = shell.home_view.repository
    db = home.database
    generation = db.session_generation
    with ui.row().classes('w-full items-center'):
        ui.button('홈', icon='arrow_back', on_click=lambda: shell.navigate('home')).props('flat')
        ui.label('상담 목표 · ' + labels(ahead, gap)[metric]).classes('text-xl font-bold')
        ui.label(f'{day} 기준').classes('text-sm')
    body = ui.column().classes('w-full gap-2 flex-nowrap')
    request = 0

    def active():
        return (not body.is_deleted and shell.active_page == 'goal_list' and not db.is_locked
                and generation == db.session_generation)

    async def open_case(item):
        if not active() or not await shell.navigate('counseling'):
            return
        view = shell.counseling_view
        shell.counseling_tabs.set_value('logs')
        await view.select_student(item['student_id'], preferred_case=item['case_id'])
        if shell.active_page != 'counseling' or db.is_locked or db.session_generation != generation:
            return
        case = view.selected_case
        if (case and case.student_id == item['student_id'] and case.id == item['case_id']
                and case.created_at == datetime.fromisoformat(item['created_at'])):
            await view.open_case_tool(GoalDialog, goal_id=item['id'])
        else:
            ui.notify('선택한 사례를 다시 확인해 주세요.')

    async def page(offset):
        nonlocal request
        if not active():
            return
        request += 1
        ticket = request
        body.clear()
        with body:
            ui.label('목표를 불러오는 중…')
        try:
            rows = await run.io_bound(home.goal_summary, day, ahead, gap, metric, offset)
        except DatabaseError:
            rows = None
        if not active() or ticket != request:
            return
        body.clear()
        with body:
            if rows is None:
                ui.button('다시 불러오기', on_click=partial(page, offset)).props('outline')
                return
            if not rows:
                ui.label('이 조건에 해당하는 목표가 없습니다.')
            for item in rows[:PAGE_SIZE]:
                with ui.card().props('flat bordered').classes('w-full p-3 gap-1 shrink-0'):
                    with ui.row().classes('w-full items-center'):
                        ui.label(f"{item['name']} · {item['title']}").classes('flex-1 break-all')
                        ui.button('사례 열기', icon='arrow_forward', on_click=partial(open_case, item)).props('flat')
                    ui.label(item['goal']).classes('font-semibold break-all')
                    if metric == 'achieved':
                        ui.label('달성일 · ' + item['reached'])
                    elif metric == 'unrated':
                        ui.label('최근 평가 · ' + (item['last_day'] or '기록 없음'))
                    elif item['review_on']:
                        ui.label('검토일 · ' + item['review_on'])
            with ui.row():
                if offset:
                    ui.button('이전', on_click=partial(page, offset - PAGE_SIZE)).props('flat')
                if len(rows) > PAGE_SIZE:
                    ui.button('다음', on_click=partial(page, offset + PAGE_SIZE)).props('flat')

    await page(0)
