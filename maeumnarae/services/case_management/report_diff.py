"""동일한 문서의 두 사본을 표시용 필드와 일반 텍스트로 비교한다."""

from dataclasses import dataclass

from maeumnarae.core.case_models import MARK_LABELS, WORK_LABELS
from maeumnarae.core.report_forms import FormData
from maeumnarae.core.rich_text import editor_text


@dataclass(frozen=True)
class Difference:
    label: str
    before: str
    after: str


def _fields(report):
    if report is None:
        return {}
    if report.format == 'legacy_html':
        return {'body': ('본문', editor_text(report.html))}
    data = report.data
    result = {}
    if isinstance(data, FormData):
        for section, fields in data.visible_sections():
            for field in fields:
                value = data.values.get(field.id)
                if field.type == 'table':
                    text = '\n\n'.join('\n'.join(f'{c.label} · {row.get(c.id, "")}' for c in field.columns)
                                       for row in value or ())
                elif field.type == 'hypotheses':
                    text = '\n\n'.join('\n'.join(f'{label} · {line}' for label, line in row.lines())
                                       for row in value or ())
                else:
                    text = '\n'.join(field.texts(value))
                result[field.id] = (f'{section.title} · {field.label}', text)
    else:
        for field in data.definition:
            value = data.values.get(field.id)
            if isinstance(value, bool):
                value = '예' if value else '아니요'
            if isinstance(value, tuple):
                value = '\n'.join(value)
            result[field.id] = (field.label, '' if value is None else str(value))
    return result


def differences(before, after):
    if before and after and (before.kind, before.format) != (after.kind, after.format):
        raise ValueError('같은 종류와 형식의 문서를 선택하세요.')
    left, right = _fields(before), _fields(after)
    changes = []
    for key, (label, _) in (left | right).items():
        old = left.get(key, (None, ''))[1]
        new = right.get(key, (None, ''))[1]
        if old != new:
            changes.append(Difference(label, old, new))
    if before and after:
        if before.review.state != after.review.state:
            changes.append(Difference('작성 상태', WORK_LABELS[before.review.state], WORK_LABELS[after.review.state]))
        for key in before.review.marks.keys() | after.review.marks.keys():
            old, new = before.review.marks.get(key), after.review.marks.get(key)
            if old != new:
                label = (right.get(key) or left.get(key) or ('숨겨진 항목',))[0]
                changes.append(Difference(f'{label} · 검토 표시', MARK_LABELS.get(old, '없음'), MARK_LABELS.get(new, '없음')))
    return changes


def changed_span(before, after):
    """공통 접두·접미부를 제외한 범위. 긴 반복 문자열에서도 선형 시간으로 처리한다."""
    start = end = 0
    size = min(len(before), len(after))
    while start < size and before[start] == after[start]:
        start += 1
    while end < size - start and before[-1 - end] == after[-1 - end]:
        end += 1
    return start, end
