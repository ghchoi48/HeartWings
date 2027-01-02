"""가계도 화면과 인쇄용 선분. 분기점과 경계는 저장되는 구성원이 아니다."""

from collections import defaultdict
from math import hypot

from maeumnarae.core.relationship_maps import PARENT_KINDS, PARTNER_KINDS
from maeumnarae.services.case_management.relationship_routing import avoid_nodes, tag_position
from maeumnarae.services.case_management.relationship_maps import (
    PORTS, overlaps, port_path, positions, segment, snap, stroke,
)


def relative_position(data, anchor, role):
    """빠른 추가에서 새 구성원 한 명의 빈 자리만 찾는다."""
    points = positions(data)
    x, y = points[anchor]
    dy = {'parent': -200, 'child': 200}.get(role, 0)
    for i in range(101):
        for dx in (240*i, -240*i):
            p = snap((x+dx, y+dy))
            if all(abs(v) <= 30000 for v in p) and not overlaps(p, points.values()):
                return p
    raise ValueError('빈 위치로 옮긴 후 다시 추가하세요.')


def boundaries(data, points):
    """선택하지 않은 사람이 안에 들어오면 같은 번호의 경계로 나눠 그린다."""
    result = []
    for number, group in enumerate(data.households, 1):
        others = [p for k, p in points.items() if k not in group]
        pending = [list(group)]
        while pending:
            members = pending.pop()
            xs, ys = zip(*(points[k] for k in members))
            l, r, t, b = min(xs)-82, max(xs)+82, min(ys)-58, max(ys)+54
            if len(members) > 1 and any(l < x < r and t < y < b for x, y in others):
                axis = 0 if max(xs)-min(xs) >= max(ys)-min(ys) else 1
                members.sort(key=lambda k: points[k][axis])
                mid = len(members)//2
                pending.extend((members[:mid], members[mid:]))
            else:
                result.append(dict(number=number, members=members, x=l, y=t, width=r-l, height=b-t))
    return result


def emotional_strokes(quality, a, b):
    """표기 참고: SAMHSA TIP 39, Exhibit 4.2. 지지·미상은 마음나래 범례를 따른다."""
    if quality == 'none':
        return []
    length, point = segment(a, b)
    mid = length/2
    tone = 'support' if quality == 'support' else 'emotion'
    if quality == 'cutoff':
        return [stroke([point(0), point(mid-5)], tone), stroke([point(mid+5), point(length)], tone),
                *(stroke([point(x, -8), point(x, 8)], tone) for x in (mid-5, mid+5))]
    offsets = {'close': (-3, 3), 'fused': (-6, 0, 6), 'fused_conflict': (-6, 0, 6), 'conflict': ()}
    dash = {'distant': (2, 6), 'unknown': (7, 4, 1, 4)}.get(quality, ())
    result = [stroke([point(0, v), point(length, v)], tone, 4 if quality == 'support' else 2, dash)
              for v in offsets.get(quality, (0,))]
    if quality in ('conflict', 'fused_conflict'):
        steps = min(160, max(4, round(length/7)))
        wave = [point(i*length/steps, 8 if i % 2 else -8) for i in range(1, steps)]
        result.append(stroke([a, *wave, b], 'conflict', 2.5))
    return result


def _couple_path(link, points):
    if link.start_side and link.end_side:
        return port_path(link, points)
    x, y = points[link.start]
    u, v = points[link.end]
    if abs(u-x) < 100:
        return [(x+26, y-16), (max(x, u)+104, y-16), (max(x, u)+104, v-16), (u+26, v-16)]
    sign = 1 if u > x else -1
    start, end = (x+sign*26, y-16), (u-sign*26, v-16)
    if abs(y-v) < 60 and any(min(x,u) < px < max(x,u) and abs(py-y) < 88 for px, py in points.values()):
        top = min(y, v)-76
        return [(x, y-44), (x, top), (u, top), (u, v-44)]
    return [start, end]


def _mid_segment(path):
    a, b = max(zip(path, path[1:]), key=lambda pair: hypot(pair[1][0]-pair[0][0], pair[1][1]-pair[0][1]))
    length, point = segment(a, b)
    return length/2, point


