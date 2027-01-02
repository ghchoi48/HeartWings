"""저장 여부와 구분되는 작성 상태 및 항목별 검토 표시."""

from functools import partial

from nicegui import ui

from maeumnarae.core.case_models import MARK_LABELS, WORK_LABELS
from maeumnarae.views.journals.case_management.report_fields import ReportFields
from maeumnarae.views.journals.case_management.report_layout import jump


class ReviewTools:
    def __init__(self, view):
        self.view = view
        self.flags = {}
        self.started = set()
        with ui.button(icon='fact_check').props('dense flat aria-label="작성 상태 변경"') as self.button:
            ui.tooltip('현재 서식의 작성 상태 변경')
            with ui.menu().props('auto-close'):
                ui.label('작성 상태 · 저장하면 반영됩니다.').classes('px-4 py-2 text-sm')
                for state, label in WORK_LABELS.items():
                    ui.menu_item(label, on_click=partial(self.choose, state))

    def choose(self, state):
        view = self.view
        if not view.live() or view.saving or not view.save_button.enabled:
            return
        view.clear_field_error()
        if state == 'complete':
            if not view.body.capture():
                view.error.text = view.body.message.text
                return
            if isinstance(view.body.content, ReportFields):
                missing = view.editor.data.missing()
                if missing:
                    key = missing[0]
                    if key in view.body.content.hidden_ids:
                        view.switch('detail')
                    jump(view.show_field_error(key, '필수 항목을 입력한 뒤 작성 완료를 선택하세요.'))
                    return
        view.editor.set_work_state(state)
        self.started.add(view.editor.source)
        view.input_changed()

    def refresh(self, changed):
        view = self.view
        editor = view.editor
        self.button.set_enabled(view.save_button.enabled)
        exists = (editor.original is not None if editor.source == 'structured' else
                  bool(editor.legacy.html.strip() or editor.revision > 1 or editor.legacy.review.encoded()))
        active = exists or changed or editor.source in self.started
        self.button.text = WORK_LABELS[editor.review.state] if active else '미작성'

    def bind(self):
        self.flags.clear()
        fields = self.view.body.content
        if not isinstance(fields, ReportFields):
            return
        for field in fields.form.fields():
            if field.id not in fields.headings:
                continue
            with fields.headings[field.id]:
                button = ui.button(color=None, on_click=partial(self.open_field, field)).props(
                    'flat dense').classes('review-flag shrink-0 text-sm')
                button.tooltip('항목 검토 표시')
                self.flags[field.id] = button
                self.update_flag(field)

    def update_flag(self, field):
        button = self.flags[field.id]
        mark = self.view.editor.review.marks.get(field.id)
        button.set_icon({'later': 'schedule', 'na': 'do_not_disturb_on'}.get(mark, 'outlined_flag'))
        button.text = MARK_LABELS.get(mark, '')
        button.props['aria-label'] = f'{field.label} · {button.text or "검토 표시"} 변경'

    async def open_field(self, field):
        view = self.view
        fields = view.body.content
        with view.card, ui.dialog() as dialog, ui.card().classes('w-96 max-w-full gap-3'):
            ui.label(field.label).classes('text-lg font-bold break-all')
            ui.label('검토 표시는 인쇄와 PDF에 나오지 않습니다.').classes('text-sm')
            if field.required:
                ui.label('필수 항목은 해당 없음으로 표시할 수 없습니다.').classes('text-sm')
            else:
                if not field.empty(fields.controls[field.id].value):
                    ui.label('이미 입력한 내용이 있습니다.').classes('font-medium')
                ui.label('해당 없음은 입력률에서 제외됩니다. 내용은 지워지지 않으며 기존 출력 설정을 따릅니다.').classes('text-sm')
            for mark, label in MARK_LABELS.items():
                ui.button(label, on_click=lambda m=mark: dialog.submit(m)).props('outline').classes(
                    'w-full').set_enabled(mark != 'na' or not field.required)
            with ui.row().classes('w-full justify-end'):
                ui.button('표시 해제', on_click=lambda: dialog.submit('')).props('flat')
                ui.button('취소', on_click=dialog.close).props('flat')
        try:
            mark = await dialog
            if mark is not None and view.live() and not view.saving and fields is view.body.content:
                self.mark(field, mark)
        finally:
            if not dialog.is_deleted:
                dialog.delete()

    def mark(self, field, mark):
        editor = self.view.editor
        editor.review = editor.review.mark(field, mark)
        self.update_flag(field)
        self.view.input_changed()
