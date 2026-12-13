"""앱 실행 중 한 번만 업데이트를 확인하고 릴리스 변경사항을 표시한다."""

import sys
import webbrowser
from contextlib import suppress
from pathlib import Path
from threading import Event

from nicegui import run, ui

from maeumnarae.core.desktop import shutdown_after_update
from maeumnarae.core.program_info import PROGRAM_VERSION
from maeumnarae.services.system.updates import Release, fetch_update


def show_update_dialog(release: Release) -> None:
    installer = release.installer if sys.platform == 'win32' else None
    downloaded: Path | None = None
    cancelled = Event()
    launching = False

    def remove_download():
        nonlocal downloaded
        if downloaded:
            with suppress(OSError):
                downloaded.unlink(missing_ok=True)
            downloaded = None

    def discard():
        if not launching:
            cancelled.set()
            remove_download()

    async def download():
        nonlocal downloaded
        if cancelled.is_set() or not download_button.enabled or downloaded:
            return
        if installer is None:
            await run.io_bound(webbrowser.open, release.url)
            return
        received = 0

        # 다운로드 스레드는 바이트 수만 기록하고 화면은 UI 타이머에서 갱신한다.
        def record_progress(count: int):
            nonlocal received
            received = count

        def refresh_progress():
            count = received
            progress.set_value(count / installer.size)
            if count == installer.size:
                status.set_text('다운로드한 설치 파일을 확인하는 중입니다…')
            else:
                status.set_text(f'설치 파일 다운로드 중 · {count * 100 // installer.size}%')

        download_button.disable()
        download_button.set_visibility(False)
        refresh_progress()
        progress.set_visibility(True)
        timer = ui.timer(0.1, refresh_progress)
        try:
            downloaded = await run.io_bound(installer.download, cancelled, record_progress)
        except (OSError, ValueError):
            if not cancelled.is_set():
                status.set_text('다운로드 또는 파일 검증에 실패했습니다. 다시 시도해 주세요.')
                download_button.set_visibility(True)
                download_button.enable()
            return
        finally:
            timer.cancel()
            if not progress.is_deleted:
                progress.set_visibility(False)
        if cancelled.is_set() or dialog.is_deleted or not dialog.value:
            discard()
            return
        if downloaded:
            status.set_text('다운로드 완료. 실행하면 설치 프로그램이 시작되고 마음나래가 종료됩니다. 저장하지 않은 내용은 사라집니다.')
            launch_button.set_visibility(True)

    async def launch():
        nonlocal launching
        if launching or not downloaded or not installer or cancelled.is_set():
            return
        launching = True
        dialog.props('persistent')
        cancel_button.disable()
        launch_button.props('loading')
        try:
            if not await run.io_bound(installer.launch, downloaded):
                return
        except (OSError, ValueError):
            launching = False
            dialog.props(remove='persistent')
            cancel_button.enable()
            launch_button.props(remove='loading')
            status.set_text('설치 파일을 확인하거나 실행할 수 없습니다. 다시 다운로드해 주세요.')
            remove_download()
            launch_button.set_visibility(False)
            download_button.enable()
            download_button.set_visibility(True)
            return
        shutdown_after_update()

    with ui.dialog() as dialog, ui.card().classes('w-[640px] max-w-full max-h-[85vh] flex-nowrap'):
        ui.label('새 버전 알림').classes('text-xl font-bold')
        ui.label(f'현재 버전 {PROGRAM_VERSION} → 새 버전 {release.version}').classes('text-sm text-slate-500')
        ui.separator()
        with ui.column().classes('w-full min-h-0 overflow-auto'):
            # 릴리스 본문을 HTML로 실행하지 않고 줄바꿈을 유지한다.
            ui.label(release.notes).classes('w-full whitespace-pre-wrap break-words')
        ui.separator()
        status = ui.label('다운로드한 뒤 실행을 누르면 마음나래가 종료됩니다.' if installer else
                          '릴리스 페이지에서 설치 파일을 다운로드해 주세요.').classes('text-sm text-slate-500')
        progress = ui.linear_progress(value=0, size='8px', show_value=False).classes('w-full shrink-0')
        progress.props('rounded instant-feedback')
        progress.set_visibility(False)
        with ui.row().classes('w-full justify-end shrink-0'):
            cancel_button = ui.button('취소', on_click=dialog.close).props('flat')
            download_button = ui.button('다운로드' if installer else '다운로드 페이지 이동',
                                        icon='download' if installer else 'open_in_new', on_click=download)
            launch_button = ui.button('실행', icon='play_arrow', on_click=launch)
            launch_button.set_visibility(False)
    dialog.on_value_change(lambda: discard() if not dialog.value else None)
    dialog.client.on_delete(discard)
    dialog.open()


class StartupUpdateCheck:
    def __init__(self) -> None:
        self.checked = False

    async def check(self) -> None:
        if self.checked:
            return
        self.checked = True
        release = await run.io_bound(fetch_update)
        if release is not None:
            show_update_dialog(release)
