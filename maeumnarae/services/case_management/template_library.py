"""상담 항목 라이브러리. 기본 서식 정의만 참조하고 보고서 값은 읽지 않는다."""

from typing import NamedTuple
from uuid import uuid4

from maeumnarae.services.case_management.report_guides import GUIDES
from maeumnarae.services.case_management.report_roles import BUILTINS, CATALOG
from maeumnarae.services.case_management.templates import FIXED_MESSAGE, TemplateError


class Entry(NamedTuple):
    category: str
    kind: str
    key: str
    title: str = ''
    note: str = ''

    @property
    def source(self):
        return SOURCES[self.kind][self.key]

    @property
    def label(self):
        return self.title or self.source.label

    @property
    def description(self):
        guide = GUIDES[self.kind].get(self.key)
        return self.note or (guide.description if guide else self.source.hint)

    def matches(self, category, query):
        text = self.label + ' ' + self.source.label
        return (not category or category == self.category) and compact(query) in compact(text)


def compact(text):
    return ''.join(text.split()).casefold()


SOURCES = {kind: {f.id: f for f in form.fields()} for kind, form in BUILTINS.items()}
# 기본 항목과 다른 이름이나 별도 설명이 필요한 경우만 지정한다.
ENTRIES = (
    Entry('기본 정보', 'intake', 'counselor', note='상담을 담당하는 사람을 적습니다.'),
    Entry('기본 정보', 'intake', 'received_on', note='상담 신청을 받은 날짜입니다.'),
    Entry('기본 정보', 'intake', 'interviewed_on', note='첫 면접을 진행한 날짜입니다.'),
    Entry('기본 정보', 'closing', 'case_title', note='보고서에 사용할 사례명을 적습니다.'),
    Entry('접수면접', 'intake', 'referral_route', '상담 신청 경위'),
    Entry('접수면접', 'intake', 'referral_types', note='신청하거나 의뢰한 경로를 모두 선택합니다.'),
    Entry('접수면접', 'intake', 'presenting_problem', '주 호소 문제'),
    Entry('접수면접', 'intake', 'client_expectations', '상담 기대'),
    Entry('접수면접', 'intake', 'guardian_expectations'),
    Entry('접수면접', 'intake', 'treatment_experience', '기존 상담 경험'),
    Entry('개인 특성', 'intake', 'developmental_history', '성장 및 발달 과정'),
    Entry('개인 특성', 'formulation', 'emotion'),
    Entry('개인 특성', 'formulation', 'cognition'),
    Entry('개인 특성', 'formulation', 'behavior'),
    Entry('개인 특성', 'formulation', 'relations'),
    Entry('가족 및 환경', 'intake', 'family_members', '가족 구성'),
    Entry('가족 및 환경', 'formulation', 'environment', '가족관계',
          '가족 간 상호작용과 학생이 경험한 관계를 구분해 적습니다.'),
    Entry('가족 및 환경', 'intake', 'support_network', note='도움을 받을 수 있는 사람과 기관을 적습니다.'),
    Entry('사례개념화', 'formulation', 'precipitating', '문제 촉발 요인'),
    Entry('사례개념화', 'formulation', 'maintenance', '문제 유지 요인'),
    Entry('사례개념화', 'formulation', 'protective'),
    Entry('사례개념화', 'formulation', 'resources'),
    Entry('사례개념화', 'formulation', 'hypotheses'),
    Entry('상담 목표 및 계획', 'formulation', 'goals'),
    Entry('상담 목표 및 계획', 'formulation', 'goals', '장기 목표', '상담을 통해 장기적으로 기대하는 변화를 적습니다.'),
    Entry('상담 목표 및 계획', 'formulation', 'goals', '단기 목표', '가까운 회기에 확인할 수 있는 변화를 적습니다.'),
    Entry('상담 목표 및 계획', 'formulation', 'plan', '상담 전략'),
    Entry('상담 진행 과정', 'closing', 'early', '초기 상담 과정'),
    Entry('상담 진행 과정', 'closing', 'middle', '중기 상담 과정'),
    Entry('상담 진행 과정', 'closing', 'ending', '종결 단계'),
    Entry('상담 진행 과정', 'closing', 'plans', '개입 내용'),
    Entry('상담 결과 및 종결', 'closing', 'outcomes', '목표 달성 정도'),
    Entry('상담 결과 및 종결', 'closing', 'events', '상담을 통한 변화'),
    Entry('상담 결과 및 종결', 'closing', 'difficulties', '미해결 과제'),
    Entry('상담 결과 및 종결', 'closing', 'opinion'),
    Entry('추후 관리', 'closing', 'followup_needed', note='종결 후 추가 상담이 필요한지 선택합니다.'),
    Entry('추후 관리', 'closing', 'follow_up', '추후 상담 계획'),
    Entry('추후 관리', 'closing', 'support_plan'),
)


def library_fields(draft, section, entries):
    if not any(s is section for s in draft.sections) or draft.is_fixed(section):
        raise TemplateError(FIXED_MESSAGE)
    if len(draft.fields()) + len(entries) > 200:
        raise TemplateError('서식에 항목을 200개까지 추가할 수 있습니다.')
    kind = draft.data['kind']
    taken = {f.get('role') for f in draft.fields()}
    fields = []
    for entry in entries:
        source = entry.source
        field = source.model_dump(mode='json', exclude_defaults=True,
                                  exclude={'default', 'order', 'show_when', 'role', 'initial_choice'})
        field.update(id=f'library.{entry.kind}.{entry.key}.{uuid4().hex}', label=entry.label)
        # 다른 종류의 동명 항목과 장·단기 목표에 도식 역할을 임의로 부여하지 않는다.
        if (kind == entry.kind and entry.key in CATALOG[kind] and entry.key not in taken
                and not (entry.key == 'goals' and entry.title)):
            field['role'] = entry.key
            taken.add(entry.key)
        fields.append(field)
    return fields
