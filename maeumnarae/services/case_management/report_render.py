"""저장된 정의와 현재 표시값만 사용하는 사례 문서 출력."""

from html import escape

from maeumnarae.core.case_models import ReportBody, ReportData
from maeumnarae.core.report_forms import FormField, Value
from maeumnarae.core.rich_text import clean_html
from maeumnarae.services.case_management.report_roles import COMPARISON, roles_for
from maeumnarae.services.case_management.closing_render import comparison, goal_blocks


def _plain(text: str) -> str:
    return escape(text).replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br>')


def _list(items) -> str:
    return '<ul>' + ''.join(f'<li>{_plain(item)}</li>' for item in items if item.strip()) + '</ul>'


def field_html(field: FormField, value: Value) -> str:
    if field.type == 'rich_text':
        return clean_html(value)
    if field.type in ('list', 'multiple'):
        return _list(field.texts(value))
    if field.type == 'hypotheses':
        items = []
        for row in value:
            lines = ''.join(f'<div><strong>{label}</strong> · {_plain(text)}</div>' for label, text in row.lines())
            if lines:
                items.append(f'<li>{lines}</li>')
        return '<ol>' + ''.join(items) + '</ol>'
    if field.type == 'table':
        header = ''.join(f'<th>{escape(c.label)}</th>' for c in field.columns)
        rows = []
        for row in value:
            cells = ''.join(f'<td>{_plain(row.get(c.id, ""))}</td>' for c in field.columns)
            rows.append(f'<tr>{cells}</tr>')
        return f'<table><thead><tr>{header}</tr></thead><tbody>{"".join(rows)}</tbody></table>'
    if field.type == 'scale':
        return f'{value} ({field.minimum}~{field.maximum})'
    return _plain(next(field.texts(value)))


def _flat_html(data: ReportData, show_empty: bool) -> str:
    result = []
    for field in data.definition:
        value = data.values.get(field.id)
        if value is None or value == '' or value == ():
            if not show_empty:
                continue
            body = '미입력'
        elif isinstance(value, tuple):
            body = _list(value)
        elif type(value) is bool:
            body = '예' if value else '아니요'
        else:
            body = _plain(str(value))
        result.append(f'<h3>{escape(field.label)}</h3><div>{body}</div>')
    return ''.join(result)


def printable_fields(content, fields, show_empty):
    for field in fields:
        if not field.printable:
            continue
        value = content.values.get(field.id)
        if not field.empty(value):
            yield field, value
        elif show_empty:
            yield field, None


def render_html(content: ReportBody | str, *, show_empty=False) -> str:
    if isinstance(content, str):
        return clean_html(content)
    if isinstance(content, ReportData):
        return _flat_html(content, show_empty)
    result = [f'<h1>{escape(content.definition.name)}</h1>']
    roles = roles_for(content.definition) if content.definition.kind == 'closing' else {}
    goals = {roles.get('plans'), roles.get('outcomes')}
    for section, fields in content.visible_sections():
        parts = []
        printable = list(printable_fields(content, fields, show_empty))
        ids = {f.id for f, _ in printable}
        paired = {k: fid for k, fid in roles.items() if k in COMPARISON and fid in ids}
        if paired and (table := comparison(content.values, show_empty, roles=paired)):
            parts.append(table)
        for field, value in printable:
            if field.id in paired.values():
                continue
            body = ('미입력' if value is None else
                    goal_blocks(field, value) if field.id in goals
                    else field_html(field, value))
            parts.append(f'<h3>{escape(field.label)}</h3><div>{body}</div>')
        if parts:
            result.append(f'<section><h2>{escape(section.title)}</h2>{"".join(parts)}</section>')
    return ''.join(result)
