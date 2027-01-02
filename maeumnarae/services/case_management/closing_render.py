"""수정 가능한 종결 평가 사본만으로 비교표와 점수 그래프를 표시한다."""

from html import escape

from maeumnarae.services.case_management.closing import DIMENSIONS


def _text(value):
    return escape(value).replace('\n', '<br>')


def comparison(values, show_empty, *, roles=None):
    if roles is not None:
        values = {key: values.get(fid) for key, fid in roles.items()}
    rows = [(label, values.get(f'{k}_before'), values.get(f'{k}_after')) for k, label in DIMENSIONS.items()
            if roles is None or f'{k}_before' in roles or f'{k}_after' in roles]
    fixed_count = len(rows)
    rows.extend((r.get('name'), r.get('before'), r.get('after')) for r in values.get('custom') or ())
    body = ''.join(f'<tr><th>{_text(label or "")}</th><td>{_text(before or "")}</td><td>{_text(after or "")}</td></tr>'
                   for i, (label, before, after) in enumerate(rows)
                   if before or after or show_empty or (i >= fixed_count and label))
    if not body:
        return ''
    return ('<table class="closing-compare"><thead><tr><th>항목</th><th>상담 전</th><th>상담 후</th></tr></thead>'
            f'<tbody>{body}</tbody></table>')


def graph_rows(text):
    """한 줄에 한 관측값. 미측정은 0점과 구분하며 입력 중인 줄도 그대로 보여 준다."""
    rows = []
    for line in text.splitlines():
        label, sep, raw = line.rpartition('=')
        raw = raw.strip()
        try:
            score = int(raw) if sep and len(raw) <= 11 else None
        except ValueError:
            score = None
        rows.append((label.strip() if sep else line, raw if sep else '', score))
    return rows


def graph(text, *, bounds=None, editing=False):
    rows = graph_rows(text)
    numbers = [n for _, _, n in rows if n is not None]
    if not numbers and (not editing or not rows):
        return _text(text)
    low, high = bounds or (min([0, *numbers]), max([0, *numbers]))
    origin = min(high, max(low, 0))
    unit = 100 / (high - low or 1)
    bars = []
    for label, raw, score in rows:
        bar = ''
        if editing and not raw:
            raw = '미평가'
        if score is not None and low <= score <= high:
            left, width = (min(score, origin) - low) * unit, abs(score - origin) * unit
            bar = f'<span style="margin-left:{left:.3f}%;width:{width:.3f}%"></span>'
        bars.append(f'<div><span>{_text(label)}</span><div>{bar}</div><strong>{_text(raw)}</strong></div>')
    return '<div class="closing-graph">' + ''.join(bars) + '</div>'


def goal_blocks(field, rows):
    blocks = []
    for row in rows:
        parts = []
        for col in field.columns:
            if value := row.get(col.id):
                content = graph(value) if col.id == 'points' else _text(value)
                parts.append(f'<div><strong>{escape(col.label)}</strong><div>{content}</div></div>')
        if parts:
            blocks.append('<div class="closing-goal">' + ''.join(parts) + '</div>')
    return ''.join(blocks)
