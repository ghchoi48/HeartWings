"""합성 자료로 명시적 정렬, 수동 좌표 보호, X6와 PDF의 기하를 함께 검사한다."""

from itertools import combinations
from math import atan2, hypot
from time import perf_counter
from unittest import TestCase

from maeumnarae.core.relationship_maps import (
    CENTER, PARENT_KINDS, PARTNER_KINDS, RESOURCES, Ecomap, FamilyLink, Genogram, Member, Resource, ResourceLink,
)
from maeumnarae.services.case_management.relationship_layout import family_layout, resource_layout
from maeumnarae.services.case_management.relationship_maps import MapEditor, display_copy, overlaps, positions
from maeumnarae.services.reports.relationship_maps import Overview
from maeumnarae.views.journals.case_management.relationship_x6 import graph_data


def network(n):
    categories = list(RESOURCES)
    nodes = [Resource(id=str(i), name=f'학교상담지원센터{i}', category=categories[i % len(categories)])
             for i in range(n)]
    links = [ResourceLink(start=CENTER, end=r.id, kind='both', direction='both') for r in nodes]
    links.extend(ResourceLink(start=str(i), end=str(i+1), kind='support') for i in range(0, n-1, 3))
    return Ecomap(nodes=nodes, links=links)


def relatives(n):
    nodes = [Member(id=str(i), name=f'가족구성원{i}', symbol='female' if i % 2 else 'male') for i in range(n)]
    links = []
    for i in range(0, n, 2):
        if i+1 < n:
            links.append(FamilyLink(start=str(i), end=str(i+1), kind='married', quality='none'))
        if i:
            parent = 2*((i//2-1)//2)
            links.extend(FamilyLink(start=str(p), end=str(i), kind='parent', quality='conflict')
                         for p in (parent, parent+1))
    return Genogram(nodes=nodes, links=links, client=str(n-1))


def cuts_node(a, b, p):
    # 사각형과 선분의 세 분리축으로 판정한다. 우회 알고리즘과 독립적인 검사다.
    x, y = p
    dx, dy = b[0]-a[0], b[1]-a[1]
    return (min(a[0], b[0])-78 < x < max(a[0], b[0])+78 and
            min(a[1], b[1])-48 < y < max(a[1], b[1])+48 and
            abs((x-a[0])*dy-(y-a[1])*dx) < 78*abs(dy)+48*abs(dx))


class LayoutTests(TestCase):
    def check_geometry(self, data, view):
        points = positions(data)
        for a, b in combinations(points.values(), 2):
            self.assertFalse(overlaps(a, [b]), (a, b))
        for e in view['edges']:
            others = [p for k, p in points.items() if k not in (e['start'], e['end'])]
            for line in e['strokes']:
                for a, b in zip(line['points'], line['points'][1:]):
                    self.assertFalse(any(cuts_node(a, b, p) for p in others), (e['start'], e['end'], a, b))
            for tag in e['tags']:
                x, y = tag['at']
                self.assertTrue(all(abs(x-u) > 78 or abs(y-v) > 48 for u, v in points.values()))
        pdf = Overview(data, str)
        self.assertEqual(pdf.points, points)
        self.assertEqual(pdf.edges, view['edges'])
        self.assertEqual(view['bounds'][:2], (pdf.left, pdf.top))
        self.assertAlmostEqual(view['bounds'][2]*pdf.scale, pdf.width)
        self.assertAlmostEqual(view['bounds'][3]*pdf.scale, pdf.height)

    def test_scale_determinism_single_undo_and_round_trip(self):
        for make in (relatives, network):
            for n in (5, 10, 20, 50):
                with self.subTest(kind=make.__name__, count=n):
                    data = make(n)
                    editor = MapEditor(data)
                    start = perf_counter()
                    editor.arrange()
                    view = graph_data(editor.data)
                    self.assertLess(perf_counter()-start, 2)  # CI 여유를 포함한 상한
                    arranged = editor.data
                    self.assertEqual(arranged.links, data.links)
                    self.assertTrue(all(n.position is not None for n in arranged.nodes))
                    self.assertEqual(positions(arranged)[data.client if isinstance(data, Genogram) else CENTER], (0, 0))
                    self.check_geometry(arranged, view)
                    self.assertEqual(graph_data(type(data).model_validate_json(arranged.model_dump_json())), view)
                    editor.arrange()
                    self.assertEqual(len(editor.past), 1)
                    editor.undo()
                    self.assertEqual(editor.data, data)
                    editor.redo()
                    self.assertEqual(editor.data, arranged)
                    other = MapEditor(make(n))
                    other.arrange()
                    self.assertEqual(positions(other.data), positions(arranged))

    def test_generations_remarriage_birth_order_and_emotional_independence(self):
        nodes = [Member(id=k, birth_order={'f': 2, 'g': 1}.get(k)) for k in 'abcdefghij']
        links = [FamilyLink(start=a, end=b, kind=k, quality='none') for a, b, k in [
            ('a', 'b', 'married'), ('a', 'c', 'parent'), ('b', 'c', 'parent'),
            ('c', 'd', 'divorced'), ('c', 'e', 'remarried'), ('c', 'f', 'parent'), ('d', 'f', 'parent'),
            ('c', 'g', 'parent'), ('d', 'g', 'parent'), ('f', 'g', 'sibling'),
            ('c', 'h', 'adopted'), ('e', 'h', 'adopted'), ('i', 'j', 'sibling')]]
        data = Genogram(nodes=nodes, links=links, client='f')
        p = family_layout(data)
        self.assertLess(p['g'][0], p['f'][0])
        self.assertLess(min(p['d'][0], p['e'][0]), p['c'][0])
        self.assertGreater(max(p['d'][0], p['e'][0]), p['c'][0])
        for e in links:
            if e.kind in PARENT_KINDS:
                self.assertLess(p[e.start][1], p[e.end][1])
            if e.kind in PARTNER_KINDS or e.kind == 'sibling':
                self.assertEqual(p[e.start][1], p[e.end][1])
        extra = FamilyLink(start='a', end='h', kind='none', quality='conflict')
        self.assertEqual(p, family_layout(data.updated(links=(*links, extra))))
        self.assertIsNone(display_copy(data, mask_personal=True).nodes[5].birth_order)
        self.assertNotIn('birth_order', nodes[0].model_dump())
        editor = MapEditor(data)
        editor.arrange()
        self.check_geometry(editor.data, graph_data(editor.data))

    def test_conflicting_peer_and_disconnected_groups(self):
        data = Genogram(nodes=[Member(id=k) for k in 'abcde'], links=[
            FamilyLink(start='a', end='b', kind='parent'), FamilyLink(start='b', end='c', kind='adopted'),
            FamilyLink(start='a', end='c', kind='sibling'), FamilyLink(start='d', end='c', kind='other')])
        editor = MapEditor(data)
        editor.arrange()
        p = positions(editor.data)
        self.assertLess(p['a'][1], p['b'][1])
        self.assertLess(p['b'][1], p['c'][1])
        self.assertEqual(set(p), set('abcde'))
        self.assertEqual(editor.data.links, data.links)
        self.assertEqual(len(graph_data(editor.data)['edges']), 4)

    def test_type_sectors_rings_and_strength_neutrality(self):
        data = network(50)
        grouped = resource_layout(data)
        self.assertNotEqual(grouped, resource_layout(data, grouped=False))
        self.assertGreater(max(hypot(*p) for p in grouped.values()), 2*min(hypot(*p) for p in grouped.values()))
        by_angle = sorted(data.nodes, key=lambda n: atan2(grouped[n.id][1], grouped[n.id][0]))
        changes = sum(a.category != b.category for a, b in zip(by_angle, by_angle[1:]+by_angle[:1]))
        self.assertEqual(changes, len(RESOURCES))
        changed = [e.model_copy(update=dict(kind='conflict', strength='strong', direction='reverse')) for e in data.links]
        self.assertEqual(resource_layout(data.updated(center='family', links=changed)), grouped)

    def test_legacy_slots_manual_moves_and_additions(self):
        for data in (relatives(5), network(5)):
            data = data.updated(nodes=[data.nodes[0].model_copy(update={'position': (893, -107)}), *data.nodes[1:]])
            original = data.model_dump_json()
            editor = MapEditor(data)
            before = positions(data)
            graph_data(editor.data)
            self.assertEqual(editor.data.model_dump_json(), original)
            self.assertFalse(editor.past)
            editor.put(Member(id='add') if isinstance(data, Genogram) else Resource(id='add', category='family'))
            self.assertTrue(before.items() <= positions(editor.data).items())
            editor.append_rows([Member(name='추가 가족')])
            self.assertTrue(before.items() <= positions(editor.data).items())
            editor.undo()
            editor.undo()
            self.assertEqual(editor.data.model_dump_json(), original)
            editor.arrange()
            editor.undo()
            self.assertEqual(editor.data.model_dump_json(), original)

    def test_blocked_port_preserves_endpoints(self):
        for data in (Genogram(nodes=[Member(id=k, position=(x, 0)) for k, x in zip('abc', (-400, 0, 400))]),
                     Ecomap(nodes=[Resource(id=k, category='friend', position=(x, 0))
                                   for k, x in zip('ac', (-400, 400))])):
            cls = FamilyLink if isinstance(data, Genogram) else ResourceLink
            edge = cls(start='a', end='c', start_side='right', end_side='left')
            data = data.updated(links=[edge])
            view = graph_data(data)
            path = view['edges'][0]['path']
            self.assertEqual(path[0], dict(x=-322, y=0))
            self.assertEqual(path[-1], dict(x=322, y=0))
            self.check_geometry(data, view)

    def test_empty_and_isolated_members_keep_client_central(self):
        for data in (Genogram(), Ecomap()):
            editor = MapEditor(data)
            editor.arrange()
            self.assertFalse(editor.past)
        data = Genogram(client='0', nodes=[Member(id=str(i)) for i in range(25)])
        pts = family_layout(data)
        self.assertEqual(pts['0'], (0, 0))
        for axis in zip(*pts.values()):
            self.assertLess(min(axis), 0)
            self.assertGreater(max(axis), 0)
        self.assertEqual(len(set(pts.values())), len(pts))

    def test_moving_one_node_does_not_release_another_legacy_slot(self):
        data = Genogram(nodes=[Member(id='a', position=(160, 0)), Member(id='b')])
        editor = MapEditor(data)
        before = positions(data)
        self.assertEqual(before['b'], (360, 0))
        editor.move('a', -440, 0)
        self.assertEqual(positions(editor.data)['b'], before['b'])
        editor.undo()
        self.assertEqual(editor.data, data)

    def test_reordered_children_follow_their_parent_groups(self):
        data = Genogram(nodes=[Member(id=k) for k in 'abcdef'],
                        links=[FamilyLink(start='a', end='b', kind='sibling'),
                               FamilyLink(start='a', end='e', kind='parent'),
                               FamilyLink(start='a', end='f', kind='parent'),
                               FamilyLink(start='b', end='c', kind='parent'),
                               FamilyLink(start='b', end='d', kind='parent')])
        p = family_layout(data)
        self.assertLess(p['a'][0], p['b'][0])
        self.assertLess(max(p[k][0] for k in 'ef'), min(p[k][0] for k in 'cd'))
