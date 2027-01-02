"""네이티브 창 설정과 운영 로그. DB·화면 비즈니스 로직과 분리한다."""

import asyncio
import logging
import multiprocessing
import os
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock, Thread, Timer, current_thread

from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.core.startup import log_folders
from maeumnarae.core.splash import close_splash

ICON_PATH = RESOURCE_ROOT / 'icons' / 'icon.ico'
NATIVE_START_TIMEOUT = 30.0
NATIVE_SHUTDOWN_GRACE = 5.0
_original_open_window = None


def _exit_after_flush(code: int) -> None:
    """웹뷰의 비데몬 스레드가 남아 있어도 오류 로그를 기록하고 종료한다."""
    try:
        logging.shutdown()
        for stream in (sys.stdout, sys.stderr):
            if stream is not None:
                stream.flush()
    finally:
        os._exit(code)


def _guarded_open_window(*args, **kwargs) -> None:
    """spawn으로 직렬화할 수 있는 네이티브 자식 프로세스 진입점."""
    from nicegui.native import native_mode

    # frozen 자식은 application.main()을 거치지 않을 수 있다.
    if not logging.getLogger('nicegui').handlers:
        configure_logging(None)
    try:
        original = _original_open_window or native_mode._open_window
        create_window = native_mode.webview.create_window

        def create_fitted_window(*window_args, **window_kwargs):
            state_path = window_kwargs.pop('_maeumnarae_state_path', None)
            window = create_window(*window_args, **window_kwargs)
            if window is not None and window.frameless:
                _install_window_controls(window)
            if sys.platform == 'win32' and window is not None:
                if state_path:
                    from maeumnarae.core.window_state import install_window_state
                    install_window_state(window, Path(state_path), _fit_window_to_work_area)
                else:
                    window.events.before_show += _fit_window_to_work_area
            return window

        native_mode.webview.create_window = create_fitted_window
        try:
            original(*args, **kwargs)
        finally:
            native_mode.webview.create_window = create_window
    except BaseException:
        logging.getLogger('nicegui').exception('네이티브 창 초기화에 실패했습니다. 창 프로세스를 종료합니다.')
        _exit_after_flush(1)


