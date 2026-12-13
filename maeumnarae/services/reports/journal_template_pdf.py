"""검증된 HWPX 서식을 기존 일지와 같은 인쇄 영역에 배치한다."""
from dataclasses import replace
from html import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, Spacer, Table as PdfTable, TableStyle

from maeumnarae.services.reports.journal_fields import field_values
from maeumnarae.services.reports.journal_hwpx import SIDES, Table, TemplateError
from maeumnarae.services.reports.journal_pdf import FORM_HEIGHT, INDIVIDUAL_WIDTH, rich_blocks, style

_ALIGN = {'CENTER': TA_CENTER, 'RIGHT': TA_RIGHT, 'JUSTIFY': TA_JUSTIFY}
_EDGE = {'left': 'LINEBEFORE', 'right': 'LINEAFTER', 'top': 'LINEABOVE', 'bottom': 'LINEBELOW'}


def _paragraph(block, record, values, width):
    fmt = block.style
    align = _ALIGN.get(fmt.align, TA_LEFT)
    size = max((span.font.size for span in block.spans), default=10)
    leading = max(size * 1.05, fmt.fixed_leading or size * fmt.spacing)
    options = dict(alignment=align, leading=leading, spaceBefore=fmt.before, spaceAfter=fmt.after)
    parts = []
    for span in block.spans:
        font = span.font
        face = 'JournalBold' if font.bold else 'Journal'
        if span.field and span.text == '본문':
            body = rich_blocks(record.content, record.content_format, width, underline=font.underline, text_style=dict(
                **options, fontSize=font.size, fontName=face, textColor=colors.HexColor(font.color)))
            return body or [Spacer(1, leading)]
        text = escape(values[span.text] if span.field else span.text).replace('\n', '<br/>')
        if font.underline:
            text = f'<u>{text}</u>'
        parts.append(f'<font name="{face}" size="{font.size}" color="{font.color}">{text}</font>')
    if not parts:
        return [Spacer(1, leading + fmt.before + fmt.after)]
    return [Paragraph(''.join(parts), style(**options))]


def _widths(table):
    # 병합 셀의 폭은 여러 열의 합이다. 작은 범위부터 아직 폭을 모르는 열에 나눈다.
    widths = [0.] * table.cols
    for cell in sorted(table.cells, key=lambda c: c.cols):
        indices = range(cell.col, cell.col + cell.cols)
        missing = [i for i in indices if not widths[i]]
        if missing:
            remaining = cell.width - sum(widths[i] for i in indices)
            for i in missing:
                widths[i] = remaining / len(missing)
    if min(widths) <= 0:
        raise TemplateError('표의 열 너비와 병합 범위를 확인해 주세요.')
    scale = min(1, INDIVIDUAL_WIDTH / sum(widths))
    return [w * scale for w in widths]


def _groups(block):
    """세로 병합이 이어지는 행만 묶고, 한 행의 가로 병합은 실제 셀 폭으로 바꾼다."""
    widths = _widths(block)
    rows = [[] for _ in range(block.rows)]
    for cell in block.cells:
        rows[cell.row].append(cell)
    start = stop = 0
    cells = []
    for row, current in enumerate(rows):
        for cell in sorted(current, key=lambda c: c.col):
            stop = max(stop, row + cell.rows)
            cells.append(replace(cell, row=row - start))
        if row + 1 < stop:
            continue
        if stop - start == 1:
            sizes = [sum(widths[c.col:c.col+c.cols]) for c in cells]
            cells = [replace(c, col=i, cols=1) for i, c in enumerate(cells)]
        else:
            sizes = widths
        yield cells, sizes, stop - start
        start, cells = stop, []


def _cut_body(items, canvas, width, height):
    first = []
    for i, item in enumerate(items):
        height -= item.getSpaceBefore()
        _, used = item.wrapOn(canvas, width, height)
        if used > height:
            parts = item.splitOn(canvas, width, height) if height > 0 else []
            if parts:
                return first + parts[:1], parts[1:] + items[i+1:]
            return first, items[i:]
        first.append(item)
        height -= used + item.getSpaceAfter()
    return first, []


