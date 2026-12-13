"""첨부파일을 디스크에 풀지 않고 제한된 크기의 PNG로 렌더링한다."""
import base64
from contextlib import closing, contextmanager
from dataclasses import dataclass
from io import BytesIO
import math
from pathlib import Path
from threading import Event, Lock
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError
import pypdfium2 as pdfium

from maeumnarae.repositories.journals.attachment_repo import MAX_ATTACHMENT_BYTES

IMAGE_FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP',
                 '.gif': 'GIF', '.bmp': 'BMP'}
MAX_INPUT_PIXELS = 40_000_000
MAX_OUTPUT_PIXELS = 8_000_000
MAX_OUTPUT_SIDE = 4096
MAX_DOCUMENT_PIXELS = 32_000_000
_pdf_lock = Lock()


class PreviewError(ValueError):
    pass


@dataclass(frozen=True)
class TextGlyph:
    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class PreviewPage:
    source: str
    pages: int
    width: float
    height: float
    text: tuple[TextGlyph, ...] = ()


def can_preview(filename: str) -> bool:
    return Path(filename).suffix.lower() in {*IMAGE_FORMATS, '.pdf'}


def _check_dimensions(width, height):
    if not all(math.isfinite(v) and v > 0 for v in (width, height)):
        raise PreviewError('파일의 화면 크기가 올바르지 않습니다.')


def _scale(width, height, desired=1.0, pixel_limit=MAX_OUTPUT_PIXELS):
    _check_dimensions(width, height)
    # PDFium rounds bitmap dimensions up; leave a pixel of room on each axis.
    return min(desired, (MAX_OUTPUT_SIDE - 1) / width, (MAX_OUTPUT_SIDE - 1) / height,
               (math.sqrt(pixel_limit) - 2) / math.sqrt(width * height))


def _result(image, pages, width, height, text=()):
    with BytesIO() as output:
        image.save(output, format='PNG')
        source = 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode('ascii')
    return PreviewPage(source, pages, width, height, text)


def _text_layer(page, bitmap, cancelled):
    """렌더링 좌표 변환을 공유하여 회전·크롭된 PDF도 같은 위치에 선택 영역을 둔다."""
    glyphs = []
    convert = bitmap.get_posconv(page)
    with closing(page.get_textpage()) as textpage:
        for index in range(textpage.count_chars()):
            if cancelled is not None and cancelled.is_set():
                return ()
            codepoint = pdfium.raw.FPDFText_GetUnicode(textpage, index)
            if not codepoint or codepoint > 0x10ffff:
                continue
            char = chr(codepoint)
            left, bottom, right, top = textpage.get_charbox(index)
            points = [convert.to_bitmap(x, y) for x in (left, right) for y in (bottom, top)]
            x, y = min(p[0] for p in points), min(p[1] for p in points)
            width = max(p[0] for p in points) - x
            height = max(p[1] for p in points) - y
            if width <= 0 or height <= 0:
                # PDFium-generated whitespace has no visible glyph box.
                if char.isspace() and glyphs:
                    previous = glyphs[-1]
                    glyphs.append(TextGlyph(char, previous.x + previous.width, previous.y, 0, previous.height))
                continue
            glyphs.append(TextGlyph(char, x / bitmap.width, y / bitmap.height,
                                    width / bitmap.width, height / bitmap.height))
    return tuple(glyphs)


@contextmanager
def _open_pdf(content: bytes, generated: bool):
    # 앱에서 생성한 전체 일지는 업로드용 첨부파일 크기 제한을 적용하지 않는다.
    if not content or (not generated and len(content) > MAX_ATTACHMENT_BYTES) or not content.startswith(b'%PDF-'):
        raise PreviewError('비어 있거나 올바르지 않은 PDF 파일입니다.')
    try:
        with _pdf_lock, pdfium.PdfDocument(content) as document:
            if not len(document):
                raise PreviewError('표시할 PDF 페이지가 없습니다.')
            yield document
    except pdfium.PdfiumError as error:
        raise PreviewError('PDF를 열 수 없습니다. 손상되었거나 비밀번호가 필요한 파일입니다.') from error


def pdf_page_sizes(content: bytes, cancelled: Event, *, generated=False) -> list[tuple[float, float]]:
    """스크롤 공간을 확보하기 위해 비트맵 없이 100% 배율의 페이지 크기만 읽는다."""
    with _open_pdf(content, generated) as document:
        sizes = []
        for index in range(len(document)):
            if cancelled.is_set():
                return []
            width, height = document.get_page_size(index)
            _check_dimensions(width, height)
            sizes.append((width * 1.5, height * 1.5))
        return sizes


