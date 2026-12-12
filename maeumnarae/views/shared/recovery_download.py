"""복구 키 PDF 저장과 현재 발급된 키의 보관 확인."""

from datetime import datetime
from enum import Enum, auto
from pathlib import Path

from nicegui import app, run, ui

from maeumnarae.core import recovery_pdf


class PdfDelivery(Enum):
    REQUESTED = auto()
    SAVED = auto()


async def create_recovery_pdf(code, *, backup_label=None):
    try:
        document = await run.io_bound(recovery_pdf.create, code, backup_label=backup_label)
    except OSError as error:
        raise ValueError('복구 키 PDF 생성을 다시 시도해 주세요.') from error
    if not document:
        raise ValueError('복구 키 PDF 생성을 다시 시도해 주세요.')
    return document


async def deliver_recovery_pdf(document, db_path, window, *, is_current, filename=recovery_pdf.FILENAME):
    """브라우저 요청과 로컬 저장을 구분한다. 취소하거나 발급 대상이 바뀌면 결과를 버린다."""
    if not is_current():
        return None
    if window is None:
        ui.download.content(document, filename, media_type='application/pdf')
        return PdfDelivery.REQUESTED

    from webview import FileDialog
    try:
        result = await window.create_file_dialog(
            FileDialog.SAVE, save_filename=filename, file_types=('PDF (*.pdf)',))
        if not result or not is_current():
            return None
        path = Path(result[0] if isinstance(result, (tuple, list)) else result)
        if not path.suffix:
            path = path.with_suffix('.pdf')
        if path.resolve() == db_path.resolve():
            raise ValueError('DB와 다른 파일 이름을 지정해 주세요.')
        if not await run.io_bound(recovery_pdf.save_new, path, document):
            raise OSError
        if is_current():
            ui.notify('복구 키 PDF를 저장했습니다.', type='positive')
            return PdfDelivery.SAVED
    except FileExistsError:
        if is_current():
            ui.notify('같은 이름의 파일이 있습니다. 다른 이름이나 폴더를 선택해 주세요.', type='warning')
    except OSError:
        if is_current():
            ui.notify('PDF를 저장하지 못했습니다. 저장 위치와 여유 공간을 확인해 주세요.', type='negative')
    return None


class RecoveryDownload:
    def __init__(self, db_path, on_change):
        self.db_path = db_path
        self.on_change = on_change
        self.window = app.native.main_window
        self.code = self.document = self.backup_label = None
        self.revision = 0
        self.delivery = None
        self.saving = self.disabled = False
        self.button = ui.button('복구 키 PDF 내려받기', icon='download', on_click=self.download).props(
            'outline rounded').classes('w-full')
        self.confirm = ui.checkbox('복구 키 PDF를 안전한 곳에 저장했습니다.')
        self.confirm.set_visibility(self.window is None)
        self.confirm.on_value_change(on_change)
        self.set_disabled(False)

    @property
    def ready(self):
        return not self.saving and (self.delivery is PdfDelivery.SAVED or
                                    (self.delivery is PdfDelivery.REQUESTED and self.confirm.value))

    def set_disabled(self, value):
        self.disabled = value
        enabled = not value and not self.saving and bool(self.code)
        self.button.set_enabled(enabled)
        self.confirm.set_enabled(enabled and self.delivery is PdfDelivery.REQUESTED)

    def reset(self, code=None, document=None, *, backup_label=None):
        self.code, self.document, self.backup_label = code, document, backup_label
        self.revision += 1
        self.delivery = None
        self.saving = False
        self.confirm.value = False
        self.button.set_text('복구 키 PDF 내려받기')
        self.filename = (f'마음나래-백업-복구-키-{datetime.now():%Y%m%d%H%M%S}.pdf'
                         if backup_label else recovery_pdf.FILENAME)
        self.set_disabled(self.disabled)

    async def download(self):
        if self.disabled or self.saving or not self.code:
            return
        revision = self.revision

        def is_current():
            return self.revision == revision and not self.button.is_deleted

        self.saving = True
        self.set_disabled(False)
        self.on_change()
        try:
            if not self.document:
                document = await create_recovery_pdf(self.code, backup_label=self.backup_label)
                if not is_current():
                    return
                self.document = document
            result = await deliver_recovery_pdf(self.document, self.db_path, self.window,
                                                filename=self.filename, is_current=is_current)
            if result is not None and is_current():
                self.delivery = result
                self.button.set_text('복구 키 PDF 다시 받기')
        except ValueError as error:
            if is_current():
                ui.notify(str(error), type='negative')
        finally:
            if is_current():
                self.saving = False
                self.set_disabled(self.disabled)
                self.on_change()
