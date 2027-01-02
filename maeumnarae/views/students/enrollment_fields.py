"""학생 편집과 학년도 준비 화면의 학적 필드 동작."""

from collections.abc import Callable

from nicegui import ui

from maeumnarae.core.models import is_grade_applicable


def bind_grade_state(status: ui.select, grade: ui.select, classroom: ui.input) -> Callable[[], None]:
    """학적 상태에 학년을 연동하고 미리보기 갱신 후 다시 적용할 함수를 반환한다."""
    def update_grade_state():
        enabled = is_grade_applicable(status.value)
        if not enabled:
            grade.value = None
        grade.set_enabled(enabled)
        for control, label, required in ((grade, '학년', enabled), (classroom, '반', status.value == '재학')):
            control.label = f'* {label}' if required else label
            control.props['aria-required'] = str(required).lower()
            if not required:
                control.error = None

    status.on_value_change(lambda _: update_grade_state())
    update_grade_state()
    return update_grade_state
