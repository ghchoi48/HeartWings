"""복구 키 PDF 저장과 현재 발급된 키의 보관 확인."""

from datetime import datetime
from pathlib import Path

from nicegui import app, run, ui

from maeumnarae.core import recovery_pdf


class RecoveryDownload:
    def __init__(self, db_path, on_change):
        self.db_path = db_path
        self.on_change = on_change
        self.window = app.native.main_window
        self.code = self.document = self.backup_label = None
        self.requested = self.saving = self.disabled = False
        self.button = ui.button('복구 키 PDF 내려받기', icon='download', on_click=self.download).props(
            'outline rounded').classes('w-full')
        self.confirm = ui.checkbox('복구 키 PDF를 안전한 곳에 저장했습니다.')
        self.confirm.set_visibility(self.window is None)
        self.confirm.on_value_change(on_change)
        self.set_disabled(False)

    @property
    def ready(self):
        return self.requested and not self.saving and (self.window is not None or self.confirm.value)

    def set_disabled(self, value):
        self.disabled = value
        enabled = not value and not self.saving and bool(self.code)
        self.button.set_enabled(enabled)
        self.confirm.set_enabled(enabled and self.requested)

    def reset(self, code=None, document=None, *, backup_label=None):
        self.code, self.document, self.backup_label = code, document, backup_label
        self.requested = False
        self.confirm.value = False
        self.button.set_text('복구 키 PDF 내려받기')
        self.filename = (f'마음나래-백업-복구-키-{datetime.now():%Y%m%d%H%M%S}.pdf'
                         if backup_label else recovery_pdf.FILENAME)
        self.set_disabled(self.disabled)

    async def download(self):
        if self.disabled or self.saving or not self.code:
            return
        code = self.code
        self.saving = True
        self.set_disabled(False)
        self.on_change()
        try:
            if not self.document:
                document = await run.io_bound(recovery_pdf.create, code, backup_label=self.backup_label)
                if self.code != code:
                    return
                if not document:
                    raise ValueError('복구 키 PDF 생성을 다시 시도해 주세요.')
                self.document = document
            if self.window is None:
                ui.download.content(self.document, self.filename, media_type='application/pdf')
            else:
                from webview import FileDialog
                result = await self.window.create_file_dialog(
                    FileDialog.SAVE, save_filename=self.filename, file_types=('PDF (*.pdf)',))
                if not result or self.code != code:
                    return
                path = Path(result if isinstance(result, str) else result[0])
                if not path.suffix:
                    path = path.with_suffix('.pdf')
                if path.resolve() == self.db_path.resolve():
                    raise ValueError('DB와 다른 파일 이름을 지정해 주세요.')
                if not await run.io_bound(recovery_pdf.save_new, path, self.document):
                    raise OSError
                if self.code != code:
                    return
                ui.notify('복구 키 PDF를 저장했습니다.', type='positive')
            self.requested = True
            self.button.set_text('복구 키 PDF 다시 받기')
        except FileExistsError:
            ui.notify('같은 이름의 파일이 있습니다. 다른 이름이나 폴더를 선택해 주세요.', type='warning')
        except OSError:
            ui.notify('PDF를 저장하지 못했습니다. 저장 위치와 여유 공간을 확인해 주세요.', type='negative')
        except ValueError as error:
            ui.notify(str(error), type='negative')
        finally:
            self.saving = False
            self.set_disabled(self.disabled)
            self.on_change()
