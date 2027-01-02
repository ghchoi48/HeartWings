"""명시적인 자동 정렬 전용. 저장본을 표시할 때는 기존 좌표와 빈 좌표의 기존 규칙을 쓴다."""

from collections import defaultdict, deque
from math import ceil, cos, floor, hypot, pi, sin, sqrt
from unicodedata import east_asian_width

from maeumnarae.core.relationship_maps import CENTER, PARENT_KINDS, PARTNER_KINDS, RESOURCES, Member


GRID = 20
WIDTH, HEIGHT = 156, 96  # X6 선택 영역 및 생태도 타원


def snap(point):
    """화면 드래그의 Math.round와 같은 방향으로 반 칸을 반올림한다."""
    x, y = point
    return floor(x / GRID + .5) * GRID, floor(y / GRID + .5) * GRID


def _width(text, size):
    # 한글 전각, 숫자·라틴 문자, 줄임표를 실제 표시 크기로 근사한다.
    return sum(size if east_asian_width(c) in 'WF' or c == '…' else size*.62 for c in text)


def short_text(text, limit, size=13):
    text = ' '.join(text.split())
    if _width(text[:24], size) <= limit:
        return text
    width = size
    for i, char in enumerate(text):
        width += _width(char, size)
        if width > limit:
            return text[:i] + '…'
    return text


def node_label(n, number, name):
    prefix = f'{number}. '
    age = f'  {n.age}세' if isinstance(n, Member) and n.age is not None else ''
    limit = WIDTH-16-_width(prefix+age, 15)
    return prefix + short_text(name.strip() or '이름 미입력', limit, 15)


def _spacing(nodes):
    long_label = any(_width(n.name[:10], 15) > 88 or
                     (isinstance(n, Member) and (n.age is not None or
                      _width(n.relationship[:10]+n.cohabitation[:10], 13) > 96)) for n in nodes)
    return ceil((WIDTH+56)/GRID)*GRID + (GRID if long_label else 0)


def _components(keys, adjacent):
    """입력 순서를 유지한다. 집합 순서나 생성된 UUID는 배치에 영향을 주지 않는다."""
    remaining = set(keys)
    for root in keys:
        if root not in remaining:
            continue
        found = {root}
        pending = [root]
        while pending:
            for other in adjacent[pending.pop()]:
                if other in remaining and other not in found:
                    found.add(other)
                    pending.append(other)
        remaining.difference_update(found)
        yield [k for k in keys if k in found]


def _generations(keys, ancestry, peers):
    # 부모 → 자녀의 선후 관계를 우선한다. 같은 세대로 묶을 때 순환이 생기면 그 묶음만 건너뛴다.
    def levels(groups):
        following = defaultdict(list)
        pending = dict.fromkeys(groups.values(), 0)
        for a, b in ancestry:
            following[groups[a]].append(groups[b])
            pending[groups[b]] += 1
        queue = deque(k for k, n in pending.items() if not n)
        rank = dict.fromkeys(pending, 0)
        while queue:
            k = queue.popleft()
            for child in following[k]:
                rank[child] = max(rank[child], rank[k]+1)
                pending[child] -= 1
                if not pending[child]:
                    queue.append(child)
        if not any(pending.values()):
            return {k: rank[groups[k]] for k in keys}
        return None

    groups = {k: k for k in keys}
    result = levels(groups)
    if result is None:  # 유효성 검사 이전의 불완전한 자료도 유한 시간 안에 표시
        return dict.fromkeys(keys, 0)
    for a, b in peers:
        if groups[a] == groups[b]:
            continue
        merged = {k: groups[a] if v == groups[b] else v for k, v in groups.items()}
        candidate = levels(merged)
        if candidate is not None:
            groups, result = merged, candidate
    return result


def _neighbor_order(keys, partners):
    # 전 배우자와 현 배우자가 있으면 공통 구성원이 가운데 오도록 끝점부터 잇는다.
    remaining = set(keys)
    ordered = []
    while remaining:
        candidates = remaining.intersection(partners[ordered[-1]]) if ordered else set()
        key = min((k for k in keys if k in (candidates or remaining)),
                  key=lambda k: len(remaining.intersection(partners[k])))
        ordered.append(key)
        remaining.remove(key)
    return ordered


