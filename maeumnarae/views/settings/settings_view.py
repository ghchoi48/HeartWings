"""일반, 화면, AI, 시스템, DB, 내보내기, 프로그램 정보 설정."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from subprocess import SubprocessError
import sys

from nicegui import run, ui

from maeumnarae.core.database import Database, default_database_path
from maeumnarae.core.desktop import open_folder
from maeumnarae.core.paths import PROJECT_ROOT
from maeumnarae.repositories.settings.school_settings_repo import SchoolSettingsRepository
from maeumnarae.views.settings.display_settings import DisplaySettings
from maeumnarae.views.shell.auto_lock import AutoLock
from maeumnarae.views.settings.password_settings_view import build_password_settings
from maeumnarae.views.settings.school_settings_view import build_school_settings
from maeumnarae.views.settings.about_view import build_about
from maeumnarae.views.settings.ai_settings_view import build_ai_settings
from maeumnarae.views.settings.database_settings_view import build_database_settings
from maeumnarae.views.settings.export_settings_view import build_export_settings
from maeumnarae.views.shared.settings_card import settings_card
from maeumnarae.views.reports.journal_print_view import invalidate_prints


def build_settings(display: DisplaySettings | None = None,
                   school: SchoolSettingsRepository | None = None,
                   database: Database | None = None,
                   on_school_change: Callable[[str, str], None] | None = None,
                   on_roster_import=None,
                   auto_lock: AutoLock | None = None,
                   is_active: Callable[[], bool] = lambda: True,
                   search=None) -> Callable[[], Awaitable[None]]:
    """일반 탭을 먼저 만들고, 재진입 시 선택된 탭을 표시할 콜백을 반환한다."""
    refresh_exports = None
    refresh_history = None
    pending_tabs = {}
    visit = 0

    def refresh():
        # 예약된 작업보다 먼저 탭이 바뀌면 이전 요청을 무시한다.
        nonlocal visit
        visit += 1
        return refresh_visible(visit)

    async def refresh_visible(current):
        def is_current():
            return (current == visit and not tabs.is_deleted and is_active()
                    and (database is None or not database.is_locked))

        if not is_current():
            return
        pending = pending_tabs.pop(tabs.value, None)
        if pending is not None:
            panel, build = pending
            with panel:
                build()
        elif tabs.value == 'db' and refresh_history is not None:
            refresh_history()
        if tabs.value == 'export' and refresh_exports is not None:
            await refresh_exports(is_current)

    def tab_changed():
        invalidate_prints(tabs.client)
        return refresh()

    def build_display():
        with settings_card('화면 설정', 'palette',
                           '보기 편한 화면으로 맞춤 설정하세요.', '즉시 적용', collapsible=True):
            (display or DisplaySettings()).build_controls()

    def build_system():
        async def open_installation_folder():
            folder_button.disable()
            try:
                folder = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else PROJECT_ROOT
                await run.io_bound(open_folder, folder)
            except (OSError, SubprocessError):
                ui.notify('설치 폴더를 열지 못했습니다. 폴더 위치와 접근 권한을 확인해 주세요.', type='negative')
            finally:
                folder_button.enable()

        async def open_data_folder():
            data_folder_button.disable()
            try:
                folder = (database.path if database is not None else default_database_path()).resolve().parent
                await run.io_bound(open_folder, folder)
            except (OSError, SubprocessError):
                ui.notify('데이터 폴더를 열지 못했습니다. 폴더 위치와 접근 권한을 확인해 주세요.', type='negative')
            finally:
                data_folder_button.enable()

        with ui.column().classes('w-full gap-6'):
            with settings_card('설치 및 데이터 폴더', 'folder_open',
                               '마음나래 설치 폴더와 현재 DB가 저장된 데이터 폴더를 엽니다.',
                               collapsible=True):
                with ui.row().classes('items-center gap-3'):
                    folder_button = ui.button('설치 폴더 열기', icon='folder_open',
                                              on_click=open_installation_folder).props('outline')
                    data_folder_button = ui.button('데이터 폴더 열기', icon='folder_open',
                                                   on_click=open_data_folder).props('outline')
            if auto_lock is not None:
                with settings_card('자동 잠금', 'timer',
                                   '일정 시간 조작이 없으면 DB를 잠급니다.', '즉시 적용', collapsible=True):
                    auto_lock.build_controls()
            with settings_card('보안 설정', 'lock_outline',
                               '상담 기록을 여는 방법을 관리하세요.', collapsible=True):
                if database is not None:
                    build_password_settings(database)

    def database_visit():
        if not tabs.is_deleted and tabs.value == 'db' and is_active():
            return visit
        return None

    def build_database():
        nonlocal refresh_history
        with ui.column().classes('w-full gap-6'):
            if database is not None:
                refresh_history = build_database_settings(database, on_roster_import, active_visit=database_visit)

    def build_export():
        nonlocal refresh_exports
        with ui.column().classes('w-full gap-6'):
            if database is not None:
                refresh_exports = build_export_settings(database)

    def build_about_card():
        with settings_card('프로그램 정보', 'info_outline', '마음나래 프로그램을 소개합니다.'):
            build_about()

    with ui.column().classes('w-full max-w-7xl mx-auto gap-6 p-4 md:p-8'):
        with ui.column().classes('gap-2'):
            ui.label('설정').classes('text-3xl font-bold text-slate-800')
        with ui.tabs().props('align=left outside-arrows mobile-arrows').classes('w-full') as tabs:
            ui.tab('general', label='일반', icon='tune')
            ui.tab('display', label='화면', icon='palette')
            ui.tab('ai', label='AI', icon='smart_toy')
            ui.tab('system', label='시스템', icon='settings')
            ui.tab('db', label='데이터·백업', icon='storage')
            ui.tab('export', label='내보내기', icon='file_download')
            ui.tab('about', label='프로그램 정보', icon='info_outline')
        with ui.tab_panels(tabs, value='general').props('keep-alive').classes('w-full bg-transparent'):
            with ui.tab_panel('general').classes('p-3'):
                with ui.column().classes('w-full gap-6'):
                    with settings_card('학교 정보 설정', 'school',
                                       '상담 업무에 사용할 학교 정보를 관리하세요.', '저장 후 적용',
                                       collapsible=True):
                        if school is not None:
                            build_school_settings(school, on_school_change)
                    if search is not None:
                        search.build_settings()
            for name, build in (('display', build_display), ('ai', build_ai_settings),
                                ('system', build_system), ('db', build_database),
                                ('export', build_export), ('about', build_about_card)):
                pending_tabs[name] = (ui.tab_panel(name).classes('p-3'), build)
        tabs.on_value_change(tab_changed)
    return refresh
