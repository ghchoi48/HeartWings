"""공용 입력란의 보조 동작과 표시 형식."""

from datetime import date

from nicegui import ui

from maeumnarae.core.dates import today_kst


def password_input(label: str, *, value: str = '') -> ui.input:
    """비밀번호와 인증키의 표시 여부를 키보드로도 전환한다."""
    field = ui.input(label, value=value, password=True).classes('password-field')

    def toggle():
        shown = field.props['type'] == 'password'
        field.props('type=text' if shown else 'type=password')
        button.props(f'aria-pressed={str(shown).lower()}')

    with field.add_slot('append'):
        button = ui.button(icon='visibility', color=None, on_click=toggle).props(
            'flat round dense type=button aria-label="입력값 표시" aria-pressed=false'
        ).classes('field-action field-eye').bind_enabled_from(field, 'enabled')
        # 키보드로 표시 버튼을 누를 때 입력란의 Enter 제출을 실행하지 않는다.
        button.on('keydown', js_handler='event => event.stopPropagation()')
    return field


def picker_cancel_button(control):
    """취소하면 이번에 선택기를 열기 직전의 입력값을 복구한다."""
    original = control.value

    def remember():
        nonlocal original
        original = control.value

    def cancel():
        control.value = original
        control.menu.close()

    control.menu.on('before-show', remember)
    ui.button('취소', on_click=cancel).props('outline')


def period_days(value: str | None) -> int:
    """기간의 양 끝을 포함하며, 비어 있거나 편집 중인 값은 0으로 처리한다."""
    if not value:
        return 0
    start, separator, end = value.partition(' - ')
    try:
        return max(0, (date.fromisoformat(end if separator else start) - date.fromisoformat(start)).days + 1)
    except ValueError:
        return 0


class DateInput(ui.date_input):
    """화면의 연월일 구분점과 저장·검증에 쓰는 ISO 날짜를 분리한다."""

    def __init__(self, label=None, *, value='', range_input=False, placeholder=None, on_change=None):
        super().__init__(label, value=value, range_input=range_input, placeholder=placeholder, on_change=on_change)
        self.button.classes('field-action field-calendar').props('dense aria-label="날짜 선택"')
        self.button.bind_enabled_from(self, 'enabled')
        self.menu.props('anchor="center middle" self="center middle"').classes('field-picker date-picker')
        self.picker.props('minimal flat')
        with self.menu, ui.row().classes('picker-actions'):
            if range_input:
                self._range_actions()
            else:
                ui.button('오늘', on_click=self._today).props('outline')
                ui.button('선택', on_click=self.menu.close).bind_text_from(
                    self, 'value', backward=self._selection_label)

    def _range_actions(self):
        self.menu.classes('period-picker')
        hint = ui.label().classes('period-hint')
        picker_cancel_button(self)
        confirm = ui.button('적용', on_click=self.menu.close)

        def refresh():
            count = period_days(self.value)
            hint.text = f'총 {count}일' if count else '시작일을 선택하세요'
            confirm.set_enabled(count > 0)

        def started():
            hint.text = '종료일을 선택하세요'
            confirm.disable()

        self.menu.on('before-show', refresh)
        self.picker.on('range-start', started)
        self.picker.on('range-end', refresh)
        self.on_value_change(refresh)
        refresh()

    @property
    def error(self) -> str | None:
        return self.props.get('error-message')

    @error.setter
    def error(self, message: str | None) -> None:
        self.props['error'] = bool(message)
        self.props['error-message'] = message

    def _today(self):
        day = today_kst()
        self.value = day.isoformat()
        self.picker.run_method('setCalendarTo', day.year, day.month)

    @staticmethod
    def _selection_label(value):
        try:
            day = date.fromisoformat(value or '')
        except ValueError:
            return '날짜 선택'
        return f'{day.month}월 {day.day}일 선택'

    def _value_to_model_value(self, value):
        return value.replace(' - ', ' ~ ').replace('-', '.') if value else value

    def _value_to_event_value(self, value):
        return value.replace(' ~ ', ' - ').replace('.', '-') if value else value

    def _event_args_to_value(self, event):
        return self._value_to_event_value(event.args)
