"""도식별 기본 경로에서 다른 기호와 겹치는 구간만 우회한다."""

from heapq import heappop, heappush
from math import dist

from maeumnarae.services.case_management.relationship_layout import HEIGHT, WIDTH


# 삼중선, 지그재그와 화살촉을 그릴 여백도 확보한다.
RX, RY = WIDTH//2 + 12, HEIGHT//2 + 12


def _first(a, b, obstacles):
    """선분을 노드 사각형에 잘라 보며 가장 먼저 통과하는 노드를 반환한다."""
    x, y = a
    u, v = b
    dx, dy = u-x, v-y
    left, right = min(x, u)-RX, max(x, u)+RX
    top, bottom = min(y, v)-RY, max(y, v)+RY
    best, first = 1, None
    for cx, cy in obstacles:
        if not left < cx < right or not top < cy < bottom:
            continue
        begin, end = 0, 1
        if dx:
            t, span = (cx-x)/dx, RX/abs(dx)
            begin, end = max(0, t-span), min(1, t+span)
        if dy:
            t, span = (cy-y)/dy, RY/abs(dy)
            begin, end = max(begin, t-span), min(end, t+span)
        if begin < end-1e-9 and begin < best:
            best, first = begin, (cx, cy)
    return first


def _detour(start, end, obstacles):
    # 막힌 사각형의 네 모서리만 후보로 확장한다. 꺾임마다 비용을 더해 잔굴곡을 줄인다.
    queue = [(dist(start, end), 0, start, [start])]
    cost = {start: 0}
    while queue:
        _, length, point, path = heappop(queue)
        if length > cost[point]:
            continue
        blocker = _first(point, end, obstacles)
        if blocker is None:
            return [*path, end]
        pending, seen = [blocker], {blocker}
        while pending:
            cx, cy = pending.pop()
            for x in (cx-RX-2, cx+RX+2):
                for y in (cy-RY-2, cy+RY+2):
                    corner = (x, y)
                    total = length+dist(point, corner)+12
                    if corner == end or total >= cost.get(corner, float('inf')):
                        continue
                    other = _first(point, corner, obstacles)
                    if other is None:
                        cost[corner] = total
                        heappush(queue, (total+dist(corner, end), total, corner, [*path, corner]))
                    elif other not in seen:
                        pending.append(other)
                        seen.add(other)
    # 저장된 수동 좌표가 겹쳐 통로가 없을 때도 원래 선과 데이터를 유지한다.
    return [start, end]


def avoid_nodes(path, points, link):
    obstacles = [p for k, p in points.items() if k not in (link.start, link.end)]
    if not obstacles:
        return path
    # 실제 포트·부부 분기점은 그대로 두고 가려진 중간 경유점만 생략한다.
    route = [path[0]]
    for p in path[1:-1]:
        if all(abs(p[0]-x) >= RX or abs(p[1]-y) >= RY for x, y in obstacles):
            route.append(p)
    route.append(path[-1])
    result = [route[0]]
    for a, b in zip(route, route[1:]):
        if a != b:
            if _first(a, b, obstacles) is None:
                result.append(b)
            else:
                result.extend(_detour(a, b, obstacles)[1:])
    return result if len(result) > 1 else path


def tag_position(length, point, offset, points, tags):
    for fraction in (.5, .35, .65, .2, .8):
        for delta in (offset, -offset, offset*2, -offset*2):
            a, b = point(length*fraction, delta)
            if (all(abs(a-x) >= RX+10 or abs(b-y) >= RY for x, y in points.values()) and
                    all(abs(a-x) >= 36 or abs(b-y) >= 20 for x, y in tags)):
                tags.append((a, b))
                return a, b
    return point(length/2, offset)
