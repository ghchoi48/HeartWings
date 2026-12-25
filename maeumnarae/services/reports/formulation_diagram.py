"""사례개념화 도식을 A4 본문 폭에 맞춰 벡터 도형과 번들 글꼴로 출력한다."""

from reportlab.lib import colors
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Flowable

from maeumnarae.services.reports.journal_pdf import WIDTH

INK = colors.HexColor('#203640')
WIRE = colors.HexColor('#849da3')
ACCENTS = {'confirmed': colors.HexColor('#11685e'), 'hypothesis': colors.HexColor('#88500e')}
GAP = 24
LEADING = 15
MAX_LINES = 44


def _lines(text, width):
    # 원문 줄바꿈과 공백 없는 한글·영문 모두 처리한다. 가림을 마친 문장만 전달받는다.
    for line in text.replace('\r\n', '\n').replace('\r', '\n').expandtabs(4).split('\n'):
        start = used = 0
        for index, char in enumerate(line):
            advance = stringWidth(char, 'Journal', 10)
            if used + advance > width:
                yield line[start:index]
                start, used = index, 0
            used += advance
        yield line[start:]


class DiagramRow(Flowable):
    def __init__(self, cells, width, first, last):
        super().__init__()
        self.cells, self.cell_width = cells, width
        self.first, self.last = first, last
        self.width = WIDTH
        self.height = 46 + max(len(lines) for _, _, lines in cells) * LEADING

    def split(self, availWidth, availHeight):
        # 짧은 노드는 통째로 옮기고, 긴 단일 노드는 남은 지면부터 사용한다.
        count = int((availHeight - 46) // LEADING)
        if len(self.cells) != 1 or count < 5:
            return []
        title, role, lines = self.cells[0]
        if count >= len(lines):
            return []
        count = min(count, len(lines) - 2)
        continued = title if title.endswith(' · 계속') else title + ' · 계속'
        return [DiagramRow([(title, role, lines[:count])], WIDTH, self.first, False),
                DiagramRow([(continued, role, lines[count:])], WIDTH, False, self.last)]

    def draw(self):
        canvas = self.canv
        x, y = WIDTH / 2, self.height / 2
        canvas.setStrokeColor(WIRE)
        canvas.setFillColor(WIRE)
        canvas.line(x, y if self.first else self.height, x, y if self.last else 0)
        if len(self.cells) == 2:
            canvas.line(x - GAP/2 - 1, y, x + GAP/2 + 1, y)
            canvas.circle(x, y, 2.5, stroke=0, fill=1)
        for i, (title, role, lines) in enumerate(self.cells):
            left = i * (self.cell_width + GAP)
            canvas.saveState()
            canvas.setLineWidth(1.2 if role in ACCENTS else .7)
            canvas.setStrokeColor(ACCENTS.get(role, WIRE))
            canvas.setFillColor(colors.white)
            if role == 'hypothesis':
                canvas.setDash(4, 3)
            canvas.roundRect(left + 1, 6, self.cell_width - 2, self.height - 12, 6, fill=1)
            canvas.setFillColor(ACCENTS.get(role, INK))
            canvas.setFont('JournalTitle', 10)
            canvas.drawString(left + 11, self.height - 23, title)
            canvas.setFillColor(INK)
            canvas.setFont('Journal', 10)
            for n, line in enumerate(lines):
                canvas.drawString(left + 11, self.height - 40 - n * LEADING, line)
            canvas.restoreState()


def _cells(row, mask):
    # 한쪽이 길면 두 항목을 전폭으로 쌓아 빈 반쪽과 불필요한 페이지를 줄인다.
    texts = [mask(node.text) for node in row]
    if len(row) == 2:
        columns = [list(_lines(text, (WIDTH - GAP) / 2 - 22)) for text in texts]
        if max(map(len, columns)) <= 12:
            yield [(node.title, node.role, lines) for node, lines in zip(row, columns)]
            return
    for node, text in zip(row, texts):
        lines = list(_lines(text, WIDTH - 22))
        for start in range(0, len(lines), MAX_LINES):
            title = node.title + (' · 계속' if start else '')
            yield [(title, node.role, lines[start:start + MAX_LINES])]


def diagram_rows(diagram, mask, check):
    for index, row in enumerate(diagram.rows):
        parts = list(_cells(row, mask))
        for part, cells in enumerate(parts):
            check()
            yield DiagramRow(cells, WIDTH if len(cells) == 1 else (WIDTH - GAP) / 2,
                             index == 0 and part == 0, index == len(diagram.rows)-1 and part == len(parts)-1)
