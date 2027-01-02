"""현재 보고서와 최신 원본만 비교한다. 이전 원문을 추정하거나 자동으로 교체하지 않는다."""

from nicegui import run, ui

from maeumnarae.services.case_management.report_import import fingerprint
from maeumnarae.services.case_management.report_sources import SAME, inspect_sources

NAMES = {'intake': '접수면접', 'formulation': '사례개념화', 'family': '학생 가족 정보', 'student': '학생 정보',
         'goal': '상담 목표와 평가', 'goals': '상담 목표와 평가', 'summary': '진행 현황'}


def preview(field, value):
    if field.type == 'table':
        return '\n\n'.join('\n'.join(f'{c.label} · {row[c.id]}' for c in field.columns if row.get(c.id))
                           for row in value)
    return '\n'.join(field.texts(value)) or '없음'


def comparison(title, text):
    with ui.column().classes('w-full gap-1 min-w-0'):
        ui.label(title).classes('text-sm font-medium text-slate-600')
        ui.label(text).classes('w-full text-sm whitespace-pre-wrap break-all max-h-36 overflow-auto select-text')


class SourceTracker:
    def __init__(self, tools):
        self.tools = tools
        self.button = ui.button('원본 확인', icon='sync', on_click=self.check).props('flat dense')
        self.button.set_visibility(False)
        self.ticket = 0
        self.checks = {}
        self.panels = {}
        self.values = {}
        self.edits = {}
        self.dismissed = set()

    def bind(self):
        self.ticket += 1
        self.checks.clear()
        self.values.clear()
        self.edits.clear()
        self.dismissed.clear()
        for panel in self.panels.values():
            if not panel.is_deleted:
                panel.delete()
        self.panels.clear()
        enabled = bool(self.tools.view and self.tools.dialog.editor.data.origins)
        self.button.set_visibility(enabled)
        self.button.text = '원본 확인'
        if enabled:
            ticket = self.ticket
            ui.timer(0.15, lambda: self.check(automatic=True) if ticket == self.ticket else None, once=True)

    async def check(self, *, automatic=False):
        if not self.tools.live():
            return
        self.ticket += 1
        ticket = self.ticket
        d = self.tools.dialog
        data = d.editor.data
        result = await run.io_bound(inspect_sources, d.cases.database, d.case, d.student, data.definition, data.origins)
        if ticket != self.ticket or not self.tools.live():
            return
        self.checks = result
        self.dismissed.clear()
        self.values.clear()
        self.edits.clear()
        self.refresh()
        if not automatic:
            count = self.count()
            ui.notify(f'확인할 항목이 {count}개 있습니다.' if count else '표시된 항목은 원본과 동일합니다.')

    def count(self):
        return sum(panel.visible and self.tools.view.groups[k].visible for k, panel in self.panels.items())

    def refresh(self):
        if not self.checks:
            return
        view = self.tools.view
        traces = self.tools.dialog.editor.data.origins
        for key, checks in self.checks.items():
            values = self.tools.dialog.outline.last_values
            value = values[key] if key in values else view.controls[key].value
            if key in self.values and self.values[key] == value:
                continue
            self.values[key] = value
            edited = fingerprint(value) != traces[key].target
            if self.edits.get(key) == edited:
                continue
            self.edits[key] = edited
            changed = [(check, check.status(edited)) for check in checks
                       if check.status(edited) != SAME and (key, check.original) not in self.dismissed]
            if not changed and key not in self.panels:
                continue
            if key not in self.panels:
                with view.groups[key] as group:
                    self.panels[key] = ui.column().classes('w-full gap-1')
                    self.panels[key].move(group, 1)
            panel = self.panels[key]
            panel.clear()
            panel.set_visibility(bool(changed))
            for check, status in changed:
                with panel, ui.row().classes('w-full gap-2 items-center'):
                    ui.label(f'{NAMES[check.original.source]} · {status}').classes('text-sm font-medium')
                    if check.latest:
                        ui.button('내용 비교', on_click=lambda k=key, c=check: self.compare(k, c)).props('dense flat')
                    ui.button('기존 내용 유지', on_click=lambda k=key, c=check: self.keep(k, c)).props(
                        'dense flat').tooltip('다음 원본 확인까지 안내를 숨깁니다.')

        count = self.count()
        self.button.text = f'원본 확인 ({count})' if count else '원본 확인'

    def keep(self, key, check):
        self.dismissed.add((key, check.original))
        self.edits.pop(key, None)
        self.values.pop(key, None)
        self.refresh()

    def compare(self, key, check):
        if not self.tools.live() or check not in self.checks.get(key, ()):
            return
        d, view = self.tools.dialog, self.tools.view
        field = next(f for f in view.form.fields() if f.id == key)
        before = view.controls[key].value
        ticket = self.ticket
        with d.card, ui.dialog() as popup, ui.card().classes('w-[48rem] max-w-[95vw] max-h-[92vh] gap-3'):
            popup.on('hide', popup.delete)
            ui.label(field.label).classes('font-semibold break-all')
            ui.label('반영하면 이 항목 전체를 최신 원본으로 교체합니다. 직접 추가한 내용도 바뀝니다.').classes('text-sm')
            with ui.element('div').classes('grid w-full grid-cols-1 sm:grid-cols-2 gap-3'):
                comparison('현재 보고서', preview(field, before))
                comparison('최신 원본 · ' + check.latest.source, preview(field, check.latest.value))
            message = ui.label().classes('text-sm empty:hidden').props('role=alert')

            def keep():
                if self.ticket == ticket:
                    self.keep(key, check)
                popup.close()

            async def replace():
                if not popup.value:
                    return
                apply.disable()
                error = await self.replace(key, check, before, ticket, popup)
                if not popup.value:
                    return
                if error:
                    message.text = error
                    return
                popup.close()
                ui.notify('최신 원본을 반영했습니다. 보고서를 저장해 주세요.')

            with ui.row().classes('w-full items-center justify-end gap-2'):
                ui.button('기존 내용 유지', on_click=keep).props('flat')
                apply = ui.button('변경 내용 반영', on_click=replace).props('unelevated')
        popup.open()
        return popup

    async def replace(self, key, check, before, ticket, popup):
        stale = '원본이나 작성 내용이 바뀌었습니다. 다시 확인해 주세요.'
        if self.ticket != ticket or not self.tools.live() or not popup.value:
            return stale
        d = self.tools.dialog
        data = d.editor.data
        latest = await run.io_bound(inspect_sources, d.cases.database, d.case, d.student, data.definition,
                                    {key: data.origins[key]})
        if (self.ticket != ticket or not self.tools.live() or not popup.value or check not in latest[key]
                or not self.tools.view.groups[key].visible or self.tools.view.controls[key].value != before):
            return stale
        try:
            self.tools.write({key: check.latest.value}, items={key: check.latest}, acknowledge=True)
        except ValueError:
            return '항목 형식이나 분량을 확인하세요. 기존 내용을 유지했습니다.'
        return ''
