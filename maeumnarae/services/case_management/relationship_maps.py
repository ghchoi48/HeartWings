"""사례 도식 편집과 표시 규칙. 자동 배치는 좌표만 계산한다."""

from collections import deque
from dataclasses import dataclass, replace
from math import cos, pi, sin

from maeumnarae.core.relationship_maps import (
    CENTER, CENTERS, DIRECTION, KINSHIP, LIFE, QUALITY, RESOURCES, STRENGTH, SYMBOLS, TIES,
    Ecomap, FamilyLink, Genogram, Member, Resource, ResourceLink, Vertex,
)
from maeumnarae.core.report_forms import FormData
from maeumnarae.services.case_management.intake import INTAKE


def intake_rows(report):
    if not report or not isinstance(report.data, FormData) or report.data.definition != INTAKE:
        return ()
    return tuple(Member(source=(report.revision, i), name=row.get('member', ''),
                        **{key: row.get(key, '') for key in ('relationship', 'cohabitation', 'characteristics')})
                 for i, row in enumerate(report.data.values.get('family_members') or (), 1)
                 if any(text.strip() for text in row.values()))


def joined(*parts):
    return ' · '.join(x for x in parts if x)


def generation(node):
    return f'{node.generation}세대' if node.generation else '세대 미지정'


def brief(node):
    if isinstance(node, Member):
        return joined(generation(node), node.relationship, node.cohabitation)
    return RESOURCES[node.category]


def details(node):
    if isinstance(node, Resource):
        return RESOURCES[node.category]
    return joined(generation(node), SYMBOLS[node.symbol] if node.symbol != 'unknown' else '',
                  LIFE[node.life] if node.life != 'unknown' else '',
                  node.relationship, node.cohabitation, node.characteristics)


def connection(link):
    if isinstance(link, FamilyLink):
        return joined(KINSHIP[link.kind], QUALITY[link.quality] if link.quality != 'unknown' else '')
    return joined(TIES[link.kind], '강도 ' + STRENGTH[link.strength], '방향 ' + DIRECTION[link.direction])


def display_copy(data, *, mask_personal, hide_name=False):
    """가린 화면과 PDF에 공통으로 쓰는 사본. 메모와 출처 번호는 출력하지 않는다."""
    nodes = []
    for node in data.nodes:
        changes = dict(memo='', source=None)
        client = isinstance(node, Member) and data.client == node.id
        if mask_personal or (hide_name and client):
            changes['name'] = '내담자' if client else ('구성원' if isinstance(node, Member) else '자원')
        if mask_personal and isinstance(node, Member):
            changes.update(relationship='', cohabitation='', characteristics='')
        nodes.append(node.model_copy(update=changes))
    return data.model_copy(update={'nodes': tuple(nodes)})


def names(data):
    family = isinstance(data, Genogram)
    lookup = {} if family else {CENTER: CENTERS[data.center]}
    for i, node in enumerate(data.nodes, 1):
        label = node.name.strip() or '이름 미입력'
        client = ' (내담자)' if family and data.client == node.id and label != '내담자' else ''
        lookup[node.id] = f'{i}. {label}{client}'
    return lookup


class MapEditor:
    def __init__(self, data: Genogram | Ecomap):
        self.data = self.saved = data
        self.past, self.future = deque(maxlen=50), deque(maxlen=50)

    def change(self, **changes):
        updated = self.data.updated(**changes)
        if updated != self.data:
            self.past.append(self.data)
            self.future.clear()
            self.data = updated

    def undo(self):
        if self.past:
            self.future.append(self.data)
            self.data = self.past.pop()

    def redo(self):
        if self.future:
            self.past.append(self.data)
            self.data = self.future.pop()

    def put(self, item, *, client=None):
        key = 'nodes' if isinstance(item, Vertex) else 'links'
        records = {obj.id: obj for obj in getattr(self.data, key)}
        records[item.id] = item
        changes = {key: tuple(records.values())}
        if isinstance(item, Member):
            if client:
                changes['client'] = item.id
            elif client is False and item.id == self.data.client:
                changes['client'] = None
        self.change(**changes)

    def remove(self, key):
        changes = dict(nodes=tuple(n for n in self.data.nodes if n.id != key),
                       links=tuple(e for e in self.data.links if key not in (e.id, e.start, e.end)))
        if isinstance(self.data, Genogram) and self.data.client == key:
            changes['client'] = None
        self.change(**changes)

    def append_rows(self, rows):
        if isinstance(self.data, Ecomap):
            rows = [Resource(name=row.name, category='family', source=row.source,
                             memo=joined(row.relationship, row.cohabitation, row.characteristics)) for row in rows]
        self.change(nodes=(*self.data.nodes, *rows))

    def arrange(self):
        self.change(nodes=tuple(n.model_copy(update={'position': None}) for n in self.data.nodes))

    def move(self, key, dx, dy):
        current = positions(self.data)
        node = next(n for n in self.data.nodes if n.id == key)
        x, y = current[key]
        target = (x + dx, y + dy)
        if overlaps(target, (p for k, p in current.items() if k != key)):
            raise ValueError('다른 항목과 겹칩니다. 조금 더 떨어진 위치로 옮겨 주세요.')
        self.put(type(node).model_validate({**node.model_dump(), 'position': target}))


def overlaps(point, others):
    return any(abs(point[0] - x) < 164 and abs(point[1] - y) < 104 for x, y in others)


