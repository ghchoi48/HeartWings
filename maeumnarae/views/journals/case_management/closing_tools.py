"""종결보고서 각 절에서 원본을 검토하고 선택한 사본만 반영한다."""

from datetime import datetime

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.repositories.journals.closing_repo import ClosingRepository
from maeumnarae.services.case_management.closing import goal_rows
from maeumnarae.services.case_management.report_roles import summary_targets
from maeumnarae.views.journals.case_management.references import PAGE_SIZE, append_text


class ClosingTools:
    def __init__(self, dialog, view):
        self.dialog = dialog
        self.view = view
        self.roles = view.roles
        self.controls = {role: view.controls[fid] for role, fid in self.roles.items()}
        self.repo = ClosingRepository(dialog.cases.database, dialog.case) if dialog.case else None
        self.panels = {}
        if 'basic' in view.actions and ('started_on' in self.roles or 'closed_on' in self.roles):
            with view.actions['basic']:
                ui.label('시작일은 첫 완료일, 종결일은 사례 종결일 또는 마지막 완료일입니다. 보고서에서 수정할 수 있습니다.').classes('text-sm')
        if 'summary' in view.actions:
            with view.actions['summary']:
                ui.label('현재 사례의 완료 일지만 합산합니다. 예약·취소는 제외하며 연결한 교사 자문과 검사는 별도로 표시합니다.').classes('text-sm')
        if not self.repo:
            if view.actions:
                with next(iter(view.actions.values())):
                    ui.label('사례를 저장한 뒤 자료를 불러올 수 있습니다.')
            return
        if 'support_plan' in view.actions:
            with view.actions['support_plan']:
                ui.button('추수 상담 일정 등록·수정', icon='event_repeat', on_click=dialog.open_followups).props('outline dense')
        for key, title in [('summary', '진행 현황 다시 집계'), ('intake', '접수 면접에서 불러오기'),
                           ('formulation', '사례개념화에서 불러오기'), ('goals', '상담 목표와 평가 불러오기'),
                           ('assessment', '목표별 평가 불러오기')]:
            if key not in view.actions:
                continue
            with view.actions[key]:
                with ui.row().classes('gap-2'):
                    ui.button(title, icon='sync' if key == 'summary' else 'library_add',
                              on_click=lambda k=key: self.load(k)).props('outline dense')
                    if key == 'summary':
                        ui.button('교사 자문 연결 관리', icon='link',
                                  on_click=lambda: self.load('consultations')).props('flat dense')
                self.panels[key] = ui.column().classes('w-full gap-2')
        if 'summary' in self.panels:
            self.panels['consultations'] = self.panels['summary']

    def live(self):
        return (self.dialog.live() and self.dialog.body.content is self.view
                and not self.dialog.saving and not self.dialog.confirming)

    async def load(self, key, offset=0):
        if not self.live():
            return
        panel = self.panels[key]
        panel.clear()
        with panel:
            message = ui.label('불러오는 중…').classes('text-sm').props('role=status')
            ui.button('목록 닫기', on_click=panel.clear).props('dense flat')
        try:
            if key == 'summary':
                items = await run.io_bound(self.repo.summary)
            elif key == 'consultations':
                items = await run.io_bound(self.repo.consultations, offset=offset, limit=PAGE_SIZE + 1)
            elif key in ('goals', 'assessment'):
                items = await run.io_bound(self.repo.page, 'goal', offset=offset, limit=PAGE_SIZE + 1)
            else:
                items = await run.io_bound(self.repo.excerpts, key)
            if not self.live() or message.is_deleted:
                return
            with panel:
                if key == 'summary':
                    self.summary(items, message)
                    return
                if not items:
                    message.text = '불러올 기록이 없습니다.'
                    return
                if key in ('intake', 'formulation'):
                    message.text = '선택한 문구를 해당 항목 끝에 추가합니다.'
                    for item in items:
                        self.excerpt(key, item)
                    return
                if key == 'consultations':
                    message.text = ('교사 자문 목록에서 이 사례와 관련된 기록만 연결하세요. 연결과 해제는 즉시 저장됩니다. '
                                    '보고서에는 다시 집계한 값을 확인하고 반영하세요.')
                    for item in items[:PAGE_SIZE]:
                        day = datetime.fromisoformat(item.starts_at).astimezone(KST)
                        action = '연결 해제' if item.linked_at else '연결'
                        status = ' · 집계 제외' if item.status != 'completed' else ''
                        ui.button(f'{action} · {day:%Y.%m.%d %H:%M} · {item.teacher} · {item.title}{status}',
                                  on_click=lambda i=item: self.link(i, message)).props('flat align=left')
                else:
                    message.text = ('완료 회기와 별도 평가를 주체와 기준별로 나눕니다. '
                                    '목표를 선택하면 기존 행을 유지하고 새 행을 추가합니다.')
                    for item in items[:PAGE_SIZE]:
                        ui.button(item.title, icon='add', on_click=lambda i=item: self.goal(
                            i, key, message)).props('flat align=left')
                with ui.row():
                    if offset:
                        ui.button('이전', on_click=lambda: self.load(key, offset - PAGE_SIZE)).props('flat')
                    if len(items) > PAGE_SIZE:
                        ui.button('다음', on_click=lambda: self.load(key, offset + PAGE_SIZE)).props('flat')
        except (DatabaseError, ValueError):
            if self.live() and not message.is_deleted:
                message.text = '자료를 불러오지 못했습니다. 사례를 다시 확인하세요.'

    def excerpt(self, kind, item):
        target, title, text = item
        with ui.expansion(title).classes('w-full'):
            excerpt = ui.textarea(value=text).props('outlined rows=4').classes('w-full')
            destination = None
            if kind == 'intake':
                labels = {f.id: f.label for f in self.view.form.fields()}
                options = {k: labels[self.roles[k]] for k in ('referral', 'initial_concern') if k in self.roles}
                destination = ui.select(options, value=target if target in options else next(iter(options)),
                                        label='삽입 위치').props('outlined dense')
            ui.button('문구 추가', on_click=lambda: self.append(
                kind, item, destination.value if destination else target, excerpt)).props('flat')

    async def append(self, kind, item, target, excerpt):
        if not self.live() or excerpt.is_deleted or not (excerpt.value or '').strip():
            return
        try:
            current = await run.io_bound(self.repo.excerpts, kind)
        except (DatabaseError, ValueError):
            current = []
        if not self.live() or excerpt.is_deleted:
            return
        if item not in current:
            ui.notify('원본을 확인할 수 없습니다. 다시 불러와 주세요.', type='warning')
            return
        append_text(self.controls[target], 'multiline', excerpt.value or '')
        ui.notify('보고서에 추가했습니다.')

    def summary(self, values, message):
        message.text = '저장하거나 직접 입력한 값은 유지됩니다. 교체할 항목은 먼저 비워 주세요.'
        choices = {}
        values = summary_targets(self.roles, values)
        for field in self.view.form.fields():
            key = field.id
            if key not in values:
                continue
            value = values[key]
            control = self.view.controls[key]
            if control.value == value or (value == '' and control.value is None):
                continue
            allowed = self.can_fill(key)
            display = '없음' if value == '' else value
            label = f'{field.label} · {display}' + ('' if allowed else ' (기존 값 유지)')
            choices[key] = ui.checkbox(label, value=allowed).classes('whitespace-pre-wrap break-all')
            choices[key].set_enabled(allowed)
        if not choices:
            message.text = '현재 집계와 같습니다.'
            return

        async def apply():
            if not self.live() or message.is_deleted:
                return
            try:
                current = await run.io_bound(self.repo.summary)
            except (DatabaseError, ValueError):
                current = {}
            if not self.live() or message.is_deleted:
                return
            current = summary_targets(self.roles, current)
            if any(current.get(k) != v for k, v in values.items() if k != self.roles.get('as_of')):
                message.text = '집계 대상이 변경되었거나 확인할 수 없습니다. 다시 집계해 주세요.'
                return
            changes = {k: values[k] for k, option in choices.items() if option.value and self.can_fill(k)}
            try:
                self.dialog.editor.data.updated({**self.view.changes(), **changes})
            except ValueError:
                message.text = '입력값이나 집계 자료가 서식의 허용 범위를 벗어납니다.'
                return
            for key, value in changes.items():
                self.view.controls[key].value = value
                self.dialog.automatic[key] = value
            self.panels['summary'].clear()
            self.dialog.refresh()

        ui.button('선택 항목 반영', on_click=apply).set_enabled(any(c.enabled for c in choices.values()))

    def can_fill(self, key):
        current = self.view.controls[key].value
        return current in ('', None) or current == self.dialog.automatic.get(key)

    async def link(self, item, message):
        if not self.live() or message.is_deleted:
            return
        try:
            await run.io_bound(self.repo.change_consultation, item)
            if self.live() and not message.is_deleted:
                await self.load('consultations')
        except (DatabaseError, ValueError):
            if self.live() and not message.is_deleted:
                message.text = '연결을 변경하지 못했습니다. 목록을 다시 열어 주세요.'

    async def goal(self, item, key, message):
        if not self.live() or message.is_deleted:
            return
        try:
            history = await run.io_bound(self.repo.goal_history, item.key)
            if not self.live() or message.is_deleted:
                return
            plan, outcomes = goal_rows(history)
            additions = {'outcomes': outcomes} if 'outcomes' in self.controls else {}
            if key == 'goals':
                additions['plans'] = [plan]
            changes = self.view.changes()
            for name, rows in additions.items():
                control = self.controls[name]
                existing = control.value
                additions[name] = [row for row in rows if row not in existing]
                changes[self.roles[name]] = existing + additions[name]
            self.dialog.editor.data.updated(changes)
            for name, rows in additions.items():
                for row in rows:
                    self.controls[name].add(row)
            message.text = '선택한 목표를 반영했습니다.' if any(additions.values()) else '같은 내용이 이미 있습니다.'
        except (DatabaseError, ValueError):
            if self.live() and not message.is_deleted:
                message.text = '목표를 추가할 수 없습니다. 원본과 보고서 분량을 확인하세요.'
