"""생태도 전용 표시 규칙. 화면과 PDF 모두 같은 선분과 아이콘을 사용한다."""

from math import atan2, cos, hypot, pi, sin

from maeumnarae.core.relationship_maps import CENTER

from maeumnarae.services.case_management.relationship_routing import avoid_nodes, tag_position
from maeumnarae.services.case_management.relationship_maps import (
    overlaps, port_path, positions, segment, stroke,
)


# 자원 타원 위쪽의 20 × 20 로컬 좌표. 글꼴이나 외부 아이콘 파일에 의존하지 않는다.
ICONS = {
    'family': [[(-10, 0), (0, -9), (10, 0)], [(-7, -2), (-7, 8), (7, 8), (7, -2)],
               [(-2, 8), (-2, 2), (2, 2), (2, 8)]],
    'school': [[(-10, -3), (0, -8), (10, -3), (0, 2), (-10, -3)], [(-6, 0), (-6, 5), (0, 8), (6, 5), (6, 0)],
               [(10, -3), (10, 4)]],
    'friend': [[(-9, -3), (-6, -7), (-3, -7), (0, -4), (3, -7), (6, -7), (9, -3), (8, 1), (0, 8), (-8, 1), (-9, -3)]],
    'teacher': [[(-9, 5), (-9, -8), (9, -8), (9, 5), (-9, 5)], [(0, 5), (0, 9)], [(-5, 9), (5, 9)], [(-5, 2), (3, -5)]],
    'community': [[(-9, 8), (-9, -3), (-3, -3), (-3, -9), (4, -9), (4, 0), (9, 0), (9, 8), (-9, 8)],
                  [(-3, -3), (-3, 8)], [(4, 0), (4, 8)]],
    'medical': [[(-3, -9), (3, -9), (3, -3), (9, -3), (9, 3), (3, 3), (3, 9), (-3, 9), (-3, 3),
                 (-9, 3), (-9, -3), (-3, -3), (-3, -9)]],
    'counseling': [[(-9, -7), (9, -7), (9, 5), (-1, 5), (-6, 9), (-6, 5), (-9, 5), (-9, -7)],
                   [(-5, -3), (5, -3)], [(-5, 1), (2, 1)]],
    'welfare': [[(-10, 0), (-7, 7), (0, 9), (7, 7), (10, 0)], [(-5, -6), (0, -9), (5, -6), (5, -2),
                 (0, 3), (-5, -2), (-5, -6)]],
    'leisure': [[(0, -10), (3, -3), (10, -3), (5, 2), (6, 9), (0, 5), (-6, 9), (-5, 2), (-10, -3), (-3, -3), (0, -10)]],
    'online': [[(-10, -8), (10, -8), (10, 5), (-10, 5), (-10, -8)], [(0, 5), (0, 9)], [(-6, 9), (6, 9)],
               [(-10, -4), (10, -4)]],
    'other': [[(-8, 0), (-6, 0)], [(-1, 0), (1, 0)], [(6, 0), (8, 0)]],
}


def resource_position(data):
    """빠른 추가 시 기존 위치를 유지하고 중심 주변의 빈 곳 하나만 찾는다."""
    occupied = positions(data).values()
    for i in range(1, 101):
        for x, y in ((260, 0), (-260, 0), (0, -180), (0, 180), (220, -160), (-220, -160),
                     (220, 160), (-220, 160)):
            point = x*i, y*i
            if not overlaps(point, occupied):
                return point
    raise ValueError('빈 위치를 선택하세요.')


def _center_ports(data, points):
    # 원이 여러 겹이면 같은 방향으로 모이는 선을 중심 타원 둘레에 분산한다.
    rays = []
    for e in data.links:
        if CENTER not in (e.start, e.end) or (e.start_side and e.end_side):
            continue
        x, y = points[e.end if e.start == CENTER else e.start]
        rays.append((atan2(y/48, x/78), e.id))
    if len(rays) < 10:
        return {}
    rays.sort(key=lambda ray: ray[0])
    step = 2*pi/len(rays)
    base = sum(angle-i*step for i, (angle, _) in enumerate(rays))/len(rays)
    ports = {}
    for i, (angle, key) in enumerate(rays):
        target = base+i*step
        if abs(target-angle) <= .45:
            ports[key] = (78*cos(target), 48*sin(target))
    return ports


