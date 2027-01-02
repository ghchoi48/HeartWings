"""일지 업로드용 XLSX 생성, 누락 항목 확인 및 다운로드."""
from datetime import date, datetime, timedelta

from nicegui import run, ui

from maeumnarae.views.shared.data_table import data_table

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.services.reports.journal_export import ExportOptions, XLSX_MIME, export_journals, export_ledger
from maeumnarae.views.reports.journal_period_inputs import apply_year_options, journal_period_inputs
from maeumnarae.views.shared.settings_card import settings_card


class JournalExportView:
    def __init__(self, database, *, ledger=False):
        self.database = database
        self.ledger = ledger
        self.students_download_button = None
        self.busy = False
        self.result = None

    def build(self, *, collapsible: bool = False):
        title = '내부결재용 상담 대장 내보내기' if self.ledger else 'NEIS 업로드용 파일 내보내기'
        description = ('학생 ID를 포함한 상담 대장과 연결된 학생 정보 파일을 각각 내보냅니다.' if self.ledger else
                       '개인상담·집단상담·특별교육·자문·심리검사·교육/행사를 상담관리 업로드 서식으로 내보냅니다.')
        with settings_card(title, 'file_download', description, collapsible=collapsible):
            self.controls = journal_period_inputs(start_label='일지 시작일', end_label='일지 종료일')
            self.period, self.year, self.start, self.end, self.status = self.controls
            with ui.row():
                self.prepare = ui.button('상담 대장·학생 정보 만들기' if self.ledger else '일지 XLSX 만들기', icon='table_view', on_click=self.generate)
                self.download_button = ui.button('내부결재용 상담 대장 내보내기' if self.ledger else 'XLSX 다운로드', icon='download', on_click=self.download).props('outline')
                if self.ledger:
                    self.students_download_button = ui.button('Wee클래스 보관용 학생 정보 대장 내보내기', icon='download', on_click=self.download_students).props('outline')
            self.message = ui.label().classes('text-sm text-slate-600 empty:hidden')
            self.issues = ui.column().classes('w-full gap-5 empty:hidden')
        for control in self.controls:
            control.on_value_change(self.invalidate)
        self.invalidate()

    def apply_school_years(self, years: list[int] | None):
        if self.busy or self.year.is_deleted:
            return
        apply_year_options(self.year, self.message, years)
        self.update_period_controls()

    def invalidate(self):
        self.result = None
        self.download_button.disable()
        if self.students_download_button is not None:
            self.students_download_button.disable()
        self.issues.clear()
        self.message.text = ''
        self.update_period_controls()

    def update_period_controls(self):
        self.year.set_enabled(self.period.value == 'year' and bool(self.year.options) and not self.busy)
        self.start.set_enabled(self.period.value == 'custom' and not self.busy)
        self.end.set_enabled(self.period.value == 'custom' and not self.busy)
        self.prepare.set_enabled(not self.busy and (self.period.value == 'custom' or self.year.value is not None))

    async def generate(self):
        if self.busy:
            return
        self.invalidate()
        try:
            if self.period.value == 'year':
                year = int(self.year.value)
                start = date(year, 3, 1)
                end = date(year + 1, 3, 1) - timedelta(days=1)
            else:
                start = date.fromisoformat(self.start.value or '')
                end = date.fromisoformat(self.end.value or '')
            options = ExportOptions(
                start=start, end=end,
                wee_class='Wee클래스', status=self.status.value)
            options.validate()
        except (ValueError, TypeError):
            self.message.text = '내보낼 기간과 선택 항목을 확인해 주세요.'
            return
        self.busy = True
        for control in (*self.controls, self.prepare):
            control.disable()
        self.message.text = '모든 일지 기록을 읽고 엑셀 파일을 만드는 중입니다…'
        try:
            self.result = await run.io_bound(export_ledger if self.ledger else export_journals, self.database, options)
            counts = ' · '.join(f'{kind} {count}건' for kind, count in self.result.counts.items())
            self.message.text = f'전체 {self.result.count}건' + (f' · {counts}' if counts else ' · 내보낼 기록이 없습니다.')
            if self.ledger:
                self.message.text += f' · 연결 학생 {self.result.student_count}명'
            with self.issues:
                if self.result.issues:
                    ui.label(f'확인이 필요한 행 {len(self.result.issues)}개입니다. 다운로드한 엑셀에서 해당 항목을 확인해 주세요.').classes('text-amber-800')
                    data_table(columns=[dict(name='issue', label='확인할 항목', field='issue', align='left')],
                             rows=[dict(id=index, issue=issue) for index, issue in enumerate(self.result.issues)],
                             row_key='id', pagination=10).props('wrap-cells')
            self.download_button.enable()
            if self.students_download_button is not None:
                self.students_download_button.enable()
        except (DatabaseError, OSError, ValueError) as error:
            self.result = None
            self.message.text = f'엑셀 파일을 만들지 못했습니다. {error}'
        finally:
            self.busy = False
            for control in (*self.controls, self.prepare):
                control.enable()
            self.update_period_controls()

    def download(self):
        if self.result is None:
            return
        prefix = '상담대장' if self.ledger else '상담관리_업로드'
        ui.download.content(self.result.content,
                            f'{prefix}_{datetime.now(KST):%Y%m%d_%H%M%S}.xlsx', media_type=XLSX_MIME)

    def download_students(self):
        if not self.ledger or self.result is None:
            return
        ui.download.content(self.result.students_content,
                            f'상담대장_학생정보_{datetime.now(KST):%Y%m%d_%H%M%S}.xlsx', media_type=XLSX_MIME)