def _install_window_controls(window) -> None:
    """현재 웹뷰에서만 호출 가능한 창 제어 동작을 연결한다."""
    mac_restore_frame = None
    mac_maximized_frame = None

    def mac_is_maximized():
        from Foundation import NSEqualRects
        return (mac_maximized_frame is not None
                and NSEqualRects(window.native.frame(), mac_maximized_frame))

    def mac_toggle_maximize():
        nonlocal mac_restore_frame, mac_maximized_frame
        if not window.resizable:
            return
        native = window.native
        if mac_is_maximized():
            frame = mac_restore_frame
            mac_restore_frame = mac_maximized_frame = None
        else:
            screen = native.screen()
            if screen is None:
                return
            mac_restore_frame = native.frame()
            frame = screen.visibleFrame()  # 메뉴 막대와 Dock을 제외한다.
            mac_maximized_frame = frame
        native.setFrame_display_(frame, True)
        sync_mac_maximize_icon()

    def sync_mac_maximize_icon():
        state = 'true' if mac_is_maximized() else 'false'
        # run_js는 Cocoa의 JS 완료를 기다리므로 메인 스레드에서 호출하면 교착된다.
        Thread(target=window.run_js, args=(
            f'document.documentElement.classList.toggle("window-maximized", {state})',
        ), daemon=True).start()

    def toggle_maximize():
        if sys.platform == 'win32':
            from System import Action
            from System.Windows.Forms import FormWindowState, Screen

            form = window.native

            def toggle():
                if form.WindowState == FormWindowState.Maximized:
                    form.WindowState = FormWindowState.Normal
                else:
                    form.MaximizedBounds = _maximized_work_area(Screen.FromControl(form))
                    form.WindowState = FormWindowState.Maximized

            form.Invoke(Action(toggle))
        elif sys.platform == 'darwin':
            from PyObjCTools import AppHelper
            AppHelper.callAfter(mac_toggle_maximize)
        elif hasattr(window.native, 'is_maximized'):
            from gi.repository import GLib

            def toggle():
                if window.native.is_maximized():
                    window.native.unmaximize()
                else:
                    window.native.maximize()

            GLib.idle_add(toggle)
        elif window.native.isMaximized():
            window.restore()
        else:
            window.maximize()

    def close_after_confirmation():
        window.confirm_close = False
        if sys.platform == 'darwin':
            bridge_thread = current_thread()

            def close_when_bridge_returns():
                # JS Promise 응답 전에 WKWebView를 닫으면 브리지 스레드가
                # evaluate_js에서 영원히 기다려 프로세스 종료를 막을 수 있다.
                bridge_thread.join()
                window.destroy()

            Thread(target=close_when_bridge_returns, daemon=True).start()
        else:
            window.destroy()

    def minimize_window():
        if sys.platform == 'darwin':
            from PyObjCTools import AppHelper
            # pywebview의 Cocoa 구현은 Python BrowserView를 sender로 넘긴다.
            AppHelper.callAfter(window.native.miniaturize_, None)
        else:
            window.minimize()

    def sync_maximize_icon():
        if not window.events.before_load.is_set():
            return
        if sys.platform == 'win32':
            from System.Windows.Forms import FormWindowState
            maximized = window.native.WindowState == FormWindowState.Maximized
        elif sys.platform == 'darwin':
            from PyObjCTools import AppHelper
            AppHelper.callAfter(sync_mac_maximize_icon)
            return
        elif hasattr(window.native, 'is_maximized'):
            maximized = window.native.is_maximized()
        else:
            maximized = window.native.isMaximized()
        state = 'true' if maximized else 'false'
        window.run_js(f'document.documentElement.classList.toggle("window-maximized", {state})')

    def install_drag():
        window.run_js((RESOURCE_ROOT / 'window-drag.js').read_text(encoding='utf-8'))

    window.events.loaded += install_drag
    window.events.loaded += sync_maximize_icon
    window.events.maximized += sync_maximize_icon
    window.events.restored += sync_maximize_icon
    if sys.platform == 'darwin':
        # Cocoa reports frame changes as a resize.
        window.events.resized += lambda width, height: sync_maximize_icon()
    window.expose(minimize_window, toggle_maximize, close_after_confirmation)
    window.close_after_confirmation = close_after_confirmation
    if sys.platform == 'win32' and window.resizable:
        from maeumnarae.core.windows_snap import install_windows_snap
        install_windows_snap(window)
        _install_resize_handles(window)


def _maximized_work_area(screen):
    """최대화 위치는 가상 데스크톱 절대 좌표가 아닌 모니터 내부 좌표다."""
    from System.Drawing import Rectangle

    area = screen.WorkingArea
    bounds = screen.Bounds
    return Rectangle(area.X - bounds.X, area.Y - bounds.Y, area.Width, area.Height)


def _fit_window_to_work_area(window, saved=None) -> None:
    """DPI 적용 후의 창 외곽을 작업 표시줄을 제외한 영역 안에 배치한다."""
    from System.Drawing import Point, Size
    from System.Windows.Forms import FormStartPosition, Screen

    form = window.native
    screen = Screen.FromControl(form)
    if saved:
        from System.Drawing import Rectangle
        screen = Screen.FromRectangle(Rectangle(saved['x'], saved['y'],
                                                 saved['width'], saved['height']))
    area = screen.WorkingArea
    form.MaximizedBounds = _maximized_work_area(screen)
    # 작은 화면/높은 배율에서는 최소 크기도 작업 영역보다 작아야 한다.
    form.MinimumSize = Size(min(form.MinimumSize.Width, area.Width),
                            min(form.MinimumSize.Height, area.Height))
    width = min(max(saved['width'], form.MinimumSize.Width), area.Width) if saved else min(form.Width, area.Width)
    height = min(max(saved['height'], form.MinimumSize.Height), area.Height) if saved else min(form.Height, area.Height)
    form.Size = Size(width, height)
    form.StartPosition = FormStartPosition.Manual
    x = min(max(saved['x'], area.X), area.X + area.Width - width) if saved else area.X + (area.Width - width) // 2
    y = min(max(saved['y'], area.Y), area.Y + area.Height - height) if saved else area.Y + (area.Height - height) // 2
    form.Location = Point(x, y)
    if window.frameless:
        _round_window_corners(form)


