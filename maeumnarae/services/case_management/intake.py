"""학교 접수 면접 v1. 항목·선택지·열 ID는 후속 보고서에서도 같은 의미로 사용한다."""

from collections import Counter

from maeumnarae.core.models import format_enrollment
from maeumnarae.core.report_forms import FormData, ReportForm

TEMPLATE = 'school.intake'
BASIC = {'basic', 'referral', 'concern', 'expectations', 'observation', 'initial'}
ANSWERS = dict(absent='없음', present='있음', unknown='미확인', declined='응답하지 않음')


def student_summary(student):
    enrollment = format_enrollment(student.grade, student.classroom, student.student_number, student.status)
    return ' · '.join(filter(None, (student.name, f'{student.school_year}학년도', enrollment)))


def family_rows(student, existing=()):
    """이름과 관계가 같은 행은 인원수만큼 유지하고 학생 정보의 새 구성원만 복사한다."""
    incoming = [dict(member=m.name, relationship=m.relationship,
                     cohabitation='동거' if m.lives_together else '비동거', characteristics='')
                for m in student.family_members if m.name or m.relationship]
    return missing_family(incoming, existing)


def missing_family(incoming, existing):
    def identity(row):
        return row.get('member', '').strip(), row.get('relationship', '').strip()

    present = Counter(map(identity, existing))
    rows = []
    for row in incoming:
        key = identity(row)
        if present[key]:
            present[key] -= 1
        else:
            rows.append(row)
    return rows


def _items(items):
    return [dict(id=key, label=label) for key, label in items.items()]


def _field(key, label, kind='multiline', *, choices=None, columns=None, when=None, **options):
    if when:
        options['show_when'] = dict(field_id=when[0], equals=when[1])
    return dict(id=key, label=label, type=kind, choices=_items(choices or {}),
                columns=_items(columns or {}), **options)


def _section(key, title, *fields, **notes):
    return dict(id=key, title=title, fields=[*fields, *(_field(k, v) for k, v in notes.items())])


INTAKE = ReportForm(template_id=TEMPLATE, template_version=1, kind='intake', name='접수 면접', sections=[
    _section('basic', '기본 정보',
             _field('student_snapshot', '최초 작성 당시 학생 정보', 'linked'),
             _field('received_on', '접수일', 'date'), _field('interviewed_on', '면접일', 'date'),
             _field('counselor', '상담자', 'text'), _field('referral_route', '상담 신청 및 의뢰 경로', 'text')),
    _section('referral', '상담 신청 경위',
             _field('referral_types', '신청·의뢰 구분 (복수 선택)', 'multiple', choices=dict(
                 self='자발적 신청', homeroom='담임교사 의뢰', teacher='교과교사 의뢰',
                 guardian='보호자 의뢰', friend='친구 권유', agency='외부기관 의뢰', other='기타')),
             _field('referral_other', '기타 경위', when=('referral_types', 'other'))),
    _section('concern', '주호소 문제',
             _field('presenting_problem', '주호소 내용', searchable=True),
             _field('statements', '정보 제공자별 진술 및 관찰', 'table',
                    hint='내담자, 보호자, 담임교사, 상담자 관찰 등을 구분해 주제별로 행을 추가하세요.',
                    columns=dict(provider='정보 제공자', topic='관련 항목', statement='진술·관찰 내용',
                                 source='정보 출처', confirmed_on='확인일 (연-월-일)'))),
    _section('expectations', '상담에 대한 기대 및 참여 의사',
             client_expectations='내담자의 기대', guardian_expectations='보호자의 기대',
             participation='참여 의사'),
    _section('observation', '초기 면접 관찰', initial_observation='상담자 관찰 내용'),
    _section('initial', '초기 조치 및 상담 계획', initial_actions='초기 조치',
             initial_plan='초기 상담 계획 및 합의', next_appointment='다음 약속'),
    _section('course', '문제 발생 경과', onset='발생 시점', frequency='빈도', duration='지속 기간',
             key_events='주요 사건', daily_impact='일상생활에 미치는 영향'),
    _section('school', '학교생활', academics='학업', attendance='출결', peers='교우관계',
             teachers='교사와의 관계', adjustment='학교 적응', career='진로'),
    _section('family', '가족관계',
             _field('family_members', '가족 구성원', 'table',
                    columns=dict(member='구성원', relationship='관계', cohabitation='동거 여부',
                                 characteristics='관계 특성')), family_events='주요 가족 사건'),
    _section('development', '성장 및 발달 배경', developmental_history='성장 과정 및 발달 특성'),
    _section('treatment', '이전 상담 및 치료 경험',
             _field('treatment_status', '경험 유무', 'single', choices=ANSWERS),
             *(_field('treatment_' + key, label, when=('treatment_status', 'present'))
               for key, label in dict(provider='기관', period='기간', content='내용', experience='내담자의 경험').items())),
    _section('behavior', '심리 및 행동 관찰', appearance='외양', attitude='면접 태도', speech='언어적 특성',
             emotion='정서', behavior_notes='행동', other_observations='기타 관찰 사항'),
    _section('crisis', '위기 관련 정보',
             _field('crisis_status', '위기 관련 정보 유무', 'single', choices=ANSWERS),
             _field('crisis_facts', '확인한 내용'), _field('crisis_source', '정보 출처', 'text'),
             _field('crisis_confirmed_on', '확인일', 'date'),
             crisis_actions='실시한 조치', crisis_followup='추가 확인 계획'),
    _section('resources', '개인적 강점 및 보호 자원', strengths='개인적 강점', protective_resources='보호 자원'),
    _section('support', '지지체계', support_network='지지 인물 및 기관'),
    _section('impression', '상담자 초기 소견', initial_impression='상담자 소견'),
    _section('plan', '향후 상담 계획', future_plan='상담 방향 및 계획'),
])


def detail_ids(data):
    if isinstance(data, FormData) and data.definition == INTAKE:
        return {f.id for s in data.definition.sections if s.id not in BASIC for f in s.fields}
    if isinstance(data, FormData) and data.definition.kind == 'intake':
        return {f.id for s in data.definition.sections if s.detailed for f in s.fields}
    return set()