def render_document(filename: str, content: bytes, zoom: int = 100,
                    cancelled: Event | None = None, *, start_page: int = 1,
                    end_page: int | None = None, generated=False) -> list[PreviewPage]:
    """PDF는 1부터 세어 양 끝을 포함한 구간을 렌더링한다. 끝을 생략하면 마지막까지 그린다.

    이미지는 구간과 무관하게 한 장을 반환한다. PDF 렌더링을 취소하면 빈 목록을 반환한다.
    """
    if Path(filename).suffix.lower() != '.pdf':
        return [render_preview(filename, content, zoom=zoom)]
    if type(zoom) is not int or not 25 <= zoom <= 300:
        raise PreviewError('확대 비율이 올바르지 않습니다.')
    with _open_pdf(content, generated) as document:
        count = len(document)
        if end_page is None:
            end_page = count
        if (type(start_page) is not int or type(end_page) is not int
                or not 1 <= start_page <= end_page <= count):
            raise PreviewError('PDF 페이지 범위가 올바르지 않습니다.')
        # 구간별로 나누어 그려도 전체 문서와 같은 페이지당 픽셀 상한을 적용한다.
        # 긴 일지의 작은 화면 구간도 글자를 읽을 수 있게 현재 렌더링할 페이지만 계산한다.
        budget_pages = end_page - start_page + 1 if generated else count
        limit = min(MAX_OUTPUT_PIXELS, MAX_DOCUMENT_PIXELS / budget_pages)
        results = []
        for index in range(start_page - 1, end_page):
            if cancelled is not None and cancelled.is_set():
                return []
            with closing(document[index]) as page:
                width, height = page.get_size()
                scale = _scale(width, height, 1.5 * zoom / 100, limit)
                with closing(page.render(scale=scale)) as bitmap:
                    text = _text_layer(page, bitmap, cancelled)
                    if cancelled is not None and cancelled.is_set():
                        return []
                    with bitmap.to_pil() as image:
                        results.append(_result(image, count, width * 1.5, height * 1.5, text))
        return [] if cancelled is not None and cancelled.is_set() else results


def render_preview(filename: str, content: bytes, page: int = 1, zoom: int = 100) -> PreviewPage:
    """각 호출이 모든 디코더 자원을 닫는다. PDFium은 프로세스 내 직렬 실행한다."""
    if not content or len(content) > MAX_ATTACHMENT_BYTES:
        raise PreviewError('비어 있거나 20MB를 초과하는 파일은 미리볼 수 없습니다.')
    if type(page) is not int or page < 1 or type(zoom) is not int or not 25 <= zoom <= 300:
        raise PreviewError('페이지 또는 확대 비율이 올바르지 않습니다.')
    suffix = Path(filename).suffix.lower()
    if suffix == '.pdf':
        if not content.startswith(b'%PDF-'):
            raise PreviewError('파일 내용이 PDF 형식과 일치하지 않습니다.')
        try:
            with _pdf_lock, pdfium.PdfDocument(content) as document:
                pages = len(document)
                if not 1 <= page <= pages:
                    raise PreviewError('표시할 PDF 페이지가 없습니다.')
                with closing(document[page - 1]) as pdf_page:
                    width, height = pdf_page.get_size()
                    scale = _scale(width, height, 1.5 * zoom / 100)
                    with closing(pdf_page.render(scale=scale)) as bitmap:
                        with bitmap.to_pil() as image:
                            return _result(image, pages, width * 1.5, height * 1.5)
        except pdfium.PdfiumError as error:
            raise PreviewError('PDF를 열 수 없습니다. 손상되었거나 비밀번호가 필요한 파일입니다.') from error
    if suffix not in IMAGE_FORMATS:
        raise PreviewError('미리보기를 지원하지 않는 파일 형식입니다.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as original:
                if original.format != IMAGE_FORMATS[suffix]:
                    raise PreviewError('파일 내용이 이미지 확장자와 일치하지 않습니다.')
                if original.width * original.height > MAX_INPUT_PIXELS:
                    raise PreviewError('이미지 해상도가 너무 큽니다. 다운로드하여 확인해 주세요.')
                original.seek(0)
                with ImageOps.exif_transpose(original) as oriented:
                    width, height = oriented.size
                    scale = _scale(width, height)
                    oriented.thumbnail((max(1, int(width * scale)), max(1, int(height * scale))))
                    with oriented.convert('RGBA') as image:
                        return _result(image, 1, width, height)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise PreviewError('이미지 해상도가 너무 큽니다. 다운로드하여 확인해 주세요.') from error
    except (UnidentifiedImageError, OSError, SyntaxError) as error:
        raise PreviewError('이미지를 열 수 없습니다. 파일이 손상되었는지 확인해 주세요.') from error