def _pack(blocks, targets, gap):
    """각 부부 묶음을 목표 중심에 맞추고 겹치는 구간만 합쳐 양쪽으로 벌린다."""
    runs = []
    offset = 0
    for block, target in zip(blocks, targets):
        size = len(block)
        runs.append((target-offset-(size-1)*gap/2, 1))
        while len(runs) > 1 and runs[-2][0] > runs[-1][0]:
            right, nr = runs.pop()
            left, nl = runs.pop()
            runs.append(((left*nl+right*nr)/(nl+nr), nl+nr))
        offset += size*gap
    x = {}
    offset = 0
    for block, base in zip(blocks, (value for value, count in runs for _ in range(count))):
        for key in block:
            x[key] = snap((base+offset, 0))[0]
            offset += gap
    return x


def _family_group(keys, members, ranks, partners, siblings, parents, children, gap):
    rows = defaultdict(list)
    for k in keys:
        rows[ranks[k]].append(k)
    blocks = {r: [_neighbor_order(group, partners) for group in _components(row, partners)]
              for r, row in rows.items()}
    sibling_groups = {r: list(_components(row, siblings)) for r, row in rows.items()}
    x = {k: i*gap for row in rows.values() for i, k in enumerate(row)}

    def place(r, relatives):
        row = blocks[r]
        targets = []
        for block in row:
            near = [x[p] for k in block for p in relatives[k]]
            targets.append(sum(near)/len(near) if near else sum(x[k] for k in block)/len(block))
        order = sorted(range(len(row)), key=targets.__getitem__)
        index = {k: i for i, block in enumerate(row) for k in block}
        for group in sibling_groups[r]:
            if len(group) < 2:
                continue
            # 명시한 출생 순서만 사용한다. 사망 당시 나이나 입력 순서를 출생 순서로 간주하지 않는다.
            known = {index[k]: members[k].birth_order for k in group if members[k].birth_order is not None}
            slots = [i for i, j in enumerate(order) if j in known]
            for i, j in zip(slots, sorted((order[i] for i in slots), key=known.get)):
                order[i] = j
        blocks[r] = [row[i] for i in order]
        x.update(_pack(blocks[r], [targets[i] for i in order], gap))

    # 위에서 자녀를 모은 뒤 아래에서 부모를 맞춘다. 횟수를 제한해 모순이 있어도 종료한다.
    for _ in range(2):
        for r in sorted(rows):
            place(r, parents)
        for r in sorted(rows, reverse=True):
            place(r, children)
    left = min(x.values())
    top = min(rows)
    return {k: (x[k]-left, (ranks[k]-top)*220) for k in keys}


