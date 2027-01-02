"""STEP 13-B · 합성 자료로 두 도식의 편집·소유·복원 및 실제 PDF 출력을 검사한다."""

import asyncio
import json
from contextlib import closing, nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from nicegui import Client, ui
import pypdfium2 as pdfium

from maeumnarae.core import live_database as live
from maeumnarae.core.case_models import CaseReportInput
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.core.models import FamilyInput, FamilyMember
from maeumnarae.core.relationship_maps import (
    CENTER, RESOURCES, Ecomap, FamilyLink, Genogram, Member, Resource, ResourceLink,
)
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.journals.counseling_repo import CounselingRepository
from maeumnarae.repositories.journals.diagram_repo import DiagramRepository, StudentGenogramRepository
from maeumnarae.repositories.reports.case_print_repo import CasePrintRepository
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.services.case_management.intake import INTAKE
from maeumnarae.services.case_management.relationship_maps import PORTS, MapEditor, positions
from maeumnarae.services.data_management import backup_files, independent_backup
from maeumnarae.services.reports.case_pdf import build_case_pdf
from maeumnarae.services.reports.case_print_models import CasePrintRequest
from maeumnarae.views.journals.case_management.relationship_x6 import graph_data
from maeumnarae.services.reports.relationship_maps import Overview
from maeumnarae.views.journals.case_management.relationship_dialog import RelationshipDialog
from maeumnarae.views.students.student_view import StudentView
from tests.test_case_management import DatabaseTest, LEGACY_TABLES, PASSWORD, seed, snapshot
from tests.test_report_screen import immediate


def family():
    return Genogram(nodes=[
        Member(id='a', name='가족표식', life='deceased', symbol='male', characteristics='특성표식'),
        Member(id='b', name='가족표식', cohabitation='동거표식', memo='메모표식'),
        Member(id='c', name='내담표식', relationship='관계표식', position=(10, 300))],
        links=[FamilyLink(start='a', end='b', kind='separated', quality='distant'),
               FamilyLink(start='a', end='c', kind='parent', quality='conflict'),
               FamilyLink(start='b', end='c', kind='parent', quality='close')], client='c')


def eco():
    return Ecomap(center='family', nodes=[
        Resource(id=key, name=f'기관표식{i}', category=key, memo='자원메모') for i, key in enumerate(RESOURCES)
    ], links=[ResourceLink(start=CENTER, end='school', direction='both', strength='strong', kind='support'),
              ResourceLink(start='friend', end=CENTER, direction='reverse', strength='weak', kind='conflict')])


