"""일지 파일 내보내기와 인쇄를 모은 설정 탭."""

import asyncio
from collections.abc import Awaitable, Callable

from nicegui import run

from maeumnarae.core.database import Database, DatabaseError
from maeumnarae.repositories.reports.journal_export_repo import JournalExportRepository
from maeumnarae.views.reports.journal_export_view import JournalExportView
from maeumnarae.views.reports.journal_print_view import build_all_print
from maeumnarae.views.reports.journal_template_view import TemplateSettings


def build_export_settings(database: Database) -> Callable[[Callable[[], bool]], Awaitable[None]]:
    journals = JournalExportView(database)
    ledger = JournalExportView(database, ledger=True)
    journals.build(collapsible=True)
    ledger.build(collapsible=True)
    apply_print_years = build_all_print(database)
    templates = TemplateSettings(database)
    repository = JournalExportRepository(database)
    lock = asyncio.Lock()

    async def refresh(is_current: Callable[[], bool]):
        async with lock:
            if not is_current():
                return
            try:
                years = await run.io_bound(repository.school_years)
            except (DatabaseError, ValueError):
                years = None
            if not is_current():
                return
            journals.apply_school_years(years)
            ledger.apply_school_years(years)
            apply_print_years(years)
            await templates.refresh()

    return refresh
