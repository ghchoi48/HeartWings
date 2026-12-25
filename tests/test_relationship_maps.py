"""STEP 13-B · 합성 자료로 두 도식의 편집·소유·복원 및 실제 PDF 출력을 검사한다."""

import asyncio
from contextlib import closing, nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from nicegui import Client, ui
import pypdfium2 as pdfium

from maeumnarae.core import database as schema, live_database as live
from maeumnarae.core.case_models import CaseReportInput
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.core.relationship_maps import (
    CENTER, RESOURCES, Ecomap, FamilyLink, Genogram, Member, Resource, ResourceLink,
)
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.journals.diagram_repo import DiagramRepository
from maeumnarae.repositories.reports.case_print_repo import CasePrintRepository
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.repositories.shared.deletion_repo import DeletionRepository
from maeumnarae.services.case_management.intake import INTAKE
from maeumnarae.services.case_management.relationship_maps import MapEditor, intake_rows, names, positions, scene
from maeumnarae.services.data_management import (
    backup_files, independent_backup, partial_backup, partial_backup_files,
)
from maeumnarae.services.data_management.restore_source import full_columns
from maeumnarae.services.reports.case_pdf import build_case_pdf
from maeumnarae.services.reports.case_print_models import CasePrintRequest
from maeumnarae.views.journals.case_management.relationship_canvas import svg
from maeumnarae.views.journals.case_management.relationship_dialog import RelationshipDialog
from tests.test_case_management import DatabaseTest, LEGACY_TABLES, PASSWORD, seed, snapshot
from tests.test_report_screen import immediate


def family():
    return Genogram(nodes=[
        Member(id='a', name='가족표식', life='deceased', symbol='male', generation=1, characteristics='특성표식'),
        Member(id='b', name='가족표식', generation=1, cohabitation='동거표식', memo='메모표식'),
        Member(id='c', name='내담표식', generation=2, relationship='관계표식', position=(10, 300))],
        links=[FamilyLink(start='a', end='b', kind='separated', quality='distant'),
               FamilyLink(start='a', end='c', kind='parent', quality='conflict'),
               FamilyLink(start='b', end='c', kind='parent', quality='close')], client='c')


def eco():
    return Ecomap(center='family', nodes=[
        Resource(id=key, name=f'기관표식{i}', category=key, memo='자원메모') for i, key in enumerate(RESOURCES)
    ], links=[ResourceLink(start=CENTER, end='school', direction='both', strength='strong', kind='support'),
              ResourceLink(start='friend', end=CENTER, direction='reverse', strength='weak', kind='conflict')])


