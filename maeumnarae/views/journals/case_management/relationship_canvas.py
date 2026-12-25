"""고정 SVG 기호에 이스케이프한 텍스트만 넣는다. 이동 한 번은 이력 한 건이다."""

from html import escape

from nicegui import ui

from maeumnarae.core.relationship_maps import CENTER, CENTERS, Genogram, Member
from maeumnarae.services.case_management.relationship_maps import brief, scene

CSS = '''
.formulation-map.relationship-map.nicegui-card {
    width:1180px; height:94dvh; --conflict:#a03829; --plain:#536980; --support:var(--accent);
    --rule:color-mix(in srgb,var(--ink) 16%,transparent);
}
body.body--dark .formulation-map.relationship-map { --conflict:#ff9985; --plain:#a8bdd3; }
.relationship-map .map-bar { width:100%; padding:10px 16px; align-items:center; gap:8px;
    flex:none; border-bottom:1px solid var(--rule); }
.relationship-map .map-bar [aria-pressed=true] {background:var(--canvas);box-shadow:inset 0 -3px var(--accent)}
.relationship-map .map-window { cursor:grab; touch-action:none; user-select:none; min-height:180px;
    background-image:radial-gradient(var(--rule) .9px,transparent 1px); background-size:20px 20px; }
.relationship-map .map-window:active {cursor:grabbing}
.relationship-map .map-tree {width:max-content; padding:0}
.relationship-map .map-tree svg {display:block; overflow:visible}
.relationship-map svg text {fill:var(--ink); font-size:14px; text-anchor:middle}
.relationship-map svg .caption {font-weight:700; font-size:16px}
.q-dialog:has(.relationship-map[data-masked]) .q-dialog__backdrop {background:#101b2c;opacity:1}
.relationship-map .map-window[data-masked] svg {pointer-events:none}
.relationship-map svg .pin {cursor:move}
.relationship-map svg [role=button] {cursor:pointer}
.relationship-map svg [role=button]:is(:focus-visible,:hover) .map-outline {stroke:var(--accent);stroke-width:3}
.relationship-map svg .map-outline {fill:var(--paper);stroke:var(--wire);stroke-width:1.5}
.relationship-map svg .main .map-outline {stroke:var(--accent);stroke-width:2.5}
.relationship-map svg .main .caption {fill:var(--accent)}
.relationship-map svg .relation text {fill:currentColor; font-size:13px; font-weight:700}
.relationship-map .map-legend {font-size:13px;line-height:1.7;white-space:pre-wrap;border-top:1px solid var(--rule)}
.relationship-map .map-list {flex:1;min-height:170px;overflow:auto;overflow-wrap:anywhere}
@media(max-width:640px) {
    .relationship-map .map-bar {padding:6px 10px; gap:4px}
    .relationship-map .map-legend {font-size:12px}
}
'''

# 드래그 중에는 기호만 따라오고 놓으면 서버에서 연결선과 이력을 한 번에 갱신한다.
DOWN = '''e => {
    if (e.button !== 0 || !e.isPrimary) return;
    const view=e.currentTarget, node=e.target.closest('[data-key]'), tree=view.querySelector('.map-tree');
    view.drag={node, key:node?.dataset.key, x:e.clientX, y:e.clientY, left:view.scrollLeft,
        top:view.scrollTop, scale:tree.getBoundingClientRect().width/tree.offsetWidth, id:e.pointerId};
    view.setPointerCapture(e.pointerId);
    e.preventDefault();
}'''
MOVE = '''e => {
    const view=e.currentTarget, d=view.drag;
    if (!d || e.pointerId !== d.id) return;
    const x=e.clientX-d.x, y=e.clientY-d.y;
    if (!d.node) view.scrollTo(d.left-x,d.top-y);
    else if (d.node.classList.contains('pin')) d.node.style.translate=(x/d.scale)+'px '+(y/d.scale)+'px';
}'''
UP = '''e => {
    const view=e.currentTarget, d=view.drag;
    if (!d || e.pointerId !== d.id) return;
    view.drag=null;
    if (!d.node) return;
    d.node.style.translate='';
    if (e.type==='pointercancel') return;
    const x=e.clientX-d.x, y=e.clientY-d.y;
    if (Math.hypot(x,y)<4) emit({key:d.key});
    else if (d.node.classList.contains('pin')) emit({key:d.key,dx:Math.round(x/d.scale),dy:Math.round(y/d.scale)});
}'''
KEY = '''e => {
    const item=e.target.closest('[data-key]');
    if (!item) return;
    const offset={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if (offset && item.classList.contains('pin')) {
        e.preventDefault();
        const step=e.shiftKey ? 40 : 10;
        emit({key:item.dataset.key,dx:offset[0]*step,dy:offset[1]*step,focus:true});
    } else if (e.key==='Enter' || e.key===' ') {
        e.preventDefault(); emit({key:item.dataset.key});
    }
}'''