def family_layout(data):
    members = {n.id: n for n in data.nodes}
    if not members:
        return {}
    adjacent, parents, children = (defaultdict(list) for _ in range(3))
    partners, siblings = defaultdict(list), defaultdict(list)
    ancestry, peers = [], []
    for e in data.links:
        a, b = e.start, e.end
        if e.kind in PARENT_KINDS:
            parents[b].append(a)
            children[a].append(b)
            ancestry.append((a, b))
        elif e.kind in PARTNER_KINDS or e.kind == 'sibling':
            group = siblings if e.kind == 'sibling' else partners
            group[a].append(b)
            group[b].append(a)
            peers.append((a, b))
        else:
            continue
        adjacent[a].append(b)
        adjacent[b].append(a)
    # 공동 부모의 높이를 맞춰도 혼인 관계나 가상 구성원을 만들지 않는다.
    for group in parents.values():
        peers.extend(zip(group, group[1:]))
    for group in children.values():
        for a, b in zip(group, group[1:]):
            siblings[a].append(b)
            siblings[b].append(a)
            peers.append((a, b))
    ranks = _generations(members, ancestry, peers)
    gap = _spacing(data.nodes)
    groups = sorted(_components(members, adjacent), key=lambda g: (data.client not in g, -len(g)))
    parts = [_family_group(g, members, ranks, partners, siblings, parents, children, gap) for g in groups]
    # 독립된 가족과 단독 구성원은 별도 영역에 줄을 바꿔 놓는다.
    limit = ceil(sqrt(len(members)*1.5))*gap
    rows = []
    for part in parts:
        width = max(p[0] for p in part.values())
        height = max(p[1] for p in part.values())
        if not rows or rows[-1][1]+gap*2+60+width > limit:
            rows.append((part, width, height))
            continue
        row, used, high = rows[-1]
        # 내담자의 좌우 중 좁은 쪽에 다음 가족을 놓는다.
        if data.client in row and row[data.client][0]*2 <= used:
            left, right, offset = part, row, width+gap+60
        else:
            left, right, offset = row, part, used+gap+60
        merged = {**left, **{k: (u+offset, v) for k, (u, v) in right.items()}}
        rows[-1] = merged, used+width+gap+60, max(high, height)
    result = {}
    top = bottom = 0
    for i, (row, width, height) in enumerate(rows):
        if i == 0:
            x, y = row.get(data.client, snap((width/2, height/2)))
            top, bottom = -y, height-y
        else:
            x = snap((width/2, 0))[0]
            if -top < bottom:
                top -= height+280
                y = -top
            else:
                y = -(bottom+280)
                bottom += height+280
        result.update({k: (u-x, v-y) for k, (u, v) in row.items()})
    return result


def _resource_order(data, grouped):
    # 외부 자원끼리 연결된 항목을 이웃에 둔다. 관계 강도와 방향은 사용하지 않는다.
    adjacent = defaultdict(list)
    for e in data.links:
        if CENTER not in (e.start, e.end):
            adjacent[e.start].append(e.end)
            adjacent[e.end].append(e.start)
    buckets = defaultdict(list)
    for n in data.nodes:
        buckets[n.category if grouped else 'all'].append(n.id)
    categories = [k for k in RESOURCES if k in buckets] if grouped else ['all']
    if grouped:
        kinds = {n.id: n.category for n in data.nodes}
        near = defaultdict(list)
        for k, neighbors in adjacent.items():
            near[kinds[k]].extend(kinds[v] for v in neighbors if kinds[k] != kinds[v])
        categories = [k for part in _components(categories, near) for k in _neighbor_order(part, near)]
    for category in categories:
        keys = buckets[category]
        for component in _components(keys, adjacent):
            yield from _neighbor_order(component, adjacent)


def resource_layout(data, grouped=True):
    count = len(data.nodes)
    if not count:
        return {}
    spacing = _spacing(data.nodes)
    rings = 1 if count <= 12 else 2 if count <= 32 else 3 if count <= 66 else 4
    total = rings*(rings+1)//2
    used = 0
    radius = 0
    slots = []
    for ring in range(1, rings+1):
        upto = round(count*ring*(ring+1)/(2*total))
        size = upto-used
        used = upto
        # 원 위의 이웃 간 현 길이와 원 사이의 간격을 각각 보장한다.
        radius = max(radius+spacing, spacing/(2*sin(pi/max(2, size))))
        radius = ceil(radius/GRID)*GRID
        # 안쪽 원의 자원 사이로 외곽 연결선이 지나갈 수 있는 각도를 고른다.
        def candidates(turn):
            return [((i+turn)/size, snap((radius*sin(2*pi*(i+turn)/size),
                                         -radius*cos(2*pi*(i+turn)/size)))) for i in range(size)]

        def clearance(points):
            return min(abs(x*b-y*a)/hypot(x, y) for _, (x, y) in points for _, (a, b) in slots
                       if x*a+y*b > 0)

        band = max((candidates(i/24) for i in range(24)), key=clearance) if slots else candidates(0)
        slots.extend(band)
    return {k: point for k, (_, point) in zip(_resource_order(data, grouped), sorted(slots))}
