"""작성 화면의 현재 서식만 메모리에서 PDF로 미리 본다."""

from nicegui import run

from maeumnarae.repositories.reports.case_print_repo import report_preview_snapshot
from maeumnarae.services.reports.case_pdf import build_case_pdf
from maeumnarae.services.reports.case_print_models import SECTIONS
from maeumnarae.views.journals.attachment_preview import DocumentPreview


class ReportPdfPreview(DocumentPreview):
    def __init__(self, view, report):
        self.view = view
        self.report = report
        self.case_title = view.title.value
        super().__init__(f'{SECTIONS[report.kind]} 미리보기.pdf', view.live)
        self.dialog.props(remove='persistent')
        self.dialog.on('show', self.generate)
        self.dialog.on('hide', self.close)

    async def generate(self):
        if not self.alive() or self.report is None:
            return
        report, self.report = self.report, None
        try:
            snapshot = await run.io_bound(report_preview_snapshot, self.view.cases.database, report,
                                          self.view.student.name, self.case_title)
            if not self.alive():
                return
            if not snapshot.documents:
                self.fail('PDF에 표시할 내용이 없습니다. 출력할 항목에 내용을 입력해 주세요.')
                return
            content = await run.io_bound(build_case_pdf, snapshot, cancelled=self.cancelled)
            if self.alive():
                await self.load(content)
        except Exception:
            # PDF 변환 오류에는 본문 일부가 들어갈 수 있다.
            if self.alive():
                self.fail('PDF를 만들지 못했습니다. 작성한 내용은 유지됩니다. 다시 시도해 주세요.')

    def fail(self, message):
        self.message.set_text(message)
        self.busy = False
        self.controls()

    def close(self, *, delete_dialog=True):
        if self.closed:
            return
        self.report = None
        super().close(delete_dialog=delete_dialog)
        if self.view.viewer is self:
            self.view.viewer = None
            self.view.editor.switch(self.view.editor.source)
            if delete_dialog and self.view.live():
                self.view.show_mode(rebuild=False)
