"""공통 좌표로 그리는 벡터 개요와 페이지를 넘어 이어지는 번호별 상세 목록."""

from reportlab.lib import colors
from reportlab.platypus import Flowable

from maeumnarae.core.relationship_maps import CENTER, CENTERS, Genogram, Member
from maeumnarae.services.case_management.relationship_maps import (
    LEGENDS, brief, connection, details, joined, names, scene,
)
from maeumnarae.services.reports.formulation_diagram import ACCENTS, INK, WIRE, _lines
from maeumnarae.services.reports.journal_pdf import WIDTH, paragraph

TEAL = ACCENTS['confirmed']
TONES = dict(plain=colors.HexColor('#536980'), support=TEAL, conflict=colors.HexColor('#a03829'))


def _polygon(canvas, points):
    path = canvas.beginPath()
    path.moveTo(*points[0])
    for point in points[1:]:
        path.lineTo(*point)
    path.close()
    canvas.drawPath(path, fill=1, stroke=0)


class Overview(Flowable):
    def __init__(self, data, mask):
        super().__init__()
        self.data, self.mask = data, mask
        self.points, self.wires, width, height = scene(data)
        self.scale = min(WIDTH / width, 380 / height, .95)
        self.width, self.height = width*self.scale, height*self.scale
        self.hAlign = 'CENTER'

    def draw(self):
        c = self.canv
        c.scale(self.scale, self.scale)
        c.translate(0, self.height/self.scale)
        for w in self.wires:
            c.setStrokeColor(TONES[w.tone])
            c.setFillColor(TONES[w.tone])
            c.setLineWidth(w.width)
            if w.dashed:
                c.setDash(8, 5)
            for (x, y), (u, v) in zip(w.path, w.path[1:]):
                c.line(x, -y, u, -v)
            c.setDash()
            for polygon in w.arrows():
                _polygon(c, [(a, -b) for a, b in polygon])
            c.setFont('JournalTitle', 13)
            cx, cy = w.caption[0], -w.caption[1]
            size = c.stringWidth(w.label, 'JournalTitle', 13) + 10
            c.setFillColor(colors.white)
            c.rect(cx-size/2, cy-12, size, 24, stroke=0, fill=1)
            c.setFillColor(TONES[w.tone])
            c.drawCentredString(cx, cy-5, w.label)
        if CENTER in self.points:
            self.node(CENTER, CENTERS[self.data.center], '중심', True)
        for i, node in enumerate(self.data.nodes, 1):
            main = isinstance(self.data, Genogram) and node.id == self.data.client
            title = f'{i}. {self.mask(node.name.strip()) or "이름 미입력"}'
            self.node(node.id, title, self.mask(brief(node)), main, node)

    def node(self, key, name, caption, main, node=None):
        c = self.canv
        x, y = self.points[key]
        c.saveState()
        c.translate(x, -y)
        c.setFillColor(colors.white)
        c.setStrokeColor(TEAL if main else WIRE)
        c.setLineWidth(2)
        c.roundRect(-78, -48, 156, 96, 14, fill=1)
        if main:
            c.roundRect(-73, -43, 146, 86, 10)
        c.setFillColor(TEAL if main else INK)
        if isinstance(node, Member):
            c.setStrokeColor(INK)
            if node.symbol == 'male':
                c.rect(-9, 15, 18, 18)
            elif node.symbol == 'female':
                c.circle(0, 24, 10)
            else:
                c.saveState()
                c.translate(0, 24)
                c.rotate(45)
                c.rect(-8, -8, 16, 16)
                c.restoreState()
            if node.life == 'deceased':
                c.setStrokeColor(TONES['conflict'])
                c.line(-12, 12, 12, 36)
                c.line(-12, 36, 12, 12)
        baseline = -9 if isinstance(node, Member) else 3
        for line, size in ((name, 16), (caption, 14)):
            c.setFont('Journal', size)
            text = ' '.join(line.split())
            prefix = next(_lines(text, 1240/size))
            c.drawCentredString(0, baseline, prefix + ('…' if prefix != text else ''))
            baseline -= 22
        c.restoreState()


def map_flowables(data, mask, check):
    yield paragraph(LEGENDS[data.kind].replace('   ', ' · '), keepWithNext=True)
    yield Overview(data, mask)
    labels = names(data)
    numbers = {node.id: f'{i}번' for i, node in enumerate(data.nodes, 1)}
    if CENTER in labels:
        numbers[CENTER] = labels[CENTER]
        yield paragraph('중심 · ' + labels[CENTER], textColor=TEAL)
    for node in data.nodes:
        check()
        yield paragraph(mask(joined(labels[node.id], details(node))), leading=15, spaceAfter=3)
    for edge in data.links:
        check()
        pair = f'시작 {numbers[edge.start]} · 끝 {numbers[edge.end]}'
        yield paragraph(joined(pair, connection(edge)), textColor=INK, leading=15, spaceAfter=3)
