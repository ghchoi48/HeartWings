"""HWPX에서 일지 출력에 필요한 문단, 글자 모양, 표만 읽는다."""
from dataclasses import dataclass
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile, ZIP_STORED, ZIP_DEFLATED
from zlib import error as ZlibError

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from maeumnarae.services.reports.journal_fields import field_names
from maeumnarae.services.reports.journal_print_models import KINDS

MAX_BYTES = 5 * 1024 * 1024
MAX_EXPANDED = 20 * 1024 * 1024
TOKEN = re.compile(r'\{\{([^{}\r\n]+)\}\}')
SIDES = ('left', 'right', 'top', 'bottom')


class TemplateError(ValueError):
    """서식 작성자에게 표시할 수 있는 오류."""


@dataclass(frozen=True)
class Font:
    size: float = 10
    color: str = '#000000'
    bold: bool = False
    underline: bool = False


@dataclass(frozen=True)
class Span:
    text: str
    font: Font
    field: bool = False


@dataclass(frozen=True)
class ParagraphStyle:
    align: str = 'LEFT'
    before: float = 0
    after: float = 0
    spacing: float = 1.6
    fixed_leading: float = 0


@dataclass(frozen=True)
class Paragraph:
    spans: tuple[Span, ...]
    style: ParagraphStyle


@dataclass(frozen=True)
class BorderFill:
    background: str = ''
    lines: tuple[tuple[str, float, str], ...] = ()


@dataclass(frozen=True)
class Cell:
    row: int
    col: int
    rows: int
    cols: int
    width: float
    height: float
    padding: tuple[float, ...]
    vertical: str
    fill: BorderFill
    paragraphs: tuple[Paragraph, ...]


@dataclass(frozen=True)
class Table:
    rows: int
    cols: int
    cells: tuple[Cell, ...]
    style: ParagraphStyle


@dataclass(frozen=True)
class Template:
    kind: str
    blocks: tuple[Paragraph | Table, ...]
    omitted: tuple[str, ...]


def _tag(element):
    return element.tag.rsplit('}', 1)[-1]


def _number(element, key, default, maximum=1000000, minimum=0):
    value = int(element.get(key, default)) if element is not None else default
    if not minimum <= value <= maximum:
        raise TemplateError('표 크기, 여백 또는 글자 크기가 지원 범위를 벗어났습니다.')
    return value


def _color(value, default='#000000'):
    return value if value and re.fullmatch(r'#[0-9a-fA-F]{6}', value) else default


def _xml(archive, name):
    depth = count = 0
    with archive.open(name) as stream:
        events = ET.iterparse(stream, events=('start', 'end'), forbid_dtd=True)
        for action, _ in events:
            if action == 'start':
                depth += 1
                count += 1
                if depth > 50 or count > 60000:
                    raise TemplateError('서식이 너무 복잡합니다. 문단이나 표를 줄여 주세요.')
            else:
                depth -= 1
        return events.root