class MapTests(TestCase):
    def test_unknown_intake_same_names_no_inference_or_merge(self):
        form = FormData.new(INTAKE).updated(dict(family_members=[
            dict(member='같은명', relationship='부', cohabitation='비동거', characteristics='사망, 갈등'),
            {}, dict(member='같은명', relationship='모'), dict(relationship='관계 미상')]))
        rows = intake_rows(SimpleNamespace(data=form, revision=7))
        self.assertEqual([r.source for r in rows], [(7, 1), (7, 3), (7, 4)])
        edit = MapEditor(Genogram())
        edit.append_rows(rows)
        self.assertEqual((edit.data.client, edit.data.links), (None, ()))
        self.assertEqual(len(set(names(edit.data).values())), 3)
        member = edit.data.nodes[0]
        self.assertEqual((member.symbol, member.generation, member.life), ('unknown', None, 'unknown'))
        self.assertEqual((member.cohabitation, member.characteristics), ('비동거', '사망, 갈등'))
        with self.assertRaises(ValueError):
            edit.append_rows(intake_rows(SimpleNamespace(data=form, revision=7)))
        custom = INTAKE.model_copy(update={'template_id': 'user.copy'})
        self.assertFalse(intake_rows(SimpleNamespace(data=form.model_copy(update={'definition': custom}))))
        self.assertFalse(intake_rows(SimpleNamespace(data=None)))
        resources = MapEditor(Ecomap())
        resources.append_rows(rows)
        self.assertEqual(resources.data.nodes[1].category, 'family')
        self.assertFalse(resources.data.links)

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
        points, wires, width, height = scene(graph)
        self.assertGreater(len(wires[0].path), 2)
        x, y = wires[0].caption
        self.assertTrue(0 < x < width and 0 < y < height)
        self.assertLess(y, points['b'][1] - 48)
        edit = MapEditor(eco())
        edit.move('school', 600, 10)
        points, _, width, height = scene(edit.data)
        self.assertEqual(points[CENTER], (width/2, height/2))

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
        edit.put(Member(name='<svg/onload=bad>', memo='메모표식'))
        raw = svg(edit.data)
        self.assertIn('&lt;svg', raw)
        self.assertNotIn('<svg/onload', raw)
        self.assertNotIn('메모표식', raw)
        points, wires, width, height = scene(eco())
        self.assertEqual(len(set(points.values())), len(RESOURCES) + 1)
        self.assertTrue(all(78 < x < width-78 and 48 < y < height-48 for x,y in points.values()))
        self.assertEqual((wires[0].forward, wires[0].reverse), (True, True))
        self.assertEqual((wires[1].forward, wires[1].reverse), (False, True))
        self.assertGreater(wires[0].width, wires[1].width)
        self.assertTrue(wires[1].dashed)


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
        tables = (*LEGACY_TABLES, 'case_reports', 'case_report_versions')
        before = snapshot(self.db, tables)
        edit = MapEditor(Genogram())
        edit.append_rows(intake_rows(report))
        edit.put(Member(name='수동 입력', memo='비밀메모'))
        saved = self.repo.save(edit.data, revision=0)
        self.assertEqual(snapshot(self.db, tables), before)
        changed = report.data.updated(dict(family_members=[dict(member='수정표식')]))
        updated = self.reports.save(CaseReportInput.from_form(changed), revision=1)
        self.assertEqual(self.repo.get('genogram'), saved)
        edit.append_rows(intake_rows(updated))
        self.assertEqual([n.name for n in edit.data.nodes], ['가족표식', '수동 입력', '수정표식'])
        edit.remove(edit.data.nodes[0].id)
        self.repo.save(edit.data, revision=1)
        self.assertEqual(self.reports.get('intake','structured'), updated)
        self.reports.save(CaseReportInput.from_form(changed.updated(dict(family_members=[]))), revision=2)
        self.assertEqual(self.repo.get('genogram').data, edit.data)
        self.assertEqual(snapshot(self.db), {k:before[k] for k in LEGACY_TABLES})

    def test_conflict_lock_owner_delete_and_damaged_original(self):
        saved = self.repo.save(family(), revision=0)
        saved_eco = self.repo.save(eco(), revision=0)
        self.assertIsNone(DiagramRepository(self.db, self.other).get('genogram'))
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
            con.execute("""UPDATE case_diagrams SET data_json='{"version":2}' WHERE kind='genogram'""")
        with self.assertRaises(DatabaseError):
            self.repo.save(Genogram(), revision=1)
        with self.assertRaises(DatabaseError):
            self.repo.get('genogram')
        self.assertEqual(self.repo.get('ecomap'), saved_eco)
        DeletionRepository(self.db).delete('case', self.case.id)
        self.assertFalse(snapshot(self.db,['case_diagrams'])['case_diagrams'])
        with self.assertRaises(NotFoundError):
            self.repo.get('ecomap')
        self.db.lock()
        with self.assertRaises(DatabaseError):
            self.repo.get('genogram')

    def test_search_encrypted_reopen_and_partial_restore_scopes(self):
        saved = self.repo.save(family(), revision=0)
        self.repo.save(eco(), revision=0)
        SearchRepository(self.db).rebuild()
        self.assertFalse(SearchRepository(self.db).search('메모표식'))
        self.db.lock()
        reopened = self.open(create=False)
        self.assertEqual(DiagramRepository(reopened, self.case).get('genogram'), saved)
        expected = snapshot(reopened, ['case_diagrams'])
        for kind in ('full', 'personal', 'counseling_school'):
            with self.subTest(kind=kind):
                target = live.open_live_database(PASSWORD, self.root / kind / 'test.db', create=True,
                                                 recovery_material=live.issue_recovery_material(PASSWORD))
                self.addCleanup(target.lock)
                seed(target)
                case = CaseRepository(target).summaries(1)[1]
                DiagramRepository(target, case).save(Genogram(nodes=[Member(name='대상')]), revision=0)
                before = snapshot(target, ['case_diagrams'])
                path = independent_backup.create(reopened, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
                plan = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
                backup_files.apply_restore(target, plan, current_password=PASSWORD)
                restored = self.open(kind, create=False)
                self.integrity(restored)
                self.assertEqual(snapshot(restored, ['case_diagrams']), before if kind == 'personal' else expected)
        for path in self.root.rglob('*'):
            if path.is_file():
                self.assertNotIn('메모표식'.encode(), path.read_bytes())

    def test_upgrade_v18_keyslot_rollback_and_legacy_backups(self):
        ddl = tuple(sql for sql in schema.SCHEMA if sql not in schema.DIAGRAM_SCHEMA)
        with patch.multiple(schema, SCHEMA=ddl, SCHEMA_VERSION=18), patch.object(live,'SCHEMA_VERSION',18), \
                patch.multiple(partial_backup, SCHEMA_VERSION=18, COLUMNS=full_columns(18)), \
                patch.object(partial_backup_files,'SCHEMA_VERSION',18):
            old = self.open('old', legacy=True)
            bound = self.open('bound')
            seed(old)
            seed(bound)
            original = snapshot(old)
            baseline = snapshot(bound)
            streamed = backup_files.create_local_backup(old, kind='counseling_school')
            packed = self.root / 'partial.db'
            packed.write_bytes(partial_backup.create_partial_backup(old, 'counseling_school'))
            old.lock()
        with patch.object(schema, 'DIAGRAM_SCHEMA', (*schema.DIAGRAM_SCHEMA, schema.DIAGRAM_SCHEMA[0])):
            with self.assertRaises(DatabaseError):
                bound.initialize()
        with patch.object(schema,'SCHEMA_VERSION',18), bound.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], 18)
            self.assertFalse(con.execute('PRAGMA table_info(case_diagrams)').fetchall())
        bound.lock()
        upgraded = self.open('bound', create=False)
        self.integrity(upgraded)
        self.assertEqual(snapshot(upgraded), baseline)
        self.repo.save(family(), revision=0)
        for source in [old.path, streamed, packed]:
            plan = backup_files.prepare_restore(self.db, source, PASSWORD,
                                                expected_kind='full' if source == old.path else 'counseling_school')
            try:
                self.integrity(plan.candidate)
                self.assertEqual(snapshot(plan.candidate), original)
                self.assertFalse(snapshot(plan.candidate,['case_diagrams'])['case_diagrams'])
            finally:
                plan.close()
        legacy = self.open('old', create=False, legacy=True)
        self.integrity(legacy)
        self.assertEqual(snapshot(legacy), original)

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

    def test_long_label_and_manual_position_keep_full_printed_details(self):
        self.repo.save(Genogram(nodes=[Member(name='긴' * 3100 + '마지막', position=(-29000, 800)),
                                       Member(name='다른끝', position=(25000, 0))]), revision=0)
        text = ''.join(self.printed(target='genogram').splitlines())
        self.assertIn('마지막', text)
        self.assertIn('다른끝', text)
        self.assertGreaterEqual(text.count('긴'), 3100)

    def test_screen_preserves_unsaved_changes_and_rejects_late_response(self):
        async def check():
            client = Client(ui.page('/case_map_test'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()), patch('nicegui.ui.timer'), \
                        patch('nicegui.run.io_bound', immediate):
                    screen = RelationshipDialog(self.db, self.case, lambda: True)
                    await screen.load()
                    screen.editor.put(Member(id='a', name='상담자 입력'))
                    screen.interact(SimpleNamespace(args=dict(key='a', dx=30, dy=20)))
                    self.assertTrue(screen.dirty)
                    with patch.object(screen, 'discard', AsyncMock(return_value=False)):
                        await screen.load('ecomap')
                        self.assertEqual(screen.kind, 'genogram')
                    await screen.save()
                    self.assertFalse(screen.dirty)
                    self.assertEqual(self.repo.get('genogram').data.nodes[0].position, (30,20))
                    screen.toggle_mask()
                    self.assertNotIn('상담자 입력', screen.tree.content)
                    self.assertFalse(screen.ready())
                    self.assertFalse(screen.title.visible)
                    screen.toggle_list()
                    self.assertTrue(screen.listing.visible)
                    screen.toggle_mask()
                    self.assertIn('상담자 입력', screen.tree.content)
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