def _round_window_corners(form) -> None:
    """Windows 11에서는 DWM이 창의 모서리와 최대화 전환을 그린다."""
    from webview.platforms.winforms import DwmSetWindowAttribute

    hwnd = form.Handle.ToInt32()
    if DwmSetWindowAttribute(hwnd, 33, 2) == 0:  # DWMWA_WINDOW_CORNER_PREFERENCE / DWMWCP_ROUND
        DwmSetWindowAttribute(hwnd, 34, 0xFFFFFFFE)  # DWMWA_BORDER_COLOR / DWMWA_COLOR_NONE
        return

    # 이전 Windows에서는 크기와 DPI에 맞춘 창 영역을 사용한다.
    from System.Drawing import Region
    from System.Drawing.Drawing2D import GraphicsPath
    from System.Windows.Forms import FormWindowState

    def update_region(*_):
        if form.WindowState != FormWindowState.Normal:
            form.Region = None
            return
        width, height = form.ClientSize.Width, form.ClientSize.Height
        diameter = min(width, height, round(16 * form.DeviceDpi / 96))
        if diameter <= 0:
            return
        path = GraphicsPath()
        try:
            for x, y, angle in ((0, 0, 180), (width - diameter, 0, 270),
                                (width - diameter, height - diameter, 0), (0, height - diameter, 90)):
                path.AddArc(x, y, diameter, diameter, angle, 90)
            path.CloseFigure()
            form.Region = Region(path)
        finally:
            path.Dispose()

    form.Resize += update_region
    update_region()


def _install_resize_handles(window) -> None:
    """웹뷰 안쪽의 투명한 가장자리에서 Windows의 기본 크기 조절을 시작한다."""
    from ctypes import c_void_p, windll

    def start_resize(direction):
        from System import Action
        from System.Windows.Forms import Control, FormWindowState, MouseButtons

        if type(direction) is not int or not 1 <= direction <= 8:
            return
        form = window.native

        def begin():
            if form.WindowState == FormWindowState.Normal and Control.MouseButtons == MouseButtons.Left:
                windll.user32.ReleaseCapture()
                # WM_SYSCOMMAND / SC_SIZE with a WMSZ edge or corner.
                windll.user32.PostMessageW(c_void_p(form.Handle.ToInt64()), 0x0112, 0xF000 + direction, 0)

        form.Invoke(Action(begin))

    def update_handles():
        from System.Windows.Forms import FormWindowState

        if window.events.loaded.is_set():
            hidden = 'false' if window.native.WindowState == FormWindowState.Normal else 'true'
            window.run_js(f'document.getElementById("window-resize-handles")?.toggleAttribute("hidden", {hidden})')

    def install():
        window.run_js("""
            (() => {
                const group = document.createElement('div');
                group.id = 'window-resize-handles';
                group.setAttribute('aria-hidden', 'true');
                const edges = [
                    ['w', 'left:0;top:4px;bottom:4px;width:4px'],
                    ['e', 'right:0;top:4px;bottom:4px;width:4px'],
                    ['n', 'top:0;left:4px;right:4px;height:4px'],
                    ['nw', 'top:0;left:0;width:4px;height:4px'],
                    ['ne', 'top:0;right:0;width:4px;height:4px'],
                    ['s', 'bottom:0;left:4px;right:4px;height:4px'],
                    ['sw', 'bottom:0;left:0;width:4px;height:4px'],
                    ['se', 'bottom:0;right:0;width:4px;height:4px'],
                ];
                edges.forEach(([edge, bounds], index) => {
                    const handle = document.createElement('div');
                    handle.style.cssText = 'position:fixed;z-index:2147483647;cursor:' + edge + '-resize;' + bounds;
                    handle.onmousedown = event => {
                        if (event.button === 0) {
                            event.preventDefault();
                            window.pywebview.api.start_resize(index + 1);
                        }
                    };
                    group.appendChild(handle);
                });
                document.body.appendChild(group);
            })();
        """)
        update_handles()

    window.expose(start_resize)
    window.events.loaded += install
    window.events.maximized += update_handles
    window.events.restored += update_handles