def _parts(content):
    with ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 256 or sum(e.file_size for e in entries) > MAX_EXPANDED:
            raise TemplateError('서식은 내부 파일 256개, 압축 해제 후 20MB까지 지원합니다.')
        names = set()
        for entry in entries:
            name = entry.orig_filename
            if (name != entry.filename or name.startswith('/') or '\\' in name or ':' in name
                    or any(part in ('.', '..') for part in name.split('/')) or name.casefold() in names
                    or entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                raise TemplateError('암호화되었거나 지원하지 않는 HWPX 파일입니다.')
            names.add(name.casefold())
        if (archive.read('mimetype').strip() != b'application/hwp+zip'
                or 'contents/section0.xml' not in names):
            raise TemplateError('한글 표준 문서(.hwpx)를 선택해 주세요.')
        if any(n.startswith('contents/section') and n != 'contents/section0.xml' for n in names):
            raise TemplateError('구역이 하나인 HWPX 서식만 지원합니다.')
        if 'meta-inf/manifest.xml' in names:
            if any('encrypt' in _tag(e).lower() for e in _xml(archive, 'META-INF/manifest.xml').iter()):
                raise TemplateError('암호를 해제한 서식을 등록해 주세요.')
        package = _xml(archive, 'Contents/content.hpf')
        for item in package.iter():
            href = item.get('href', '')
            if href.startswith('/') or ':' in href or '\\' in href or '..' in href.split('/'):
                raise TemplateError('외부 파일을 참조하는 서식은 사용할 수 없습니다.')
        header = _xml(archive, 'Contents/header.xml')
        section = _xml(archive, 'Contents/section0.xml')
        if _tag(header) != 'head' or _tag(section) != 'sec' or header.get('secCnt', '1') != '1':
            raise TemplateError('구역이 하나인 HWPX 서식만 지원합니다.')
        return header, section


def _font(element):
    underline = element.find('{*}underline')
    return Font(_number(element, 'height', 1000, 9600, 100) / 100,
                _color(element.get('textColor')), element.find('{*}bold') is not None,
                underline is not None and underline.get('type', 'NONE') != 'NONE')


def _paragraph_style(element):
    align = element.find('{*}align')
    spacing = element.find('.//{*}lineSpacing')
    fixed = spacing is not None and spacing.get('type') == 'FIXED'
    return ParagraphStyle(
        align.get('horizontal', 'LEFT') if align is not None else 'LEFT',
        _number(element.find('.//{*}prev'), 'value', 0, 50000) / 100,
        _number(element.find('.//{*}next'), 'value', 0, 50000) / 100,
        1 if fixed else _number(spacing, 'value', 160, 1000) / 100,
        _number(spacing, 'value', 0, 50000) / 100 if fixed else 0)


def _border_fill(element):
    brush = element.find('.//{*}winBrush')
    lines = []
    for side in SIDES:
        edge = element.find('{*}' + side + 'Border')
        if edge is not None and edge.get('type', 'NONE') != 'NONE':
            width = float(edge.get('width', '0.12').removesuffix('mm'))
            if not 0 <= width <= 10:
                raise TemplateError('셀 테두리 두께를 확인해 주세요.')
            lines.append((side, width, _color(edge.get('color'))))
    return BorderFill(_color(brush.get('faceColor'), '') if brush is not None else '', tuple(lines))


def _text(element):
    result = [element.text or '']
    for control in element:
        value = {'lineBreak': '\n', 'tab': '    ', 'fwSpace': '　', 'nbSpace': '\u00a0'}.get(_tag(control))
        if value is None:
            raise TemplateError('지원하지 않는 문자 개체가 있습니다.')
        result.extend((value, control.tail or ''))
    return ''.join(result)


class _Reader:
    def __init__(self, kind, header):
        self.keys = field_names(kind)
        self.used = set()
        self.fonts = {e.get('id'): _font(e) for e in header.iterfind('.//{*}charPr')}
        self.styles = {e.get('id'): _paragraph_style(e) for e in header.iterfind('.//{*}paraPr')}
        self.fills = {e.get('id'): _border_fill(e) for e in header.iterfind('.//{*}borderFill')}
        self.table_count = self.field_count = self.text_count = 0

    def paragraph(self, runs, style, location):
        # 같은 문단에서 글자 모양 경계를 넘어선 항목도 첫 글자의 모양으로 한 번만 치환한다.
        text = ''.join(s.text for s in runs)
        self.text_count += len(text)
        if self.text_count > 100000:
            raise TemplateError('서식의 고정 문구가 너무 깁니다.')
        if '{{' in TOKEN.sub('', text) or '}}' in TOKEN.sub('', text):
            raise TemplateError(f'{location}에서 항목의 중괄호를 확인해 주세요.')
        matches = iter(TOKEN.finditer(text))
        match = next(matches, None)
        spans = []
        pos = consumed = 0
        for run in runs:
            end = pos + len(run.text)
            while match and match.start() < end:
                if match.start() > max(pos, consumed):
                    spans.append(Span(text[max(pos, consumed):match.start()], run.font))
                key = match[1]
                if key not in self.keys:
                    raise TemplateError(f'{location}에 사용할 수 없는 항목이 있습니다. {match[0][:50]}')
                if key == '본문' and (key in self.used or text.strip() != '{{본문}}'):
                    raise TemplateError(f'{location}의 {{{{본문}}}}은 독립된 문단에 한 번만 넣어 주세요.')
                self.used.add(key)
                self.field_count += 1
                if self.field_count > 256:
                    raise TemplateError('한 서식에는 항목을 256개까지 넣을 수 있습니다.')
                spans.append(Span(key, run.font, True))
                consumed = match.end()
                match = next(matches, None)
            if end > max(pos, consumed):
                spans.append(Span(text[max(pos, consumed):end], run.font))
            pos = end
        return Paragraph(tuple(spans), style)

    def blocks(self, parent, cell=''):
        for index, para in enumerate(parent.findall('{*}p'), 1):
            location = f'{cell}{index}번째 문단'
            style = self.styles.get(para.get('paraPrIDRef'), ParagraphStyle())
            runs = []
            had_table = False
            for run in para.findall('{*}run'):
                font = self.fonts.get(run.get('charPrIDRef'), Font())
                for item in run:
                    tag = _tag(item)
                    if tag == 't':
                        runs.append(Span(_text(item), font))
                    elif tag == 'tbl':
                        if cell:
                            raise TemplateError(f'{location}의 표 안에 중첩된 표는 지원하지 않습니다.')
                        if any(s.text.strip() for s in runs):
                            yield self.paragraph(runs, style, location)
                        runs.clear()
                        had_table = True
                        yield self.table(item, style)
                    elif tag == 'ctrl':
                        if any(_tag(c) != 'colPr' or c.get('colCount', '1') != '1' for c in item):
                            raise TemplateError(f'{location}의 다단, 머리말, 꼬리말, 필드 등은 지원하지 않습니다.')
                    elif tag != 'secPr':
                        raise TemplateError(f'{location}에 지원하지 않는 개체({tag[:30]})가 있습니다.')
            if not had_table or any(s.text.strip() for s in runs):
                yield self.paragraph(runs, style, location)

    def table(self, element, style):
        self.table_count += 1
        rows = _number(element, 'rowCnt', 0, 200, 1)
        cols = _number(element, 'colCnt', 0, 50, 1)
        if rows * cols > 2000 or self.table_count > 50:
            raise TemplateError('표의 수나 크기를 줄여 주세요.')
        if element.find('{*}caption') is not None:
            raise TemplateError('표 캡션은 일반 문단으로 옮겨 주세요.')
        cells, occupied = [], set()
        for tc in element.findall('{*}tr/{*}tc'):
            addr, span = tc.find('{*}cellAddr'), tc.find('{*}cellSpan')
            row = _number(addr, 'rowAddr', -1, rows - 1)
            col = _number(addr, 'colAddr', -1, cols - 1)
            h = _number(span, 'rowSpan', 1, rows - row, 1)
            w = _number(span, 'colSpan', 1, cols - col, 1)
            for r in range(row, row + h):
                for c in range(col, col + w):
                    if (r, c) in occupied:
                        raise TemplateError('병합된 셀의 위치가 겹칩니다.')
                    occupied.add((r, c))
            size = tc.find('{*}cellSz')
            body = tc.find('{*}subList')
            if body is None or body.get('textDirection', 'HORIZONTAL') != 'HORIZONTAL':
                raise TemplateError('표 안의 가로쓰기 문단을 확인해 주세요.')
            margin = tc.find('{*}cellMargin') if tc.get('hasMargin') == '1' else element.find('{*}inMargin')
            location = f'{self.table_count}번 표 {row+1}행 {col+1}열 '
            cells.append(Cell(row, col, h, w, _number(size, 'width', 0, minimum=1) / 100,
                              _number(size, 'height', 0) / 100,
                              tuple(_number(margin, s, 300, 10000) / 100 for s in SIDES),
                              body.get('vertAlign', 'CENTER'),
                              self.fills.get(tc.get('borderFillIDRef'), BorderFill()),
                              tuple(self.blocks(body, location))))
        if len(occupied) != rows * cols:
            raise TemplateError('표의 행과 열 또는 병합 범위를 확인해 주세요.')
        return Table(rows, cols, tuple(cells), style)


def parse_hwpx(kind: str, content: bytes) -> Template:
    if kind not in KINDS or not isinstance(content, bytes) or not 0 < len(content) <= MAX_BYTES:
        raise TemplateError('5MB 이하의 HWPX 서식 한 개를 선택해 주세요.')
    try:
        header, section = _parts(content)
        page = section.find('.//{*}pagePr')
        if page is not None and (abs(_number(page, 'width', 0) - 59528) > 100
                                 or abs(_number(page, 'height', 0) - 84189) > 100
                                 or page.get('landscape') == 'NARROWLY'):
            raise TemplateError('A4 세로 용지로 설정해 주세요.')
        reader = _Reader(kind, header)
        blocks = tuple(reader.blocks(section))
        if '본문' not in reader.used:
            raise TemplateError('{{본문}}을 독립된 문단에 한 번 넣어 주세요.')
        return Template(kind, blocks, tuple(key for key in reader.keys if key not in reader.used))
    except TemplateError:
        raise
    except (BadZipFile, KeyError, ValueError, OSError, EOFError, ZlibError, RuntimeError,
            LookupError, ET.ParseError, DefusedXmlException) as error:
        raise TemplateError('HWPX 구조를 읽을 수 없습니다. 한글 표준 문서로 다시 저장해 주세요.') from error
