"""사례 도식 편집과 표시 규칙. 자동 배치는 좌표만 계산한다."""

from collections import deque
from math import cos, hypot, pi, sin

from maeumnarae.core.relationship_maps import (
    CENTER, CENTERS, DIRECTION, KINSHIP, LIFE, QUALITY, RESOURCES, STRENGTH, SYMBOLS, TIES,
    Ecomap, FamilyLink, Genogram, Member, Resource, Vertex,
)
from maeumnarae.services.case_management.relationship_layout import (
    HEIGHT, WIDTH, family_layout, resource_layout, snap,
)


def joined(*parts):
    return ' · '.join(x for x in parts if x)


def details(node):
    if isinstance(node, Resource):
        return joined(RESOURCES[node.category], node.characteristics)
    return joined(f'{node.age}세' if node.age is not None else '',
                  f'출생 순서 {node.birth_order}번째' if node.birth_order else '',
                  SYMBOLS[node.symbol] if node.symbol != 'unknown' else '',
                  LIFE[node.life] if node.life != 'unknown' else '',
                  node.relationship, node.cohabitation, node.characteristics)


def connection(link):
    if isinstance(link, FamilyLink):
        return joined('가족 구조 ' + KINSHIP[link.kind] if link.kind != 'none' else '',
                      '정서 ' + QUALITY[link.quality] if link.quality != 'none' else '')
    return joined(TIES[link.kind], '강도 ' + STRENGTH[link.strength], '방향 ' + DIRECTION[link.direction])