def register_native_startup_guard() -> None:
    """freeze_support 이전에 설치한다. NiceGUI 내부 진입점 의존은 여기로 한정한다."""
    from nicegui.native import native_mode

    global _original_open_window
    if native_mode._open_window is not _guarded_open_window:
        _original_open_window = native_mode._open_window
        native_mode._open_window = _guarded_open_window


def _force_native_exit() -> None:
    """이 앱의 자식만 정리한다. multiprocessing의 종료 시 join은 기다리지 않는다."""
    logger = logging.getLogger('nicegui')
    logger.error('네이티브 시작 실패 후 종료가 지연되어 서버를 강제 종료합니다.')
    try:
        children = multiprocessing.active_children()
        for child in children:
            try:
                child.terminate()
            except (OSError, ValueError):
                logger.exception('자식 프로세스를 종료하지 못했습니다.')
        for child in children:
            try:
                if child.is_alive():
                    child.kill()
            except (OSError, ValueError):
                logger.exception('자식 프로세스를 강제 종료하지 못했습니다.')
    finally:
        _exit_after_flush(1)


class NativeStartupGuard:
    """shown과 종료 이벤트의 경합을 직렬화하고 이벤트 루프 밖에서 제한 시간을 감시한다."""

    def __init__(self, shutdown) -> None:
        self._shutdown = shutdown
        self._lock = Lock()
        self._state = 'waiting'
        self._timer = None
        self._exit_timer = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._state != 'waiting' or self._timer is not None:
                return
            self._timer = Timer(NATIVE_START_TIMEOUT, self._timeout, args=(loop,))
            self._timer.daemon = True
            self._timer.start()

    def shown(self) -> None:
        self._cancel('shown')
        close_splash()

    def stop(self) -> None:
        self._cancel('stopped')
        close_splash()

    def _cancel(self, state: str) -> None:
        with self._lock:
            if self._state != 'waiting':
                return
            self._state = state
            if self._timer is not None:
                self._timer.cancel()

    def _timeout(self, loop) -> None:
        with self._lock:
            if self._state != 'waiting':
                return
            self._state = 'failed'
            # on_shutdown은 종료 완료가 아니다. 실패 시에는 이 타이머를 유지한다.
            self._exit_timer = Timer(NATIVE_SHUTDOWN_GRACE, _force_native_exit)
            self._exit_timer.daemon = True
            self._exit_timer.start()
        close_splash()
        logging.getLogger('nicegui').error(
            '서버 시작 후 %.0f초 동안 창이 표시되지 않아 서버를 종료합니다.', NATIVE_START_TIMEOUT)
        try:
            loop.call_soon_threadsafe(self._shutdown)
        except RuntimeError:
            # 이미 닫힌 이벤트 루프도 위의 강제 종료 타이머로 정리한다.
            logging.getLogger('nicegui').exception('서버 종료 요청을 전달하지 못했습니다.')