class _JoinedRows(PdfTable):
    """ReportLab의 행 내부 분할은 세로 병합된 셀의 일부를 누락할 수 있다."""
    def __init__(self, data, body, **options):
        self.body, self.options = body, options
        self.source = data
        super().__init__([row[:] for row in data], **options)

    def split(self, availWidth, availHeight):
        if self._height <= FORM_HEIGHT or self.body is None:
            return []  # 병합 범위를 통째로 다음 쪽에 배치한다.
        cell, width = self.body
        y, x = cell.row, cell.col
        outside = sum(self._rowHeights[:y]) + sum(self._rowHeights[y+cell.rows:])
        height = availHeight - outside - sum(cell.padding[2:])
        prefix, rest = _cut_body(self.source[y][x], self.canv, width, height)
        if not prefix or not rest:
            return []
        first = [row[:] for row in self.source]
        first[y][x] = prefix
        # 이어지는 쪽의 병합 모양은 유지하되 다른 칸의 값은 첫 쪽에만 표시한다.
        tail = [['' for _ in row] for row in self.source]
        tail[y][x] = rest
        return [PdfTable(first, **self.options), PageBreak(), _JoinedRows(tail, self.body, **self.options)]


def _row_table(cells, widths, rows, record, values):
    heights = [0.] * rows
    data = [[''] * len(widths) for _ in range(rows)]
    styles = []
    body = None
    for cell in cells:
        x, y = cell.col, cell.row
        first, last = (x, y), (x + cell.cols - 1, y + cell.rows - 1)
        if first != last:
            styles.append(('SPAN', first, last))
        if cell.rows == 1:
            heights[y] = max(heights[y], cell.height)
        if cell.fill.background:
            styles.append(('BACKGROUND', first, last, colors.HexColor(cell.fill.background)))
        for side, thickness, color in cell.fill.lines:
            start = (last[0], y) if side == 'right' else (x, last[1]) if side == 'bottom' else first
            end = (x, last[1]) if side == 'left' else (last[0], y) if side == 'top' else last
            styles.append((_EDGE[side], start, end, thickness * mm, colors.HexColor(color)))
        for side, padding in zip(SIDES, cell.padding):
            styles.append((side.upper() + 'PADDING', first, first, padding))
        vertical = cell.vertical if cell.vertical in ('TOP', 'BOTTOM') else 'MIDDLE'
        styles.append(('VALIGN', first, first, vertical))
        width = sum(widths[x:x + cell.cols]) - sum(cell.padding[:2])
        if width < 4:
            raise TemplateError(f'{y+1}행 {x+1}열의 셀 너비를 늘리거나 안쪽 여백을 줄여 주세요.')
        if any(s.field and s.text == '본문' for p in cell.paragraphs for s in p.spans):
            body = cell, width
        data[y][x] = [item for p in cell.paragraphs for item in _paragraph(p, record, values, width)]
    options = dict(colWidths=widths, minRowHeights=heights, style=TableStyle(styles))
    if rows > 1:
        return _JoinedRows(data, body, **options)
    return PdfTable(data, splitByRow=0, splitInRow=1, **options)


def template_story(record, template):
    if template.kind != record.kind:
        raise TemplateError('일지 종류와 사용자 서식이 일치하지 않습니다.')
    values = field_values(record)
    for block in template.blocks:
        if isinstance(block, Table):
            tables = [_row_table(*group, record, values) for group in _groups(block)]
            tables[0].spaceBefore = block.style.before
            tables[-1].spaceAfter = block.style.after
            for table in tables:
                table.hAlign = block.style.align if block.style.align in ('CENTER', 'RIGHT') else 'LEFT'
                yield table
        else:
            yield from _paragraph(block, record, values, INDIVIDUAL_WIDTH)
