"""마음나래 페이지 구성과 데스크톱·브라우저 실행 설정."""

import argparse
import sys
from pathlib import Path

from nicegui import app, native, run, ui
from maeumnarae.repositories.settings.onboarding_repo import OnboardingRepository
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.views.shell.onboarding_view import OnboardingView
from maeumnarae.views.shell.security_update_view import show_security_update

from maeumnarae.core.database import DatabaseError, default_database_path
from maeumnarae.core.key_manager import AuthenticationError
from maeumnarae.core.live_database import (
    has_key_files, is_new_target, migration_pending, needs_previous_password, offers_password_reset,
    open_live_database, rotation_pending,
)
from maeumnarae.views.settings.recovery_settings_view import build_forgot_password
from maeumnarae.services.data_management.database_maintenance import initialize_app_database
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.repositories.reports.reporting_repo import ReportingRepository
from maeumnarae.views.shell.app_layout import AppLayout
from maeumnarae.core.desktop import ICON_PATH, configure_logging, configure_native
from maeumnarae.views.settings.display_settings import DEFAULT_PRIMARY, DisplaySettings
from maeumnarae.core.app_fonts import register_fonts
from maeumnarae.views.shell.update_notification import StartupUpdateCheck


def register_page(path: Path, *, native_window: bool = False, keyslots: bool = True) -> None:
    """페이지마다 비밀번호를 입력받는다. 전역으로 잠금 해제된 저장소를 공유하지 않는다."""
    register_fonts()
    ui.card.default_classes('shadow-md')

    cursor_dir = Path(__file__).resolve().parent.parent / 'resources' / 'cursors'
    app.add_static_files('/app-cursors', str(cursor_dir))


    app.add_static_files('/home-assets', str(cursor_dir.parent / 'home'))

    app.add_static_files('/calendar-v7', str(cursor_dir.parent / 'fullcalendar-7.1.5'))

    update_check = StartupUpdateCheck()
    for name in ('icon.ico', 'icon-dark.ico', 'logo.png', 'logo-dark.png'):
        app.add_static_file(url_path=f'/app-assets/{name}', local_file=ICON_PATH.with_name(name))

    @ui.page('/')
    def index():
        ui.add_head_html('<link rel="stylesheet" href="/home-assets/gridstack.min.css">'
                         '<link rel="stylesheet" href="/home-assets/dashboard.css">'
                         '<script src="/home-assets/gridstack-all.js"></script>')
        ui.add_head_html('<link rel="stylesheet" href="/calendar-v7/skeleton.css">'
                         '<link rel="stylesheet" href="/calendar-v7/themes/breezy/theme.css">'
                         '<link rel="stylesheet" href="/calendar-v7/themes/breezy/palettes/emerald.css">'
                         '<script src="/calendar-v7/fullcalendar.global.js"></script>'
                         '<script src="/calendar-v7/themes/breezy/global.js"></script>'
                         '<script src="/calendar-v7/locales-all/global.js"></script>')
        first_run = is_new_target(path)
        ui.colors(primary=DEFAULT_PRIMARY, secondary='#64748b')
        ui.add_css('''
            /* WKWebView에서도 Tailwind shadow-md와 같은 값을 직접 적용한다. */
            .q-card.nicegui-card.shadow-md {
                box-shadow: 0 4px 6px -1px rgba(0, 0, 0, .1), 0 2px 4px -2px rgba(0, 0, 0, .1);
            }
            .app-calendar {
                --fc-breezy-primary: var(--q-primary);
                --fc-breezy-primary-over: var(--q-primary);
                --fc-breezy-primary-foreground: var(--app-primary-text);
            }
            /* Breezy 7.1.5 uses fixed pixel sizes for its calendar typography. */
            .fc-breezy-n5m, .fc-breezy-1Po { font-size: calc(18px); }
            .fc-breezy-vQz { font-size: calc(13px); }
            .fc-breezy-9ZS { font-size: calc(20px); }
            .fc-breezy-9yp { font-size: calc(16px); }
            .fc-breezy-a3B { font-size: calc(14px); }
            .app-calendar-timed-label::before {
                content: "";
                display: inline-block;
                width: 8px;
                height: 8px;
                margin-inline-end: 4px;
                vertical-align: middle;
                border-radius: 50%;
                background-color: var(--fc-event-color);
            }
            .app-calendar-past-text { color: color-mix(in srgb, currentColor 65%, transparent); }
            .app-calendar-widget-day { padding-block: 4px 6px; }
            .app-calendar-widget-day button {
                position: relative;
                display: grid;
                place-items: center;
                height: 100%;
            }
            .app-calendar-widget-dots {
                position: absolute;
                top: calc(100% + 3px);
                left: 50%;
                transform: translateX(-50%);
                display: flex;
                gap: 2px;
            }
            [data-app-selected-day] {
                outline: 2px solid var(--app-primary-accent, var(--q-primary));
                outline-offset: -2px;
            }
            html, body { overflow: hidden; }
            .q-page-container { height: 100dvh; overflow: hidden; }
            .q-page {
                height: 100%;
                min-height: 0 !important;
                display: flex;
                flex-direction: column;
            }
            .nicegui-content { flex: 1; min-height: 0; flex-wrap: nowrap; }
            .app-content > * { flex-shrink: 0; }
            .app-content > .scrollable-card-page {
                height: 100%;
                min-height: 0;
            }
            /* 제목, 탭, 여백을 배치한 뒤 남은 높이를 카드까지 전달한다. */
            .scrollable-card-page > .q-tab-panels,
            .scrollable-card-page :is(.nicegui-column, .grid):has(.nicegui-card):not(.nicegui-card *) {
                flex: 1 1 0;
                min-height: 0;
                align-self: stretch;
            }
            .scrollable-card-page .grid:has(.nicegui-card):not(.nicegui-card *) {
                grid-auto-rows: minmax(0, auto);
            }
            .scrollable-card-page .grid:has(> .nicegui-column):not(.nicegui-card *) {
                grid-auto-rows: minmax(0, 1fr);
            }
            .scrollable-card-page .nicegui-card {
                --card-surface: #fff;
                --scroll-shadow: rgb(15 23 42 / 24%);
                max-height: 100%;
                min-height: 0;
                overflow-y: auto;
                flex-wrap: nowrap;
            }
            .scrollable-card-page .nicegui-card:not(.transcript-content-card, .student-profile-card),
            .scrollable-card-page .transcript-content-scroll {
                /* 내용과 함께 움직이는 배경이 스크롤 끝에 닿은 쪽의 그림자를 가린다. */
                background-image:
                    linear-gradient(to bottom, var(--card-surface) 50%, transparent),
                    linear-gradient(to top, var(--card-surface) 50%, transparent),
                    linear-gradient(to bottom, var(--scroll-shadow), transparent),
                    linear-gradient(to top, var(--scroll-shadow), transparent);
                background-position: center top, center bottom, center top, center bottom;
                background-size: 100% 20px, 100% 20px, 100% 10px, 100% 10px;
                background-attachment: local, local, scroll, scroll;
                background-repeat: no-repeat;
            }
            .scrollable-card-page .nicegui-card.q-dark {
                --card-surface: var(--q-dark);
                --scroll-shadow: rgb(203 213 225 / 20%);
            }
            .scrollable-card-page .nicegui-card > * { flex-shrink: 0; }
            .scrollable-card-page .student-profile-card {
                position: relative;
                isolation: isolate;
                overflow: hidden;
                padding: 0;
            }
            .scrollable-card-page .student-profile-card > .student-profile-scroll {
                flex: 1 1 auto;
                min-height: 0;
                overflow-y: auto;
                isolation: isolate;
            }
            .student-profile-card::before,
            .student-profile-card::after {
                content: '';
                position: absolute;
                inset-inline: 0;
                height: 10px;
                z-index: 1;
                pointer-events: none;
            }
            .student-profile-card::before {
                top: 0;
                background: linear-gradient(to bottom, var(--scroll-shadow), transparent);
                opacity: var(--profile-shadow-top, 0);
            }
            .student-profile-card::after {
                bottom: 0;
                background: linear-gradient(to top, var(--scroll-shadow), transparent);
                opacity: var(--profile-shadow-bottom, 0);
            }
            .scrollable-card-page .transcript-content-card > .transcript-review {
                flex-shrink: 1;
            }
            @supports (timeline-scope: --transcript-scroll) and (animation-range: 0px 10px) {
                .scrollable-card-page .transcript-body {
                    timeline-scope: --transcript-scroll;
                }
                .scrollable-card-page .transcript-content-scroll {
                    background-image: none;
                    scroll-timeline: --transcript-scroll block;
                }
                .scrollable-card-page .transcript-body::before,
                .scrollable-card-page .transcript-body::after {
                    content: '';
                    position: absolute;
                    inset-inline: 0;
                    height: 10px;
                    z-index: 1;
                    pointer-events: none;
                    opacity: 0;
                    animation: transcript-scroll-shadow linear both;
                    animation-timeline: --transcript-scroll;
                }
                .scrollable-card-page .transcript-body::before {
                    top: 0;
                    background: linear-gradient(to bottom, var(--scroll-shadow), transparent);
                    animation-range: 0px 10px;
                }
                .scrollable-card-page .transcript-body::after {
                    bottom: 0;
                    background: linear-gradient(to top, var(--scroll-shadow), transparent);
                    animation-range: calc(100% - 10px) 100%;
                    animation-direction: reverse;
                }
                @keyframes transcript-scroll-shadow {
                    from { opacity: 0; }
                    to { opacity: 1; }
                }
            }
            .nicegui-drawer > .q-btn { flex-shrink: 0; }
            .app-sidebar {
                padding: 16px 8px;
                overflow-x: hidden;
                clip-path: inset(0 8px 0 0);
            }
            .q-drawer:has(.app-sidebar) { transition: width 200ms ease; }
            .q-page-container { transition: padding-left 200ms ease; }
            @media (prefers-reduced-motion: reduce) {
                .q-drawer:has(.app-sidebar), .q-page-container { transition: none; }
            }
            .app-sidebar > .q-btn {
                width: 184px;
                min-width: 184px;
                padding-left: 12px;
                padding-right: 12px;
            }
            .app-sidebar .q-btn__content {
                justify-content: flex-start;
                flex-wrap: nowrap;
            }
            .app-sidebar .q-icon { margin: 0; flex-shrink: 0; }
            .sidebar-label { margin-left: 12px; white-space: nowrap; flex-shrink: 0; }
            .q-dialog__backdrop {
                -webkit-backdrop-filter: blur(4px);
                backdrop-filter: blur(4px);
            }

            .search-page { container-type: inline-size; }
            .search-layout { grid-template-columns: minmax(0, 1fr); }
            .search-results .q-item { padding-block: 1rem; overflow-wrap: anywhere; }
            @container (min-width: 44rem) {
                .search-layout { grid-template-columns: clamp(16rem, 26%, 19rem) minmax(0, 1fr); }
            }

            .global-search-dialog .q-dialog__backdrop {
                background: transparent;
                -webkit-backdrop-filter: none;
                backdrop-filter: none;
            }
            .global-search-dialog .q-dialog__inner {
                bottom: 0;
                align-items: flex-start;
                overflow: hidden;
                padding: 0 12px 16px;
            }
            .global-search-dialog .q-dialog__inner > .global-search-panel {
                width: 42rem;
                max-width: 100%;
                max-height: min(80vh, 100%);
                overflow: hidden;
                padding: 0;
                gap: 0;
                border-radius: 0 0 14px 14px;
            }
            @media (prefers-reduced-motion: no-preference) {
                .global-search-panel { animation: search-slide-down 220ms ease-out; }
                @keyframes search-slide-down {
                    from { transform: translateY(-100%); }
                    to { transform: translateY(0); }
                }
            }

            /* 라이트 모드 */
            body:not(.body--dark) input,
            body:not(.body--dark) textarea,
            body:not(.body--dark) [contenteditable="true"] {
                cursor: url('/app-cursors/text-dark.cur'), text !important;
            }

            /* 다크 모드 */
            body.body--dark input,
            body.body--dark textarea,
            body.body--dark [contenteditable="true"] {
                cursor: url('/app-cursors/text-dark.cur'), text !important;
            }
        ''')
        drawer = ui.left_drawer(value=False, bordered=True).props(
            'width=200 behavior=desktop').classes('app-sidebar bg-white')
        drawer.set_visibility(False)
        sidebar_collapsed = False

        def toggle_sidebar():
            nonlocal sidebar_collapsed
            sidebar_collapsed = not sidebar_collapsed
            if sidebar_collapsed:
                drawer.props('width=64')
            else:
                drawer.props('width=200')
            sidebar_toggle.props(f'aria-expanded={str(not sidebar_collapsed).lower()}')

        with ui.header().classes('items-center justify-between flex-nowrap px-6') as header:
            sidebar_toggle = ui.button(icon='menu', color=None, on_click=toggle_sidebar).props(
                'flat round dense aria-label="사이드바 접기/펼치기" aria-expanded=true')
            sidebar_toggle.tooltip('사이드바 접기/펼치기')
            sidebar_toggle.set_visibility(False)
            with ui.row().classes('items-center gap-3 flex-1 flex-nowrap') as title:
                ui.image('/app-assets/logo.png').classes('app-logo w-9 h-9').props('no-spinner')
                school_heading = ui.label('마음나래 · Wee클래스').classes('text-lg font-bold')
            if native_window:
                ui.add_css('''
                    html:not(.window-maximized) .window-restore-icon,
                    html.window-maximized .window-maximize-icon { display: none; }
                ''')
                header.classes('flex-nowrap')
                title.classes('pywebview-drag-region flex-1 self-stretch select-none')
                title.on('dblclick', js_handler='() => window.pywebview?.api.toggle_maximize()')
                with ui.dialog().props('aria-labelledby="exit-dialog-title"') as exit_dialog, ui.card():
                    ui.label('마음나래를 종료할까요?').props('id=exit-dialog-title').classes('text-lg font-bold')
                    ui.label('저장하지 않은 내용은 사라집니다.')
                    with ui.row().classes('w-full justify-end'):
                        ui.button('취소', on_click=exit_dialog.close).props('flat autofocus')
                        ui.button('종료', color='negative').on(
                            'click', js_handler='() => window.pywebview.api.close_after_confirmation()')
                with ui.row().classes('order-last items-center flex-nowrap gap-0'):
                    for label, icon, method in (
                        ('최소화', 'minimize', 'minimize_window'),
                        ('최대화 또는 이전 크기로 복원', None, 'toggle_maximize'),
                    ):
                        button = ui.button(icon=icon, color=None).props(f'flat dense aria-label="{label}"')
                        if method == 'toggle_maximize':
                            with button:
                                ui.icon('crop_square').classes('window-maximize-icon')
                                ui.icon('filter_none').classes('window-restore-icon')
                        button.classes('w-10').tooltip(label)
                        button.on('click', js_handler=f'() => window.pywebview?.api.{method}()')
                    ui.button(icon='close', color=None, on_click=exit_dialog.open).props(
                        'flat dense aria-label="종료"').classes('w-10').tooltip('종료')
        display = DisplaySettings(path.parent / 'display-settings.json')
        display.install()
        ui.context.client.content.classes('bg-slate-50')
        root = ui.column().classes('app-content w-full flex-1 min-h-0 flex-nowrap overflow-auto bg-slate-50')

        def start(database, header_title: str, counselor_name: str):
            root.clear()
            school_heading.set_text(header_title)

            async def lock_database():
                from maeumnarae.views.journals.attachment_preview import close_previews
                try:
                    close_previews(ui.context.client)
                finally:
                    await run.io_bound(database.lock)
                    ui.navigate.to('/')

            AppLayout(StudentRepository(database), CounselingRepository(database),
                      ReportingRepository(database), on_lock=lock_database,
                      display=display, counselor_name=counselor_name,
                      on_header_change=school_heading.set_text).build(root, drawer, header)
            drawer.set_visibility(True)
            drawer.show()
            sidebar_toggle.set_visibility(True)

        with root:
            if first_run:
                OnboardingView(path, start, header=header, keyslots=keyslots).build()
            else:
                with ui.card().classes('w-full max-w-md m-auto p-8 rounded-2xl'):
                    ui.icon('lock_outline', size='40px').classes('text-primary')
                    ui.label('학생들의 이야기를 안전하게').classes('text-xl font-bold')
                    if rotation_pending(path):
                        ui.label('암호화 키 교체가 중단되었습니다. 새 비밀번호로 열면 교체를 마칩니다. 비밀번호를 잊었다면 새 복구 키로 재설정하세요. '
                                 '저장 공간과 파일 권한을 확인하고 다른 창을 닫아 주세요.')
                    previous = None
                    if migration_pending(path):
                        ui.label('보안 업데이트가 중단되었습니다. 업데이트할 때 정한 새 비밀번호로 마무리하세요.')
                        if needs_previous_password(path):
                            ui.label('원본 확인을 위해 업데이트 전 비밀번호도 필요합니다.')
                            previous = ui.input('업데이트 전 비밀번호', password=True, password_toggle_button=True).props(
                                'outlined autocomplete=off').classes('w-full')
                    legacy_candidate = not has_key_files(path)
                    if legacy_candidate:
                        ui.label('기존 비밀번호로 자료를 열면 보안 업데이트를 안내합니다.').classes('text-sm')
                    password = ui.input('기존 비밀번호' if legacy_candidate else 'DB 비밀번호',
                                        password=True, password_toggle_button=True).props('outlined autofocus').classes('w-full')
                    busy = False

                    async def unlock():
                        nonlocal busy
                        if busy:
                            return
                        secret = password.value or ''
                        if not secret:
                            ui.notify('비밀번호를 입력해 주세요.', type='warning')
                            return
                        if is_new_target(path):
                            ui.navigate.to('/')
                            return
                        old_secret = previous.value if previous else None
                        if previous:
                            if not old_secret:
                                ui.notify('업데이트 전 비밀번호를 입력해 주세요.', type='warning')
                                return
                            previous.value = ''
                        busy = True
                        password.value = ''
                        button.props('loading')
                        try:
                            def open_database():
                                database = open_live_database(secret, path, legacy=True,
                                                              previous_password=old_secret, initialize=initialize_app_database)
                                step = OnboardingRepository(database).get()
                                settings = SchoolSettingsRepository(database).get()
                                return database, step, settings
                            database, step, settings = await run.io_bound(open_database)
                            ui.context.client.on_delete(database.lock)
                        except (DatabaseError, ValueError) as error:
                            message = '비밀번호가 올바르지 않습니다.' if isinstance(error, AuthenticationError) else str(error)
                            ui.notify(message, type='negative')
                            password.value = ''
                            password.run_method('focus')
                            return
                        finally:
                            button.props(remove='loading')
                            busy = False
                        password.value = ''
                        def enter(opened):
                            if step and step != 'complete':
                                root.clear()
                                with root:
                                    OnboardingView(path, start, opened, step, settings, header=header).build()
                            else:
                                start(opened, settings.header_title, settings.counselor_name)

                        if database.uses_keyslots:
                            enter(database)
                        else:
                            root.clear()
                            with root:
                                show_security_update(database, enter, header=header)

                    button = ui.button('DB 열기', icon='lock_open', on_click=unlock).classes('w-full')
                    password.on('keydown.enter', unlock)
                    if offers_password_reset(path):
                        build_forgot_password(path)
        ui.timer(0.5, update_check.check, once=True)


