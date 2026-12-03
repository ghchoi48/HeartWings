"""일지 파일 내보내기와 인쇄를 모은 설정 탭."""

import asyncio
from collections.abc import Awaitable, Callable
from maeumnarae.core.database import Database
from maeumnarae.views.reports.journal_export_view import JournalExportView
from maeumnarae.views.reports.journal_print_view import build_all_print


def build_export_settings(database: Database) -> Callable[[], Awaitable[None]]:
    journals = JournalExportView(database)
    ledger = JournalExportView(database, ledger=True)
    journals.build(collapsible=True)
    ledger.build(collapsible=True)
    refresh_print = build_all_print(database)
    lock = asyncio.Lock()

    async def refresh():
        if lock.locked():
            return
        async with lock:
            await journals.load_school_years()
            await ledger.load_school_years()
            await refresh_print()

    return refresh
