"""종결보고서 v1·2. 자료를 보고서 값으로 복사한 뒤에는 원본을 따라가지 않는다."""

from collections import Counter
from datetime import datetime

from maeumnarae.core.counseling_targets import TARGET_CATEGORIES, normalize_target
from maeumnarae.core.dates import KST
from maeumnarae.core.report_forms import ReportForm
from maeumnarae.services.case_management.goals import (
    EVALUATORS, STATUSES, GoalHistory, measure, measured, value_text,
)

REASONS = dict(achieved='상담 목표 달성', agreed='합의 종결', requested='내담자 희망',
               discontinued='상담 참여 중단', graduation='졸업', transfer='전학', dropout='학업 중단',
               year_end='학년도 종료', referral='외부기관 연계', counselor='상담자 변경', other='기타')
DIMENSIONS = dict(concern='주호소', emotion='정서', behavior='행동', relations='대인관계',
                  school='학교생활', coping='대처 방식', support='지지체계')
COUNTS = dict(sessions='총 완료 회기', minutes='총 상담 시간 (분)', students='학생 상담 횟수',
              guardians='보호자 상담 횟수', consultations='교사 자문 횟수')


def _field(key, label, kind='multiline', **options):
    return dict(id=key, label=label, type=kind, **options)


def _table(key, label, **columns):
    return _field(key, label, 'table', columns=[dict(id=k, label=v) for k, v in columns.items()])


def _section(key, title, *fields, **notes):
    return dict(id=key, title=title, fields=[*fields, *(_field(k, v) for k, v in notes.items())])


_SECTIONS = [
    _section('basic', '기본 정보', _field('student', '학생 정보', 'text'),
             _field('case_title', '보고서에 표시할 사례명', 'text'), _field('counselor', '상담자', 'text'),
             _field('started_on', '상담 시작일', 'date'), _field('closed_on', '상담 종결일', 'date')),
    _section('summary', '상담 진행 현황', _field('as_of', '집계 시점 (한국 시각)', 'text'),
             _field('period', '상담 기간', 'text'),
             *(_field(k, v, 'number', minimum=0) for k, v in COUNTS.items()),
             methods='상담 방법별 횟수', tests='관련 심리검사'),
    _section('intake', '상담 신청 경위 및 초기 주호소', referral='상담 신청 경위', initial_concern='초기 주호소'),
    _section('formulation', '초기 사례 이해', understanding='초기 사례에 대한 이해'),
    _section('goals', '상담 목표 및 개입 내용',
             _table('plans', '목표별 개입과 진행 과정', goal='상담 목표', intervention='주요 개입 내용',
                    progress='목표별 진행 과정')),
    _section('process', '상담 진행 과정 요약', early='초기', middle='중기', ending='종결 단계', events='주요 변화 및 사건'),
    _section('comparison', '상담 전후 비교',
             *(_field(f'{key}_{side}', f'{label} · 상담 {when}') for key, label in DIMENSIONS.items()
               for side, when in [('before', '전'), ('after', '후')]),
             _table('custom', '사용자 지정 항목', name='항목', before='상담 전', after='상담 후')),
    _section('assessment', '상담 목표 달성 평가',
             _table('outcomes', '목표별 평가와 변화 그래프', goal='상담 목표', criteria='평가 주체와 기준',
                    initial='초기 평가', final='최종 평가', change='목표별 변화', achieved='달성 여부',
                    evidence='평가 근거', points='변화 그래프')),
    _section('reason', '종결 사유',
             _field('reasons', '사유 선택 (복수 가능)', 'multiple',
                    choices=[dict(id=k, label=v) for k, v in REASONS.items()]),
             _field('other_reason', '기타 사유', show_when=dict(field_id='reasons', equals='other')),
             reason_notes='종결 경위 및 합의 내용'),
    _section('agency', '외부기관 연계 정보', agency_details='기관명, 연계일 및 지원 내용'),
    _section('remaining', '남아 있는 어려움', difficulties='남은 어려움과 확인할 사항'),
    _section('support_plan', '향후 지원 및 추수 상담 계획', support_plan='향후 지원', follow_up='추수 상담 계획'),
    _section('opinion', '상담자 종합 소견', opinion='종합 소견'),
]


