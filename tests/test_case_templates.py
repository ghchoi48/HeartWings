"""STEP 11. 형식 교환, 개인 설정, 작성 당시 정의 및 백업 호환."""

import json
from unittest import TestCase

from maeumnarae.core import live_database as live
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
from maeumnarae.services.data_management import backup_files, independent_backup
from maeumnarae.services.data_management.database_maintenance import soft_reset_database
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
    def test_library_search_guides_and_independent_roles(self):
        from maeumnarae.services.case_management.report_guides import GUIDES, guides_for
        from maeumnarae.services.case_management.report_roles import roles_for
        from maeumnarae.services.case_management.template_library import ENTRIES, library_fields

        self.assertEqual(len({e.category for e in ENTRIES}), 9)
        self.assertTrue(all(e.description for e in ENTRIES))
        concern, = [e for e in ENTRIES if e.matches('접수면접', '주호소')]
        self.assertFalse(concern.matches('기본 정보', '주호소'))
        for kind in BUILTINS:
            draft = TemplateDraft(kind)
            draft.pin_sections()
            draft.data['name'] = '라이브러리 시험'
            section = draft.sections[-1]
            entries = list(ENTRIES)
            added = library_fields(draft, section, entries)
            section['fields'].extend(added)
            again = library_fields(draft, section, entries)
            self.assertFalse(any('role' in f for f in again))
            section['fields'].extend(again)
            self.assertEqual(len({f['id'] for f in added + again}), 2 * len(entries))
            self.assertFalse(any('default' in f or 'show_when' in f for f in added))
            key = added[entries.index(concern)]['id']
            added[entries.index(concern)]['label'] = '이름 변경'
            form = import_json(export_json(draft.validate())).form()
            roles = roles_for(form)
            self.assertEqual(guides_for(form, roles)[key], GUIDES['intake']['presenting_problem'])
            if kind == 'formulation':
                self.assertEqual(roles['goals'], added[next(i for i, e in enumerate(entries)
                                                          if e.label == '상담 목표')]['id'])
            if draft.fixed_count:
                with self.assertRaises(TemplateError):
                    library_fields(draft, draft.sections[0], entries)

    def test_duplicate_section_remaps_only_internal_conditions_and_slots(self):
        draft = TemplateDraft('formulation')
        draft.data['name'] = '복제 시험'
        first = draft.sections[0]['fields'][0]
        first.update(type='single', choices=[dict(id='yes', label='선택')])
        source = draft.insert_section('method')
        method = source['fields'][0]
        role = method['role']
        key = method['initial_choice']
        external = dict(field_id=first['id'], equals='yes')
        source['show_when'] = external
        source['fields'].extend([
            dict(id='inner', label='내부', type='text', show_when=dict(field_id=method['id'], equals=key)),
            dict(id='outer', label='외부', type='text', show_when=external),
            dict(id='table', label='표', type='table', columns=[dict(id='yes', label='열')]),
        ])
        downstream = draft.insert_section('integrated')
        original = draft.validate()
        copy = draft.duplicate(source)
        draft.sections.insert(2, copy)
        cloned, inner, outer, table = copy['fields']
        self.assertNotIn('role', cloned)
        self.assertEqual(method['role'], role)
        self.assertEqual(downstream['show_when']['field_id'], method['id'])
        self.assertEqual(copy['show_when'], external)
        self.assertEqual(outer['show_when'], external)
        self.assertNotEqual(table['columns'][0]['id'], 'yes')
        self.assertNotEqual(cloned['initial_choice'], key)
        self.assertEqual(inner['show_when'], dict(field_id=cloned['id'], equals=cloned['initial_choice']))
        self.assertTrue({v['id'] for v in cloned['choices']}.isdisjoint(v['id'] for v in method['choices']))
        self.assertEqual(draft.validate().sections[1], original.sections[1])
        self.assertEqual(draft.validate().sections[3], original.sections[2])

    def test_template_history_session_limits_and_rejected_edits(self):
        from maeumnarae.services.case_management.template_history import TemplateHistory

        draft = TemplateDraft('intake', sample())
        history = TemplateHistory(draft)
        history.MAX_STEPS = 3
        for i in range(6):
            with history.edit(None):
                draft.data['name'] = str(i)
        self.assertEqual(len(history.past), 3)
        history.restore(None)
        self.assertEqual(draft.data['name'], '4')
        fields = draft.sections[0]['fields']
        with self.assertRaises(TemplateError), history.edit(None):
            draft.remove(fields, fields[1])
        history.restore(None, redo=True)
        self.assertEqual(draft.data['name'], '5')
        self.assertFalse(TemplateHistory(draft).past)
        history.MAX_BYTES = len(history.snapshot(None)[0])
        with history.edit(None):
            draft.data['name'] = '변경'
        self.assertEqual(len(history.past), 1)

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

    def test_fixed_sections_remain_first_and_read_only(self):
        for kind, titles in [('intake', ['기본 정보']), ('closing', ['기본 정보', '상담 진행 현황']), ('formulation', [])]:
            draft = TemplateDraft(kind)
            draft.pin_sections()
            draft.data['name'] = '고정 영역 확인'
            self.assertEqual([s['title'] for s in draft.sections[:-1]], titles)
            editable = draft.sections[-1]
            self.assertFalse(draft.is_fixed(editable))
            original = draft.validate()
            for index, section in enumerate(draft.sections[:-1]):
                self.assertTrue(draft.is_fixed(section))
                fields = section['fields']
                self.assertTrue(all(draft.is_fixed(f) for f in fields))
                with self.assertRaises(TemplateError):
                    draft.insert_section(section['id'])
                with self.assertRaises(TemplateError):
                    draft.remove(draft.sections, section)
                with self.assertRaises(TemplateError):
                    draft.remove(fields, fields[0])
                with self.assertRaises(TemplateError):
                    draft.duplicate(fields[0])
                with self.assertRaises(TemplateError):
                    draft.move(draft.sections, len(titles), draft.sections, index)
                with self.assertRaises(TemplateError):
                    draft.move(editable['fields'], 0, fields, 0)
                with self.assertRaises(TemplateError):
                    draft.move(fields, 0, editable['fields'], 0)
                self.assertEqual(draft.validate(), original)
            if titles:
                draft.sections[0]['fields'][0]['label'] = '바꾼 이름'
                with self.assertRaises(TemplateError):
                    draft.validate()

    def test_fixed_sections_preserve_custom_fields_after_reopening(self):
        for kind in ('intake', 'closing'):
            draft = TemplateDraft(kind, BlankTemplate.from_form(BUILTINS[kind]))
            draft.sections[0]['fields'].append(dict(id='extra', type='text', label='추가 항목'))
            draft.sections.reverse()
            draft.pin_sections()
            self.assertEqual(draft.sections[0]['title'], '기본 정보')
            extra, = [f for f in draft.fields() if f['id'] == 'extra']
            self.assertFalse(draft.is_fixed(extra))
            saved = draft.validate()
            reopened = TemplateDraft(kind, import_json(export_json(saved)))
            reopened.pin_sections()
            self.assertEqual(reopened.validate(), saved)

    def test_rebuild_all_sections_with_new_ids(self):
        from maeumnarae.services.case_management.formulation import goal_candidate
        from maeumnarae.services.case_management.formulation_diagram import diagram_for
        from maeumnarae.services.case_management.intake import detail_ids
        from maeumnarae.services.case_management.report_roles import roles_for

        for kind, original in BUILTINS.items():
            draft = TemplateDraft(kind)
            draft.data['name'] = '직접 만든 서식'
            draft.sections.clear()
            for section in original.sections:
                draft.insert_section(section.id)
            form = import_json(export_json(draft.validate())).form()
            self.assertEqual([f.label for f in original.fields()], [f.label for f in form.fields()])
            self.assertTrue({f.id for f in original.fields()}.isdisjoint(f.id for f in form.fields()))
            roles = roles_for(form)
            self.assertEqual(roles.keys(), roles_for(original).keys())
            data = FormData.new(form)
            if kind == 'intake':
                self.assertEqual(len(detail_ids(data)), len(detail_ids(FormData.new(original))))
            elif kind == 'formulation':
                self.assertEqual(data.values[roles['approach']], 'integrated')
                for key in ('integrated', 'five_p', 'cbt', 'free'):
                    updated = data.updated({roles['approach']: key})
                    base = FormData.new(original).updated({'approach': key})
                    self.assertEqual([s.title for s, _ in updated.visible_sections()],
                                     [s.title for s, _ in base.visible_sections()])
                data = data.updated({roles['goals']: '목표 문구'})
                self.assertEqual(goal_candidate(data), (roles['goals'], '목표 문구'))
                self.assertIn('목표 문구', diagram_for(data).rows[0][0].text)
            else:
                data = data.updated({roles['concern_before']: '이전', roles['concern_after']: '이후',
                                     roles['outcomes']: [{'points': '첫 회기 = 3'}]})
                html = render_html(data)
                for text in ('closing-compare', '이전', '이후', 'closing-graph'):
                    self.assertIn(text, html)

    def test_section_condition_and_duplicate_links(self):
        draft = TemplateDraft('formulation')
        draft.sections.clear()
        draft.data['name'] = '섹션 연결'
        source = draft.insert_section('method')['fields'][0]
        section = draft.insert_section('integrated')
        self.assertTrue(draft.referenced(source, source['choices'][0]))
        with self.assertRaises(TemplateError):
            draft.move(draft.sections, 0, draft.sections, 1)
        draft.set_slot(source, source['choices'][0], 'new_choice')
        self.assertEqual(section['show_when']['equals'], 'new_choice')
        self.assertEqual(source['initial_choice'], 'new_choice')
        self.assertEqual(len(list(FormData.new(draft.validate().form()).visible_sections())), 2)
        draft = TemplateDraft('intake', sample())
        with self.assertRaises(TemplateError):
            draft.duplicate(draft.sections[0])
        draft.sections[0]['fields'].pop(0)
        copy = draft.duplicate(draft.sections[0])
        draft.sections.append(copy)
        self.assertEqual(copy['fields'][1]['show_when']['field_id'], copy['fields'][0]['id'])
        draft.validate()

    def test_dropdown_preserves_choices_and_conditions(self):
        from nicegui import ui
        from maeumnarae.views.journals.case_management.report_fields import ReportFields

        draft = TemplateDraft('intake', sample())
        self.assertNotIn(b'"dropdown"', export_json(draft.validate()))
        draft.sections[0]['fields'].pop()  # 이 테스트에서는 서식 있는 글 편집기가 필요하지 않다.
        choice = draft.fields()[1]
        choice['dropdown'] = True
        restored = import_json(export_json(draft.validate()))
        data = FormData.new(restored.form())
        with ui.column() as container:
            try:
                view = ReportFields(data)
                control = view.controls['choice']
                self.assertIsInstance(control, ui.select)
                self.assertFalse(view.groups['note'].visible)
                control.set_value('yes')
                self.assertTrue(view.groups['note'].visible)
                self.assertEqual(view.changes(), {'choice': 'yes'})
                control.set_value(None)
                self.assertFalse(view.groups['note'].visible)
            finally:
                container.delete()
        choice['type'] = 'multiple'
        with self.assertRaises(TemplateError):
            draft.validate()

    def test_scale_step_round_trip_and_validation(self):
        draft = TemplateDraft('intake')
        draft.data['name'] = '선형 배율'
        field = draft.fields()[0]
        field.update(type='scale', minimum=1, maximum=9)
        self.assertNotIn(b'"step"', export_json(draft.validate()))
        field['step'] = 2
        restored = import_json(export_json(draft.validate()))
        data = FormData.new(restored.form())
        self.assertEqual(restored.sections[0].fields[0].step, 2)
        for score in (1, 3, 9):
            self.assertEqual(data.updated({field['id']: score}).values[field['id']], score)
        with self.assertRaises(ValueError):
            data.updated({field['id']: 4})
        for step in (0, -1, 1.5, 3):
            field['step'] = step
            with self.assertRaises(TemplateError):
                draft.validate()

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

    def test_duplicate_save_reopen_preserves_snapshot_and_version(self):
        record = self.repo.save(sample().as_input())
        reports = CaseReportRepository(self.db, self.case)
        data = FormData.new(record.form()).updated(dict(choice='yes', note='기존 내용'))
        reports.save(CaseReportInput.from_form(data))
        draft = TemplateDraft('intake', BlankTemplate.from_form(record.form()))
        draft.pin_sections()
        section = draft.sections[-1]
        section['fields'][0]['initial_choice'] = 'yes'
        section['fields'][0]['dropdown'] = True
        copy = draft.duplicate(section)
        draft.sections.append(copy)
        changed = draft.validate()
        self.repo.save(changed.as_input(record.template_id), version=1)
        saved, = self.repo.list()
        self.assertEqual(saved.template_version, 2)
        reopened = TemplateDraft('intake', BlankTemplate.from_form(saved.form(), include_initial=True))
        reopened.pin_sections()
        self.assertEqual(reopened.validate().sections, changed.sections)
        self.assertEqual(reports.get('intake', 'structured').data, data)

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

    def test_default_template_after_upgrade_and_local_backup(self):
        source = self.upgraded_v11()
        repo = CaseTemplateRepository(source)
        record = repo.save(sample().as_input())
        repo.set_default('intake', record)
        self.check_local_backups(source, self.db, 'personal', ['case_templates'])
        source.lock()
        db = self.open('v11', create=False, legacy=True)
        default = CaseTemplateRepository(db).default('intake')
        self.assertEqual(default.description, '개인 설명')
        self.assertEqual(default.form().sections, record.form().sections)
