"""STEP 13-A · 서식별 표시 범위, 확인 구분과 로컬 도식의 줄바꿈."""

from unittest import TestCase

from reportlab.pdfbase.pdfmetrics import stringWidth

from maeumnarae.core.report_forms import FormData
from maeumnarae.services.case_management.formulation import FORMULATION, FORMULATION_V1, goal_candidate
from maeumnarae.services.case_management.formulation_diagram import diagram_for
from maeumnarae.services.reports.formulation_diagram import diagram_rows
from maeumnarae.services.reports.journal_pdf import WIDTH, register_fonts


def nodes(data):
    return {node.title: node for row in diagram_for(data).rows for node in row}


class DiagramTests(TestCase):
    def test_only_selected_model_without_cross_filling(self):
        data = FormData.new(FORMULATION).updated(dict(
            presenting_problem='현재', background='개인', environment='환경', maintenance='통합유지',
            strengths='강점', goals='목표', plan='방향', understanding='해석표식',
            current='호소', predisposing='소인값', precipitating='촉발', perpetuating='5P유지', protective='보호',
            situation='장면', thoughts='생각', feelings='기쁨', physical='감각', actions='반응', result='결과값',
            cycle='반복', core_beliefs=[dict(content='신념', links=[])]))
        self.assertEqual({k: n.text for k, n in nodes(data).items()}, {
            '현재 어려움': '현재', '배경 요인': '개인적 배경 · 개인\n가족 및 환경적 배경 · 환경',
            '유지 요인': '통합유지', '강점 및 보호 자원': '강점',
            '개입 방향': '상담 목표 · 목표\n개입 전략 및 계획 · 방향'})
        self.assertEqual({k: n.text for k, n in nodes(data.updated(dict(approach='five_p'))).items()},
                         {'현재 문제': '호소', '소인': '소인값', '촉발 요인': '촉발', '유지 요인': '5P유지', '보호 요인': '보호'})
        self.assertEqual({k: n.text for k, n in nodes(data.updated(dict(approach='cbt'))).items()}, {
            '상황': '장면', '자동적 사고': '생각', '감정': '기쁨', '신체 반응': '감각', '행동': '반응',
            '결과': '결과값', '유지 과정': '반복', '핵심 신념 가설': '신념'})

    def test_hypothesis_content_only_and_no_automatic_confirmation(self):
        source = '<script>입력</script> & "그대로"'
        data = FormData.new(FORMULATION).updated(dict(
            approach='cbt', confirmed='직접 확인', facts='전해 들은 말', interpretation='해석',
            core_beliefs=[dict(content=source, conflicting='반례', links=[]), dict(questions='질문', links=[])],
            hypotheses=[dict(content='첫 가설', links=[]), dict(content='둘째 가설', links=[])]))
        result = nodes(data)
        self.assertEqual(result['핵심 신념 가설'].text, source)
        self.assertEqual(result['상담 가설'].text, '첫 가설\n\n둘째 가설')
        self.assertEqual({k: n.role for k, n in result.items()}, {
            '핵심 신념 가설': 'hypothesis', '상담 가설': 'hypothesis', '확인된 정보': 'confirmed',
            '관찰된 사실과 진술': 'record', '상담자의 해석': 'record'})

    def test_empty_unsupported_legacy_and_custom(self):
        data = FormData.new(FORMULATION).updated(dict(approach='cbt', result='  ', current='숨김',
            core_beliefs=[dict(supporting='근거만 작성', links=[])]))
        self.assertIsNone(diagram_for(data))
        self.assertIsNone(diagram_for('<div>현재 문제</div>'))
        for key in ['free', 'person', 'solution', 'reality', 'dynamic']:
            self.assertIsNone(diagram_for(data.updated(dict(approach=key, facts='공통 입력'))))
        personal = FORMULATION.model_copy(update={'template_id': 'user.copy'})
        self.assertIsNone(diagram_for(FormData.new(personal).updated(dict(presenting_problem='같은 ID'))))

    def test_v1_keeps_definition_and_goal_without_inventing_missing_fields(self):
        data = FormData.new(FORMULATION_V1).updated(dict(
            goals='합의 내용', cycle='유지 기록', understanding='종합 이해', facts='진술'))
        self.assertEqual(goal_candidate(data), ('goals', '합의 내용'))
        self.assertEqual(set(nodes(data)), {'개입 방향', '관찰된 사실과 진술'})
        self.assertEqual(set(nodes(data.updated(dict(approach='cbt')))), {'유지 과정', '관찰된 사실과 진술'})
        self.assertFalse({'confirmed', 'result', 'maintenance'} & {f.id for f in data.definition.fields()})

    def test_pdf_rows_respect_glyph_widths_newlines_and_page_boundaries(self):
        register_fonts()
        text = '첫 줄\n\n' + '한WW가' * 2000 + '마지막'
        data = FormData.new(FORMULATION).updated(dict(approach='five_p', protective=text, perpetuating='짧은 글'))
        rows = list(diagram_rows(diagram_for(data), str, lambda: None))
        self.assertGreater(len(rows), 3)
        lines = []
        for row in rows[1:]:
            self.assertLessEqual(row.height, 720)
            self.assertEqual(row.cell_width, WIDTH)
            for line in row.cells[0][2]:
                self.assertLessEqual(stringWidth(line, 'Journal', 10), WIDTH-22)
                lines.append(line)
        self.assertEqual(lines[:2], ['첫 줄', ''])
        self.assertEqual(''.join(lines), text.replace('\n', ''))
        before, after = rows[1].split(WIDTH, 210)
        self.assertLessEqual(before.height, 210)
        self.assertEqual(before.cells[0][2] + after.cells[0][2], rows[1].cells[0][2])