def _closing(version):
    sections = []
    for section in _SECTIONS:
        if version == 2 and section['id'] == 'support_plan':
            needed = _field('followup_needed', '추수 상담 여부', 'single',
                            choices=[dict(id='yes', label='실시 예정'), dict(id='no', label='실시하지 않음')],
                            hint='보고서 작성 시점의 계획입니다. 실제 일정은 추수 상담 관리에서 별도로 등록하거나 취소하세요.')
            section = dict(section, fields=[needed, *section['fields']])
        sections.append(section)
    return ReportForm(template_id='school.closing', template_version=version, kind='closing',
                      name='종결 보고서', sections=sections)


CLOSING = _closing(2)
CLOSING_FORMS = (_closing(1), CLOSING)


def summary_values(info, sessions, tests, consultations, now):
    title, start, end, counselor = info
    days, minutes, targets, methods = [], 0, Counter(), Counter()
    for moment, duration, category, target, method in sessions:
        days.append(datetime.fromisoformat(moment).astimezone(KST).date())
        minutes += duration
        target = normalize_target(target.strip())
        if category == '학부모상담':
            target = '보호자(가족)'
        elif not target and category == '개인상담':
            target = '학생본인'
        targets[target] += 1
        methods[method.strip() or '미입력'] += 1
    values = dict(case_title=' '.join(title.splitlines()), counselor=' '.join(counselor.splitlines()),
                  as_of=now.strftime('%Y-%m-%d %H:%M:%S'),
                  sessions=len(days), minutes=minutes, students=targets['학생본인'],
                  guardians=targets['보호자(가족)'], consultations=consultations,
                  methods='\n'.join(f'{k} · {n}회' for k, n in sorted(methods.items())),
                  tests='\n'.join(f'{day} · {target} · {name}' for day, target, name in tests))
    if days:
        first, last = min(days), max(days)
        values.update(started_on=first.isoformat(), closed_on=end or last.isoformat(),
                      period=f'{first} ~ {last} ({(last - first).days + 1}일)')
    else:
        values.update(started_on=start or '', closed_on=end or '', period='')
    unknown = sum(n for k, n in targets.items() if k not in TARGET_CATEGORIES)
    if unknown:
        values['methods'] += f'\n대상 미분류 · {unknown}회'
    return values


def _observations(records, key):
    return '\n'.join(f'{p.when} · {getattr(p.review, key)}' for p in records if getattr(p.review, key))


def _outcome(goal, points):
    first = points[0].review
    criteria = first.criteria
    labels = [EVALUATORS[first.evaluator], measure(criteria)]
    if criteria.target:
        labels.append('목표값 · ' + value_text(criteria, criteria.target))
    labels.extend(x for x in (criteria.agreed_goal, criteria.indicator) if x)
    readings = measured(points)
    change = _observations(points, 'change')
    scores = ''
    if readings and criteria.bounds:
        scores = '\n'.join(f'{p.when} = {p.review.score if p.review.score is not None else "미평가"}' for p in points)
        if len(readings) > 1 and criteria.evaluation != 'binary':
            delta = readings[-1].review.score - readings[0].review.score
            change = f'{delta:+d}\n{change}'.strip()
    achieved = '달성' if goal.status == 'achieved' and goal.goal == criteria.goal else ''
    if readings and criteria.evaluation == 'binary':
        achieved = readings[-1].result
    return dict(goal=criteria.goal, criteria='\n'.join(labels),
                initial=f'{readings[0].when} · {readings[0].result}' if readings else '',
                final=f'{readings[-1].when} · {readings[-1].result}' if len(readings) > 1 else '',
                change=change, achieved=achieved,
                evidence='\n'.join(filter(None, (criteria.evidence, _observations(points, 'notes')))), points=scores)


def goal_rows(history: GoalHistory):
    """완료 회기와 별도 평가만 사용한다. 척도·주체가 다르면 비교하지 않는다."""
    goal = history.goal
    records = tuple(p for p in history.records if p.status in (None, 'completed'))
    plan = dict(goal=goal.goal,
                intervention='\n'.join(filter(None, (goal.intervention, _observations(records, 'intervention')))),
                progress='\n'.join(filter(None, ('목표 상태 · ' + STATUSES[goal.status], _observations(records, 'change')))))
    rows = [_outcome(goal, points) for points in GoalHistory(goal, records).series()]
    if not rows:
        rows.append(dict(goal=goal.goal, criteria='비교 가능한 평가 없음', initial=goal.baseline,
                         final='', change='', achieved='달성' if goal.status == 'achieved' else '',
                         evidence=goal.evidence, points=''))
    return plan, rows
