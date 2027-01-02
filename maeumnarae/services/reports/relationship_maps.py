"""공통 좌표로 그리는 벡터 개요와 페이지를 넘어 이어지는 번호별 상세 목록."""

from reportlab.lib import colors
from reportlab.platypus import Flowable

from maeumnarae.core.relationship_maps import CENTER, CENTERS, QUALITY, RESOURCES, TIES, Genogram
from maeumnarae.services.case_management.ecomap import ICONS, resource_edges, resource_strokes
from maeumnarae.services.case_management.genogram import boundaries, emotional_strokes, family_edges
from maeumnarae.services.case_management.relationship_layout import node_label, short_text
from maeumnarae.services.case_management.relationship_maps import (
    FAMILY_KEY, FLOW_KEY, connection, details, diagram_bounds, joined, names, positions,
)
from maeumnarae.services.reports.formulation_diagram import ACCENTS, INK
from maeumnarae.services.reports.journal_pdf import WIDTH, paragraph

TEAL = ACCENTS['confirmed']
TONES = dict(plain=INK, support=TEAL, conflict=colors.HexColor('#a03829'),
             emotion=colors.HexColor('#6555a0'))


def draw_strokes(c, strokes):
    for stroke in strokes:
        color = TONES[stroke['tone']]
        c.setStrokeColor(color)
        c.setFillColor(color)
        c.setLineWidth(stroke['width'])
        c.setDash(list(stroke['dash']))
        path = c.beginPath()
        for index, (x, y) in enumerate(stroke['points']):
            (path.lineTo if index else path.moveTo)(x, -y)
        c.drawPath(path, fill=int(stroke.get('filled', False)), stroke=1)