class MapTests(TestCase):
    def test_drag_snaps_absolute_position_and_preserves_legacy_until_moved(self):
        for data in (Genogram(nodes=[Member(id='a', position=(-133, 187))]),
                     Ecomap(nodes=[Resource(id='a', category='family', position=(-133, 187))])):
            editor = MapEditor(data)
            editor.move('a', -20, 28)
            self.assertEqual(positions(editor.data)['a'], (-160, 220))
            editor.move('a', 9, -9)
            self.assertEqual(len(editor.past), 1)
            editor.undo()
            self.assertEqual(editor.data, data)
        for data in (family(), eco()):
            editor = MapEditor(data)
            editor.arrange()
            for x, y in positions(editor.data).values():
                self.assertEqual((x % 20, y % 20), (0, 0))

    def test_grid_position_and_connection_sides(self):
        for data, new, link, start in [
                (Genogram(nodes=[Member(id='first')]), Member(id='next', position=(360, -140)), FamilyLink, 'first'),
                (Ecomap(), Resource(id='next', category='school', position=(360, -140)), ResourceLink, CENTER)]:
            edit = MapEditor(data)
            edit.put(new)
            self.assertEqual(positions(edit.data), {start: (0, 0), 'next': new.position})
            self.assertEqual(len(graph_data(edit.data)['nodes']), 2)
            edit.undo()
            self.assertEqual(edit.data, data)
            edit.redo()
            for first, (dx, dy) in PORTS.items():
                for last, (du, dv) in PORTS.items():
                    edge = link(start=start, end='next', start_side=first, end_side=last)
                    updated = edit.data.updated(links=[edge])
                    restored = type(data).model_validate_json(updated.model_dump_json())
                    path = graph_data(restored)['edges'][0]['path']
                    self.assertEqual(path[0], dict(x=dx, y=dy))
                    self.assertEqual(path[-1], dict(x=360+du, y=-140+dv))
                    pdf = Overview(restored, str)
                    self.assertEqual(pdf.edges[0]['path'], path)
                    for pt in path:
                        self.assertTrue(0 <= (pt['x']-pdf.left)*pdf.scale <= pdf.width)
                        self.assertTrue(0 <= (pt['y']-pdf.top)*pdf.scale <= pdf.height)

    def test_legacy_generation_does_not_affect_layout_or_output(self):
        original = family()
        old = original.model_dump()
        old['nodes'][0]['generation'] = 5
        old['nodes'][1]['generation'] = 1
        data = Genogram.model_validate(old)
        self.assertEqual(data, original)
        self.assertNotIn('generation', data.model_dump_json())
        self.assertNotIn('세대', str(graph_data(data)))
        self.assertEqual(positions(data)['c'], (10, 300))

    def test_invalid_pair_direction_cycle_and_unsupported_input(self):
        graph = family()
        for link in [FamilyLink(start='a', end='a'), FamilyLink(start='a', end='x'),
                     FamilyLink(start='b', end='a'), FamilyLink(start='c', end='a', kind='parent')]:
            with self.subTest(link=link), self.assertRaises(ValueError):
                graph.updated(links=(*graph.links, link))
        with self.assertRaisesRegex(ValueError, '순환'):
            graph.updated(links=[FamilyLink(start=a, end=b, kind='parent') for a, b in ('ab','bc','ca')])
        for changes in [dict(client='x'), dict(version=2), dict(nodes=[Resource(category='medical')]),
                        dict(nodes=[Member(id=CENTER)]), dict(nodes=[Member(id='a'), Member(id='a')]),
                        dict(links=[ResourceLink(start='a', end='b')])]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                graph.updated(**changes)
        with self.assertRaises(ValueError):
            Resource(category='unknown')
        with self.assertRaises(ValueError):
            Member(position=(1.2, 0))
        with self.assertRaises(ValueError):
            Genogram(nodes=[Member(memo='한'*200000), Member(memo='글'*200000)])

    def test_edit_remove_attached_links_history_and_branch(self):
        edit = MapEditor(family())
        edit.put(edit.data.nodes[0].model_copy(update=dict(name='수정')), client=True)
        self.assertEqual(edit.data.client, 'a')
        saved = edit.data
        edit.remove('a')
        self.assertEqual(len(edit.data.nodes), 2)
        self.assertIsNone(edit.data.client)
        self.assertEqual(edit.data.links, (saved.links[-1],))
        edit.undo()
        self.assertEqual(edit.data, saved)
        edit.redo()
        edit.undo()
        edit.remove(saved.links[0].id)
        self.assertFalse(edit.future)
        self.assertEqual(len(edit.data.nodes), 3)
        self.assertEqual(len(edit.data.links), 2)

    def test_same_row_link_avoids_unrelated_person_and_center_stays_fixed(self):
        graph = Genogram(nodes=[Member(id=k) for k in 'abc'], links=[
            FamilyLink(start='a', end='c', kind='married')])
        path = graph_data(graph)['edges'][0]['path']
        self.assertGreater(len(path), 2)
        self.assertLess(path[1]['y'], positions(graph)['b'][1] - 48)
        edit = MapEditor(eco())
        edit.move('school', 600, 10)
        center = graph_data(edit.data)['nodes'][0]
        self.assertEqual((center['x'], center['y'], center['fixed']), (0, 0, True))

    def test_position_only_layout_symbol_escaping_and_directions(self):
        edit = MapEditor(family())
        old = edit.data
        edit.move('a', -50, 0)
        self.assertLess(positions(edit.data)['a'][0], positions(old)['a'][0])
        edit.arrange()
        points = positions(edit.data)
        self.assertEqual(points['a'][1], points['b'][1])
        self.assertLess(points['a'][1], points['c'][1])
        self.assertEqual(edit.data.links, old.links)
        with self.assertRaises(ValueError):
            edit.move('a', points['b'][0] - points['a'][0], 0)
        edit.put(Member(name='<svg/>', memo='메모표식'))
        view = graph_data(edit.data)
        self.assertIn('<svg/>', view['nodes'][-1]['label'])
        self.assertNotIn('메모표식', str(view))
        data = eco()
        self.assertEqual(len(set(positions(data).values())), len(RESOURCES) + 1)
        pdf = Overview(data, str)
        self.assertEqual(pdf.edges, graph_data(data)['edges'])
        for x, y in pdf.points.values():
            self.assertTrue(78 < x-pdf.left < pdf.width/pdf.scale-78)
            self.assertTrue(48 < y-pdf.top < pdf.height/pdf.scale-48)
        first, second = (e['strokes'] for e in pdf.edges)
        self.assertEqual(sum(bool(s.get('filled')) for s in first), 2)
        self.assertEqual(sum(bool(s.get('filled')) for s in second), 1)
        self.assertGreater(first[0]['width'], second[0]['width'])
        self.assertGreater(len(second[0]['points']), 2)


class DiagramStoreTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.other, self.case = CaseRepository(self.db).summaries(1)
        self.repo = DiagramRepository(self.db, self.case)
        self.reports = CaseReportRepository(self.db, self.case)
        self.prints = CasePrintRepository(self.db, self.case)

    def intake(self):
        form = FormData.new(INTAKE).updated(dict(family_members=[dict(member='가족표식', relationship='관계표식')]))
        return self.reports.save(CaseReportInput.from_form(form))

    def test_intake_and_diagram_edits_preserve_both_originals(self):
        report = self.intake()
        students = StudentRepository(self.db)
        students.update_family(1, FamilyInput(family_members=[FamilyMember(name='학생가족', relationship='부')]))
        tables = (*LEGACY_TABLES, 'case_reports', 'case_report_versions')
        before = snapshot(self.db, tables)
        edit = MapEditor(Genogram())
        edit.append_rows(self.repo.family_members())
        edit.put(Member(name='수동 입력', memo='비밀메모'))
        saved = self.repo.save(edit.data, revision=0)
        self.assertEqual(snapshot(self.db, tables), before)
        changed = report.data.updated(dict(family_members=[dict(member='수정표식')]))
        updated = self.reports.save(CaseReportInput.from_form(changed), revision=1)
        self.assertEqual(self.repo.get('genogram'), saved)
        self.assertEqual([n.name for n in self.repo.family_members()], ['학생가족'])
        self.assertEqual([n.name for n in edit.data.nodes], ['학생가족', '수동 입력'])
        edit.remove(edit.data.nodes[0].id)
        self.repo.save(edit.data, revision=1)
        self.assertEqual(self.reports.get('intake','structured'), updated)
        self.reports.save(CaseReportInput.from_form(changed.updated(dict(family_members=[]))), revision=2)
        self.assertEqual(self.repo.get('genogram').data, edit.data)
        self.assertEqual(snapshot(self.db), {k:before[k] for k in LEGACY_TABLES})

    def test_student_genogram_without_case_and_deletion(self):
        students = StudentRepository(self.db)
        repo = StudentGenogramRepository(self.db, students.get(1))
        for case in (self.case, self.other):
            DeletionRepository(self.db).delete('case', case.id)
        saved = repo.save(family(), revision=0)
        self.assertEqual(repo.get('genogram'), saved)
        self.assertIsNone(StudentGenogramRepository(self.db, students.get(2)).get('genogram'))
        DeletionRepository(self.db).delete('student', 1)
        with self.assertRaises(NotFoundError):
            repo.get('genogram')
        self.assertFalse(snapshot(self.db, ['student_genograms'])['student_genograms'])

    def test_v1_json_open_without_write_then_edit_and_reopen(self):
        # 현재 모델의 직렬화기를 거치지 않은 X6 이전 원본.
        family_v1 = dict(version=1, kind='genogram', client='b', nodes=[
            dict(id='a', name=' 합성가족 ', symbol='female', life='deceased', generation=-1,
                 source=[3, 1], position=[-231, 20], memo='가족메모', characteristics='특성'),
            dict(id='b', name='내담자', relationship='자녀', position=[110, 270])],
            links=[dict(id='ab', start='a', end='b', kind='parent', quality='conflict',
                        start_side='bottom', end_side='left')])
        eco_v1 = dict(version=1, kind='ecomap', center='family', nodes=[
            dict(id='r', name='합성기관', category='community', memo='자원메모', position=[275, -111])],
            links=[dict(id='link', start='r', end=CENTER, kind='both', strength='weak',
                        direction='reverse', start_side='left', end_side='right')])
        other = DiagramRepository(self.db, self.other)
        for table, raw, model in [('student_genograms', family_v1, Genogram), ('case_diagrams', eco_v1, Ecomap)]:
            with self.subTest(kind=raw['kind']):
                self.repo.save(model(), revision=0)
                with self.db.session(write=True) as con:
                    con.execute(f'UPDATE {table} SET data_json=?', (json.dumps(raw, ensure_ascii=False),))
                before = snapshot(self.db, [table])
                original = self.repo.get(raw['kind'])
                editor = MapEditor(original.data)
                view = graph_data(editor.data)
                self.assertEqual(view['edges'][0]['id'], raw['links'][0]['id'])
                self.assertEqual(snapshot(self.db, [table]), before)
                first = editor.data.nodes[0]
                editor.put(first.model_copy(update=dict(name='새 이름')))
                saved = self.repo.save(editor.data, revision=original.revision)
                raw['nodes'][0]['name'] = '새 이름'
                self.assertEqual(self.repo.get(raw['kind']).data, model.model_validate(raw))
                self.assertEqual(other.get(raw['kind']), saved if model is Genogram else None)

    def test_v14_genogram_moves_to_student(self):
        saved = self.repo.save(family(), revision=0)
        with self.db.session(write=True) as con:
            con.execute("""INSERT INTO case_diagrams SELECT ?,kind,data_json,revision,created_at,updated_at,author
                           FROM student_genograms""", (self.case.id,))
            con.execute('DROP TABLE student_genograms')
            con.execute('PRAGMA user_version=14')
        self.db.initialize()
        self.assertEqual(self.repo.get('genogram'), saved)
        DeletionRepository(self.db).delete('case', self.case.id)
        self.assertEqual(DiagramRepository(self.db, self.other).get('genogram'), saved)

    def test_conflict_lock_owner_delete_and_damaged_original(self):
        saved = self.repo.save(family(), revision=0)
        saved_eco = self.repo.save(eco(), revision=0)
        self.assertEqual(DiagramRepository(self.db, self.other).get('genogram'), saved)
        self.assertIsNone(DiagramRepository(self.db, self.other).get('ecomap'))
        wrong = self.case.model_copy(update={'student_id': 2})
        with self.assertRaises(NotFoundError):
            DiagramRepository(self.db, wrong).save(family(), revision=1)
        for revision in (0, 2):
            with self.assertRaises(ConflictError):
                self.repo.save(Genogram(), revision=revision)
        with self.assertRaises(DatabaseError), self.db.session(write=True) as con:
            con.execute('UPDATE case_diagrams SET case_id=?', (self.other.id,))
        self.assertEqual(self.repo.get('genogram'), saved)
        with self.db.session(write=True) as con:
            con.execute("""UPDATE student_genograms SET data_json='{"version":2}' WHERE kind='genogram'""")
        with self.assertRaises(DatabaseError):
            self.repo.save(Genogram(), revision=1)
        with self.assertRaises(DatabaseError):
            self.repo.get('genogram')
        self.assertEqual(self.repo.get('ecomap'), saved_eco)
        DeletionRepository(self.db).delete('case', self.case.id)
        self.assertFalse(snapshot(self.db, ['case_diagrams'])['case_diagrams'])
        with self.assertRaises(NotFoundError):
            self.repo.get('ecomap')
        self.db.lock()
        with self.assertRaises(DatabaseError):
            self.repo.get('genogram')

    def test_search_encrypted_reopen_and_partial_restore_scopes(self):
        data = family()
        a, b, child = data.nodes
        adopted = data.links[1].model_copy(update=dict(kind='adopted', quality='fused_conflict'))
        data = data.updated(nodes=(a, b, child.model_copy(update=dict(age=14, birth_order=1))), households=[['b', 'c']],
                            links=(data.links[0], adopted, data.links[2]))
        editor = MapEditor(data)
        editor.arrange()
        saved = self.repo.save(editor.data, revision=0)
        self.assertEqual(saved.data, editor.data)
        network = eco()
        first, *rest = network.nodes
        extra = ResourceLink(start='online', end='teacher', kind='normal', direction='forward')
        network = network.updated(nodes=(first.model_copy(update={'characteristics': '자원특성표식'}), *rest),
                                  links=(*network.links, extra))
        editor = MapEditor(network)
        editor.arrange()
        network = editor.data
        self.repo.save(network, revision=0)
        SearchRepository(self.db).rebuild()
        self.assertFalse(SearchRepository(self.db).search('메모표식'))
        self.db.lock()
        reopened = self.open(create=False)
        self.assertEqual(DiagramRepository(reopened, self.case).get('genogram'), saved)
        self.assertEqual(DiagramRepository(reopened, self.case).get('ecomap').data, network)
        expected = snapshot(reopened, ['case_diagrams', 'student_genograms'])
        for kind in ('full', 'personal', 'counseling_school'):
            with self.subTest(kind=kind):
                target = live.open_live_database(PASSWORD, self.root / kind / 'test.db', create=True,
                                                 recovery_material=live.issue_recovery_material(PASSWORD))
                self.addCleanup(target.lock)
                seed(target)
                case = CaseRepository(target).summaries(1)[1]
                DiagramRepository(target, case).save(Genogram(nodes=[Member(name='대상')]), revision=0)
                before = snapshot(target, ['case_diagrams', 'student_genograms'])
                path = independent_backup.create(reopened, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
                plan = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
                backup_files.apply_restore(target, plan, current_password=PASSWORD)
                restored = self.open(kind, create=False)
                self.integrity(restored)
                self.assertEqual(snapshot(restored, ['case_diagrams', 'student_genograms']), before if kind == 'personal' else expected)
                restored.lock()
                target.lock()
        reopened.lock()
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotIn('메모표식'.encode(), path.read_bytes())

    def test_diagrams_after_upgrade_and_local_backup(self):
        source = self.upgraded_v11()
        case = CaseRepository(source).summaries(1)[-1]
        repo = DiagramRepository(source, case)
        self.assertIsNone(repo.get('genogram'))
        saved = repo.save(family(), revision=0)
        repo.save(eco(), revision=0)
        self.check_local_backups(source, self.db, 'counseling_school', ['case_diagrams', 'student_genograms'])
        source.lock()
        db = self.open('v11', create=False, legacy=True)
        self.assertEqual(DiagramRepository(db, case).get('genogram'), saved)

    def printed(self, **kwargs):
        data = build_case_pdf(self.prints.snapshot(CasePrintRequest(**kwargs)))
        with pdfium.PdfDocument(data) as pdf:
            pages = []
            for page in pdf:
                with closing(page.get_textpage()) as text:
                    pages.append(text.get_text_bounded())
                self.assertIsNotNone(page.render(scale=.5).to_pil().getextrema())
            return ''.join(pages)

    def test_selected_saved_maps_only_and_redaction_before_layout(self):
        self.repo.save(family(), revision=0)
        self.repo.save(eco(), revision=0)
        queries = []
        with self.db.session() as con, patch.object(self.db, 'session', return_value=nullcontext(con)):
            con.set_trace_callback(queries.append)
            text = self.printed()
            con.set_trace_callback(None)
        self.assertNotIn('case_diagrams', ' '.join(queries))
        self.assertNotIn('student_genograms', ' '.join(queries))
        self.assertNotIn('가계도', text)
        self.assertNotIn('생태도', text)
        self.intake()
        selected = self.printed(target='formulation', include_genogram=True, mask_name=True)
        self.assertIn('가족표식', selected)
        self.assertNotIn('내담표식', selected)
        self.assertNotIn('생태도', selected)
        self.assertIn('기관표식', self.printed(target='ecomap'))
        self.assertNotIn('메모표식', self.printed(target='genogram'))
        options = dict(include_genogram=True, include_ecomap=True, mask_personal=True)
        masked = self.printed(**options)
        for word in ['가계도', '생태도', '강함', '양방향', '친밀', '별거', '사망', '소원']:
            self.assertIn(word, masked)
        for word in ['표식', '가상학생가', '자원메모', '동명']:
            self.assertNotIn(word, masked)
        rendered = self.prints.snapshot(CasePrintRequest(**options))
        self.assertNotIn('표식', repr(rendered.documents))

    def test_vector_output_and_narrow_frame(self):
        for data in (family(), eco()):
            with self.subTest(kind=data.kind):
                self.repo.save(data, revision=0)
                overview = Overview(data, str)
                width, height = overview.wrap(180, 600)
                self.assertLessEqual(width, 180.001)
                self.assertAlmostEqual(width/height, overview.logical_size[0]/overview.logical_size[1])
                self.assertEqual(overview.wrap(180, 1), (width, height))
                request = CasePrintRequest(target=data.kind)
                with pdfium.PdfDocument(build_case_pdf(self.prints.snapshot(request))) as pdf:
                    page = pdf[0]
                    types = [obj.type for obj in page.get_objects()]
                    self.assertIn(pdfium.raw.FPDF_PAGEOBJ_PATH, types)
                    self.assertNotIn(pdfium.raw.FPDF_PAGEOBJ_IMAGE, types)
                    self.assertEqual(page.render(grayscale=True).to_pil().mode, 'L')
                    with closing(page.get_textpage()) as text:
                        legend = text.get_text_bounded()
                    self.assertIn('밀착과 갈등' if data.kind == 'genogram' else '지지와 갈등', legend)
                    self.assertNotIn('보라 실선', legend)

    def test_long_label_and_manual_position_keep_full_printed_details(self):
        self.repo.save(Genogram(nodes=[Member(name='긴' * 3100 + '마지막', position=(-29000, 800)),
                                       Member(name='다른끝', position=(25000, 0))]), revision=0)
        text = ''.join(self.printed(target='genogram').splitlines())
        self.assertIn('마지막', text)
        self.assertIn('다른끝', text)
        self.assertGreaterEqual(text.count('긴'), 3100)

    def test_ecomap_details_masking_and_compound_relation_print(self):
        resource = Resource(id='a', name='기관표식', category='welfare', characteristics='상세표식', memo='메모표식')
        data = Ecomap(nodes=[resource], links=[ResourceLink(start='a', end=CENTER, kind='both',
                                                           direction='both', strength='strong')])
        self.repo.save(data, revision=0)
        rendered = self.printed(target='ecomap')
        masked = self.printed(target='ecomap', mask_personal=True)
        for value in ['복지기관', '지지와 갈등', '양방향', '강함']:
            self.assertIn(value, rendered)
            self.assertIn(value, masked)
        self.assertIn('상세표식', rendered)
        self.assertNotIn('메모표식', rendered)
        self.assertNotIn('표식', masked)
        self.assertEqual(self.repo.get('ecomap').data, data)

    def test_optional_family_age_and_private_household_print(self):
        students = StudentRepository(self.db)
        students.update_family(1, FamilyInput(family_members=[
            FamilyMember(name='가족가', relationship='부', age=48, contact='비공개연락처'),
            FamilyMember(name='가족나', relationship='모'), FamilyMember(name='아동', age=0)]))
        members = self.repo.family_members()
        self.assertEqual([m.age for m in members], [48, None, 0])
        a, b, c = [n.id for n in members]
        data = Genogram(nodes=members, client=c, households=[(a, c)], links=[
            FamilyLink(start=a, end=b, kind='remarried', quality='close'),
            FamilyLink(start=a, end=c, kind='adopted', quality='fused_conflict'),
            FamilyLink(start=b, end=c, kind='parent', quality='cutoff')])
        self.repo.save(data, revision=0)
        text = self.printed(target='genogram')
        for value in ['48세', '0세', '동거 1', '입양', '재혼', '밀착과 갈등', '단절']:
            self.assertIn(value, text)
        self.assertNotIn('비공개연락처', text)
        masked = self.printed(target='genogram', mask_personal=True)
        for value in ['48세', '0세', '동거 1', '가족가', '가족나', '아동']:
            self.assertNotIn(value, masked)
        self.assertEqual(self.repo.get('genogram').data, data)

    def test_student_profile_and_case_open_separate_maps(self):
        async def check():
            client = Client(ui.page('/student_map_test'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'), \
                        patch('nicegui.run.io_bound', immediate):
                    students = StudentRepository(self.db)
                    students.update_family(1, FamilyInput(family_members=[
                        FamilyMember(name='가족', relationship='부', lives_together=True)]))
                    view = StudentView(students, CounselingRepository(self.db))
                    view.detail = ui.column()
                    await view.load_profile(1)
                    buttons = [e.text for e in view.detail.descendants() if isinstance(e, ui.button)]
                    self.assertEqual(buttons[buttons.index('가족 정보 수정') - 1], '가계도')
                    task = asyncio.create_task(view.open_genogram(view.selected))
                    await asyncio.sleep(0)
                    dialog = next(e for e in client.layout.descendants() if isinstance(e, ui.dialog) and e.value)
                    self.assertTrue(any(getattr(e, 'text', '') == '가계도' for e in dialog.descendants()))
                    dialog.submit(False)
                    await task
                    self.assertFalse(view.editor_open)
                    screen = RelationshipDialog(self.db, view.selected, lambda: True)
                    await screen.load()
                    await screen.import_family()
                    self.assertTrue(any('가족 · 부 · 동거' in e.text for e in screen.popup.descendants()
                                        if isinstance(e, ui.checkbox)))
                    case_screen = RelationshipDialog(self.db, self.case, lambda: True)
                    await case_screen.load()
                    self.assertIsInstance(case_screen.editor.data, Ecomap)
                    self.intake()
                    students.update_family(1, FamilyInput(family_members=[
                        FamilyMember(name='학생가족', relationship='모', contact='연락처표식'),
                        FamilyMember(name='학생가족', relationship='부', lives_together=True)]))
                    await case_screen.import_family()
                    checks = [e.text for e in case_screen.popup.descendants() if isinstance(e, ui.checkbox)]
                    self.assertEqual(checks, ['1. 학생가족 · 모 · 비동거', '2. 학생가족 · 부 · 동거'])
                    case_screen.editor.append_rows(case_screen.repo.family_members())
                    first, second = case_screen.editor.data.nodes
                    self.assertEqual(first.category, 'family')
                    self.assertEqual(first.memo, '모 · 비동거')
                    self.assertEqual(second.memo, '부 · 동거')
                    self.assertNotIn('연락처표식', case_screen.editor.data.model_dump_json())
                    self.assertFalse(case_screen.editor.data.links)
            finally:
                client.delete()
        asyncio.run(check())

    def test_x6_connect_reverse_and_retarget(self):
        async def check():
            client = Client(ui.page('/x6-link-edit'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'), \
                        patch('nicegui.run.io_bound', immediate):
                    for data, owner in [(family(), StudentRepository(self.db).get(1)), (eco(), self.case)]:
                        screen = RelationshipDialog(self.db, owner, lambda: True)
                        await screen.load()
                        screen.editor.change(nodes=data.nodes)
                        screen.refresh()
                        graph = screen.graph
                        a, b, c = [n.id for n in data.nodes[:3]]
                        if isinstance(data, Ecomap):
                            a = CENTER

                        async def command(action, **fields):
                            args = dict(frame=graph.props['diagram']['frame'], action=action, **fields)
                            await graph._on_action(SimpleNamespace(args=args))

                        def apply(start, end):
                            with ui.column() as controls:
                                submit = screen.form.call_args.args[1]()
                            choices = [e for e in controls.descendants() if isinstance(e, ui.select)]
                            choices[0].value, choices[1].value = start, end
                            submit()
                            screen.refresh()

                        with patch.object(screen, 'form'):
                            await command('connect', start=a, end=b, start_side='right', end_side='top')
                            self.assertFalse(screen.editor.data.links)
                            apply(a, b)
                            edge, = screen.editor.data.links
                            self.assertEqual((edge.start_side, edge.end_side), ('right', 'top'))
                            await command('connect', start=b, end=a, start_side='bottom', end_side='left')
                            self.assertEqual(screen.form.call_args.args[2], edge)
                            apply(b, a)
                            reversed_edge, = screen.editor.data.links
                            self.assertEqual((reversed_edge.id, reversed_edge.start_side, reversed_edge.end_side),
                                             (edge.id, 'top', 'right'))
                            await command('edit', key=edge.id)
                            apply(a, c)
                            changed, = screen.editor.data.links
                            self.assertEqual((changed.id, changed.start, changed.end), (edge.id, a, c))
                            self.assertIsNone(changed.start_side)
                            self.assertIsNone(changed.end_side)
                            screen.history(False)
                            self.assertEqual(screen.editor.data.links, (reversed_edge,))
            finally:
                client.delete()
        asyncio.run(check())

    def test_x6_round_trip_preserves_owners_fields_and_ports(self):
        async def check():
            client = Client(ui.page('/x6-round-trip'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'), \
                        patch('nicegui.run.io_bound', immediate):
                    for data, owner in [(family(), StudentRepository(self.db).get(1)), (eco(), self.case)]:
                        first, *rest = data.nodes
                        first = first.model_copy(update=dict(name='긴 표시 이름을 그대로 유지', source=(3, 2),
                                                             memo='비공개', position=(-900, -900)))
                        link, *links = data.links
                        link = link.model_copy(update=dict(start_side='top', end_side='left'))
                        original = data.updated(nodes=(first, *rest), links=(link, *links))
                        self.repo.save(original, revision=0)
                        screen = RelationshipDialog(self.db, owner, lambda: True)
                        await screen.load()
                        graph = screen.graph
                        payload = graph.props['diagram']
                        self.assertEqual([e['id'] for e in payload['edges']], [e.id for e in original.links])
                        self.assertEqual(payload['edges'][0]['start_side'], 'top')
                        self.assertEqual(payload['edges'][0]['end_side'], 'left')
                        self.assertNotIn('비공개', str(payload))
                        self.assertFalse(screen.dirty)
                        graph._on_move(SimpleNamespace(args=dict(frame=payload['frame'], key=first.id, dx=-40, dy=20)))
                        self.assertTrue(screen.dirty)
                        self.assertEqual(len(screen.editor.past), 1)
                        screen.history(False)
                        self.assertEqual(screen.editor.data, original)
                        self.assertFalse(screen.dirty)
                        screen.history(True)
                        screen.dialog.open()
                        with patch.object(graph, 'settled', AsyncMock(return_value=False)):
                            await screen.save()
                            await screen.close()
                            self.assertTrue(screen.live())
                            self.assertEqual(self.repo.get(data.kind).revision, 1)
                        with patch.object(graph, 'settled', AsyncMock(return_value=True)):
                            await screen.save()
                        expected = original.updated(nodes=(first.model_copy(update=dict(position=(-940, -880))), *rest))
                        self.assertEqual(self.repo.get(data.kind).data.model_dump(), expected.model_dump())
                        self.assertEqual(screen.editor.saved, expected)
                        with patch('maeumnarae.views.journals.case_management.relationship_dialog.confirm_discard',
                                   AsyncMock(return_value=True)):
                            await graph._on_action(SimpleNamespace(args=dict(frame=graph.props['diagram']['frame'],
                                                                            action='delete', keys=[first.id, link.id])))
                        self.assertNotIn(first.id, positions(screen.editor.data))
                        self.assertFalse(any(first.id in (e.start, e.end) for e in screen.editor.data.links))
                        screen.history(False)
                        self.assertEqual(screen.editor.data, expected)
                        screen.dialog.close()
            finally:
                client.delete()
        asyncio.run(check())

    def test_switch_owner_while_loading(self):
        async def check():
            client = Client(ui.page('/map-switch'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'):
                    students = StudentRepository(self.db)
                    for original, other in [(students.get(1), students.get(2)), (self.case, self.other)]:
                        active = original
                        old = RelationshipDialog(self.db, original, lambda: active is original)
                        new = RelationshipDialog(self.db, other, lambda: active is other)
                        pending = asyncio.Future()

                        async def read(method, kind):
                            if method == old.repo.get:
                                return await pending
                            return method(kind)

                        with patch('nicegui.run.io_bound', read):
                            loading = asyncio.create_task(old.load())
                            await asyncio.sleep(0)
                            active = other
                            await new.load()
                            pending.set_result(SimpleNamespace(data=family() if old.student else eco(), revision=1))
                            await loading
                        self.assertIsNone(old.editor)
                        self.assertIsNone(old.graph)
                        self.assertFalse(new.editor.data.nodes)
                        self.assertFalse(new.dirty)
            finally:
                client.delete()
        asyncio.run(check())

    def test_screen_preserves_unsaved_changes_and_rejects_late_response(self):
        async def check():
            client = Client(ui.page('/case_map_test'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'), \
                        patch('nicegui.run.io_bound', immediate):
                    screen = RelationshipDialog(self.db, StudentRepository(self.db).get(1), lambda: True)
                    await screen.load()
                    with patch.object(screen, 'node') as add:
                        await screen.graph_action('add', dict(x=-230, y=140))
                        add.assert_called_once_with(position=(-220, 140))
                        await screen.graph_action('add', dict(x=99999, y=0))
                        add.assert_called_once()
                    screen.editor.put(Member(id='a', name='상담자 입력'))
                    screen.refresh()
                    frame = screen.graph.props['diagram']['frame']
                    screen.graph._on_move(SimpleNamespace(args=dict(frame=frame, key='a', dx=30, dy=20)))
                    self.assertTrue(screen.dirty)
                    with patch.object(screen, 'discard', AsyncMock(return_value=False)):
                        await screen.close()
                        self.assertTrue(screen.live())
                        self.assertEqual(screen.kind, 'genogram')
                    await screen.save()
                    self.assertFalse(screen.dirty)
                    self.assertEqual(self.repo.get('genogram').data.nodes[0].position, (40, 20))
                    screen.toggle_list()
                    self.assertTrue(screen.listing.visible)
                    self.assertTrue(screen.ready())
                    screen.toggle_list()
                    self.assertTrue(screen.view.visible)
                    self.assertIn('상담자 입력', screen.graph.props['diagram']['nodes'][0]['label'])
                    self.assertFalse(hasattr(screen, 'legacy'))
                    self.assertEqual(screen.graph.props['diagram']['nodes'][0]['symbol'], 'unknown')
                    self.assertFalse(screen.dirty)
                    screen.editor.put(Member(name='미저장'))
                    self.repo.save(family(), revision=1)
                    await screen.save()
                    self.assertTrue(screen.dirty)
                    self.assertIn('다른 창', screen.message.text)
                    screen.active = lambda: False
                    await screen.save()
                    self.assertEqual(self.repo.get('genogram').revision, 2)
            finally:
                client.delete()
        asyncio.run(check())
