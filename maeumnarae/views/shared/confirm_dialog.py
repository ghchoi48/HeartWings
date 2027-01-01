"""편집 화면에서 사용하는 변경 내용 폐기 확인."""
from nicegui import ui


async def confirm_discard(
    message: str = '저장하지 않은 내용을 버릴까요?',
    *,
    title: str | None = None,
    confirm_text: str = '변경 내용 버리기',
    cancel_text: str = '계속 작성',
) -> bool:
    """사용자가 명시적으로 폐기를 선택했을 때만 True를 반환한다."""
    with ui.context.client.content:
        # NiceGUI가 다이얼로그 생성 위치에 남기는 숨은 요소도 함께 정리한다.
        host = ui.element('div').classes('hidden')
    dialog = None
    try:
        with host:
            dialog = ui.dialog().props('persistent')
        with dialog, ui.card().classes('confirm-discard'):
            if title:
                ui.label(title).classes('text-lg font-semibold')
            ui.label(message).classes('text-base' if title else 'text-xl font-bold')
            with ui.row().classes('w-full justify-end'):
                ui.button(cancel_text, on_click=lambda: dialog.submit(False)).props('flat')
                ui.button(confirm_text, on_click=lambda: dialog.submit(True)).props('color=negative')
        return (await dialog) is True
    finally:
        if dialog is not None and not dialog.is_deleted:
            dialog.delete()
        if not host.is_deleted:
            host.delete()
