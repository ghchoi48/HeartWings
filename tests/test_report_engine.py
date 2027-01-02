"""3단계 공통 엔진. 실제 문서 서식이나 학생 정보 없이 모든 유형을 쓰는 예제."""

import asyncio
import json
from unittest import TestCase
from unittest.mock import patch

from maeumnarae.core.case_models import (
    HTML_FIELDS, REPORT_BODY, CaseReportInput, CaseTemplateInput, decode_json, report_search_text,
)
from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.models import CounselingCaseInput
from maeumnarae.core.report_forms import FormData, FormField, ReportForm
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository, CaseTemplateRepository, ReportReadError
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.services.case_management.report_editor import ReportEditor
from maeumnarae.services.case_management.report_render import render_html
from maeumnarae.services.data_management import backup_files as files
from tests.test_case_management import PASSWORD, DatabaseTest, report, seed, snapshot


def example(kind='intake', version=1):
    choices = [dict(id='a', label='첫 선택' if version == 1 else '바뀐 선택'), dict(id='b', label='둘째 선택')]
    fields = [
        dict(id='title', type='text', label='제목' if version == 1 else '새 제목', max_length=10,
             required=True, default='  기본  ', hint='작성안내표식'),
        dict(id='method', type='single', label='선택', choices=choices, default='a', searchable=True),
        dict(id='tags', type='multiple', label='복수', choices=choices, show_when=dict(field_id='method', equals='a')),
        dict(id='detail', type='multiline', label='세부기록', show_when=dict(field_id='tags', equals='b'),
             searchable=True, required=True),
        dict(id='body', type='rich_text', label='서식 본문', searchable=True, order=-1),
        dict(id='flag', type='checkbox', label='확인', required=True),
        dict(id='day', type='date', label='일자', show_when=dict(field_id='flag', equals=False)),
    ]
    rows = [
        dict(id='amount', type='number', label='수치', minimum=-5, maximum=10, searchable=True),
        dict(id='score', type='scale', label='척도', minimum=0, maximum=5, required=True),
        dict(id='entries', type='list', label='목록', searchable=True),
        dict(id='grid', type='table', label='표', columns=choices, searchable=True),
        dict(id='info', type='linked', label='자동 정보'),
    ]
    return ReportForm(template_id='example', template_version=version, kind=kind, name='연습 <서식>', sections=[
        dict(id='main', title='가 & 나', order=2, fields=fields),
        dict(id='rows', title='먼저 출력', order=1, fields=rows),
    ])


def filled(kind='intake'):
    return FormData.new(example(kind), linked={'info': '연동표식'}).updated({
        'tags': ['a', 'b'], 'detail': '조건부표식\r\n둘째 줄',
        'body': '<p onclick="bad()">서식<b>표식</b></p><script>숨은코드</script>'
                '<ul><li><a href="https://example.org/secret">링크</a></li></ul><img src="https://external.test">',
        'flag': False, 'day': '2024-02-29', 'amount': -1.25, 'score': 0,
        'entries': ['목록표식', '<b>문자</b>'], 'grid': [{'b': '표내용', 'a': '왼쪽'}, {'a': '셀 & 값'}],
    })