def display_copy(data, *, mask_personal, hide_name=False):
    """PDF 출력용 사본. 메모와 출처 번호는 출력하지 않는다."""
    nodes = []
    for node in data.nodes:
        changes = dict(memo='', source=None)
        client = isinstance(node, Member) and data.client == node.id
        if mask_personal or (hide_name and client):
            changes['name'] = '내담자' if client else ('구성원' if isinstance(node, Member) else '자원')
        if mask_personal and isinstance(node, Member):
            changes.update(age=None, birth_order=None, relationship='', cohabitation='', characteristics='')
        elif mask_personal:
            changes['characteristics'] = ''
        nodes.append(node.model_copy(update=changes))
    updates = dict(nodes=tuple(nodes))
    if mask_personal and isinstance(data, Genogram):
        updates['households'] = ()
    return data.model_copy(update=updates)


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

    def _fixed_nodes(self):
        # 기존 빈 좌표는 항목 수와 순서에 따라 달라진다. 목록 변경 전에 표시 위치를 고정한다.
        current = positions(self.data)
        return tuple(n if n.position is not None else n.model_copy(update={'position': current[n.id]})
                     for n in self.data.nodes)

    def put(self, item, *, client=None, relative=None):
        key = 'nodes' if isinstance(item, Vertex) else 'links'
        records = {obj.id: obj for obj in getattr(self.data, key)}
        records[item.id] = item
        changes = {key: tuple(records.values())}
        if key == 'nodes' and len(records) > len(self.data.nodes):
            if item.position is not None and overlaps(item.position, positions(self.data).values()):
                raise ValueError('다른 항목과 겹칩니다. 조금 더 떨어진 위치를 선택하세요.')
            changes[key] = (*self._fixed_nodes(), item)
        if isinstance(item, Member):
            if relative:
                anchor, role = relative
                start, end = (item.id, anchor) if role == 'parent' else (anchor, item.id)
                link = FamilyLink(start=start, end=end, kind='parent' if role == 'child' else role, quality='none')
                changes['links'] = (*self.data.links, link)
            if client:
                changes['client'] = item.id
            elif client is False and item.id == self.data.client:
                changes['client'] = None
        self.change(**changes)

    def remove(self, key):
        self.remove_many((key,))

    def remove_many(self, keys):
        selected = set(keys) - {CENTER}
        remaining = self._fixed_nodes() if any(n.id in selected for n in self.data.nodes) else self.data.nodes
        changes = dict(nodes=tuple(n for n in remaining if n.id not in selected),
                       links=tuple(e for e in self.data.links if selected.isdisjoint((e.id, e.start, e.end))))
        if isinstance(self.data, Genogram):
            if self.data.client in selected:
                changes['client'] = None
            groups = {}
            for group in self.data.households:
                remaining = tuple(k for k in group if k not in selected)
                if len(remaining) > 1:
                    groups.setdefault(frozenset(remaining), remaining)
            changes['households'] = tuple(groups.values())
        self.change(**changes)

    def household(self, members, *, index=None):
        groups = list(self.data.households)
        if index is None:
            groups.append(tuple(members))
        elif members is None:
            groups.pop(index)
        else:
            groups[index] = tuple(members)
        self.change(households=tuple(groups))

    def emotional(self, start, end, quality):
        previous = next((e for e in self.data.links if {e.start, e.end} == {start, end}), None)
        if quality == 'none' and previous and previous.kind == 'none':
            self.remove(previous.id)
        elif previous:
            self.put(FamilyLink(**{**previous.model_dump(), 'quality': quality}))
        else:
            self.put(FamilyLink(start=start, end=end, kind='none', quality=quality))

    def reverse_flow(self, key):
        if isinstance(self.data, Ecomap):
            edge = next((e for e in self.data.links if e.id == key), None)
            if edge and edge.direction in ('forward', 'reverse'):
                direction = 'reverse' if edge.direction == 'forward' else 'forward'
                self.put(edge.model_copy(update={'direction': direction}))

    def append_rows(self, rows):
        if isinstance(self.data, Ecomap):
            rows = [Resource(name=row.name or row.relationship, category='family',
                             memo=joined(row.relationship, row.cohabitation)) for row in rows]
        if rows:
            self.change(nodes=(*self._fixed_nodes(), *rows))

    def arrange(self, *, group_resources=True):
        points = (family_layout(self.data) if isinstance(self.data, Genogram)
                  else resource_layout(self.data, group_resources))
        self.change(nodes=tuple(type(n).model_validate({**n.model_dump(), 'position': points[n.id]})
                                for n in self.data.nodes))

    def move(self, key, dx, dy):
        self.move_many((key,), dx, dy)

    def move_many(self, keys, dx, dy):
        """끌기 시작한 항목을 격자에 맞추고 기존 항목 간 간격을 보존한다."""
        current = positions(self.data)
        selected = set(keys)
        if not keys or CENTER in selected or not selected <= current.keys():
            raise ValueError('이동할 항목을 다시 선택하세요.')
        x, y = current[keys[0]]
        tx, ty = snap((x + dx, y + dy))
        if (tx, ty) == (x, y):
            return
        fixed = [p for k, p in current.items() if k not in selected]
        nodes = []
        for node in self.data.nodes:
            if node.id in selected:
                a, b = current[node.id]
                target = a + tx - x, b + ty - y
                if overlaps(target, fixed):
                    raise ValueError('다른 항목과 겹칩니다. 조금 더 떨어진 위치로 옮겨 주세요.')
                node = type(node).model_validate({**node.model_dump(), 'position': target})
            nodes.append(node)
        # 이동으로 빈 자리가 생겨도 기존 자동 좌표의 다른 항목이 그곳으로 돌아가지 않게 한다.
        if any(n.position is None for n in nodes):
            after = positions(self.data.model_copy(update={'nodes': tuple(nodes)}))
            if any(n.position is None and after[n.id] != current[n.id] for n in nodes):
                nodes = [n if n.position is not None else n.model_copy(update={'position': current[n.id]}) for n in nodes]
        self.change(nodes=tuple(nodes))


def overlaps(point, others):
    return any(abs(point[0] - x) < WIDTH+8 and abs(point[1] - y) < HEIGHT+8 for x, y in others)


