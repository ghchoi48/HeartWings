"""합성 자료만 사용한다. 실제 웹뷰 검사는 python -m tests.test_relationship_x6 --webview 로 실행한다."""

import asyncio
import hashlib
from math import dist
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from nicegui import Client, app, ui

from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.core.models import Student
from maeumnarae.core.program_info import third_party_notice_list, third_party_notice_text
from maeumnarae.core.relationship_maps import (
    CENTER, QUALITY, RESOURCES, Ecomap, FamilyLink, Genogram, Member, Resource, ResourceLink,
)
from maeumnarae.services.case_management.ecomap import resource_position
from maeumnarae.services.case_management.genogram import emotional_strokes, relative_position
from maeumnarae.services.case_management.relationship_maps import MapEditor, display_copy, positions
from maeumnarae.views.journals.case_management.relationship_x6 import RelationshipX6, graph_data, register_x6
from maeumnarae.views.journals.case_management.relationship_dialog import RelationshipDialog


def family():
    return Genogram(nodes=(Member(id='a', name='<svg/>', position=(-180, 0), memo='private', source=(1, 2)),
                           Member(id='b', name='구성원', position=(180, 0))),
                    links=(FamilyLink(id='line', start='a', end='b', start_side='right', end_side='left'),))


def eco():
    return Ecomap(nodes=(Resource(id='r', name='학교', category='school'),),
                  links=(ResourceLink(id='link', start=CENTER, end='r'),))


def resources():
    rows = [('school', '학교', 'support', 'strong', 'forward'),
            ('teacher', '담임', 'both', 'medium', 'both'),
            ('friend', '친구', 'conflict', 'weak', 'reverse'),
            ('online', '온라인 모임', 'unknown', 'unknown', 'unknown'),
            ('welfare', '복지관', 'normal', 'medium', 'reverse'),
            ('leisure', '동아리', 'both', 'strong', 'forward')]
    nodes = [Resource(id=k, name=name, category=k, characteristics='비공개특성', memo='비공개메모')
             for k, name, *_ in rows]
    links = [ResourceLink(id='to_'+k, start=CENTER, end=k, kind=kind, strength=strength, direction=flow)
             for k, _, kind, strength, flow in rows]
    links.append(ResourceLink(id='between', start='school', end='teacher', kind='normal',
                              strength='weak', direction='both'))
    return Ecomap(nodes=nodes, links=links)


class EcomapTests(unittest.TestCase):
    def test_empty_center_quick_add_and_legacy(self):
        editor = MapEditor(Ecomap())
        center, = graph_data(editor.data)['nodes']
        self.assertEqual((center['id'], center['label'], center['fixed']), (CENTER, '내담자', True))
        self.assertFalse(editor.data.nodes or editor.data.links or editor.past)
        for category in RESOURCES:
            before = positions(editor.data)
            editor.put(Resource(id=category, category=category, position=resource_position(editor.data)))
            self.assertTrue(before.items() <= positions(editor.data).items())
        self.assertFalse(editor.data.links)
        icons = {str(n['icon']) for n in graph_data(editor.data)['nodes'] if not n['fixed']}
        self.assertEqual(len(icons), 11)
        original = eco().model_dump()
        self.assertNotIn('characteristics', original['nodes'][0])
        restored = Ecomap.model_validate(original)
        graph_data(restored)
        self.assertEqual(restored.model_dump(), original)

    def test_strokes_arrows_and_external_relation(self):
        data = resources()
        view = graph_data(data)
        self.assertNotIn('비공개', str(view))
        self.assertEqual(len(view['nodes']), len(data.nodes)+1)
        self.assertEqual(len(view['edges']), len(data.links))
        for link, edge in zip(data.links, view['edges']):
            with self.subTest(edge=link.id):
                arrows = [s for s in edge['strokes'] if s.get('filled')]
                lines = [s for s in edge['strokes'] if not s.get('filled')]
                self.assertEqual(len(arrows), dict(forward=1, reverse=1, both=2, unknown=0)[link.direction])
                for mark, idx in zip(arrows, [0] if link.direction == 'reverse' else [-1, 0]):
                    tip = edge['path'][idx]
                    self.assertAlmostEqual(dist(mark['points'][0], (tip['x'], tip['y'])), 8, delta=.02)
                    self.assertGreater(dist(mark['points'][1], (tip['x'], tip['y'])), 20)
                self.assertEqual(len(lines), dict(normal=1, unknown=1, support=2, conflict=1, both=3)[link.kind])
                self.assertEqual(bool(lines[0]['dash']), link.kind == 'unknown')
                if link.kind in ('conflict', 'both'):
                    self.assertGreater(len(lines[-1]['points']), len(edge['path']))
                self.assertEqual(bool(edge['tags']), link.strength == 'unknown')
                self.assertEqual(lines[0]['width'], dict(weak=1.4, medium=3, strong=5, unknown=2)[link.strength])
        self.assertEqual((edge['start'], edge['end']), ('school', 'teacher'))
        masked = display_copy(data, mask_personal=True)
        self.assertNotIn('비공개', str(masked))
        self.assertTrue(all(n.name == '자원' for n in masked.nodes))
        self.assertEqual(Ecomap.model_validate_json(data.model_dump_json()), data)

    def test_flow_reversal_and_center_change_are_independent(self):
        data = resources()
        first = data.links[0].model_copy(update=dict(start_side='top', end_side='bottom'))
        data = data.updated(links=(first, *data.links[1:]))
        editor = MapEditor(data)
        editor.reverse_flow('to_teacher')
        editor.reverse_flow('to_online')
        self.assertFalse(editor.past)
        editor.reverse_flow(first.id)
        self.assertEqual(editor.data.links[0], first.model_copy(update=dict(direction='reverse')))
        self.assertEqual(graph_data(editor.data)['edges'][0]['path'][0], dict(x=0, y=-48))
        editor.undo()
        self.assertEqual(editor.data, data)
        editor.redo()
        reversed_map = editor.data
        editor.change(center='family')
        self.assertEqual(graph_data(editor.data)['nodes'][0]['label'], '가족')
        self.assertEqual(editor.data.links, reversed_map.links)
        self.assertEqual(positions(editor.data), positions(data))
        editor.undo()
        self.assertEqual(editor.data, reversed_map)


