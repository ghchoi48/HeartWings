"""상담 사례 선택 목록과 상태 변경 대화상자."""

from nicegui import ui

from maeumnarae.core.case_models import CaseStateInput, CaseSummary
from maeumnarae.core.dates import KST, today_kst

STATES = {'intake': '접수', 'active': '진행 중', 'paused': '일시 중단', 'closed': '종결', 'follow_up': '추수 관리'}
FILTERS = {'all': '전체', 'active': '진행 중', 'closed': '종결'}

# 사용자 입력은 Vue의 텍스트 보간으로만 표시한다.
SELECTED = r"""
  <div class="row full-width content-start overflow-hidden"
       style="gap: .5rem; height: 1.5rem; min-width: 0; font-size: 1rem; line-height: 1.5rem">
    <div class="row no-wrap items-center" style="flex: 1 1 auto; min-width: 0; gap: .5rem">
      <q-chip dense size=".875rem"
              :class="({
                '접수': 'bg-blue-1 text-blue-10',
                '진행 중': 'bg-green-1 text-green-10',
                '일시 중단': 'bg-yellow-2 text-brown-9'
              })[props.opt.label.split('\n')[1]] || 'bg-grey-3 text-grey-9'"
              class="col-auto q-ma-none" style="height: 1.5rem">
        {{ props.opt.label.split('\n')[1] }}
      </q-chip>
      <strong class="ellipsis" style="font-weight: 600">{{ props.opt.label.split('\n')[0] }}</strong>
    </div>
    <div class="text-slate-500 col-auto" style="white-space: nowrap; font-size: .875rem">
      {{ props.opt.label.split('\n')[2] }}
    </div>
  </div>
"""
OPTION = ('<q-item v-bind="props.itemProps" style="padding: 1rem"><q-item-section>' + SELECTED +
          r"""<div class="text-sm q-mt-xs">{{ props.opt.label.split('\n')[3] }}</div></q-item-section></q-item>""")


def case_label(case: CaseSummary) -> str:
    last = case.last_completed.astimezone(KST).strftime('%Y.%m.%d') if case.last_completed else '없음'
    return '\n'.join([
        ' '.join(case.title.splitlines()), STATES.get(case.status, '미지정'),
        f'완료 {case.completed_count}회 · 최근 상담 {last}',
        ' · '.join(f'{name} {case.report_label(kind)}' for kind, name in
                   [('intake', '접수'), ('formulation', '개념화'), ('closing', '종결')]),
    ])


def transition(case: CaseSummary, status: str) -> CaseStateInput:
    today = today_kst()
    return CaseStateInput(status=status, status_changed_on=today,
                          started_on=case.started_on or (today if status == 'active' else None),
                          closed_on=today if status == 'closed' else case.closed_on if status == 'follow_up' else None)


def choose_state(menu: ui.menu, case: CaseSummary, on_change):
    async def apply():
        menu.close()
        await on_change(case, choice.value)

    menu.clear()
    with menu, ui.column().classes('p-4 w-80 max-w-full gap-3'):
        choice = ui.select(STATES, value=case.status, label='변경할 상태').props('outlined dense').classes('w-full')
        ui.label('상태를 바꿔도 예약과 일지, 보고서는 그대로 유지됩니다.').classes('text-sm')
        if case.status == 'closed':
            ui.label('상담을 재개하려면 진행 중을 선택하세요.')
        with ui.row().classes('w-full justify-end gap-2'):
            ui.button('취소', on_click=menu.close).props('flat')
            ui.button('변경', on_click=apply).bind_enabled_from(
                choice, 'value', lambda value: value in STATES and value != case.status)
    menu.open()