def _automatic(data):
    if isinstance(data, Genogram):
        rows = {}
        for n in data.nodes:
            rows.setdefault(n.generation, []).append(n)
        for row, key in enumerate(sorted(rows, key=lambda k: k or 31)):
            for column, n in enumerate(rows[key]):
                yield n, ((2*column - len(rows[key]) + 1) * 159, row * 206)
    else:
        count = len(data.nodes)
        for i, n in enumerate(data.nodes):
            angle = 2*pi*i/count - pi/2
            radius = max(350, count * 38)
            yield n, (round(radius * cos(angle)), round(radius * .77 * sin(angle)))


def positions(data):
    result = {CENTER: (0, 0)} if isinstance(data, Ecomap) else {}
    result.update((n.id, n.position) for n in data.nodes if n.position is not None)
    for n, point in _automatic(data):
        if n.position is None:
            while overlaps(point, result.values()):
                point = point[0] + 200, point[1]
            result[n.id] = point
    return result


LEGENDS = {
    'genogram': '◇ 미지정   □ 남성   ○ 여성   이중선 내담자   × 사망   화살표 부모에서 자녀로   '
                '굵은 선 친밀   점선 소원   붉은 파선 갈등',
    'ecomap': '이중선 중심   화살표 관계 방향   굵기 관계 강도   청록선 지지   붉은 파선 갈등   회색선 미상',
}


@dataclass(frozen=True)
class Wire:
    link: FamilyLink | ResourceLink
    path: tuple[tuple[float, float], ...]
    caption: tuple[float, float]
    label: str
    tone: str
    width: int
    dashed: bool
    forward: bool
    reverse: bool

    def arrows(self):
        if self.forward:
            yield arrow(self.path[-1], self.path[-2])
        if self.reverse:
            yield arrow(self.path[0], self.path[1])


def wire(link, points, captions):
    """양 끝 기호 바깥에 선을 멈춘다. 같은 좌표계로 화면과 PDF를 그린다."""
    x, y = points[link.start]
    u, v = points[link.end]
    dx, dy = u - x, v - y
    inset = min(.45, 1 / max(abs(dx)/82, abs(dy)/52, 1))
    start = x + dx*inset, y + dy*inset
    end = u - dx*inset, v - dy*inset
    path = (start, end)
    # 같은 줄의 중간 구성원을 통과하면 연결 대상이 달라 보이므로 바깥으로 우회한다.
    if dy == 0 and any(min(x, u) < a < max(x, u) and abs(b-y) < 52 for a, b in points.values()):
        path = ((x, y-52), (x, y-80), (u, v-80), (u, v-52))
    elif dx == 0 and any(min(y, v) < b < max(y, v) and abs(a-x) < 82 for a, b in points.values()):
        path = ((x+82, y), (x+156, y), (u+156, v), (u+82, v))
    if isinstance(link, FamilyLink):
        label = joined('부모·자녀' if link.kind == 'parent' else KINSHIP[link.kind],
                       QUALITY[link.quality] if link.quality != 'unknown' else '')
        style = link.quality
        width = 5 if style == 'close' else 2
        forward, reverse = link.kind == 'parent', False
    else:
        label = joined(TIES[link.kind], STRENGTH[link.strength] if link.strength != 'unknown' else '')
        style = link.kind
        width = {'unknown': 2, 'weak': 1, 'medium': 3, 'strong': 6}[link.strength]
        forward, reverse = link.direction in ('forward', 'both'), link.direction in ('reverse', 'both')
    tone = 'conflict' if style in ('conflict', 'both') else 'support' if style in ('close', 'support') else 'plain'
    (a, b), (c, d) = path if len(path) == 2 else path[1:3]
    mid = (a+c)/2, (b+d)/2 - (19 if abs(a-c) > abs(b-d) else 0)
    # 겹칠 때는 기호나 앞서 놓은 설명을 가리지 않는 가까운 자리를 찾는다.
    for offset in (0, 28, -28, 56, -56):
        candidate = mid[0], mid[1]+offset
        if all(abs(candidate[0]-px) > 142 or abs(candidate[1]-py) > 62 for px, py in points.values()) and all(
                abs(candidate[0]-px) > 132 or abs(candidate[1]-py) > 25 for px, py in captions):
            mid = candidate
            break
    captions.append(mid)
    return Wire(link, path, mid, label, tone, width, style in ('distant', 'conflict', 'both'), forward, reverse)


def arrow(tip, origin):
    x, y = tip
    dx, dy = x - origin[0], y - origin[1]
    scale = 12 / max(1, (dx*dx + dy*dy)**.5)
    dx, dy = dx*scale, dy*scale
    return [(x, y), (x-dx+dy*.5, y-dy-dx*.5), (x-dx-dy*.5, y-dy+dx*.5)]


def scene(data):
    points = positions(data)
    if not points:
        return {}, [], 510, 240
    xs, ys = zip(*points.values())
    left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
    if CENTER in points:
        right, bottom = max(right, -left), max(bottom, -top)
        left, top = -right, -bottom
    # 위치를 옮긴 기호와 우회선 설명까지 화면과 인쇄 영역에 포함한다.
    captions = []
    wires = [wire(e, points, captions) for e in data.links]
    pad_x = max(110, max((x-right+80 for x, y in captions), default=0))
    pad_y = max(90, max((max(top-y, y-bottom)+20 for x, y in captions), default=0))

    def shift(point):
        return point[0]+pad_x-left, point[1]+pad_y-top

    points = {key: shift(pt) for key, pt in points.items()}
    wires = [replace(w, path=tuple(map(shift, w.path)), caption=shift(w.caption)) for w in wires]
    return points, wires, right-left+2*pad_x, bottom-top+2*pad_y