def _branches(data, points, couples):
    parents = defaultdict(list)
    for link in data.links:
        if link.kind in PARENT_KINDS:
            parents[link.end].append(link)
    families = defaultdict(list)
    for links in parents.values():
        # 부부 관계와 양쪽의 부모 관계가 모두 명시된 경우만 합친다.
        # 여러 결합이 가능하면 어느 쪽 자녀인지 임의로 선택하지 않는다.
        ids = {e.start for e in links}
        matches = [pair for pair in couples if pair <= ids]
        for e in links:
            pair = matches[0] if len(matches) == 1 and e.start in matches[0] else None
            # 한쪽만 입양인 경우 실선이 입양 점선을 덮지 않도록 각 부모에서 따로 연결한다.
            if pair and len({other.kind for other in links if other.start in pair}) > 1:
                pair = None
            families[pair or e.start].append(e)
    paths = {}
    for origin, links in families.items():
        joint = isinstance(origin, frozenset)
        if joint:
            mid, point = _mid_segment(couples[origin])
            start = point(mid)
        else:
            x, y = points[origin]
            start = (x, y+50)
        children = {e.end for e in links}
        top = min(points[k][1]-45 for k in children)
        rail = (start[1]+top)/2 if top > start[1]+32 else max(start[1]+32, max(points[k][1]+80 for k in children))
        for link in links:
            u, v = points[link.end]
            if not joint and link.start_side and link.end_side:
                path = port_path(link, points)
            elif not joint and len(parents[link.end]) > 1:
                # 부부 관계가 없는 두 사람 사이에 가로선이 생기지 않게 한다.
                others = sorted(parents[link.end], key=lambda e: points[e.start][0])
                offset = 28 * (others.index(link)/(len(others)-1) - .5)
                path = (start, (u+offset, v-44)) if v-44 > start[1]+16 else (
                    start, (start[0], rail+offset), (u+offset, rail+offset), (u+offset, v+50))
            else:
                end = (u, v-44 if rail < v else v+50)
                path = (start, (start[0], rail), (u, rail), end)
            paths[link.id] = [p for i, p in enumerate(path) if not i or p != path[i-1]]
    return paths


def _emotion_path(link, points):
    x, y = points[link.start]
    u, v = points[link.end]
    sign = 1 if u > x else -1
    if abs(v-y) < 100:
        return avoid_nodes([(x+sign*31, y-38), (u-sign*31, v-38)], points, link)
    # 세대를 가로지르는 선은 양쪽의 이름·동거 표시를 벗어난 뒤 꺾는다.
    left, right = sign, -sign
    if abs(u-x) < 190:
        left = right = -1 if x+u <= 0 else 1
    start = (x+left*94, y-30)
    end = (u+right*94, v-30)
    return avoid_nodes([start, end], points, link)


def _symbol_path(link, points, path):
    """숨겨진 좌우 포트에서 기호까지 잇되, 저장된 연결점과 분기점은 유지한다."""
    ink = list(path)
    for index, key, side in ((0, link.start, link.start_side), (-1, link.end, link.end_side)):
        if side not in ('left', 'right'):
            continue
        x, y = points[key]
        dx, _ = PORTS[side]
        if path[index] == (x+dx, y):
            ink.insert(0 if index == 0 else len(ink), (x+(26 if dx > 0 else -26), y-16))
    return ink


def family_edges(data, points):
    couples = {frozenset((e.start, e.end)): avoid_nodes(_couple_path(e, points), points, e)
               for e in data.links if e.kind in PARTNER_KINDS}
    branches = _branches(data, points, couples)
    result, placed = [], []
    for e in data.links:
        x, y = points[e.start]
        u, v = points[e.end]
        emotion = _emotion_path(e, points) if e.quality != 'none' else ()
        if e.kind in PARTNER_KINDS:
            path = couples[frozenset((e.start, e.end))]
        elif e.kind in PARENT_KINDS:
            path = branches[e.id]
        elif e.kind == 'sibling':
            rail = min(y, v)-68
            path = [(x, y-44), (x, rail), (u, rail), (u, v-44)]
        elif e.kind == 'none':
            path = emotion
        else:
            path = _couple_path(e, points)
        strokes = []
        tags = []
        if e.kind != 'none':
            if e.kind not in PARTNER_KINDS:
                path = avoid_nodes(path, points, e)
            dash = {'adopted': (8, 5), 'unknown': (2, 5), 'other': (10, 4, 2, 4)}.get(e.kind, ())
            ink = _symbol_path(e, points, path)
            strokes.append(stroke(ink, dash=dash))
            mid, point = _mid_segment(path)
            if e.kind in ('separated', 'divorced'):
                for d in ((-5, 5) if e.kind == 'divorced' else (0,)):
                    strokes.append(stroke([point(mid+d-4, 9), point(mid+d+4, -9)], width=2.5))
            if e.kind in PARENT_KINDS:
                _, tip = segment(ink[-1], ink[-2])
                strokes.append(stroke([tip(9, -5), tip(0), tip(9, 5)]))
            if e.kind in ('other', 'unknown', 'remarried'):
                text = {'other': '기타', 'unknown': '?', 'remarried': '재혼'}[e.kind]
                tags.append(dict(at=tag_position(mid*2, point, 13, points, placed), text=text))
        feelings = []
        parts = list(zip(emotion, emotion[1:]))
        if parts:
            longest = max(parts, key=lambda pair: hypot(pair[1][0]-pair[0][0], pair[1][1]-pair[0][1]))
            for a, b in parts:
                quality = 'normal' if e.quality == 'cutoff' and (a, b) != longest else e.quality
                feelings.extend(emotional_strokes(quality, a, b))
        if feelings and abs(v-y) >= 100:
            for (cx, cy), endpoint in zip(((x, y), (u, v)), (emotion[0], emotion[-1])):
                side = 1 if endpoint[0] > cx else -1
                feelings.append(stroke([(cx+side*28, cy-30), endpoint], feelings[0]['tone']))
        strokes.extend(feelings)
        result.append(dict(id=e.id, start=e.start, end=e.end, start_side=e.start_side, end_side=e.end_side,
                           path=[dict(x=a, y=b) for a, b in path], strokes=strokes, tags=tags))
    return result