def _path(edge, points, ports):
    if edge.start_side and edge.end_side:
        return avoid_nodes(port_path(edge, points), points, edge)
    def endpoint(k):
        return ports[edge.id] if k == CENTER and edge.id in ports else points[k]

    path = avoid_nodes([endpoint(edge.start), endpoint(edge.end)], points, edge)

    def rim(p, toward):
        dx, dy = toward[0]-p[0], toward[1]-p[1]
        inset = min(.45, 1 / max(1, hypot(dx/78, dy/48)))
        return p[0]+dx*inset, p[1]+dy*inset

    start = path[0] if edge.start == CENTER and edge.id in ports else rim(path[0], path[1])
    end = path[-1] if edge.end == CENTER and edge.id in ports else rim(path[-1], path[-2])
    return [start, *path[1:-1], end]


def _lines(edge, path, points, placed):
    width = {'weak': 1.4, 'medium': 3, 'strong': 5, 'unknown': 2}[edge.strength]
    strokes, tags, arrows = [], [], []
    # 원본 경로는 포트와 선택 판정에 쓴다. 표시선만 줄여 화살촉과 연결점이 겹치지 않게 한다.
    ink = list(path)
    for direction, i, j in (('forward', -1, -2), ('reverse', 0, 1)):
        if edge.direction not in (direction, 'both'):
            continue
        length, point = segment(path[i], path[j])
        size = min(1, length / (52 if len(path) == 2 and edge.direction == 'both' else 26))
        tip = point(8*size)
        base = 23*size
        span = (11 if edge.kind == 'both' else 8)*size
        ink[i] = point(base)
        arrows.append(dict(stroke([tip, point(base, span), point(base, -span), tip], width=2), filled=True))
    segments = [segment(a, b) for a, b in zip(ink, ink[1:]) if a != b]
    if not segments:
        return strokes, tags
    strokes = resource_strokes(edge.kind, ink, width, segments)
    if edge.strength == 'unknown':
        length, point = max(segments, key=lambda pair: pair[0])
        tags.append(dict(at=tag_position(length, point, -17, points, placed), text='?'))
    return strokes + arrows, tags


def resource_strokes(kind, ink, width, segments=None):
    """화면·출력·인쇄 범례에서 같은 선 모양을 사용한다."""
    if segments is None:
        segments = [segment(a, b) for a, b in zip(ink, ink[1:]) if a != b]
    strokes = []
    if kind in ('normal', 'unknown'):
        strokes.append(stroke(ink, width=width, dash=(3, 6) if kind == 'unknown' else ()))
    if kind in ('support', 'both'):
        gap = 8 if kind == 'both' else 4
        for offset in (-gap, gap):
            line = [point(t, offset) for length, point in segments for t in (0, length)]
            strokes.append(stroke(line, 'support', width))
    if kind in ('conflict', 'both'):
        wave = []
        for length, point in segments:
            steps = min(180, max(2, round(length/8)))
            amplitude = 4 if kind == 'both' else 6
            wave.append(point(0))
            wave.extend(point(i*length/steps, amplitude if i % 2 else -amplitude) for i in range(1, steps))
            wave.append(point(length))
        strokes.append(stroke(wave, 'conflict', width))
    return strokes


def resource_edges(data, points):
    result, placed = [], []
    ports = _center_ports(data, points)
    for e in data.links:
        path = _path(e, points, ports)
        strokes, tags = _lines(e, path, points, placed)
        result.append(dict(id=e.id, start=e.start, end=e.end, start_side=e.start_side, end_side=e.end_side,
                           path=[dict(x=x, y=y) for x, y in path], strokes=strokes, tags=tags))
    return result