def canvas(handler):
    ui.add_css(CSS)
    with ui.element('div').classes('map-window').props('tabindex=0 role=region aria-label="관계 도식"') as view:
        view.on('pointerdown', js_handler=DOWN)
        view.on('pointermove', js_handler=MOVE)
        view.on('pointerup', handler, js_handler=UP)
        view.on('pointercancel', js_handler=UP)
        view.on('keydown', handler, js_handler=KEY)
        with ui.element('div').classes('map-size'):
            tree = ui.html().classes('map-tree')
    return view, tree


def _short(text, limit=10):
    text = ' '.join(text.split())
    return escape(text[:limit-1]+'…' if len(text) > limit else text)


def _polygon(vertices):
    return ' '.join(f'{x:.2f},{y:.2f}' for x, y in vertices)


def _edge(w):
    path = 'M' + ' L'.join(f'{x} {y}' for x, y in w.path)
    dash = 'stroke-dasharray="8 5"' if w.dashed else ''
    yield (f'<g class="relation" role="button" tabindex="0" data-key="{w.link.id}" color="var(--{w.tone})">'
           f'<path d="{path}" stroke="transparent" stroke-width="18"/>'
           f'<path d="{path}" stroke="currentColor" stroke-width="{w.width}" {dash}/>')
    for polygon in w.arrows():
        yield f'<polygon points="{_polygon(polygon)}" fill="currentColor"/>'
    middle = w.caption
    width = len(w.label)*12+16
    yield (f'<g transform="translate({middle[0]} {middle[1]})">'
           f'<rect x="{-width/2}" y="-12" width="{width}" height="24" rx="7" fill="var(--paper)"/>'
           f'<text y="5">{w.label}</text></g></g>')


def _node(node, i, point, main, center=''):
    x, y = point
    key = node.id if node else CENTER
    title = f'{i}. {_short(node.name.strip() or "이름 미입력", 8)}' if node else center
    label = _short(brief(node)) if node else '중심'
    kind = ('pin ' if node else '') + ('main' if main else '')
    yield (f'<g class="{kind}" role="button" tabindex="0" data-key="{key}" transform="translate({x} {y})">'
           '<rect class="map-outline" x="-78" y="-48" width="156" height="96" rx="14"/>')
    if main:
        yield '<rect x="-73" y="-43" width="146" height="86" rx="10" fill="none" stroke="var(--accent)"/>'
    if isinstance(node, Member):
        yield '<g transform="translate(0 -24)" fill="none" stroke="var(--ink)" stroke-width="2">'
        yield {'male': '<rect x="-9" y="-9" width="18" height="18"/>', 'female': '<circle r="10"/>',
               'unknown': '<path d="M0 -11 L11 0 0 11 -11 0 Z"/>'}[node.symbol]
        if node.life == 'deceased':
            yield '<path d="M-12 -12 L12 12 M-12 12 L12 -12" stroke="var(--conflict)" stroke-width="3"/>'
        yield '</g>'
        if main:
            yield '<text x="44" y="-19">내담자</text>'
    y = 9 if isinstance(node, Member) else -3
    yield f'<text class="caption" y="{y}">{title}</text><text y="{y+22}">{label}</text></g>'


def svg(data):
    points, wires, width, height = scene(data)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">']
    if not points:
        parts.append('<text class="caption" x="255" y="115">구성원을 추가하거나 접수 면접에서 불러오세요.</text>')
    for w in wires:
        parts.extend(_edge(w))
    family = isinstance(data, Genogram)
    if not family:
        parts.extend(_node(None, 0, points[CENTER], True, CENTERS[data.center]))
    for i, node in enumerate(data.nodes, 1):
        parts.extend(_node(node, i, points[node.id], family and node.id == data.client))
    return ''.join(parts) + '</svg>'
