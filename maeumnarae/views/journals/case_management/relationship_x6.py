"""두 관계 도식의 표시와 입력을 위한 NiceGUI 컴포넌트. 저장과 이력은 Python에 둔다."""

from collections.abc import Callable

from nicegui import app, ui
from nicegui.element import Element

from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.core.relationship_maps import CENTER, CENTERS, RESOURCES, Genogram
from maeumnarae.services.case_management.ecomap import ICONS, resource_edges
from maeumnarae.services.case_management.genogram import boundaries, family_edges
from maeumnarae.services.case_management.relationship_layout import GRID, node_label, short_text
from maeumnarae.services.case_management.relationship_maps import PORTS, MapEditor, diagram_bounds, positions


X6_PATH = 'x6-3.1.8'


def register_x6():
    app.add_static_files('/' + X6_PATH, RESOURCE_ROOT / X6_PATH)
    ui.add_head_html('''<style>
        .relationship-x6 {
            --x6-paper: var(--paper, #fff); --x6-ink: var(--ink, #203640);
            --x6-wire: var(--wire, #7796a6); --x6-accent: var(--accent, var(--q-primary));
            height: 100%; min-height: 180px; position: relative; background: var(--canvas, #f3f7f8);
        }
        body.body--dark .relationship-x6 {
            --x6-paper: var(--paper, #1e293b); --x6-ink: var(--ink, #e2e8f0);
            --x6-wire: var(--wire, #a8bdd3); --x6-accent: var(--accent, #68e0c8);
            background: var(--canvas, #101b2c);
        }
        .relationship-x6 [role=alert] { position: absolute; top: 8px; left: 12px; color: var(--x6-ink);
            background: var(--x6-paper); padding: 4px 8px; border-radius: 8px; pointer-events: none; }
        .relationship-x6 .x6-port-body { cursor: crosshair; fill: var(--x6-paper); stroke: var(--x6-accent); }
        .relationship-x6 .x6-port-body:is(:hover, .x6-available-magnet) { fill: var(--x6-accent); }
        .relationship-x6 .x6-available-node rect { stroke: var(--x6-accent); stroke-width: 3; }
        .relationship-x6 .x6-widget-snapline line { stroke: var(--x6-accent); stroke-dasharray: 5 3; }
        .relationship-x6 .x6-edge { cursor: pointer; }
        .relationship-x6 { --family-emotion: #6555a0; --family-line: var(--x6-ink); }
        body.body--dark .relationship-x6 { --family-emotion: #c4b5fd; --conflict: #ff9985; }
        .relationship-x6 :is(.family-node,.eco-resource):not(:hover, :focus-visible, .x6-available-node, [aria-pressed=true])
            .x6-port-body { opacity: 0; }
        .relationship-x6 .family-node .x6-port-body { stroke-width: 2; }
        .relationship-x6 .family-node[aria-pressed=true] .family-body {
            stroke-width: 2; stroke-dasharray: 4 3;
            fill: color-mix(in srgb, var(--x6-accent) 8%, transparent);
        }
        .diagram-dialog.nicegui-card { border-radius: var(--panel-radius,20px); font-size: var(--type-body,15px); }
        .diagram-dialog .map-bar { padding: 8px 16px; gap: 8px; }
        .diagram-dialog .q-btn:not(.q-btn--round) { min-height: var(--button-height,42px); border-radius: var(--control-radius,10px); }
        .diagram-dialog .q-field__control { min-height: var(--input-height,46px); }
        .diagram-dialog .diagram-title { font-size: var(--type-title,24px); font-weight: 700; }
        .diagram-dialog .map-legend { flex: none; max-height: 16dvh; overflow-y: auto; }
        .diagram-dialog .map-bar .text-sm { line-height: 1.4; }
        .relationship-x6 .eco-node { --eco-color:var(--x6-accent); }
        .relationship-x6 .eco-learning { --eco-color:#4163a6; }
        .relationship-x6 .eco-care { --eco-color:#85509c; }
        .relationship-x6 .eco-social { --eco-color:#975422; }
        body.body--dark .relationship-x6 .eco-learning { --eco-color:#a7c7ff; }
        body.body--dark .relationship-x6 .eco-care { --eco-color:#dab9fa; }
        body.body--dark .relationship-x6 .eco-social { --eco-color:#ffc38f; }
        .relationship-x6 .eco-node:is([aria-pressed=true], :focus-visible, .x6-available-node) .eco-body {
            stroke:var(--x6-accent); stroke-width:4;
            fill:color-mix(in srgb,var(--x6-accent) 12%,var(--x6-paper));
        }
        .relationship-x6 .eco-node text, .relationship-x6 .family-node text { font-family: inherit; }
        .relationship-x6 .diagram-preview .diagram-ink { display:none; }
        .relationship-x6 .diagram-preview .diagram-hit { stroke:var(--x6-accent); stroke-width:2; opacity:1; }
        .relationship-x6 .family-border { stroke:var(--x6-accent); fill:none; stroke-dasharray:5 5; stroke-width:1.6; }
        .relationship-x6 .family-group { stroke:var(--x6-paper); paint-order:stroke; stroke-width:5;
            font-weight:600; font-size:13px; fill:var(--x6-accent); }
        .relationship-x6 .x6-node:focus-visible rect, .relationship-x6 .x6-edge:focus-visible path:last-child {
            stroke: var(--x6-accent); stroke-width: 4; }
    </style>''', shared=True)


