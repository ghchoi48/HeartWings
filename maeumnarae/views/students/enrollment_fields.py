"""학생 편집과 학년도 준비 화면의 학적 필드 동작."""

from collections.abc import Callable

from nicegui import ui

from maeumnarae.core.models import is_grade_applicable


def bind_grade_state(status: ui.select, grade: ui.select) -> Callable[[], None]:
    """학적 상태에 학년을 연동하고 미리보기 갱신 후 다시 적용할 함수를 반환한다."""
    def update_grade_state():
        enabled = is_grade_applicable(status.value)
        if not enabled:
            grade.value = None
        grade.set_enabled(enabled)

    status.on_value_change(lambda _: update_grade_state())
    update_grade_state()
    return update_grade_state