class LineKey(Flowable):
    """색을 구분하기 어려운 인쇄물에도 실제 선 모양을 함께 싣는다."""
    keepWithNext = True

    def __init__(self, family):
        super().__init__()
        if family:
            self.items = [(label, emotional_strokes(key, (0, 0), (68, 0)))
                          for key, label in QUALITY.items() if key != 'none']
        else:
            self.items = [(label, resource_strokes(key, [(0, 0), (68, 0)], 3))
                          for key, label in TIES.items()]

    def wrap(self, width, height):
        self.columns = max(1, min(len(self.items), int(width//100)))
        self.width = width
        self.height = 18*((len(self.items)+self.columns-1)//self.columns)
        return self.width, self.height

    def draw(self):
        c = self.canv
        c.setFont('Journal', 9)
        c.setFillColor(INK)
        for i, (label, lines) in enumerate(self.items):
            row, col = divmod(i, self.columns)
            x, y = col*self.width/self.columns, self.height-9-row*18
            c.saveState()
            c.translate(x+1, y)
            c.scale(.5, .5)
            draw_strokes(c, lines)
            c.restoreState()
            c.drawString(x+41, y-3, label)


class Overview(Flowable):
    """화면과 같은 중심 좌표, 관계선, 동거 집단을 벡터로 출력한다."""

    def __init__(self, data, mask):
        super().__init__()
        self.data, self.mask = data, mask
        self.points = positions(data)
        family = isinstance(data, Genogram)
        self.groups = boundaries(data, self.points) if family else ()
        self.edges = (family_edges if family else resource_edges)(data, self.points)
        self.left, self.top, width, height = diagram_bounds(self.points, self.edges)
        self.logical_size = width, height
        self.hAlign = 'CENTER'
        self.wrap(WIDTH, 380)

    def wrap(self, width, height):
        # 페이지 끝 자투리 공간에 맞춰 축소하지 않고 다음 페이지로 넘긴다.
        w, h = self.logical_size
        frame_height = getattr(getattr(self, '_frame', None), '_aH', 380)
        self.scale = min(width/w, min(380, frame_height)/h, .95)
        self.width, self.height = w*self.scale, h*self.scale
        return self.width, self.height

    def draw(self):
        c = self.canv
        c.scale(self.scale, self.scale)
        c.translate(-self.left, self.height/self.scale + self.top)
        for box in self.groups:
            c.setStrokeColor(TEAL)
            c.setLineWidth(1.6)
            c.setDash(5, 5)
            c.roundRect(box['x'], -box['y']-box['height'], box['width'], box['height'], 20, fill=0)
            c.setDash()
            c.setFont('JournalTitle', 13)
            c.setFillColor(TEAL)
            c.drawString(box['x']+18, -box['y']+3, f"동거 {box['number']}")
        for edge in self.edges:
            draw_strokes(c, edge['strokes'])
            c.setDash()
            c.setFont('JournalTitle', 13)
            c.setFillColor(INK)
            for tag in edge['tags']:
                x, y = tag['at']
                c.drawCentredString(x, -y-4, tag['text'])
        if not isinstance(self.data, Genogram):
            self.draw_resources(c)
            return
        for i, n in enumerate(self.data.nodes, 1):
            x, y = self.points[n.id]
            c.saveState()
            c.translate(x, -y+16)
            main = self.data.client == n.id
            c.setStrokeColor(TEAL if main else INK)
            c.setFillColor(colors.white)
            c.setLineWidth(2.4)
            for r in ((25, 20) if main else (20,)):
                if n.symbol == 'male':
                    c.rect(-r, -r, 2*r, 2*r, fill=1)
                elif n.symbol == 'female':
                    c.circle(0, 0, r, fill=1)
                else:
                    d = r+2
                    path = c.beginPath()
                    path.moveTo(0, d)
                    for p in ((d, 0), (0, -d), (-d, 0)):
                        path.lineTo(*p)
                    path.close()
                    c.drawPath(path, fill=1, stroke=1)
            if n.life == 'deceased':
                c.setStrokeColor(TONES['conflict'])
                c.setLineWidth(3)
                c.line(-11, -11, 11, 11)
                c.line(-11, 11, 11, -11)
            c.setFillColor(TEAL if main else INK)
            age = '' if n.age is None else f'  {n.age}세'
            name = node_label(n, i, self.mask(n.name)) + age
            caption = joined(short_text(self.mask(n.relationship), 78), short_text(self.mask(n.cohabitation), 52))
            for text, size, y in [(name, 15, -42), (caption, 13, -61)]:
                c.setFont('Journal', size)
                c.drawCentredString(0, y, text)
            c.restoreState()

    def draw_resources(self, c):
        c.setLineCap(1)
        c.setLineJoin(1)
        for i, n in enumerate((None, *self.data.nodes)):
            x, y = self.points[CENTER if n is None else n.id]
            c.saveState()
            c.translate(x, -y)
            c.setStrokeColor(TEAL)
            c.setFillColor(colors.white)
            c.setLineWidth(3 if n is None else 1.8)
            c.ellipse(-78, -48, 78, 48, fill=1)
            if n is None:
                c.setLineWidth(1.5)
                c.ellipse(-71, -41, 71, 41, fill=0)
                label, caption = CENTERS[self.data.center], '중심'
            else:
                for line in ICONS[n.category]:
                    for (a, b), (u, v) in zip(line, line[1:]):
                        c.line(a, 26-b, u, 26-v)
                label = node_label(n, i, self.mask(n.name))
                caption = RESOURCES[n.category]
            c.setFillColor(INK)
            c.setFont('JournalTitle', 21 if n is None else 15)
            c.drawCentredString(0, 1 if n is None else -5, label)
            c.setFillColor(TEAL)
            c.setFont('Journal', 13)
            c.drawCentredString(0, -21 if n is None else -25, caption)
            c.restoreState()


def map_flowables(data, mask, check):
    family = isinstance(data, Genogram)
    if family:
        caption = FAMILY_KEY + '\n정서적 관계'
    else:
        caption = FLOW_KEY + '\n선 굵기 약함·보통·강함   ? 강도 미상'
    yield paragraph(caption.replace('   ', ' · '), keepWithNext=True)
    yield LineKey(family)
    yield Overview(data, mask)
    labels = names(data)
    numbers = {node.id: f'{i}번' for i, node in enumerate(data.nodes, 1)}
    if CENTER in labels:
        numbers[CENTER] = labels[CENTER]
        yield paragraph('중심 · ' + labels[CENTER], textColor=TEAL)
    if isinstance(data, Genogram):
        for i, group in enumerate(data.households, 1):
            yield paragraph(f'동거 {i} · ' + ', '.join(numbers[k] for k in group), textColor=TEAL)
    for node in data.nodes:
        check()
        yield paragraph(mask(joined(labels[node.id], details(node))), leading=15, spaceAfter=3)
    for edge in data.links:
        check()
        pair = f'시작 {numbers[edge.start]} · 끝 {numbers[edge.end]}'
        yield paragraph(joined(pair, connection(edge)), textColor=INK, leading=15, spaceAfter=3)
