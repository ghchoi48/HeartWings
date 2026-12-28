"""사례 출력 전용 선택과 표시값. 문서 작성 당시 정의를 사용하며 편집 모델을 보관하지 않는다."""

from dataclasses import dataclass

from maeumnarae.core.case_models import HTML_FIELDS, ReportData
from maeumnarae.core.report_forms import FormData
from maeumnarae.core.relationship_maps import Ecomap, Genogram, TITLES
from maeumnarae.core.rich_text import editor_text
from maeumnarae.services.case_management.report_roles import COMPARISON, roles_for
from maeumnarae.services.case_management.closing_render import comparison
from maeumnarae.services.case_management.formulation_diagram import Diagram, diagram_for
from maeumnarae.services.case_management.relationship_maps import display_copy
from maeumnarae.services.case_management.report_render import field_html, printable_fields, render_html

SECTIONS = dict(student='학생 기본정보', intake='접수 면접지', formulation='사례개념화보고서',
                goals='상담 목표 및 평가 기록', journals='회기별 상담 일지', tests='관련 심리검사',
                charts='상담 성과 그래프', closing='종결보고서', followups='추수 상담 계획')
TARGETS = {'combined': '사례 종합보고서', **{k: SECTIONS[k] for k in (*HTML_FIELDS, 'goals')}, **TITLES}
FORMATS = dict(structured='항목별 서식', legacy_html='기존 자유서식 (HTML)')


@dataclass(frozen=True)
class CasePrintRequest:
    target: str = 'combined'
    sections: tuple[str, ...] = tuple(SECTIONS)
    legacy: tuple[str, ...] = ()
    skip_empty: bool = True
    mask_personal: bool = False
    mask_name: bool = False
    school: bool = False
    counselor: bool = False
    approval: bool = False
    page_numbers: bool = True
    print_date: bool = True
    page_breaks: bool = False
    include_diagram: bool = False
    include_genogram: bool = False
    include_ecomap: bool = False

    def selected(self):
        if (self.target not in TARGETS or not self.sections or not set(self.sections) <= (SECTIONS.keys() | TITLES.keys())
                or not set(self.legacy) <= HTML_FIELDS.keys()):
            raise ValueError('출력 대상과 항목을 확인하세요.')
        if self.target not in ('combined', 'formulation'):
            return (self.target,)
        maps = tuple(key for key in TITLES if getattr(self, 'include_' + key))
        if self.target == 'formulation':
            return ('formulation', *maps)
        return tuple(key for key in (*SECTIONS, *TITLES) if key in self.sections or key in maps)

    @property
    def hide_name(self):
        return self.mask_personal or self.mask_name


@dataclass(frozen=True)
class Block:
    title: str
    body: str
    format: str = 'text'
    section: str = ''
    bounds: tuple[int, int] | None = None


@dataclass(frozen=True)
class Document:
    key: str
    blocks: tuple[Block, ...]
    subtitle: str = ''
    diagram: Diagram | None = None
    relationship_map: Genogram | Ecomap | None = None


def map_document(key, record, options):
    if not record or not record.data.nodes:
        return Document(key, ())
    data = display_copy(record.data, mask_personal=options.mask_personal, hide_name=options.hide_name)
    return Document(key, (), relationship_map=data)


@dataclass(frozen=True)
class CaseSnapshot:
    request: CasePrintRequest
    documents: tuple[Document, ...]
    description: str
    redact: tuple[str, ...]


def _hidden(field, options):
    # 임의의 자유서술은 분류하지 않는다. 고정 ID와 학생 자동 표시, 명시적인 식별 항목만 처리한다.
    if getattr(field, 'role', None) in ('student', 'counselor', 'family_members', 'case_title'):
        field = field.model_copy(update={'id': field.role})
    label = ''.join(field.label.split())
    if (getattr(field, 'type', '') == 'linked' or field.id in ('student', 'student_snapshot', 'student_name')
            or label in ('학생명', '학생이름', '학생성명', '학생정보')):
        return options.hide_name or (options.target == 'combined' and 'student' not in options.sections)
    if field.id in ('school', 'school_name') or label == '학교명':
        return options.mask_personal or not options.school
    if field.id in ('counselor', 'counselor_name') or label in ('상담자', '상담자명', '상담교사명'):
        return options.mask_personal or not options.counselor
    return options.mask_personal and (field.id in ('family_members', 'case_title', 'student_number', 'birth_date', 'classroom',
                                                  'grade', 'address', 'contact', 'guardian_contact', 'student_contact')
                                      or label in ('사례명', '학번', '학년', '반', '번호', '생년월일', '주소', '연락처',
                                                   '보호자연락처', '학생연락처', '전화번호'))


def report_document(key, report, options):
    """숨은 항목은 빈 칸으로도 내보내지 않는다. 종결 그래프는 저장한 점수 사본을 쓴다."""
    if not report:
        return Document(key, ())
    data = report.data
    subtitle = FORMATS[report.format]
    show_empty = not options.skip_empty
    if isinstance(data, ReportData):
        data = data.model_copy(update={'definition': tuple(f for f in data.definition if not _hidden(f, options))})
    if not isinstance(data, FormData):
        html = render_html(data or report.html, show_empty=show_empty)
        blocks = (Block('', html, 'html'),) if editor_text(html) else ()
        return Document(key, blocks, subtitle)

    roles = roles_for(data.definition) if data.definition.kind == 'closing' else {}
    goals = {roles.get('plans'), roles.get('outcomes')}
    blocks = []
    for section, fields in data.visible_sections():
        heading = section.title
        printable = [(f, value) for f, value in printable_fields(data, fields, show_empty) if not _hidden(f, options)]
        ids = {f.id for f, _ in printable}
        paired = {k: fid for k, fid in roles.items() if k in COMPARISON and fid in ids}
        if paired and (html := comparison(data.values, show_empty, roles=paired)):
            blocks.append(Block('', html, 'html', heading))
            heading = ''
        for field, value in printable:
            if field.id in paired.values():
                continue
            if field.type == 'table' and value:
                columns = tuple(c for c in field.columns if not _hidden(c, options))
                if not columns:
                    continue
                field = field.model_copy(update={'columns': columns})
                if not show_empty:
                    value = tuple(row for row in value if any(row.get(c.id, '').strip() for c in columns))
                    if not value:
                        continue
            if value and field.id in goals:
                for index, row in enumerate(value, 1):
                    group = f'{field.label} · {index}'
                    for column in field.columns:
                        if text := row.get(column.id):
                            fmt = 'graph' if column.id == 'points' else 'text'
                            blocks.append(Block(column.label, text, fmt, group))
                            group = ''
            else:
                html = field_html(field, value) if value is not None else '미입력'
                blocks.append(Block(field.label, html, 'html', heading))
            heading = ''
    name = data.definition.name
    diagram = diagram_for(data) if key == 'formulation' and options.include_diagram else None
    return Document(key, tuple(blocks), '' if name.replace(' ', '') == SECTIONS[key] else name, diagram)