def graph_data(data):
    """화면 표시용 값만 보낸다. 메모·관계 특성·복사 출처는 포함하지 않는다."""
    points = positions(data)
    if isinstance(data, Genogram):
        if not data.nodes:
            return dict(nodes=[], edges=[])
        nodes = []
        for i, n in enumerate(data.nodes, 1):
            x, y = points[n.id]
            nodes.append(dict(id=n.id, x=x, y=y, fixed=False, symbol=n.symbol, client=n.id == data.client,
                              deceased=n.life == 'deceased', label=node_label(n, i, n.name), age=n.age,
                              relation=short_text(n.relationship, 78), living=short_text(n.cohabitation, 52)))
        edges = family_edges(data, points)
        return dict(nodes=nodes, edges=edges, households=boundaries(data, points), bounds=diagram_bounds(points, edges))
    nodes = [dict(id=CENTER, label=CENTERS[data.center], fixed=True, x=0, y=0, category='center')]
    for i, n in enumerate(data.nodes, 1):
        x, y = points[n.id]
        nodes.append(dict(id=n.id, x=x, y=y, fixed=False, label=node_label(n, i, n.name), category=n.category,
                          caption=RESOURCES[n.category], icon=ICONS[n.category]))
    edges = resource_edges(data, points)
    return dict(nodes=nodes, edges=edges, bounds=diagram_bounds(points, edges))


