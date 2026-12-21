"""상담 사례 선택 목록과 상태 변경 대화상자."""

from nicegui import ui

from maeumnarae.core.case_models import CaseStateInput, CaseSummary
from maeumnarae.core.dates import KST, today_kst

STATES = {'intake': '접수', 'active': '진행 중', 'paused': '일시 중단', 'closed': '종결', 'follow_up': '추수 관리'}
DOCUMENTS = {'not_started': '미작성', 'in_progress': '작성 중', 'completed': '작성 완료'}
FILTERS = {'all': '전체', 'active': '진행 중', 'closed': '종결'}

# 사용자 입력은 Vue의 텍스트 보간으로만 표시한다.
SELECTED = r"""
  <div class="column full-width">
    <div class="row items-center q-gutter-x-sm">
      <q-badge outline>{{ props.opt.label.split('\n')[1] }}</q-badge>
      <strong class="col ellipsis">{{ props.opt.label.split('\n')[0] }}
        <q-tooltip>{{ props.opt.label.split('\n')[0] }}</q-tooltip>
      </strong>
    </div>
    <div class="text-caption">{{ props.opt.label.split('\n')[2] }}</div>
    <div class="row q-gutter-xs">
      <q-badge v-for="item in props.opt.label.split('\n').slice(3)" :key="item" outline>
        {{ item }}
      </q-badge>
    </div>
  </div>
"""
OPTION = '<q-item v-bind="props.itemProps"><q-item-section>' + SELECTED + '</q-item-section></q-item>'


def case_label(case: CaseSummary) -> str:
    last = case.last_completed.astimezone(KST).strftime('%Y.%m.%d') if case.last_completed else '없음'
    return '\n'.join([
        ' '.join(case.title.splitlines()), STATES.get(case.status, '미지정'),
        f'완료 {case.completed_count}회 · 최근 상담 {last}',
        f'접수 {DOCUMENTS.get(case.intake, "미지정")}',
        f'개념화 {DOCUMENTS.get(case.formulation, "미지정")}',
        f'종결 {DOCUMENTS.get(case.closing, "미지정")}',
        *(f'{name} 항목별 {DOCUMENTS[status]}' for name, status in (
            ('접수', case.structured_intake), ('개념화', case.structured_formulation),
            ('종결', case.structured_closing)) if status),
    ])


def transition(case: CaseSummary, status: str) -> CaseStateInput:
    today = today_kst()
    return CaseStateInput(status=status, status_changed_on=today,
                          started_on=case.started_on or (today if status == 'active' else None),
                          closed_on=today if status == 'closed' else case.closed_on if status == 'follow_up' else None)


async def choose_state(case: CaseSummary):
    with ui.dialog() as dialog, ui.card().classes('p-6 w-96 max-w-full'):
        ui.label('사례 상태 변경').classes('text-lg font-bold')
        ui.label(case.title).classes('break-all')
        ui.label(f'현재 {STATES.get(case.status, "미지정")} · 남은 예약 {case.scheduled_count}건')
        ui.label('상태를 바꿔도 예약과 일지, 보고서는 그대로 유지됩니다.').classes('text-sm')
        if case.status == 'closed':
            ui.label('상담을 재개하려면 진행 중을 선택하세요.')
        choice = ui.select(STATES, value=case.status, label='변경할 상태').props('outlined').classes('w-full')
        with ui.row().classes('w-full justify-end'):
            ui.button('취소', on_click=lambda: dialog.submit(None)).props('flat')
            ui.button('변경', on_click=lambda: dialog.submit(choice.value)).bind_enabled_from(
                choice, 'value', lambda value: value in STATES and value != case.status)
    try:
        return await dialog
    finally:
        dialog.delete()
