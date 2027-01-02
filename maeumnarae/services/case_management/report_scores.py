"""종결 평가의 기존 '시점 = 점수' 문자열을 편집한다. 원문과 줄바꿈은 별도로 보존한다."""

from dataclasses import dataclass
import re

from maeumnarae.services.case_management.closing_render import graph_rows
from maeumnarae.services.case_management.goals import EVALUATORS, METHODS


def score_bounds(criteria):
    """목표 평가에서 복사한 기준이나 직접 적은 명시적 범위만 사용한다."""
    lines = criteria.strip().splitlines()
    if not lines:
        return None
    line = lines[1] if len(lines) > 1 and lines[0] in EVALUATORS.values() else lines[0]
    method, _, details = line.partition(' · ')
    if method == METHODS['ten']:
        return 0, 10
    if method == METHODS['binary']:
        return 0, 1
    if method == METHODS['frequency']:
        return 0, 2**31 - 1
    text = details.partition(' · ')[0] if method == METHODS['custom'] else method
    match = re.fullmatch(r'(-?\d{1,11})\s*~\s*(-?\d{1,11})(?:점(?: 척도)?)?', text)
    if match:
        low, high = map(int, match.groups())
        if low < high:
            return low, high
    return None


def score_error(label, raw, bounds):
    if not raw.strip():
        return ''
    if not label.strip():
        return '회기 또는 날짜를 입력하세요.'
    if raw.strip() == '미평가':
        return ''
    if not re.fullmatch(r'[+-]?\d+', raw.strip()) or len(raw.strip()) > 11:
        return '점수는 정수로 입력하세요.'
    if bounds and not bounds[0] <= int(raw) <= bounds[1]:
        return f'{bounds[0]}~{bounds[1]} 범위로 입력하세요.'
    return ''


@dataclass(frozen=True)
class ScoreLine:
    label: str = ''
    score: str = ''
    original: str = ''
    ending: str = ''

    def render(self, label, score):
        if not label.strip() and not score.strip():
            return ''
        if not self.original:
            return f'{label} = {score}'
        left, _, right = self.original.rpartition('=')
        if label != self.label:
            left = label + left[len(left.rstrip()):]
        if score != self.score:
            right = right[:len(right) - len(right.lstrip())] + score
        return left + '=' + right


def parse_scores(text):
    """원문 편집이 필요한 경우 None을 반환한다. 부분 변환으로 행을 유실하지 않는다."""
    rows = []
    for raw, (label, score, _) in zip(text.splitlines(keepends=True), graph_rows(text), strict=True):
        body = raw.rstrip('\r\n')
        if ('=' not in body or not label or score_error(label, score, None)
                or any(c in body for c in '\v\f\x1c\x1d\x1e\x85\u2028\u2029')):
            return None
        rows.append(ScoreLine(label, score, body, raw[len(body):]))
    return rows


def serialize_scores(rows):
    lines = [(line.render(label, score), line.ending) for line, label, score in rows]
    lines = [(body, end) for body, end in lines if body]
    default = next((end for _, end in lines if end), '\n')
    return ''.join(body + (end or (default if i + 1 < len(lines) else '')) for i, (body, end) in enumerate(lines))
