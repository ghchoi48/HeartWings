"""Stored and derived home layouts, expressed entirely in grid cells."""

from math import ceil
import re

from maeumnarae.views.home.home_layout import arrange, row_span

COLUMNS = (24, 18, 12, 6, 1)
MIN_ROWS, MAX_ROWS = 4, 40


def overlaps(a, b):
    return (a['x'] < b['x'] + b['w'] and b['x'] < a['x'] + a['w']
            and a['y'] < b['y'] + b['h'] and b['y'] < a['y'] + a['h'])


def project(layout, columns, source=24):
    result = []
    for item in layout:
        w = min(columns, ceil(item['w'] * columns / source))
        card = dict(item, x=min(columns - w, item['x'] * columns // source), w=w)
        while collisions := [other for other in result if overlaps(card, other)]:
            card['y'] = max(other['y'] + other['h'] for other in collisions)
        result.append(card)
    return result


def first_free(layout, columns, size, instance_id):
    w, h = size
    card = dict(id=instance_id, x=0, y=0, w=min(columns, ceil(w * columns / 24)), h=h)
    # The first free row starts at zero or at the bottom edge of an existing card.
    for y in sorted({0, *(other['y'] + other['h'] for other in layout)}):
        for x in range(columns - card['w'] + 1):
            card.update(x=x, y=y)
            if not any(overlaps(card, other) for other in layout):
                return card


def validate(layout, columns, instances):
    if type(columns) is not int or columns not in COLUMNS or not isinstance(layout, list):
        raise ValueError('지원하지 않는 배치입니다.')
    from maeumnarae.widgets import WIDGETS
    seen = set()
    for index, card in enumerate(layout):
        if not isinstance(card, dict) or set(card) != {'id', 'x', 'y', 'w', 'h'}:
            raise ValueError('위젯 위치 정보가 올바르지 않습니다.')
        ident = card['id']
        if (not isinstance(ident, str) or ident not in instances or ident in seen
                or any(type(card[key]) is not int for key in ('x', 'y', 'w', 'h'))
                or not 1 <= card['w'] <= columns or not 0 <= card['x'] <= columns - card['w']
                or not 0 <= card['y'] or not MIN_ROWS <= card['h'] <= MAX_ROWS
                or any(overlaps(card, other) for other in layout[:index])):
            raise ValueError('위젯 위치나 크기가 올바르지 않습니다.')
        widget = WIDGETS[instances[ident]]
        if not (min(columns, widget.min_size[0]) <= card['w'] <= widget.max_size[0]
                and widget.min_size[1] <= card['h'] <= widget.max_size[1]):
            raise ValueError('위젯 크기가 허용 범위를 벗어났습니다.')
        seen.add(ident)
    if seen != instances.keys():
        raise ValueError('위젯 목록이 변경되었습니다.')


def validate_dashboard(state, kinds):
    if not isinstance(state, dict) or state.get('version') != 2:
        raise ValueError('지원하지 않는 홈 배치 버전입니다.')
    if type(state['revision']) is not int or state['revision'] < 0:
        raise ValueError('배치 저장 번호가 올바르지 않습니다.')
    instances = state['instances']
    if not isinstance(instances, dict) or any(not re.fullmatch(r'[a-zA-Z0-9_-]+', ident) or kind not in kinds
           for ident, kind in instances.items()):
        raise ValueError('지원하지 않는 위젯입니다.')
    layouts = state['layouts']
    if not isinstance(layouts, dict) or '24' not in layouts or layouts.keys() - {str(c) for c in COLUMNS}:
        raise ValueError('기본 배치가 올바르지 않습니다.')
    for columns, layout in layouts.items():
        validate(layout, int(columns), instances)
    if not isinstance(state['sizes'], dict):
        raise ValueError('기본 크기가 올바르지 않습니다.')
    for kind, (w, h) in state['sizes'].items():
        if kind not in kinds or type(w) is not int or not 1 <= w <= 24 or type(h) is not int or not MIN_ROWS <= h <= MAX_ROWS:
            raise ValueError('기본 크기가 올바르지 않습니다.')


def migrate(layout, sizes, normalize):
    def convert(items):
        return [dict(id=item['id'], x=item['x'], y=item['y'] // 2,
                     w=item['width'], h=ceil(row_span(item) / 2))
                for item in arrange(normalize(items))]

    items = normalize(layout)
    defaults = {}
    for kind, size in sizes.items():
        card, = project(convert([dict(size, kind=kind)]), 24, source=48)
        defaults[kind] = [card['w'], card['h']]
    return dict(version=2, revision=0, instances={item['id']: item['kind'] for item in items},
                layouts={'24': project(convert(items), 24, source=48)}, sizes=defaults)
