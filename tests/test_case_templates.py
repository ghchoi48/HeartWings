"""STEP 11. 형식 교환, 개인 설정, 작성 당시 정의 및 v17 백업 호환."""

import json
from unittest import TestCase
from unittest.mock import patch

from maeumnarae.core import database as schema, live_database as live
from maeumnarae.core.case_models import CaseReportInput, report_search_text
from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository, CaseTemplateRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.case_management.report_render import render_html
from maeumnarae.services.case_management.templates import (
    BUILTINS, MAX_BYTES, TYPES, BlankTemplate, TemplateDraft, TemplateError, available_name, export_json, import_json,
)
from maeumnarae.services.data_management import backup_files, independent_backup, partial_backup, partial_backup_files
from maeumnarae.services.data_management.database_maintenance import soft_reset_database
from maeumnarae.services.data_management.restore_source import full_columns
from maeumnarae.views.journals.case_management.report_dialog import open_document
from tests.test_case_management import DatabaseTest, PASSWORD, seed, snapshot
from tests.test_report_engine import example


def sample(kind='intake', name='관찰 서식'):
    return BlankTemplate(kind=kind, name=name, description='개인 설명', sections=[
        dict(id='main', title='첫 면접', fields=[
            dict(id='student', label='학생', type='linked'),
            dict(id='choice', label='구분', type='single', choices=[dict(id='yes', label='직접')]),
            dict(id='note', label='비출력', type='multiline', printable=False, required=True, searchable=True,
                 show_when=dict(field_id='choice', equals='yes')),
            dict(id='body', label='관찰', type='rich_text'),
        ])])


class TemplateExchangeTests(TestCase):
    def test_builtins_and_engine_types_round_trip(self):
        forms = [*BUILTINS.values(), example().model_copy(update={'name': '입력 형식'})]
        self.assertEqual({f.type for form in forms for f in form.fields()}, set(TYPES))
        for form in forms:
            blank = BlankTemplate.from_form(form)
            content = export_json(blank)
            self.assertEqual(import_json(content), blank)
            self.assertNotIn(b'"default"', content)
            self.assertFalse(FormData.new(blank.form()).values)
            self.assertEqual(TemplateDraft(form.kind, blank).validate(), blank)

    def test_private_values_and_metadata_do_not_cross_boundary(self):
        original = sample().form('internal', 7)
        data = FormData.new(original, linked={'student': '가상학생표식'}).updated(
            dict(body='<p>실제값표식</p>', choice='yes', note='비밀표식'))
        with self.assertRaises(TemplateError):
            export_json(data)
        content = export_json(BlankTemplate.from_form(data.definition)).decode()
        for token in ['가상학생표식', '실제값표식', '비밀표식', 'internal', 'author', 'template_id', 'values']:
            self.assertNotIn(token, content)
        self.assertIn('실제값표식', render_html(data))
        self.assertIn('비밀표식', report_search_text(data))
        self.assertNotIn('비밀표식', render_html(data, show_empty=True))
        self.assertNotIn('비출력', render_html(data, show_empty=True))
        self.assertEqual(data.updated({'note': ''}).missing(), ('note',))
        self.assertFalse(data.updated({'choice': None, 'note': ''}).missing())

    def test_invalid_files_and_versions(self):
        data = export_json(sample())
        for content in [b'', b'\xff', b'[]', b'null', b'[' * 2000, b' ' * (MAX_BYTES+1),
                        data.replace(b'"version":1', b'"version":1,"version":1'),
                        data.replace(b'"version":1', b'"version":NaN'),
                        data.replace(b'"template":', b'"values":{},"template":')]:
            with self.assertRaises(TemplateError):
                import_json(content)
        for version in ('2', 'true', '1.0', '"1"'):
            with self.assertRaisesRegex(TemplateError, '버전'):
                import_json(data.replace(b'"version":1', f'"version":{version}'.encode()))

    def test_rejects_html_bad_types_expression_and_invalid_reference(self):
        for change in [
            dict(label='<img src=x>'), dict(hint='<script>bad()</script>'), dict(hint='\x00'),
            dict(type='script'), dict(type=['checkbox']), dict(required=1), dict(searchable='true'),
            dict(printable='false'), dict(default='학생표식'), dict(default=None), dict(values={}),
            dict(show_when='run()'), dict(show_when=dict(field_id='choice', equals='yes', code='x')),
            dict(show_when=dict(field_id='choice', equals='no')), dict(show_when=dict(field_id='body', equals=True)),
            dict(show_when=dict(field_id='note', equals=True)), dict(id='choice'), dict(order=1),
            dict(type='table', columns=[dict(id='x', label='<b>표</b>')]),
            dict(type='scale', minimum=3, maximum=2), dict(type='number', minimum=False),
        ]:
            obj = json.loads(export_json(sample()))
            obj['template']['sections'][0]['fields'][2].update(change)
            with self.subTest(change=change), self.assertRaises(TemplateError):
                import_json(json.dumps(obj).encode())

    def test_limits_and_duplicates(self):
        for count in [200, 201]:
            obj = json.loads(export_json(sample()))
            obj['template']['sections'][0]['fields'] = [
                dict(id=f'k{i}', type='text', label='항목') for i in range(count)]
            if count == 200:
                self.assertEqual(len(import_json(json.dumps(obj).encode()).sections[0].fields), 200)
            else:
                with self.assertRaises(TemplateError):
                    import_json(json.dumps(obj).encode())
        name = '서' * 200
        copy = available_name(name, [name])
        self.assertEqual(len(copy), 200)
        self.assertNotIn(available_name(name, [name, copy]), [name, copy])

    def test_reordering_deletion_keeps_ids_and_protects_conditions(self):
        draft = TemplateDraft('intake', sample())
        fields = draft.sections[0]['fields']
        self.assertTrue(draft.referenced(fields[1], fields[1]['choices'][0]))
        with self.assertRaises(TemplateError):
            draft.move(fields, 1, fields, 3)
        with self.assertRaises(TemplateError):
            draft.remove(fields, fields[1])
        self.assertEqual(draft.validate(), sample())
        draft.move(fields, 3, fields, 0)
        draft.remove(fields, fields[1])
        fields[1]['choices'][0]['label'] = '수정됨'
        self.assertEqual([f.id for f in draft.validate().form().fields()], ['body', 'choice', 'note'])


class TemplateStorageTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.repo = CaseTemplateRepository(self.db)
        self.student = StudentRepository(self.db).get(1)
        self.case = CaseRepository(self.db).summaries(1)[0]

    def test_separate_defaults_conflicts_deletion_and_readonly_builtin(self):
        first = self.repo.save(sample().as_input())
        second = self.repo.save(sample(name='다른 서식').as_input())
        closing = self.repo.save(sample(kind='closing').as_input())
        self.repo.set_default('intake', first)
        self.repo.set_default('closing', closing)
        self.repo.set_default('intake', second)
        self.assertEqual(self.repo.default('closing').template_id, closing.template_id)
        self.assertEqual(self.repo.default('intake').template_id, second.template_id)
        self.repo.save(first.model_copy(update={'name': '다른 이름'}), version=1)
        with self.assertRaises(ConflictError):
            self.repo.set_default('intake', first)
        self.assertEqual(self.repo.default('intake').template_id, second.template_id)
        with self.assertRaises(ConflictError):
            self.repo.save(second, version=0)
        with self.assertRaises(ConflictError):
            self.repo.save(sample(name=second.name).as_input())
        with self.assertRaises(ValueError):
            self.repo.save(sample().as_input('school.intake'))
        self.repo.set_default('closing', None)
        self.assertIsNone(self.repo.default('closing'))
        self.repo.delete(second.template_id, 1)
        self.assertEqual(open_document(self.db, self.case, 'intake', self.student).data.definition, BUILTINS['intake'])
        self.db.lock()
        with self.assertRaises(DatabaseError):
            self.repo.list()

    def test_snapshot_and_handover(self):
        record = self.repo.save(sample().as_input())
        self.repo.set_default('intake', record)
        editor = open_document(self.db, self.case, 'intake', self.student)
        self.assertIn(self.student.name, editor.data.values['student'])
        reports = CaseReportRepository(self.db, self.case)
        data = editor.data.updated(dict(body='기존 본문', choice='yes', note='보존됨'))
        reports.save(CaseReportInput.from_form(data))
        new = self.repo.save(BlankTemplate.from_form(BUILTINS['intake']).as_input(record.template_id), version=1)
        self.assertEqual(new.template_version, 2)
        self.assertEqual(open_document(self.db, None, 'intake', self.student).data.definition, new.form())
        self.assertEqual(open_document(self.db, self.case, 'intake', self.student).data, data)
        self.repo.delete(new.template_id, 2)
        self.repo.save(sample().as_input())
        soft_reset_database(self.db, '후임자')
        db = self.open(create=False)
        self.assertFalse(CaseTemplateRepository(db).list())
        reopened = open_document(db, self.case, 'intake', self.student)
        self.assertEqual(reopened.data, data)
        reopened.switch('structured')
        reopened.update(dict(body='추가 작성'))
        saved = CaseReportRepository(db, self.case).save(reopened.for_save(), revision=1)
        self.assertEqual(saved.data.definition, record.form())
        self.assertEqual(saved.data.values['note'], '보존됨')

    def test_partial_and_full_restore(self):
        item = self.repo.save(sample().as_input())
        self.repo.set_default('intake', item)
        report = CaseReportInput.from_form(FormData.new(item.form()).updated(dict(body='상담기록')))
        CaseReportRepository(self.db, self.case).save(report)
        for kind in ('personal', 'counseling_school', 'full'):
            target = live.open_live_database(PASSWORD, self.root / kind / 'test.db', create=True,
                                             recovery_material=live.issue_recovery_material(PASSWORD))
            self.addCleanup(target.lock)
            seed(target)
            other = CaseTemplateRepository(target).save(sample(name='대상').as_input())
            before = snapshot(target, ['case_templates'])
            path = independent_backup.create(self.db, self.root / f'{kind}.mnbak', PASSWORD, kind=kind)
            plan = backup_files.prepare_restore(target, path, PASSWORD, expected_kind=kind)
            backup_files.apply_restore(target, plan, current_password=PASSWORD)
            db = self.open(kind, create=False)
            self.integrity(db)
            self.assertEqual(snapshot(db, ['case_templates']), before if kind == 'counseling_school'
                             else snapshot(self.db, ['case_templates']))
            restored = CaseTemplateRepository(db)
            if kind == 'counseling_school':
                self.assertEqual(restored.list(), [other])
            else:
                self.assertEqual(restored.default('intake').description, '개인 설명')
            case = CaseRepository(db).summaries(1)[0]
            original = CaseReportRepository(db, case).get('intake', 'structured')
            if kind == 'personal':
                self.assertIsNone(original)
            else:
                self.assertEqual(original.data, report.data)

    def test_v17_open_and_restore_both_partial_formats(self):
        ddl = tuple(sql for sql in schema.SCHEMA if sql not in (*schema.TEMPLATE_SCHEMA, *schema.DIAGRAM_SCHEMA))
        old_template = BlankTemplate.from_form(BUILTINS['intake'])
        with patch.multiple(schema, SCHEMA=ddl, SCHEMA_VERSION=17), patch.object(live, 'SCHEMA_VERSION', 17), \
                patch.multiple(partial_backup, SCHEMA_VERSION=17, COLUMNS=full_columns(17)), \
                patch.object(partial_backup_files, 'SCHEMA_VERSION', 17):
            old = self.open('old', legacy=True)
            seed(old)
            with old.session(write=True) as con:
                con.execute("""INSERT INTO case_templates SELECT 'old','intake','구형',3,1,?,created_at,updated_at,
                            author FROM counseling_cases WHERE id=1""",
                            (json.dumps(old_template.model_dump(mode='json')['sections']),))
            before = snapshot(old)
            path = backup_files.create_local_backup(old, kind='personal')
            packed = self.root / 'old-personal.db'
            packed.write_bytes(partial_backup.create_partial_backup(old, 'personal'))
            old.lock()

        def check(db):
            self.integrity(db)
            item, = CaseTemplateRepository(db).list()
            self.assertEqual((item.description, item.is_default, item.template_version), ('', 0, 3))
            self.assertEqual(item.form().sections, old_template.sections)
        for source in [old.path, path, packed]:
            plan = backup_files.prepare_restore(self.db, source, PASSWORD,
                                                expected_kind='full' if source == old.path else 'personal')
            try:
                check(plan.candidate)
            finally:
                plan.close()
        upgraded = self.open('old', create=False, legacy=True)
        check(upgraded)
        self.assertEqual(snapshot(upgraded), before)

    def test_v17_keyslot_upgrade_and_rollback(self):
        ddl = tuple(sql for sql in schema.SCHEMA if sql not in (*schema.TEMPLATE_SCHEMA, *schema.DIAGRAM_SCHEMA))
        with patch.multiple(schema, SCHEMA=ddl, SCHEMA_VERSION=17), patch.object(live, 'SCHEMA_VERSION', 17):
            old = self.open('rollback')
            seed(old)
            before = snapshot(old)
            binding = old._binding
        with patch.object(schema, 'TEMPLATE_SCHEMA', (*schema.TEMPLATE_SCHEMA, schema.TEMPLATE_SCHEMA[0])):
            with self.assertRaises(DatabaseError):
                old.initialize()
        with patch.object(schema, 'SCHEMA_VERSION', 17), old.session() as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], 17)
            self.assertNotIn('description', [row[1] for row in con.execute('PRAGMA table_info(case_templates)')])
        old.lock()
        upgraded = self.open('rollback', create=False)
        self.assertEqual(upgraded._binding, binding)
        self.assertEqual(snapshot(upgraded), before)
        self.integrity(upgraded)
        self.assertFalse(CaseTemplateRepository(upgraded).list())