def open_folder(folder: Path) -> None:
    """운영체제의 파일 탐색기로 폴더를 연다."""
    folder = folder.resolve()
    if not folder.is_dir():
        raise FileNotFoundError('폴더를 찾을 수 없습니다.')
    if sys.platform == 'win32':
        os.startfile(str(folder))
    else:
        command = 'open' if sys.platform == 'darwin' else 'xdg-open'
        subprocess.run([command, str(folder)], check=True, timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _set_app_icon(window, dark: bool) -> None:
    """웹뷰 자식 프로세스에서 OS의 창/실행 중인 앱 아이콘을 변경한다."""
    path = ICON_PATH.with_name('icon-dark.ico' if dark else 'icon.ico')
    if sys.platform == 'darwin':
        from AppKit import NSApplication, NSImage
        from PyObjCTools import AppHelper

        def apply():
            image = NSImage.alloc().initByReferencingFile_(str(path.with_suffix('.icns')))
            NSApplication.sharedApplication().setApplicationIconImage_(image)
        AppHelper.callAfter(apply)
    elif sys.platform == 'win32':
        from nicegui.native.window_icon import apply_icon
        apply_icon(window.native.Handle.ToInt32(), window.title, str(path))
    elif sys.platform.startswith('linux'):
        from gi.repository import GLib
        GLib.idle_add(window.native.set_icon_from_file, str(path.with_name(f'{path.stem}-desktop.png')))


def shutdown_after_update() -> None:
    """실행 버튼에서 종료를 확인했으므로 네이티브 종료 질문을 생략한다."""
    from nicegui import app
    from nicegui.native import native
    if native.method_queue is not None:
        native.method_queue.put(('close_after_confirmation', (), {}))
    else:
        app.shutdown()


def update_native_icon(dark: bool) -> None:
    """브라우저 모드에서는 무시하고 네이티브 창으로만 아이콘 변경을 전달한다."""
    from nicegui.native import native
    if native.method_queue is not None:
        native.method_queue.put(('set_app_icon', (dark,), {}))


def _set_app_zoom(window, factor: float) -> None:
    from System import Action

    form = window.native
    form.Invoke(Action(lambda: setattr(form.webview, 'ZoomFactor', factor)))


def update_native_zoom(factor: float) -> bool:
    """WebView2에서는 뷰포트와 포인터 좌표도 함께 조절한다."""
    from nicegui.native import native
    if sys.platform != 'win32' or native.method_queue is None:
        return False
    native.method_queue.put(('set_app_zoom', (factor,), {}))
    return True


def register_native_icon() -> None:
    """freeze_support 이전에 각 프로세스의 Window에 메서드를 등록한다."""
    try:
        import webview
    except ImportError:
        return
    webview.Window.set_app_icon = _set_app_icon
    webview.Window.set_app_zoom = _set_app_zoom


def configure_logging(database_path: Path | None) -> Path:
    """콘솔 없는 앱에서도 오류 위치를 확인할 수 있도록 회전 로그를 생성한다."""
    for folder in log_folders(database_path):
        try:
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = folder / 'maeumnarae.log'
            handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding='utf-8')
            break
        except OSError:
            if folder == log_folders(database_path)[-1]:
                raise
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s'))
    handler.setLevel(logging.WARNING)
    for name in ('nicegui', 'uvicorn.error', 'webview'):
        logging.getLogger(name).addHandler(handler)
    return path


def configure_native(state_path: Path | None = None) -> None:
    """종료 확인, 로컬 다운로드, 최소 창 크기와 비공개 웹뷰 세션을 설정한다."""
    from nicegui import app
    guard = NativeStartupGuard(app.shutdown)
    app.on_startup(guard.start)
    app.on_shutdown(guard.stop)
    app.native.on('shown', guard.shown)
    app.native.window_args.update(min_size=(960, 700), confirm_close=True, frameless=True, easy_drag=False)
    if sys.platform == 'win32':
        app.native.window_args['shadow'] = True
    if state_path is not None:
        app.native.window_args['_maeumnarae_state_path'] = str(state_path)
    app.native.settings['ALLOW_DOWNLOADS'] = True
    app.native.start_args.update(private_mode=True, debug=False, icon=str(ICON_PATH), localization={
        'global.quitConfirmation': '마음나래를 종료할까요? 저장하지 않은 내용은 사라집니다.',
        'global.ok': '확인', 'global.cancel': '취소',
    })