class RelationshipX6(Element, component='relationship_x6.js'):
    """기본은 읽기 전용이다. 외부 변경은 refresh(), 다른 편집본은 load()로 반영한다.

    on_select는 항목 ID를, on_move는 편집기에 반영한 뒤 ID와 드래그 이동량을 받는다.
    격자 보정 후의 최종 위치는 editor.data에서 읽는다.
    """

    def __init__(self, editor: MapEditor, *, editable=False, ready: Callable[[], bool] = lambda: True,
                 on_select: Callable[[str], None] | None = None,
                 on_move: Callable[[str, int, int], None] | None = None, on_action=None, on_selection=None):
        super().__init__()
        self.classes('w-full min-w-0')
        self._props['bundle'] = f'/{X6_PATH}/x6.min.js'
        self._props['grid'] = GRID
        self._editable = editable
        self._ready = ready
        self._select = on_select
        self._selection = on_selection
        self._move = on_move
        self._action = on_action
        self._frame = 0
        self.on('selectCell', self._on_select)
        if on_selection:
            self.on('selection', self._on_selection)
        self.on('moveNode', self._on_move)
        self.on('action', self._on_action)
        self.on('resync', self._resync)
        self.load(editor)

    def load(self, editor: MapEditor):
        self.editor = editor
        self._instance = self._frame + 1
        self.refresh()

    def refresh(self, *, error='', fit=False):
        # 한 화면에서 이동 요청은 한 번만 받는다. 거절한 경우에도 새 판으로 복구한다.
        self._frame += 1
        self._shown = self.editor.data
        self._props['diagram'] = dict(instance=self._instance, frame=self._frame, editable=self._editable,
                                      error=error, fit=fit, **graph_data(self._shown))

    def fit(self):
        self.run_method('fit')

    def sync(self, *, fit=False):
        if self._shown is not self.editor.data:
            self.refresh(fit=fit)
        elif fit:
            self.fit()

    def zoom(self, delta: float):
        self.run_method('zoom', delta)

    async def settled(self):
        """저장·닫기 전에 마지막으로 확인한 화면 판과 Python 상태의 일치를 확인한다."""
        try:
            frame = await self.run_method('settled', timeout=3)
        except TimeoutError:
            return False
        return type(frame) is int and frame == self._frame and self._shown is self.editor.data

    def _current(self, args):
        return (not self.is_deleted and isinstance(args, dict) and type(args.get('frame')) is int
                and args['frame'] == self._frame and self._shown is self.editor.data and self._ready())

    def _resync(self, event):
        if not self.is_deleted and self._ready():
            self.refresh()

    def _on_select(self, event):
        args = event.args
        if not self._select or not self._current(args) or args.keys() != {'frame', 'key'}:
            return
        key = args['key']
        if isinstance(key, str) and (any(item.id == key for item in (*self._shown.nodes, *self._shown.links))
                                    or (key == CENTER and self._shown.kind == 'ecomap')):
            self._select(key)

    def _on_selection(self, event):
        args = event.args
        if not self._current(args):
            return
        keys = args.get('keys')
        valid = {n.id for n in (*self._shown.nodes, *self._shown.links)}
        if self._shown.kind == 'ecomap':
            valid.add(CENTER)
        if isinstance(keys, list) and len(keys) <= len(valid) and all(isinstance(k, str) and k in valid for k in keys):
            self._selection(tuple(dict.fromkeys(keys)))

    def _on_move(self, event):
        args = event.args
        fields = {'frame', 'key', 'dx', 'dy'}
        if not self._editable or not self._current(args) or args.keys() not in (fields, fields | {'others'}):
            return
        key, dx, dy = args['key'], args['dx'], args['dy']
        others = args.get('others', [])
        if (not isinstance(key, str) or not isinstance(others, list) or len(others) >= 100
                or not all(isinstance(k, str) for k in others) or len(set([key, *others])) != len(others) + 1
                or not all(type(v) is int and abs(v) <= 60000 for v in (dx, dy))):
            self.refresh(error='이동할 항목과 위치를 확인하세요.')
            return
        try:
            self.editor.move_many([key, *others], dx, dy)
        except ValueError:
            self.refresh(error='다른 항목과 겹치거나 도식 범위를 벗어났습니다.')
            return
        changed = self._shown is not self.editor.data
        self.refresh()
        if changed and self._move:
            self._move(key, dx, dy)

    async def _on_action(self, event):
        args = event.args
        if not self._editable or not self._action or not self._current(args):
            return
        action = args.get('action')
        fields = {k: v for k, v in args.items() if k not in ('action', 'frame')}
        nodes = {n.id for n in self._shown.nodes}
        if self._shown.kind == 'ecomap':
            nodes.add(CENTER)
        items = nodes | {e.id for e in self._shown.links}
        if action in ('undo', 'redo', 'create', 'import', 'link'):
            valid = not fields
        elif action == 'add':
            valid = fields.keys() == {'x', 'y'} and all(type(n) is int for n in fields.values())
        elif action == 'connect':
            valid = (fields.keys() == {'start', 'end', 'start_side', 'end_side'}
                     and all(isinstance(v, str) for v in fields.values())
                     and fields['start'] in nodes and fields['end'] in nodes and fields['start'] != fields['end']
                     and fields['start_side'] in PORTS and fields['end_side'] in PORTS)
        elif action == 'edit':
            valid = fields.keys() == {'key'} and isinstance(fields['key'], str) and fields['key'] in items
        elif action == 'delete':
            keys = fields.get('keys')
            valid = (fields.keys() == {'keys'} and isinstance(keys, list) and 0 < len(keys) <= len(items)
                     and all(isinstance(k, str) and k != CENTER and k in items for k in keys))
        else:
            return
        if valid:
            await self._action(action, fields)
