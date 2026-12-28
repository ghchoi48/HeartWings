"""화면과 PDF가 함께 쓰는 읽기 전용 도식. 행은 배치 단위이며 관계를 나타내지 않는다."""

from dataclasses import dataclass

from maeumnarae.core.report_forms import FormData
from maeumnarae.services.case_management.formulation import APPROACHES
from maeumnarae.services.case_management.report_roles import roles_for
from maeumnarae.services.case_management.report_render import printable_fields

LAYOUTS = {
    'five_p': (('current',), ('predisposing', 'precipitating'), ('perpetuating', 'protective')),
    'cbt': (('situation', 'thoughts'), ('feelings', 'physical'), ('actions', 'result'),
            ('cycle', 'core_beliefs')),
    'integrated': (('presenting_problem',), ('context', 'maintenance'), ('strengths', 'direction')),
}
COMMON = (('confirmed', 'facts'), ('interpretation', 'hypotheses'))
GROUPS = {'context': ('background', 'environment'), 'direction': ('goals', 'plan')}
TITLES = {'situation': '상황', 'context': '배경 요인', 'presenting_problem': '현재 어려움',
          'strengths': '강점 및 보호 자원', 'direction': '개입 방향'}
NOTE = '선은 항목을 묶어 보여 주며 인과관계를 뜻하지 않습니다.'


@dataclass(frozen=True)
class Node:
    title: str
    text: str
    role: str = 'record'


@dataclass(frozen=True)
class Diagram:
    title: str
    rows: tuple[tuple[Node, ...], ...]


def diagram_for(data: FormData) -> Diagram | None:
    if not isinstance(data, FormData) or data.definition.kind != 'formulation':
        return None
    roles = roles_for(data.definition)
    approach = data.values.get(roles.get('approach'))
    if approach not in LAYOUTS:
        return None
    by_id = {field.id: (field, value) for _, fields in data.visible_sections()
             for field, value in printable_fields(data, fields, False)}

    entries = {role: by_id[fid] for role, fid in roles.items() if fid in by_id}

    def node(key):
        if key in GROUPS:
            parts = [f'{entries[k][0].label} · {entries[k][1]}' for k in GROUPS[key] if k in entries]
            return Node(TITLES[key], '\n'.join(parts)) if parts else None
        if key not in entries:
            return None
        field, value = entries[key]
        if field.type == 'hypotheses':
            # 검토일·근거 제목·반례는 가설 문장이 아니다.
            texts = [row.content for row in value if row.content.strip()]
            return Node(field.label, '\n\n'.join(texts), 'hypothesis') if texts else None
        return Node(TITLES.get(key, field.label), value, 'confirmed' if key == 'confirmed' else 'record')

    rows = [tuple(item for key in row if (item := node(key))) for row in LAYOUTS[approach] + COMMON]
    return Diagram(APPROACHES[approach][0], tuple(filter(None, rows))) if any(rows) else None