def three_generations():
    members = [
        ('g', '조부', 'male', -320, -220), ('h', '조모', 'female', 0, -220),
        ('a', '부', 'male', -160, 0), ('b', '모', 'female', 160, 0),
        ('c', '본인', 'unknown', -140, 220), ('d', '동생', 'female', 140, 220),
    ]
    nodes = [Member(id=k, position=(x, y), symbol=s, name=name, age=15 if k == 'c' else None,
                    life='deceased' if k == 'g' else 'alive', cohabitation='동거' if k in 'bcd' else '비동거')
             for k, name, s, x, y in members]
    links = [FamilyLink(id=i+j, start=i, end=j, kind='married' if i+j in ('gh', 'ab') else 'parent',
                        quality={'gh': 'close', 'ab': 'conflict', 'ac': 'fused_conflict', 'bd': 'support'}.get(i+j, 'none'))
             for i, j in ['gh', 'ga', 'ha', 'ab', 'ac', 'bc', 'ad', 'bd']]
    return Genogram(nodes=nodes, links=links, client='c', households=[['b', 'c', 'd']])


class GenogramTests(unittest.TestCase):
    def test_three_generations_and_deceased_client_symbols(self):
        data = three_generations()
        view = graph_data(data)
        self.assertTrue(view['nodes'][0]['deceased'])
        self.assertTrue(view['nodes'][4]['client'])
        self.assertEqual(view['nodes'][4]['age'], 15)
        self.assertEqual({n['id'] for n in view['nodes']}, {n.id for n in data.nodes})
        edges = {e['id']: e for e in view['edges']}
        self.assertEqual(edges['ga']['path'][0], dict(x=-160, y=-236))
        self.assertEqual(edges['ac']['path'][0], dict(x=0, y=-16))
        self.assertEqual(edges['ac']['path'][:2], edges['bd']['path'][:2])
        self.assertEqual([s['tone'] for s in edges['ac']['strokes'][:6]],
                         ['plain', 'plain', 'emotion', 'emotion', 'emotion', 'conflict'])
        self.assertEqual(Genogram.model_validate_json(data.model_dump_json()), data)

    def test_single_parent_grandparent_and_missing_parent(self):
        cases = {
            '한부모': ('ac', [('a', 'c', 'parent')]),
            '조손': ('gc', [('g', 'c', 'other')]),
            '부모 미입력': ('cd', [('c', 'd', 'sibling')]),
            '혼인 미상': ('abc', [('a', 'c', 'parent'), ('b', 'c', 'parent')]),
        }
        for case, (keys, relations) in cases.items():
            with self.subTest(case=case):
                data = Genogram(nodes=[n for n in three_generations().nodes if n.id in keys],
                                links=[FamilyLink(start=a, end=b, kind=k) for a, b, k in relations])
                view = graph_data(data)
                self.assertEqual(len(view['edges']), len(relations))
                self.assertEqual(len(view['nodes']), len(keys))
                self.assertEqual(len({e['path'][0]['x'] for e in view['edges']}), len(relations))
                self.assertEqual(view['households'], [])
                self.assertNotIn('households', data.model_dump())

    def test_divorce_remarriage_half_siblings_and_adoption(self):
        children = [Member(id=k, symbol=s, position=(x, 240))
                    for k, s, x in [('son', 'male', -160), ('daughter', 'female', 160)]]
        data = Genogram(nodes=[Member(id=k, position=(x, 0)) for k, x in zip('abc', (-320, 0, 320))] + children,
                        links=[FamilyLink(start=a, end=b, kind=k, quality='none') for a,b,k in [
                            ('a','b','divorced'), ('b','c','remarried'), ('a','son','parent'), ('b','son','parent'),
                            ('b','daughter','parent'), ('c','daughter','parent')]])
        edges = graph_data(data)['edges']
        self.assertEqual(len(edges[0]['strokes']), 3)
        self.assertEqual(edges[1]['tags'][0]['text'], '재혼')
        self.assertEqual([e['path'][0]['x'] for e in edges[2:]], [-160, -160, 160, 160])
        self.assertFalse(any(e.kind == 'sibling' for e in data.links))
        adopted = data.updated(links=[e.model_copy(update={'kind': 'adopted'}) if e.end == 'daughter' else e
                                      for e in data.links])
        drawn = graph_data(adopted)['edges']
        self.assertTrue(drawn[-1]['strokes'][0]['dash'])
        self.assertEqual(drawn[-1]['path'], drawn[-2]['path'])
        with self.assertRaises(ValueError):
            data.updated(links=[FamilyLink(start='a', end='b', kind='parent'),
                                FamilyLink(start='b', end='c', kind='adopted'),
                                FamilyLink(start='c', end='a', kind='parent')])

    def test_independent_emotion_and_legacy_pair(self):
        old = family()
        edge = old.links[0].model_copy(update={'kind': 'parent', 'quality': 'conflict'})
        data = old.updated(links=(edge,))
        self.assertNotIn('age', data.model_dump()['nodes'][0])
        edit = MapEditor(Genogram.model_validate_json(data.model_dump_json()))
        for quality in QUALITY:
            edit.emotional('b', 'a', quality)
            self.assertEqual(edit.data.links[0], edge.model_copy(update={'quality': quality}))
            self.assertEqual(bool(emotional_strokes(quality, (0, 0), (160, 20))), quality != 'none')
        edit.remove('line')
        edit.emotional('a', 'b', 'support')
        self.assertEqual(edit.data.links[0].kind, 'none')
        edit.emotional('a', 'b', 'none')
        self.assertFalse(edit.data.links)

    def test_households_are_explicit_and_follow_moves(self):
        edit = MapEditor(three_generations().updated(households=[]))
        self.assertFalse(graph_data(edit.data)['households'])
        edit.household(['c', 'd'])
        box, = graph_data(edit.data)['households']
        edit.move('d', 120, 0)
        self.assertEqual(graph_data(edit.data)['households'][0]['width'], box['width']+120)
        edit.household(['a', 'b'], index=0)
        with self.assertRaises(ValueError):
            edit.household(['b', 'a'])
        with self.assertRaises(ValueError):
            edit.household(['a', 'absent'])
        edit.remove('a')
        self.assertFalse(edit.data.households)
        edit.undo()
        edit.household(None, index=0)
        self.assertFalse(edit.data.households)
        masked = display_copy(three_generations(), mask_personal=True)
        self.assertFalse(masked.households)
        self.assertTrue(all(n.age is None and not n.cohabitation for n in masked.nodes))

    def test_quick_add_is_one_change(self):
        for role in ('parent', 'child', 'married', 'sibling'):
            edit = MapEditor(Genogram(nodes=[Member(id='a')]))
            point = relative_position(edit.data, 'a', role)
            edit.put(Member(id='b', age=0, position=point), relative=('a', role))
            link, = edit.data.links
            self.assertEqual(link.start, 'b' if role == 'parent' else 'a')
            self.assertEqual(link.kind, 'parent' if role == 'child' else role)
            edit.undo()
            self.assertEqual(edit.data, edit.saved)
        for age in (-1, 151, True, 3.5):
            with self.assertRaises(ValueError):
                Member(age=age)


