"""사례 저장본을 로컬 글꼴과 벡터 그래프로 조판한다. 파일 경로를 받지 않는다."""

import re
from datetime import datetime
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import BaseDocTemplate, Flowable, Frame, PageBreak, PageTemplate, Paragraph, Spacer

from maeumnarae.core.dates import KST
from maeumnarae.core.relationship_maps import TITLES
from maeumnarae.services.case_management.closing_render import graph_rows
from maeumnarae.services.case_management.formulation_diagram import NOTE
from maeumnarae.services.reports.formulation_diagram import diagram_rows
from maeumnarae.services.reports.relationship_maps import map_flowables
from maeumnarae.services.reports.case_print_models import CaseSnapshot, SECTIONS, TARGETS
from maeumnarae.services.reports.journal_pdf import WIDTH, paragraph, register_fonts, rich_blocks, table

TEAL = colors.HexColor('#11685e')
INK = colors.HexColor('#203640')
GRAY = colors.HexColor('#52636a')
RULE = colors.HexColor('#b9d2ce')
LABEL = dict(fontName='Journal', fontSize=10, leading=15, spaceAfter=0)
HEADING = dict(fontSize=11, leading=16, spaceBefore=6, spaceAfter=3, textColor=INK, keepWithNext=True)


def _heading(text, size=11, color=INK):
    return paragraph(text, fontName='JournalTitle', fontSize=size, leading=size+6,
                     textColor=color, spaceBefore=9, spaceAfter=4, keepWithNext=True)


def _cell_text(node):
    if isinstance(node, str):
        return node
    text = ''.join(map(_cell_text, node.children))
    return text + ('\n' if node.tag in ('br', 'li', 'p', 'div', 'tr') else '')


def _grid(raw, width):
    count = max(map(len, raw))
    header = any(cell.tag == 'th' for cell in raw[0])
    rows = [[_cell_text(cell).strip() for cell in row] + [''] * (count - len(row)) for row in raw]
    # 서식에서 최대 200열까지 허용한다. 가로 폭보다 긴 표는 각 행을 열 이름과 함께 세로로 읽는다.
    if count > 6 or (header and any(len(x) > 120 or x.count('\n') > 6 for x in rows[0])):
        names = rows.pop(0) if header and len(rows) > 1 else [f'{i+1}열' for i in range(count)]
        for index, row in enumerate(rows, 1):
            yield _heading(f'{index}행')
            yield table([[paragraph(k, **LABEL), paragraph(v, **LABEL)] for k, v in zip(names, row)],
                        [width * .32, width * .68], header=False)
        return
    data = [[paragraph(text, **LABEL) for text in row] for row in rows]
    yield table(data, [width/count]*count, header=header and len(rows) > 1)


class ScoreBar(Flowable):
    """한 관측값과 축은 한 셀에 그려 페이지 경계에서 분리되지 않게 한다."""
    def __init__(self, score, low, high):
        super().__init__()
        self.score, self.low, self.high = score, low, high

    def wrap(self, width, height):
        self.width, self.height = width, 15
        return width, self.height

    def draw(self):
        unit = (self.width - 4) / (self.high - self.low or 1)
        origin = min(self.high, max(self.low, 0))
        zero = 2 + (origin - self.low) * unit
        self.canv.setStrokeColor(RULE)
        self.canv.line(0, 7, self.width, 7)
        self.canv.line(zero, 1, zero, 13)
        if self.score is not None:
            self.canv.setFillColor(TEAL)
            self.canv.rect(zero, 4, (self.score - origin) * unit, 6, stroke=0, fill=1)
            self.canv.circle(zero + (self.score - origin) * unit, 7, 2, stroke=0, fill=1)


def _graph(text, bounds):
    rows = graph_rows(text)
    scores = [score for _, _, score in rows if score is not None]
    if not scores:
        return paragraph(text)
    low, high = bounds or (min(0, min(scores)), max(0, max(scores)))
    # 편집된 종결 사본의 긴 주석도 손실 없이 출력한다.
    if any(len(label) > 500 or len(raw) > 200 for label, raw, _ in rows):
        return paragraph(text)
    cells = [[paragraph(x, **LABEL) for x in ('평가 시점', '변화', '평가값')]]
    cells.extend([paragraph(label, **LABEL), ScoreBar(score, low, high), paragraph(raw, **LABEL)]
                 for label, raw, score in rows)
    result = table(cells, [WIDTH*.44, WIDTH*.39, WIDTH*.17])
    result.splitInRow = 0
    return result


def _approval():
    labels = [paragraph(x, alignment=TA_CENTER, **LABEL) for x in ('담당', '검토', '결재')]
    grid = table([labels, [Spacer(1, 30) for _ in labels]], [32*mm]*3)
    grid.hAlign = 'RIGHT'
    grid.keepWithNext = True
    return grid