def _legacy_slots(data):
    """기존 v1 문서에서 위치가 없던 항목의 화면 좌표를 재현한다."""
    if isinstance(data, Genogram):
        for offset in range(0, len(data.nodes), 4):
            row = data.nodes[offset:offset+4]
            for column, n in enumerate(row):
                yield n, ((2*column - len(row) + 1) * 160, (offset // 4) * 200)
    else:
        count = len(data.nodes)
        for i, n in enumerate(data.nodes):
            angle = 2*pi*i/count - pi/2
            radius = max(350, count * 38)
            yield n, (radius * cos(angle), radius * .77 * sin(angle))


def positions(data):
    result = {CENTER: (0, 0)} if isinstance(data, Ecomap) else {}
    result.update((n.id, n.position) for n in data.nodes if n.position is not None)
    for n, point in _legacy_slots(data):
        if n.position is None:
            point = snap(point)
            while overlaps(point, result.values()):
                point = point[0] + 200, point[1]
            result[n.id] = point
    return result


FAMILY_KEY = (
    '□ 남성   ○ 여성   ◇ 미지정   이중 테두리 내담자   × 사망   점선 경계 동거 집단(같은 번호는 같은 집단)\n'
    '구조  ─ 혼인   / 별거   // 이혼   재혼·기타는 글자 표시   ↓ 자녀   파선 화살표 입양   위쪽 가로선 형제자매   ? 미상'
)
EMOTION_KEY = ('정서  보라 실선 일반   두 줄 친밀   세 줄 밀착   점선 소원   붉은 지그재그 갈등   ‖ 단절   '
               '세 줄과 지그재그 밀착과 갈등   청록 굵은 선 지지   일점쇄선 미상')
FLOW_KEY = '이중 타원 중심   → 에너지·자원의 흐름   ↔ 양방향   화살표 없음 방향 미상'


PORTS = {'top': (0, -48), 'right': (78, 0), 'bottom': (0, 48), 'left': (-78, 0)}


def port_path(link, points):
    """선택한 변에서 바깥으로 나온 뒤 양쪽 카드와 겹치지 않는 경로를 고른다."""
    def endpoint(key, side):
        x, y = points[key]
        dx, dy = PORTS[side]
        return (x+dx, y+dy), (x+dx+24*(dx//78), y+dy+24*(dy//48))

    start, a = endpoint(link.start, link.start_side)
    end, b = endpoint(link.end, link.end_side)
    x, y = a
    u, v = b
    routes = [[(x, v)], [(u, y)]]
    sx, sy = points[link.start]
    ex, ey = points[link.end]
    for mid in ((x+u)/2, min(sx, ex)-108, max(sx, ex)+108):
        routes.append([(mid, y), (mid, v)])
    for mid in ((y+v)/2, min(sy, ey)-78, max(sy, ey)+78):
        routes.append([(x, mid), (u, mid)])

    def score(path):
        crossings = length = 0
        for (x1, y1), (x2, y2) in zip(path, path[1:]):
            length += abs(x2-x1) + abs(y2-y1)
            left, right = min(x1, x2)-78, max(x1, x2)+78
            top, bottom = min(y1, y2)-48, max(y1, y2)+48
            crossings += sum(left < px < right and top < py < bottom for px, py in points.values())
        return crossings, length

    route = min(([a, *middle, b] for middle in routes), key=score)
    return (start, a, *(q for p, q in zip(route, route[1:]) if p != q), end)


def stroke(points, tone='plain', width=2, dash=()):
    return dict(points=points, tone=tone, width=width, dash=dash)


def segment(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = hypot(dx, dy)
    ux, uy = dx/max(1, length), dy/max(1, length)

    def point(distance, offset=0):
        return (round(a[0]+distance*ux-offset*uy, 2), round(a[1]+distance*uy+offset*ux, 2))

    return length, point


def diagram_bounds(points, edges):
    """전체 보기와 PDF에 같은 여백을 둔다. 분기선·기호·동거 경계도 포함한다."""
    xs, ys = zip(*points.values())
    left, right = min(xs)-WIDTH/2-16, max(xs)+WIDTH/2+16
    top, bottom = min(ys)-HEIGHT/2-28, max(ys)+HEIGHT/2+20
    for edge in edges:
        for line in edge['strokes']:
            xs, ys = zip(*line['points'])
            left, right = min(left, min(xs)-16), max(right, max(xs)+16)
            top, bottom = min(top, min(ys)-16), max(bottom, max(ys)+16)
        for tag in edge['tags']:
            x, y = tag['at']
            left, right = min(left, x-32), max(right, x+32)
            top, bottom = min(top, y-22), max(bottom, y+22)
    if CENTER in points:
        right, bottom = max(right, -left), max(bottom, -top)
        left, top = -right, -bottom
    return left, top, right-left, bottom-top