def capacity_map(model):
    family = model is Genogram
    nodes, links = [], []
    for i in range(100):
        item = dict(id=f'n{i}', name=f'합성{i}', position=((i % 10-5)*240+120, (i//10-5)*180+90))
        nodes.append(Member(**item) if family else Resource(**item, category='school'))
        for step in (1, 2, 10, 11):
            edge = dict(id=f'e{i}_{step}', start=item['id'], end=f'n{(i+step)%100}')
            links.append(FamilyLink(**edge, kind='none', quality='close') if family else
                         ResourceLink(**edge, kind='support', strength='medium', direction='both'))
    return model(nodes=nodes, links=links)


class X6Tests(unittest.TestCase):
    def test_capacity_and_bounded_history(self):
        for model in (Genogram, Ecomap):
            with self.subTest(model=model):
                editor = MapEditor(capacity_map(model))
                for i in range(51):
                    editor.put(editor.data.nodes[0].model_copy(update=dict(name=f'수정{i}')))
                self.assertEqual(len(editor.past), 50)
                last = editor.data
                for _ in range(3):
                    for _ in range(50):
                        editor.undo()
                    self.assertEqual(editor.data.nodes[0].name, '수정0')
                    for _ in range(50):
                        editor.redo()
                    self.assertIs(editor.data, last)
                self.assertEqual(model.model_validate_json(last.model_dump_json()), last)
                view = graph_data(editor.data)
                self.assertEqual(len(view['nodes']), 100 + (model is Ecomap))
                self.assertEqual(len(view['edges']), 400)
                self.assertTrue(all(e['strokes'] for e in view['edges']))


    def test_bundle_and_notices(self):
        path = RESOURCE_ROOT / 'x6-3.1.8/x6.min.js'
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
                         '0cda942c20b32e3e2b3b8ff11560aefda39008a8c00d43c75295e4a5543593b0')
        entries = third_party_notice_list()['libraries']
        entry = next(item for item in entries if item['name'] == 'AntV X6')
        self.assertEqual(entry['version'], '3.1.8')
        notices = third_party_notice_text(entry)
        for term in ('Alipay.inc', 'dom-align', 'lodash-es', 'Craig Campbell', 'tslib'):
            self.assertIn(term, notices)

    def test_display_only(self):
        for data in (family(), eco()):
            payload = graph_data(data)
            self.assertEqual({n['id']: (n['x'], n['y']) for n in payload['nodes']}, positions(data))
            self.assertNotIn('private', str(payload))
            self.assertNotIn('source', str(payload))
        edge = graph_data(family())['edges'][0]
        self.assertEqual(edge['path'][0], dict(x=-102, y=0))
        self.assertEqual(edge['path'][-1], dict(x=102, y=0))
        ink = edge['strokes'][0]['points']
        self.assertEqual(ink[:2], [(-154, -16), (-102, 0)])
        self.assertEqual(ink[-2:], [(102, 0), (154, -16)])
        self.assertEqual(graph_data(Genogram()), dict(nodes=[], edges=[]))

    def test_events_and_stale_frames(self):
        client = Client(ui.page('/x6-test'))
        self.addCleanup(client.delete)
        selected, moves = [], []
        with client.content:
            editor = MapEditor(family())
            view = RelationshipX6(editor, editable=True, on_select=selected.append,
                                  on_move=lambda *args: moves.append(args))
            readonly = RelationshipX6(editor)

        def event(key, **args):
            return SimpleNamespace(args=dict(frame=view.props['diagram']['frame'], key=key, **args))

        for key in ('a', 'line', 'absent'):
            view._on_select(event(key))
        self.assertEqual(selected, ['a', 'line'])
        drag = event('a', dx=41, dy=0)
        readonly._on_move(drag)
        self.assertFalse(editor.past)
        view._on_move(drag)
        view._on_move(drag)
        self.assertEqual(positions(editor.data)['a'], (-140, 0))
        self.assertEqual(moves, [('a', 41, 0)])
        for dx in (320, False, 60001, '20'):
            view._on_move(event('a', dx=dx, dy=0))
        self.assertEqual(len(editor.past), 1)
        view.load(MapEditor(eco()))
        view._on_move(event(CENTER, dx=100, dy=0))
        view._on_select(event(CENTER))
        self.assertEqual(selected[-1], CENTER)
        self.assertEqual(view.editor.data, eco())

    def test_ignored_while_inactive_or_after_external_change(self):
        client = Client(ui.page('/x6-stale-test'))
        self.addCleanup(client.delete)
        editor = MapEditor(family())
        active = False
        with client.content:
            view = RelationshipX6(editor, editable=True, ready=lambda: active)
        request = SimpleNamespace(args=dict(frame=view.props['diagram']['frame'], key='a', dx=40, dy=0))
        view._on_move(request)
        self.assertFalse(editor.past)
        active = True
        editor.move('b', 20, 0)
        view._on_move(request)
        self.assertEqual(len(editor.past), 1)
        view.refresh()
        view._on_move(request)
        self.assertEqual(len(editor.past), 1)

    def test_rigid_move_is_atomic_and_respects_legacy_coordinates(self):
        a, b = family().nodes
        b = b.model_copy(update=dict(position=(183, -7)))
        editor = MapEditor(family().updated(nodes=(a, b, Member(id='c', position=(520, 0)))))
        original = editor.data
        for dx in (320, 30000):
            with self.assertRaises(ValueError):
                editor.move_many(['a', 'b'], dx, 0)
            self.assertIs(editor.data, original)
            self.assertFalse(editor.past)
        editor.move_many(['a', 'b'], -11, 11)
        self.assertEqual(positions(editor.data), {'a': (-200, 20), 'b': (163, 13), 'c': (520, 0)})
        self.assertEqual(len(editor.past), 1)
        editor.undo()
        self.assertEqual(editor.data, original)
        editor.remove_many(['a', 'b', 'line'])
        self.assertFalse(editor.data.links)
        self.assertFalse(editor.future)
        editor.undo()
        self.assertEqual(editor.data, original)


def check_webview():
    """임시 서버와 숨김 웹뷰에서 실제 X6 마우스 입력과 Vue 마운트 수명을 검사한다."""
    register_x6()
    app.native.window_args['hidden'] = True
    ui.dialog.default_props('transition-show=fade transition-hide=fade transition-duration=0')
    passed = False

    @ui.page('/')
    def page():
        selected, moves = [], []
        actions = []

        async def action(name, fields):
            actions.append((name, fields))
            if name in ('undo', 'redo'):
                getattr(editor, name)()
                view.sync()

        editor = MapEditor(family())
        with ui.dialog().props('transition-show=fade transition-hide=fade transition-duration=0') as dialog, \
                ui.card().style('width:600px;height:380px'):
            view = RelationshipX6(editor, editable=True, on_select=selected.append, on_action=action,
                                  on_move=lambda *args: moves.append(args))

        async def evaluate(script):
            return await ui.run_javascript(f'const v = getElement({view.id}); ' + script, timeout=5)

        async def until(expression):
            for _ in range(60):
                if await evaluate('return !!(' + expression + ')'):
                    return
                await asyncio.sleep(.05)
            sizes = await evaluate('''return [v?.failure, v?.closed, window.errors,
                ...Array.from(document.querySelectorAll(".map-workspace,.map-stage,.relationship-x6")).map(
                e => [e.clientWidth,e.clientHeight,getComputedStyle(e).display])]''')
            raise AssertionError((expression, sizes))

        async def check():
            nonlocal passed
            try:
                await evaluate("""
                    window.errors = [];
                    window.addEventListener("error", () => errors.push("error"));
                    window.addEventListener("unhandledrejection", () => errors.push("unhandledrejection"));
                    window.canLeave = () => window.dispatchEvent(new Event("beforeunload", {cancelable: true}));
                    performance.setResourceTimingBufferSize(2000);
                """)
                for turn in range(8):
                    dialog.open()
                    await until('v?.graph && v.$el.querySelectorAll(".x6-node").length === 2')
                    assert await evaluate('return v.$el.querySelectorAll(".x6-edge").length === 1')
                    assert await evaluate('return v.$el.querySelectorAll(".x6-port-body").length === 8')
                    assert not await evaluate('return !!v.$el.querySelector(".x6-node svg")')
                    assert await evaluate('return v.$el.querySelector(".x6-node text").textContent.includes("<svg/>")')
                    await evaluate('''
                        window.lastView = v;
                        const dispose = v.graph.dispose.bind(v.graph);
                        v.graph.dispose = () => { window.disposals = (window.disposals || 0) + 1; dispose(); };
                        window.mouse = (selector, dx, shiftKey=false, cancel=false) => {
                          const el = v.$el.querySelector(selector);
                          const r = el.getBoundingClientRect();
                          const send = (type, offset) => el.dispatchEvent(new MouseEvent(type, {
                            view: window, shiftKey, bubbles: true, cancelable: true, buttons: type === "mouseup" ? 0 : 1,
                            clientX: r.x + r.width/2 + offset, clientY: r.y + r.height/2,
                          }));
                          send("mousedown", 0);
                          if (dx) { send("mousemove", 5); send("mousemove", dx); }
                          if (cancel) {
                            if (!v.drag) throw new Error("drag did not start");
                            key("Escape");
                          }
                          send("mouseup", dx);
                          if (!dx) send("click", 0);
                        };
                        mouse(".x6-node rect", 0);
                        mouse(".x6-edge path", 0);
                        mouse(".x6-node rect", -40);
                    ''')
                    await until('v.frame > ' + str(turn + 1))
                    assert selected == ['a', 'line'] * (turn + 1), selected
                    assert len(moves) == len(editor.past) == turn + 1
                    assert await evaluate('return v.graph.getCellById("a").position().x') == positions(editor.data)['a'][0] - 78
                    if turn == 7:
                        scale = await evaluate('return v.graph.zoom()')
                        view.zoom(.2)
                        await until(f'v.graph.zoom() > {scale}')
                        x = await evaluate('return v.graph.translate().tx')
                        await evaluate('mouse(".x6-graph-svg", 30)')
                        await until(f'v.graph.translate().tx > {x}')
                        viewport = await evaluate('return [v.graph.zoom(),v.graph.translate()]')
                        view.refresh()
                        await until(f"v.frame === {view.props['diagram']['frame']}")
                        assert await evaluate('return [v.graph.zoom(),v.graph.translate()]') == viewport
                        view.zoom(-.4)
                        await until(f'v.graph.zoom() < {scale}')
                        view.fit()
                        await until(f'v.graph.zoom() > {scale - .15}')
                        fill = 'getComputedStyle(v.$el.querySelector(".family-symbol")).fill'
                        light = await evaluate('return ' + fill)
                        assert await evaluate('document.body.classList.add("body--dark"); return ' + fill) != light
                        await evaluate('v.$el.style.setProperty("width", "420px", "important")')
                        await until('v.$el.clientWidth === 420')
                        # 숨긴 WebView2는 프레임과 ResizeObserver 전달을 중지한다.
                        await evaluate('if (document.hidden) v.resize()')
                        await until('v.width === 420')
                        assert await evaluate('return v.graph.options.width') == 420
                        await check_editing()
                        view.load(MapEditor(three_generations()))
                        await until('v.$el.querySelectorAll(".family-symbol").length === 6')
                        assert await evaluate('return v.graph.getNodes().length') == 6
                        assert await evaluate('return v.$el.querySelectorAll(".family-client").length') == 1
                        assert await evaluate('return v.$el.querySelectorAll(".family-death").length') == 1
                        assert await evaluate('return v.$el.querySelectorAll(".family-border").length') == 2
                        assert await evaluate('return v.$el.querySelector(".family-nameText").getBBox().y') < 80
                        assert await evaluate('return v.$el.querySelector(\'[data-cell-id="c"] .family-symbol\').tagName') == 'path'
                        assert await evaluate('return v.$el.querySelector(\'[data-cell-id="b"] .family-symbol\').tagName') == 'circle'
                        assert await evaluate('return v.$el.querySelector(\'[data-cell-id="a"] .family-symbol\').tagName') == 'rect'
                        assert await evaluate('return v.$el.querySelector(\'[data-cell-id="ab"] .diagram-ink\').getTotalLength()') > 200
                        view.load(MapEditor(eco()))
                        await until('v.graph.getCellById("center")')
                        await evaluate('mouse(".eco-body", 40)')
                        assert await evaluate('return v.graph.getCellById("center").position().x') == -78
                        view.load(MapEditor(Genogram()))
                        await until('v.graph.getCells().length === 0')
                        view.editor.put(Member(id='constructor', name='한글'))
                        view.refresh()
                        await until('v.graph.getNodes().length === 1')
                        assert await evaluate('return v.graph.getNodes()[0].getData().key') == 'constructor'
                        for model in (Genogram, Ecomap):
                            view.load(MapEditor(capacity_map(model)))
                            await until('v.graph.getEdges().length === 400 && v.frame === ' +
                                        str(view.props['diagram']['frame']))
                            await until('v.$el.querySelectorAll(".x6-edge").length === 400')
                            assert await evaluate('return v.graph.getNodes().length') == 100 + (model is Ecomap)
                        view.load(MapEditor(family()))
                        await until('v.graph.getCells().length === 3')
                    dialog.close()
                    await until('lastView.closed && !lastView.graph && !lastView.observer')
                    assert await evaluate('return window.disposals') == turn + 1
                await check_dialog()
                await check_ecomap_dialog()
                assert await evaluate('return errors') == []
                assert await evaluate('return performance.getEntriesByType("resource").every('
                                      'e => !/^https?:/.test(e.name) || new URL(e.name).origin === location.origin)')
                assert await evaluate('return !document.querySelector(".x6-graph")')
                assert await evaluate('return canLeave()')
                passed = True
            finally:
                # 검사 실패 시에도 숨김 창과 서버가 같은 소켓을 동시에 닫지 않도록 한다.
                disconnected = asyncio.Event()
                ui.context.client.on_disconnect(disconnected.set)
                ui.run_javascript('window.socket.disconnect()')
                try:
                    await asyncio.wait_for(disconnected.wait(), timeout=3)
                finally:
                    app.shutdown()

        async def check_editing():
            before = positions(editor.data)
            history_size = len(editor.past)
            await evaluate('''
                window.key = (key, options={}, el=v.$el) =>
                  el.dispatchEvent(new KeyboardEvent("keydown", {key, bubbles:true, cancelable:true, ...options}));
                mouse('[data-cell-id="a"] rect', 0);
                mouse('[data-cell-id="b"] rect', 0, true);
                mouse('[data-cell-id="a"] rect', -40);
            ''')
            assert await view.settled()
            after = positions(editor.data)
            assert after['a'] != before['a'] and len(editor.past) == history_size + 1
            assert after['a'][0] - before['a'][0] == after['b'][0] - before['b'][0], (before, after)
            frame = view.props['diagram']['frame']
            await evaluate('key("z", {ctrlKey:true})')
            await until(f'v.frame > {frame}')
            assert positions(editor.data) == before
            frame = view.props['diagram']['frame']
            await evaluate('key("z", {metaKey:true, shiftKey:true})')
            await until(f'v.frame > {frame}')
            assert positions(editor.data) == after
            frame = view.props['diagram']['frame']
            await evaluate('key("z", {metaKey:true})')
            await until(f'v.frame > {frame}')
            await evaluate('key("y", {ctrlKey:true})')
            await until(f'v.frame > {frame + 1}')
            assert positions(editor.data) == after
            await evaluate('''
                v.command("center");
                const input = document.createElement("textarea");
                v.$el.append(input);
                key("Backspace", {}, input);
                key("z", {ctrlKey:true}, input);
                input.remove();
                key("Delete");
                key("Escape");
            ''')
            await until('v.selected.size === 0')
            assert actions == [('undo', {}), ('redo', {})] * 2 + [('delete', {'keys': ['a', 'b']})], actions
            await evaluate('''
                window.linkDrag = (cancel, graph=v, from="a", to="b") => {
                    const a = graph.$el.querySelector('[data-cell-id="'+from+'"] circle[port="right"]');
                    const b = graph.$el.querySelector('[data-cell-id="'+to+'"] circle[port="left"]');
                    const send = (el, type) => {
                        const r = el.getBoundingClientRect();
                        el.dispatchEvent(new MouseEvent(type, {bubbles:true, view:window,
                            clientX:r.x+r.width/2, clientY:r.y+r.height/2, buttons:type==="mouseup" ? 0 : 1}));
                    };
                    send(a,"mousedown");
                    send(b,"mousemove");
                    window.targetReady = b.matches(".x6-available-magnet") || !!b.closest(".x6-available-node");
                    if (cancel) key("Escape");
                    send(b,"mouseup");
                };
                linkDrag(true);
                linkDrag(false);
            ''')
            await until('!v.connection && v.graph.getEdges().length === 1')
            assert await evaluate('return targetReady')
            assert await evaluate('return errors') == []
            assert actions[5:] == [('connect', dict(start='a', end='b', start_side='right', end_side='left'))], actions
            frame = view.props['diagram']['frame']
            separation = after['b'][0] - after['a'][0]
            await evaluate(f'''mouse('[data-cell-id="a"] rect', {separation} * v.graph.zoom())''')
            await until(f'v.frame > {frame} && !!v.diagram.error')
            assert positions(editor.data) == after and len(editor.past) == history_size + 1
            assert await evaluate('return v.graph.getCellById("a").position().x') == after['a'][0] - 78

            await evaluate('''mouse('[data-cell-id="a"] rect', 60, false, true)''')
            assert await view.settled()
            assert await evaluate('return !v.drag && !v.selected.size')
            assert await evaluate('return v.graph.getCellById("a").position().x') == after['a'][0] - 78
            assert positions(editor.data) == after and len(editor.past) == history_size + 1
            await evaluate('''
                const node = v.$el.querySelector('[data-cell-id="a"]');
                node.focus();
                key(" ", {}, node);
                key("ArrowDown", {}, node);
            ''')
            assert await view.settled()
            assert positions(editor.data)['a'][1] == after['a'][1] + 20
            assert await evaluate('return document.activeElement === v.$el')
            await evaluate('key("ArrowUp", {shiftKey:true})')
            assert await view.settled()
            assert positions(editor.data)['a'][1] == after['a'][1] - 20
            await evaluate('''key("Enter", {}, v.$el.querySelector('[data-cell-id="a"]'))''')
            await until('v.selected.has("a")')
            assert actions[-1] == ('edit', {'key': 'a'})

        async def check_dialog():
            nonlocal view
            db = SimpleNamespace(session_generation=1, is_locked=False)
            student = Student.model_construct(id=1, name='합성 자료', created_at=None)
            screen = RelationshipDialog(db, student, lambda: True)
            screen.dialog.props('transition-show=fade transition-hide=fade transition-duration=0')
            screen.repo.get = Mock(return_value=SimpleNamespace(data=family(), revision=1))
            screen.repo.save = Mock(side_effect=lambda data, revision: SimpleNamespace(data=data, revision=revision+1))
            await screen.load()
            view = screen.graph
            screen.dialog.open()
            await until('v?.graph && v.width > 0 && v.height > 0')
            await evaluate('''
                const el = v.$el.querySelector('[data-cell-id="a"] rect');
                const r = el.getBoundingClientRect();
                for (const [type, dx] of [["mousedown", 0], ["mousemove", -40], ["mouseup", -40]]) {
                    el.dispatchEvent(new MouseEvent(type, {view:window, bubbles:true, buttons:type==="mouseup" ? 0 : 1,
                        clientX:r.x+r.width/2+dx, clientY:r.y+r.height/2}));
                }
            ''')
            await screen.save()
            assert screen.repo.save.call_count == 1
            assert screen.editor.saved.nodes[0].position == (-220, 0) and not screen.dirty
            assert not hasattr(screen, 'legacy')
            await evaluate('v.select(null)')
            await until('!document.querySelector(".map-side").offsetWidth')
            await check_arrange(screen)
            screen.toggle_list()
            await until('!v.$el.clientWidth')
            screen.toggle_list()
            await until('v.$el.clientWidth > 0')
            await evaluate('v.select(v.graph.getCellById("a")); v.select(v.graph.getCellById("b"), true)')
            await until('v.selected.size === 2')
            assert screen.selected == ('a', 'b')
            screen.household_form()
            await until('document.querySelector(".q-dialog .q-select")')
            await evaluate('document.querySelectorAll(".q-dialog .q-card").item(1).querySelector("button:last-child").click()')
            await until('v.$el.querySelector(".family-border")')
            assert screen.editor.data.households == (('a', 'b'),)
            screen.emotion_form()
            await until('document.querySelectorAll(".q-dialog .q-select").length >= 2')
            assert screen.popup is not None
            screen.popup.delete()
            screen.popup = None
            await evaluate('v.select(v.graph.getCellById("a"))')
            await until('v.selected.size === 1')
            screen.add_relative('child')
            await until('document.querySelector(".q-dialog .q-card:not(.relationship-map) textarea")')
            assert screen.popup is not None
            screen.popup.delete()
            screen.popup = None
            await evaluate('v.command("edit")')
            await until('document.querySelector(".map-side textarea")')
            assert screen.popup is None and screen.side.visible
            screen.toggle_panel()
            await until('!document.querySelector(".map-side").offsetWidth')
            screen.toggle_panel()
            await until('document.querySelector(".map-side").offsetWidth')
            await evaluate('v.showGrid(false)')
            assert await evaluate('return v.$refs.canvas.style.backgroundImage') == 'none'
            screen.toggle_legend()
            assert screen.legend.visible
            await evaluate('''const el = document.querySelector(".map-side textarea");
                el.value = "수정한 이름"; el.dispatchEvent(new Event("input", {bubbles:true}));''')
            await until('document.querySelector(".map-head").innerText.includes("수정 중")')
            assert screen.draft and not screen.graph_ready()
            assert not await evaluate('return canLeave()')
            await screen.save()
            assert screen.editor.saved.nodes[0].name == '수정한 이름' and not screen.dirty
            await until('canLeave()')
            screen.dialog.delete()
            await until('!v?.graph')

        async def check_arrange(screen):
            original = screen.editor.data
            size = len(screen.editor.past)
            frame = view.props['diagram']['frame']
            await evaluate('Array.from(document.querySelectorAll("button")).find(b=>b.innerText.includes("자동 정렬")).click()')
            await until(f'v.frame > {frame} && v.diagram.fit')
            assert len(screen.editor.past) == size+1 and screen.editor.data.links == original.links
            assert await evaluate('''
                const box = v.$el.getBoundingClientRect();
                return Array.from(v.$el.querySelectorAll(".x6-node")).every(el => {
                    const r = el.getBoundingClientRect();
                    return r.left >= box.left+8 && r.top >= box.top+8 &&
                           r.right <= box.right-8 && r.bottom <= box.bottom-8;
                });
            ''')
            screen.history(False)
            await until(f'v.frame > {frame+1}')
            assert screen.editor.data == original

        async def check_ecomap_dialog():
            nonlocal view
            db = SimpleNamespace(session_generation=1, is_locked=False)
            case = SimpleNamespace(id=1, student_id=1, created_at=None, title='합성 사례')
            screen = RelationshipDialog(db, case, lambda: True)
            screen.dialog.props('transition-show=fade transition-hide=fade transition-duration=0')
            screen.repo.get = Mock(return_value=None)
            await screen.load()
            view = screen.graph
            screen.dialog.open()
            await until('v?.graph && v.$el.querySelector(".eco-inner")')
            await until('document.querySelectorAll(".eco-key svg").length === 6')
            assert await evaluate('return v.graph.getCells().length') == 1
            assert not screen.dirty
            screen.quick_resource('teacher')
            await until('document.querySelector(".q-dialog textarea")')
            assert not screen.editor.data.nodes
            await evaluate('document.querySelectorAll(".q-dialog .q-card").item(1).querySelector("button:last-child").click()')
            await until('v.$el.querySelector(".eco-icon")')
            await until('!document.querySelector(".q-dialog textarea")')
            assert screen.editor.data.nodes[0].category == 'teacher' and not screen.editor.data.links
            data = resources()
            screen.editor.change(nodes=data.nodes, links=data.links)
            screen.refresh()
            await until('v.graph.getEdges().length === 7')
            assert await evaluate('return v.$el.querySelectorAll(".eco-icon").length') == 6
            await evaluate('v.select(v.graph.getCellById("to_school"))')
            await until('document.querySelector(".diagram-dialog").innerText.includes("방향 반전")')
            assert screen.flow_tools.visible and screen.reverse.enabled
            await evaluate('Array.from(document.querySelectorAll("button")).find(b=>b.innerText.includes("방향 반전")).click()')
            await until('v.frame > 3')
            assert screen.editor.data.links[0].direction == 'reverse'
            screen.history(False)
            assert screen.editor.data == data
            screen.history(True)
            assert screen.editor.data.links[0].direction == 'reverse'
            await evaluate('v.select(null)')
            await until('!document.querySelector(".map-side").offsetWidth')
            screen.editor.change(links=())
            screen.refresh()
            await until('v.graph.getEdges().length === 0')
            for start, end in [('center', 'teacher'), ('school', 'teacher')]:
                await evaluate(f'linkDrag(false, v, "{start}", "{end}")')
                await until('document.querySelectorAll(".q-dialog .q-select").length >= 5')
                assert screen.popup is not None
                await evaluate('Array.from(document.querySelectorAll(".q-dialog button")).find(b=>b.innerText==="적용").click()')
                await until('!document.querySelector(".q-dialog .q-select")')
                edge = screen.editor.data.links[-1]
                assert (edge.start, edge.end, edge.start_side, edge.end_side) == (start, end, 'right', 'left')
            screen.editor.change(center='family')
            screen.refresh()
            await until('v.$el.querySelector(".eco-label").textContent.includes("가족")')
            assert len(screen.editor.data.links) == 2
            await evaluate('''
                const card = document.querySelector(".relationship-map");
                card.style.setProperty("--paper", "#dce8f5");
                card.style.setProperty("--app-zoom", "1.25");
                card.style.zoom = "1.25";
                v.resize();
            ''')
            await until('getComputedStyle(v.$el.querySelector(".eco-resource .eco-body")).fill === "rgb(220, 232, 245)"')
            await check_arrange(screen)
            assert await evaluate('return errors') == []
            screen.dialog.delete()
            await until('!v?.graph')

        ui.timer(.2, check, once=True)

    ui.run(native=True, host='127.0.0.1', show=False, reload=False, language='ko-KR')
    if not passed:
        raise AssertionError('X6 webview check failed')
    print('X6 webview OK')


if __name__ == '__main__':
    if '--webview' in sys.argv:
        check_webview()
    else:
        unittest.main()