def build_case_pdf(snapshot: CaseSnapshot, *, cancelled=None) -> bytes:
    options = snapshot.request
    if not snapshot.documents:
        raise ValueError('선택한 항목에 출력할 저장본이 없습니다.')
    register_fonts()
    title = TARGETS[options.target]
    today = datetime.now(KST).strftime('%Y.%m.%d')
    output = BytesIO()
    doc = BaseDocTemplate(output, pagesize=A4, title=title, author='마음나래',
                          leftMargin=15*mm, rightMargin=15*mm, topMargin=20*mm, bottomMargin=18*mm)

    def check():
        if cancelled is not None and cancelled.is_set():
            raise ValueError('출력이 취소되었습니다.')

    terms = sorted(set(snapshot.redact), key=len, reverse=True)
    pattern = re.compile('|'.join(map(re.escape, terms))) if terms else None

    def mask(text):
        return pattern.sub('[가림]', text) if pattern else text

    def prepare(root):
        # 굵게·링크 등으로 이름이 여러 노드에 나뉜 경우에도 원래의 서식과 셀 경계를 유지한다.
        def nodes(node):
            for i, child in enumerate(node.children):
                if isinstance(child, str):
                    yield node, i, child
                else:
                    yield from nodes(child)

        parts = list(nodes(root))
        matches = iter(pattern.finditer(''.join(text for _, _, text in parts)))
        match = next(matches, None)
        offset = 0
        for node, index, text in parts:
            if match is None:
                break
            end = offset + len(text)
            start, result = 0, []
            while match and match.start() < end:
                if match.start() >= offset:
                    result.extend((text[start:match.start()-offset], '[가림]'))
                start = match.end() - offset
                if match.end() > end:
                    break
                match = next(matches, None)
            node.children[index] = ''.join(result) + text[start:]
            offset = end

    def page_end(canvas, document):
        check()
        canvas.setFont('JournalTitle', 9)
        canvas.setFillColor(TEAL)
        canvas.drawString(15*mm, A4[1]-13*mm, '마음나래')
        canvas.setFillColor(GRAY)
        canvas.setFont('Journal', 9)
        canvas.drawRightString(A4[0]-15*mm, A4[1]-13*mm, title)
        canvas.setStrokeColor(RULE)
        canvas.line(15*mm, A4[1]-16*mm, A4[0]-15*mm, A4[1]-16*mm)
        if options.print_date:
            canvas.drawString(15*mm, 10*mm, f'출력일  {today}')
        if options.page_numbers:
            canvas.drawRightString(A4[0]-15*mm, 10*mm, f'{document.page} 쪽')

    frame = Frame(15*mm, 18*mm, WIDTH, A4[1]-38*mm, leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0)
    doc.addPageTemplates(PageTemplate(id='Case', frames=[frame], onPageEnd=page_end))
    story = [_heading(title, 20)]
    if snapshot.description:
        story.append(paragraph(mask(snapshot.description), textColor=GRAY, keepWithNext=True))
    if options.approval:
        story.append(_approval())
    for index, document in enumerate(snapshot.documents):
        if index and options.page_breaks:
            story.append(PageBreak())
        if document.key in TITLES:
            if document.key not in options.selected():
                continue
            if document.key != options.target:
                story.append(_heading(TITLES[document.key], 15, TEAL))
            if document.relationship_map:
                story.extend(map_flowables(document.relationship_map, mask, check))
        elif options.target == 'combined':
            story.append(_heading(SECTIONS[document.key], 15, TEAL))
        if document.subtitle:
            story.append(paragraph(mask(document.subtitle), textColor=GRAY, keepWithNext=True))
        if options.include_diagram and document.diagram:
            story.append(_heading('사례개념화 도식 · ' + document.diagram.title, 13, TEAL))
            story.append(paragraph(NOTE, textColor=GRAY, keepWithNext=True))
            story.extend(diagram_rows(document.diagram, mask, check))
        for block in document.blocks:
            check()
            if block.section:
                story.append(_heading(mask(block.section), 13, TEAL))
            if block.title:
                story.append(_heading(mask(block.title)))
            if block.format == 'graph':
                story.append(_graph(mask(block.body), block.bounds))
            elif block.format == 'text':
                story.append(paragraph(mask(block.body), leading=17))
            else:
                story.extend(rich_blocks(block.body, block.format, prepare=prepare if pattern else None,
                                         table_builder=_grid,
                                         heading_style=HEADING, text_style=dict(leading=17)) or [paragraph('')])
    # 긴 본문 전체가 다음 페이지로 밀리지 않도록 제목과 함께 둘 첫 부분만 분리한다.
    flowables = []
    for item in story:
        check()
        if (flowables and flowables[-1].getKeepWithNext() and not item.getKeepWithNext()
                and isinstance(item, Paragraph) and item.wrap(WIDTH, A4[1])[1] > 170):
            flowables.extend(item.split(WIDTH, 85) or [item])
        else:
            flowables.append(item)
    doc.build(flowables)
    return output.getvalue()