def main() -> None:
    """기본은 네이티브 창. --browser로 브라우저 모드를 선택한다."""
    parser = argparse.ArgumentParser(description='마음나래 상담 관리')
    parser.add_argument('--db', type=Path, default=default_database_path())
    # Older launchers may still pass this flag. New desktop DBs always use key slots.
    parser.add_argument('--keyslots', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--port', type=int, default=None, help='생략 시 네이티브는 빈 포트, 브라우저는 8080')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--native', dest='native', action='store_true', help='데스크톱 창으로 실행 (기본)')
    mode.add_argument('--browser', dest='native', action='store_false', help='브라우저에서 실행')
    parser.set_defaults(native=True)
    parser.add_argument('--no-open', action='store_true', help='브라우저 자동 열기 생략')
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error('포트는 1~65535 범위여야 합니다.')
    configure_logging(args.db)
    if args.native:
        configure_native(args.db.parent / 'window-settings.json')
    port = args.port if args.port is not None else native.find_open_port() if args.native else 8080
    register_page(args.db, native_window=args.native)
    ui.run(title='마음나래', favicon=str(ICON_PATH), host='127.0.0.1', port=port,
           native=args.native, window_size=(1440, 1000) if args.native else None,
           reload=not args.native and not getattr(sys, 'frozen', False), language='ko-KR',
           show=not args.native and not args.no_open)

