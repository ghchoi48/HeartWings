"""복구 키를 읽거나 인쇄하기 위한 안내문. 데이터베이스나 슬롯 정보는 받지 않는다."""

import os
from datetime import datetime
from pathlib import Path
from io import BytesIO
from threading import Lock

from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from maeumnarae.core.paths import RESOURCE_ROOT

FILENAME = '마음나래-복구-키.pdf'
_lock = Lock()


def save_new(path: Path, document: bytes) -> Path:
    """Save only to a new PDF, without replacing an existing recovery guide."""
    if not path.suffix:
        path = path.with_suffix('.pdf')
    if path.suffix.lower() != '.pdf':
        raise ValueError('파일 이름이 .pdf로 끝나도록 지정해 주세요.')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(document)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path


def create(code: str, *, backup_label: str | None = None) -> bytes:
    # A verified key supplied for reprinting may contain spaces or omit separators.
    compact = code.replace('-', '').replace(' ', '').upper()
    code = '-'.join(compact[i:i + 4] for i in range(0, len(compact), 4))
    with _lock:
        try:
            pdf = _render(code, backup_label)
        except Exception as error:
            raise ValueError('복구 안내문을 만들지 못했습니다. 다시 시도해 주세요.') from error
    return pdf


def _render(code, backup_label):
    fonts = RESOURCE_ROOT / 'fonts' / 'SpoqaHanSansNeo'
    for weight in ('Regular', 'Bold'):
        name = 'Recovery' + weight
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(fonts / f'SpoqaHanSansNeo-{weight}.ttf')))

    output = BytesIO()
    page = Canvas(output, pagesize=A4, pageCompression=1)
    title = '마음나래 백업 전용 복구 키' if backup_label else '마음나래 복구 키'
    page.setTitle(title)
    page.setAuthor('마음나래')
    center = A4[0] / 2

    def line(y, text, size=11, *, bold=False, centered=False, color='#202723'):
        page.setFillColor(color)
        page.setFont('RecoveryBold' if bold else 'RecoveryRegular', size)
        if centered:
            page.drawCentredString(center, y, text)
        else:
            page.drawString(42, y, text)

    with Image.open(RESOURCE_ROOT / 'icons' / 'logo.png') as logo:
        logo.thumbnail((128, 128))
        page.drawImage(ImageReader(logo), 40, 762, 38, 38, mask='auto')
    line(708, title, 24, bold=True, centered=True)
    line(648, datetime.now().strftime('저장일     %Y년 %m월 %d일'), bold=True)
    if backup_label:
        line(618, f'이 키는 이번에 만든 {backup_label} 백업 파일 하나에만 사용할 수 있습니다.')
        line(600, '마음나래 비밀번호를 재설정하거나 다른 백업을 여는 데 사용할 수 없습니다.')
        line(550, '백업을 복원할 때', 13, bold=True)
        line(524, '백업·복원에서 해당 백업 파일을 선택하고 ‘복구 키’를 선택하세요.')
        line(506, '아래 키를 입력하고 복원할 데이터와 범위를 확인하세요.')
        line(457, '보관 방법', 13, bold=True)
        line(431, '백업 생성이 끝나면 해당 백업의 파일 이름을 이 안내문에 함께 기록하세요.')
        line(413, '이 문서는 백업 파일과 분리해 보관하고 다른 사람과 공유하지 마세요.')
    else:
        line(618, '이 문서에는 마음나래 비밀번호를 재설정할 수 있는 복구 키가 적혀 있습니다.')
        line(600, '상담 자료가 있는 컴퓨터와 분리해 보관하고, 다른 사람과 공유하지 마세요.')
        line(550, '비밀번호를 잊었을 때', 13, bold=True)
        line(524, '잠금 화면에서 ‘비밀번호를 잊으셨나요?’를 선택하세요.')
        line(506, '아래 복구 키와 새 비밀번호를 입력하세요. 설정한 새 비밀번호로 마음나래를 여세요.')
        line(457, '백업을 복원할 때', 13, bold=True)
        line(431, '자동 백업과 복원 전 백업은 백업 당시의 복구 키로 열 수 있습니다.')
        line(413, '복구 키를 새로 발급받아도 이전 백업이 필요하다면 당시 키를 보관하세요.')
    page.setStrokeColor('#B8C9C0')
    page.roundRect(40, 237, A4[0] - 80, 108, 10, stroke=1, fill=0)
    line(302, title, 13, bold=True, centered=True)
    page.setFont('Courier-Bold', 11.5)
    page.drawCentredString(center, 271, code)
    line(176, '이 문서에는 상담 기록과 보안 설정 파일이 포함되지 않습니다.',
         bold=True, centered=True, color='#20613F')
    line(156, '데이터나 보안 설정 파일을 잃어버린 경우에는 별도의 백업이 필요합니다.', centered=True)
    page.save()
    return output.getvalue()