class FormTests(TestCase):
    def test_score_strings_preserve_existing_spacing_endings_and_unreadable_lines(self):
        from maeumnarae.services.case_management.report_scores import parse_scores, serialize_scores

        for text in ('1회기 = 0\n2회기 = 7', ' 1회기  =  +08 \r\n2회기=미평가\r\n',
                     '전 = 후 = -1\r둘째 = ', '1회기=0\n', ''):
            lines = parse_scores(text)
            self.assertIsNotNone(lines)
            self.assertEqual(serialize_scores((p, p.label, p.score) for p in lines), text)
        for text in ('잘 모르는 기존 원문', '1회기 = 0\n\n2회기 = 4', '첫날 = 모름', '= 1', '첫날 = 4.5'):
            self.assertIsNone(parse_scores(text))

    def test_score_bounds_and_graph_use_measurement_scale(self):
        from maeumnarae.services.case_management.closing_render import graph, graph_rows
        from maeumnarae.services.case_management.report_scores import score_bounds, score_error

        self.assertEqual(score_bounds('상담자 평가\n사용자 지정 범위 척도 · -5~5 · 방향'), (-5, 5))
        self.assertEqual(score_bounds('0~10점 척도'), (0, 10))
        self.assertEqual(score_bounds('달성 여부'), (0, 1))
        self.assertIsNone(score_bounds('판단 보류'))
        self.assertFalse(score_error('1회기', '0', (0, 10)))
        self.assertFalse(score_error('1회기', '', (0, 10)))
        self.assertTrue(score_error('', '0', None))
        self.assertTrue(score_error('1회기', '0', (1, 5)))
        self.assertTrue(score_error('1회기', '1.5', None))
        text = '1회기 = 0\n2회기 = 5\n3회기 = \n4회기 = 미평가'
        self.assertEqual([r[2] for r in graph_rows(text)], [0, 5, None, None])
        chart = graph(text, bounds=(0, 10), editing=True)
        self.assertIn('width:50.000%', chart)
        self.assertIn('<strong>0</strong>', chart)
        self.assertEqual(chart.count('미평가'), 2)
        self.assertIn('width:50.000%', graph('첫날 = 3', bounds=(1, 5)))
        self.assertNotIn('<script>', graph('<script> = 3', editing=True))

    def test_all_types_render_order_escaping_and_search(self):
        data = filled()
        self.assertEqual(data.missing(), ())
        html = render_html(data)
        for text in ('연습 &lt;서식&gt;', '가 &amp; 나', '  기본  ', '첫 선택', '둘째 선택', '아니요', '2024-02-29',
                     '조건부표식<br>둘째 줄', '<b>표식</b>', '<a href="https://example.org/secret"', '-1.25',
                     '0 (0~5)', '<li>목록표식</li>', '&lt;b&gt;문자&lt;/b&gt;', '<th>첫 선택</th>',
                     '<td>왼쪽</td><td>표내용</td>', '<td>셀 &amp; 값</td><td></td>', '연동표식'):
            self.assertIn(text, html)
        self.assertLess(html.index('먼저 출력'), html.index('가 &amp; 나'))
        self.assertLess(html.index('서식 본문'), html.index('제목'))
        for text in ('<script', 'onclick', 'external.test', '숨은코드', '작성안내표식'):
            self.assertNotIn(text, html)
        plain = report_search_text(data)
        for text in ('첫 선택', '조건부표식', '서식표식', '링크', '목록표식', '표내용', '-1.25'):
            self.assertIn(text, plain)
        for text in ('example.org', '숨은코드', '<b>표식', '연동표식', '작성안내표식', '기본', '2024-02-29'):
            self.assertNotIn(text, plain)

    def test_defaults_missing_and_partial_completion(self):
        data = FormData.new(example())
        self.assertEqual(data.values, {'title': '  기본  ', 'method': 'a'})
        self.assertEqual(data.missing(), ('score', 'flag'))
        self.assertNotIn('미입력', render_html(data))
        self.assertIn('미입력', render_html(data, show_empty=True))
        self.assertNotIn('세부기록', render_html(data, show_empty=True))
        self.assertEqual(CaseReportInput.from_form(data).data, data)
        data = data.updated({'score': 0, 'flag': False, 'title': None})
        self.assertEqual(data.missing(), ('title',))
        self.assertIsNone(REPORT_BODY.validate_python(decode_json(data.model_dump_json())).values['title'])
        self.assertEqual(data.updated({'title': '  '}).missing(), ('title',))
        self.assertTrue(FormField(id='x', type='rich_text', label='본문').empty('<p><br>&nbsp;</p>'))
        self.assertTrue(FormField(id='x', type='list', label='목록').empty((' ', '')))
        self.assertTrue(FormField(id='x', type='table', columns=[dict(id='a', label='열')], label='표').empty(({},)))
        CaseReportInput.from_form(data.updated({'title': '확인'}))

    def test_nested_visibility_retains_originals(self):
        data = filled()
        hidden = data.updated({'method': 'b', 'flag': True})
        self.assertEqual(hidden.missing(), ())
        for output in (render_html(hidden), render_html(hidden, show_empty=True), report_search_text(hidden)):
            for token in ('조건부표식', '세부기록', '2024-02-29', '복수'):
                self.assertNotIn(token, output)
        reopened = REPORT_BODY.validate_python(decode_json(hidden.model_dump_json()))
        self.assertEqual(reopened.updated({'method': 'a', 'flag': False}), data)
        self.assertEqual(hidden.updated({'detail': None}).missing(), ())
        self.assertEqual(data.updated({'detail': None}).missing(), ('detail',))

    def test_bad_types_ranges_and_linked_writes(self):
        data = FormData.new(example())
        for key, bad in {
            'title': ('a\nb', '가' * 11, 2), 'method': ('없음', ['a']), 'tags': (['a', 'a'], ['missing'], 'a'),
            'detail': (True, ['문자']), 'body': (False,), 'flag': (1, 'true'), 'day': ('2025-02-29', '20240229', 1),
            'amount': ('0', True, 11, -6, float('inf'), float('nan')), 'score': (-1, 6, 2.5, True),
            'entries': ('문자', [{'a': '행'}], [1]), 'grid': (['값'], [{'bad': '값'}], [{'a': 1}]),
            'info': ('수정',), 'unknown': (None,),
        }.items():
            for value in bad:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    data.updated({key: value})
        with self.assertRaises(ValueError):
            FormData.new(example(), linked={'title': '외부 값'})
        self.assertEqual(data.updated({'title': '가' * 10}).values['title'], '가' * 10)

    def test_invalid_definitions_and_conditions(self):
        bad = [
            dict(id='more', label='추가', type='python'),
            dict(id='title', label='중복', type='text'),
            dict(id='more', label='추가', type='text', show_when=dict(field_id='method', equals='없는값')),
            dict(id='more', label='추가', type='text', show_when=dict(field_id='title', equals='a')),
            dict(id='more', label='추가', type='text', show_when=dict(field_id='more', equals='a')),
            dict(id='more', label='추가', type='text', show_when={'eval': 'not_allowed()'}),
            dict(id='more', label='추가', type='checkbox', default='yes'),
            dict(id='more', label='추가', type='table', columns=[]),
            dict(id='more', label='추가', type='scale', minimum=3, maximum=2),
            dict(id='more', label='추가', type='single', choices=[dict(id='a', label='1'), dict(id='a', label='2')]),
        ]
        for field in bad:
            doc = example().model_dump(mode='json')
            doc['sections'][1]['fields'].append(field)
            with self.subTest(field=field), self.assertRaises(ValueError):
                ReportForm.model_validate(doc)
        doc = example().model_dump(mode='json')
        doc['sections'][1]['id'] = 'main'
        with self.assertRaises(ValueError):
            ReportForm.model_validate(doc)

    def test_boundaries_including_hidden_rows_and_json(self):
        data = FormData.new(example()).updated({'method': None, 'title': None, 'detail': '가' * 199998})
        data.updated({'grid': [{'a': '가'}], 'entries': ['나']})
        with self.assertRaises(ValueError):
            data.updated({'grid': [{'a': '가'}], 'entries': ['나다']})
        with self.assertRaises(ValueError):
            data.updated({'detail': '\x01' * 200000})
        with self.assertRaises(ValueError):
            data.updated({'grid': [{}] * 5001})
        with self.assertRaises(ValueError):
            decode_json('{"values":{"name":"a","name":"b"}}')
        doc = example().model_dump(mode='json')
        doc['sections'][0]['fields'] = [dict(id=f'x{i}', label='칸', type='text') for i in range(200)]
        with self.assertRaises(ValueError):
            ReportForm.model_validate(doc)

    def test_version_and_metadata_checks(self):
        value = CaseReportInput.from_form(filled())
        self.assertEqual(CaseReportInput.model_validate(decode_json(value.model_dump_json())), value)
        for changes in (dict(template_id='other'), dict(kind='closing'), dict(template_version=2),
                        dict(schema_version=2), dict(schema_version=True)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                CaseReportInput.model_validate({**value.model_dump(), **changes})
        doc = value.model_dump()
        for version in (99, True, 1.0):
            doc['data']['definition']['layout_version'] = version
            with self.assertRaises(ValueError):
                CaseReportInput.model_validate(doc)

    def test_flat_data_and_legacy_html(self):
        old = report('<tag>').data
        self.assertIn('&lt;tag&gt;', render_html(old))
        self.assertIn('<tag>', report_search_text(old))
        self.assertNotIn('제외표식', report_search_text(old))
        raw = '<p>한글<br>둘</p><script>삭제</script><a href="javascript:bad()">링크</a>'
        self.assertEqual(report_search_text(raw), '한글\n둘\n링크')
        self.assertNotIn('javascript', render_html(raw))
        self.assertNotIn('삭제', render_html(raw))


class EditorTests(DatabaseTest):
    def setUp(self):
        super().setUp()
        self.db = self.open()
        seed(self.db)
        self.cases = CaseRepository(self.db)
        self.case = self.cases.summaries(1)[1]
        self.reports = CaseReportRepository(self.db, self.case)

    def test_modes_cancel_and_original_html(self):
        raw = ' <p title="원문">유지</p><script>원문전용</script> '
        self.cases.save(CounselingCaseInput(student_id=1, title='원제', intake_html=raw), 1, 'intake_html')
        case = self.cases.summaries(1)[1]
        tables = ('counseling_cases', 'case_reports', 'case_report_versions')
        before = snapshot(self.db, tables)
        editor = ReportEditor(self.reports, 'intake', form=example())
        self.assertNotIn('원문전용', editor.html)
        editor.set_html(editor.html)
        self.assertEqual(editor.for_save().html, raw)
        editor.set_html('<b>자유편집</b><script>제거</script>')
        self.assertIn('자동 변환', editor.switch('structured'))
        editor.update({'title': '항목편집'})
        editor.switch('preview')
        self.assertIn('항목편집', editor.preview())
        self.assertNotIn('자유편집', editor.preview())
        for operation in (lambda: editor.update({}), lambda: editor.set_html(''), editor.for_save):
            with self.assertRaises(ValueError):
                operation()
        editor.switch('legacy_html')
        self.assertEqual(editor.for_save().html, '<b>자유편집</b>')
        editor.switch('preview')
        self.assertEqual(editor.preview(), '<b>자유편집</b>')
        editor.switch('structured')
        self.assertEqual(editor.for_save().data.values['title'], '항목편집')
        self.assertEqual(snapshot(self.db, tables), before)
        # 취소 후 다시 열고 사례명만 저장한다.
        reopened = ReportEditor(self.reports, 'intake', form=example())
        saved = self.cases.save(CounselingCaseInput(student_id=1, title='제목 수정', intake_html=reopened.for_save().html),
                                case.id, 'intake_html', expected=case, revision=reopened.revision)
        self.assertEqual(saved.intake_html, raw)
        self.assertEqual(snapshot(self.db, tables[1:]), {t: before[t] for t in tables[1:]})

    def test_three_reports_history_and_stale_edits(self):
        before = snapshot(self.db)
        for kind in HTML_FIELDS:
            editor = ReportEditor(self.reports, kind, form=example(kind))
            editor.switch('structured')
            self.assertEqual(editor.revision, 0)
            editor.update({'title': kind[:10]})
            first = self.reports.save(editor.for_save(), revision=editor.revision)
            with self.assertRaises(ConflictError):
                self.reports.save(editor.for_save(), revision=editor.revision)
            current = ReportEditor(self.reports, kind)
            stale = ReportEditor(self.reports, kind)
            for opened in (current, stale):
                opened.switch('structured')
                self.assertEqual(opened.data, first.data)
            current.update({'score': 0, 'flag': False})
            second = self.reports.save(current.for_save(), revision=current.revision)
            stale.update({'title': '미저장'})
            with self.assertRaises(ConflictError):
                self.reports.save(stale.for_save(), revision=stale.revision)
            self.assertIn('미저장', stale.preview())
            self.assertEqual(self.reports.history(kind, 'structured'), [first])
            self.assertEqual(self.reports.get(kind, 'structured'), second)
        self.assertEqual(snapshot(self.db), before)

    def test_template_replacement_deletion_and_link_snapshot(self):
        templates = CaseTemplateRepository(self.db)
        form = example()
        original = templates.save(CaseTemplateInput(template_id=form.template_id, name=form.name,
                                                    kind=form.kind, definition=form.sections))
        self.assertEqual(original.form(), form)
        stored = self.reports.save(CaseReportInput.from_form(filled()))
        newer = templates.save(original.model_copy(update={'definition': example(version=2).sections}), version=1)
        self.assertEqual(newer.template_version, 2)
        self.assertIn('바뀐 선택', render_html(FormData.new(newer.form())))
        templates.delete(newer.template_id, 2)
        opened = ReportEditor(self.reports, 'intake', form=newer.form(), linked={'info': '새 정보'})
        opened.switch('structured')
        self.assertEqual(opened.data, stored.data)
        self.assertIn('첫 선택', opened.preview())
        self.assertNotIn('새 제목', opened.preview())
        self.assertIn('연동표식', opened.preview())
        with self.assertRaises(ConflictError):
            self.reports.save(CaseReportInput.from_form(FormData.new(newer.form())), revision=1)
        with self.assertRaises(ValueError):
            forged = FormData.new(form, linked={'info': '바꾼 정보'})
            self.reports.save(CaseReportInput.from_form(forged), revision=1)
        opened.update({'title': '수정'})
        self.reports.save(opened.for_save(), revision=opened.revision)
        self.assertEqual(self.reports.history('intake', 'structured')[0], stored)

    def test_unreadable_layout_and_flat_data_keep_legacy_available(self):
        self.reports.save(report(kind='closing'))
        flat = ReportEditor(self.reports, 'closing', form=example('closing'))
        flat.switch('structured')
        self.assertIn('현재표식', flat.preview())
        with self.assertRaises(ValueError):
            flat.for_save()
        source = CaseReportInput.from_form(filled())
        self.reports.save(source)
        invalid = source.data.model_dump(mode='json')
        invalid['definition']['layout_version'] = 99
        with self.db.session(write=True) as con:
            con.execute("UPDATE case_reports SET data_json=? WHERE kind='intake'", (json.dumps(invalid),))
        before = snapshot(self.db, ('case_reports', 'case_report_versions'))
        opened = ReportEditor(self.reports, 'intake', form=example())
        self.assertIn('원본을 유지', opened.notice)
        self.assertNotIn('연동표식', opened.notice)
        self.assertIn('접수원문', opened.preview())
        with self.assertRaises(ValueError):
            opened.switch('structured')
        with self.assertRaises(ReportReadError):
            self.reports.save(source, revision=1)
        with self.assertRaises(ReportReadError):
            self.reports.delete_structured('intake', 1)
        self.assertEqual(snapshot(self.db, before), before)

    def test_search_visibility_update_rebuild_and_draft(self):
        search = SearchRepository(self.db)
        search.rebuild()
        data = filled()
        self.reports.save(CaseReportInput.from_form(data))
        self.reports.save_draft(CaseReportInput.from_form(data.updated({'detail': '임시표식'})), 'example', base_revision=1)
        for word in ('조건부표식', '표내용', '목록표식', '서식표식', '첫 선택'):
            self.assertEqual([hit.record_id for hit in search.search(word)], [1])
        self.reports.save(CaseReportInput.from_form(data.updated({'method': 'b'})), revision=1)
        for rebuild in (False, True):
            if rebuild:
                search.rebuild()
            self.assertTrue(search.search('둘째 선택'))
            for word in ('조건부표식', '첫 선택', '연동표식', 'example.org', '임시표식', '숨은코드', '작성안내표식'):
                self.assertFalse(search.search(word))
        self.reports.save(CaseReportInput.from_form(data), revision=2)
        self.assertTrue(search.search('조건부표식'))

    def test_partial_restore_without_personal_form_and_invalid_version(self):
        source = self.open('old', legacy=True)
        seed(source)
        repo = CaseReportRepository(source, CaseRepository(source).summaries(1)[1])
        original = repo.save(CaseReportInput.from_form(filled()))
        repo.save(CaseReportInput.from_form(filled().updated({'method': 'b'})), revision=1)
        path = files.create_local_backup(source, kind='counseling_school')
        plan = files.prepare_restore(self.db, path, PASSWORD, expected_kind='counseling_school')
        try:
            restored = CaseReportRepository(plan.candidate, CaseRepository(plan.candidate).summaries(1)[1])
            self.assertEqual(restored.history('intake', 'structured'), [original])
            editor = ReportEditor(restored, 'intake')
            editor.switch('structured')
            self.assertNotIn('조건부표식', editor.preview())
            editor.update({'method': 'a'})
            self.assertEqual(editor.data, original.data)
            self.assertFalse(CaseTemplateRepository(plan.candidate).list())
        finally:
            plan.close()
        with source.session(write=True) as con:
            con.execute("UPDATE case_reports SET data_json=json_set(data_json,'$.definition.layout_version',99)")
        source.lock()
        with self.assertRaises(DatabaseError):
            files.prepare_restore(self.db, source.path, PASSWORD, expected_kind='full')
        self.assertIsNone(self.reports.get('intake', 'structured'))

    def test_nicegui_controls_hide_restore_and_edit_rows(self):
        from nicegui import Client, ui
        from maeumnarae.views.journals.case_management.report_fields import ReportContent

        editor = ReportEditor(self.reports, 'intake', form=example(), linked={'info': '연동표식'})

        async def exercise():
            client = Client(ui.page('/test-report-fields'))
            try:
                with client.content, patch('nicegui.core.loop', asyncio.get_running_loop()):
                    panel = ReportContent(editor)
                    panel.content.set_value('자유서식 편집 중')
                    self.assertTrue(panel.switch('structured'))
                    self.assertIn('자동 변환', panel.message.text)
                    view = panel.content
                    controls = view.controls
                    self.assertEqual(view.changes(), {})
                    self.assertNotIn('info', controls)
                    self.assertIsInstance(controls['method'], ui.radio)
                    self.assertIsInstance(controls['score'], ui.slider)
                    self.assertIsNone(controls['score'].value)
                    self.assertIsInstance(controls['tags'].boxes['b'], ui.checkbox)
                    controls['tags'].boxes['b'].set_value(True)
                    self.assertTrue(view.groups['detail'].visible)
                    controls['tags'].boxes['b'].set_value(False)
                    self.assertFalse(view.groups['detail'].visible)
                    controls['tags'].set_value(['b'])
                    self.assertTrue(view.groups['detail'].visible)
                    controls['detail'].set_value('남기는 값')
                    controls['method'].set_value('b')
                    self.assertFalse(view.groups['detail'].visible)
                    controls['flag'].set_value(False)
                    self.assertTrue(view.groups['day'].visible)
                    controls['day'].set_value('2024-02-29')
                    controls['score'].set_value(6.0)
                    self.assertFalse(panel.switch('preview'))
                    self.assertIs(view, panel.content)
                    self.assertEqual(editor.mode, 'structured')
                    self.assertEqual(controls['detail'].value, '남기는 값')
                    self.assertIn('유지', panel.message.text)
                    controls['score'].set_value(0.0)
                    controls['amount'].set_value(-1.25)
                    controls['body'].set_value('<b>안전</b><script>삭제</script>')
                    rows = controls['entries']
                    rows.add('지울 값')
                    rows.add('남은 값')
                    with patch('maeumnarae.views.journals.case_management.report_scores.confirm_discard',
                               return_value=True):
                        await rows.remove(next(iter(rows.rows)))
                    self.assertEqual(rows.value, ['남은 값'])
                    controls['grid'].add({'b': '열 값'})
                    self.assertTrue(panel.switch('preview'))
                    result = panel.content.content
                    self.assertNotIn('남기는 값', result)
                    self.assertNotIn('삭제', result)
                    for word in ('<b>안전</b>', '0 (0~5)', '-1.25', '남은 값', '열 값', '연동표식'):
                        self.assertIn(word, result)
                    self.assertTrue(panel.switch('legacy_html'))
                    self.assertEqual(panel.content.value, '자유서식 편집 중')
                    self.assertTrue(panel.switch('structured'))
                    reopened = panel.content
                    reopened.controls['method'].set_value('a')
                    self.assertTrue(reopened.groups['detail'].visible)
                    self.assertEqual(reopened.controls['detail'].value, '남기는 값')
                    self.assertEqual(reopened.changes(), {'method': 'a'})
                    self.assertTrue(panel.capture())
                    reopened.controls['method'].set_value('b')
                    self.assertTrue(panel.capture())
                    self.assertEqual(editor.data.values['method'], 'b')
            finally:
                client.delete()

        asyncio.run(exercise())
