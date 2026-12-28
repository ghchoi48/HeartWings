"""사례개념화 v1·2. 접근별 본문은 독립적이고 관찰·해석·가설은 함께 검토한다."""

from maeumnarae.core.report_forms import ReportForm

# 항목 ID는 서식을 전환해도 바뀌지 않는다. 목표 관리에서 사용할 후보만 명시한다.
GOAL_FIELDS = {
    'integrated': 'goals', 'five_p': 'goals_plan', 'cbt': 'intervention',
    'person': 'facilitation', 'solution': 'practice', 'dynamic': 'direction',
    'reality': 'action_plan', 'free': 'free_body',
}

APPROACHES = {
    'integrated': ('통합적 사례개념화', [
        ('presenting_problem', '주호소 문제', '내담자가 호소하는 어려움을 본인의 표현으로 적으세요.'),
        ('development', '문제 발생 및 발달 과정', '시작 시점과 변화, 주요 사건을 시간순으로 정리하세요.'),
        ('background', '개인적 배경', '성장 과정과 현재 생활에서 관련된 경험을 적으세요.'),
        ('environment', '가족 및 환경적 배경', '가족·학교·지역에서의 관계와 생활 조건을 살펴보세요.'),
        ('cognition', '인지적 특성', '상황을 받아들이고 의미를 부여하는 방식을 적으세요.'),
        ('emotion', '정서적 특성', '주로 느끼는 감정과 표현 방식에 대한 사례를 적으세요.'),
        ('behavior', '행동적 특성', '어떤 상황에서 어떤 행동이 반복되는지 적으세요.'),
        ('relations', '대인관계 특성', '관계별로 다른 상호작용을 구체적인 장면과 함께 적으세요.'),
        ('maintenance', '유지 요인', '현재 어려움이 이어지는 데 관련될 수 있는 요인을 적으세요.'),
        ('strengths', '강점 및 보호 요인', '어려움을 견디는 데 도움이 된 능력과 지지를 적으세요.'),
        ('understanding', '문제에 대한 종합적 이해', '각 요인이 어떻게 연결되는지 상담자의 관점에서 정리하세요.'),
        ('goals', '상담 목표', '내담자와 합의한 변화와 이를 확인할 방법을 적으세요.'),
        ('plan', '개입 전략 및 계획', '목표별 개입 순서와 검토 시점을 적으세요.'),
    ]),
    'five_p': ('5P 모델', [
        ('current', '현재 문제', '현재 어려움과 생활에 미치는 영향을 적으세요.'),
        ('predisposing', '소인', '취약성과 관련될 수 있는 이전 경험과 환경을 살펴보세요.'),
        ('precipitating', '촉발 요인', '어려움이 시작되거나 커지기 직전의 변화를 적으세요.'),
        ('perpetuating', '유지 요인', '어려움이 이어지는 상황과 반응을 적으세요.'),
        ('protective', '보호 요인', '도움이 되는 관계, 행동, 환경을 적으세요.'),
        ('synthesis', '종합적 사례 이해', '다섯 요인의 상호작용과 아직 불분명한 점을 정리하세요.'),
        ('goals_plan', '상담 목표 및 개입 계획', '합의한 목표와 우선 다룰 요인을 연결하세요.'),
    ]),
    'cbt': ('인지행동치료', [
        ('situation', '주요 상황', '언제 어디서 무슨 일이 있었는지 적으세요.'),
        ('thoughts', '자동적 사고', '그때 떠오른 말이나 이미지를 내담자의 표현으로 적으세요.'),
        ('feelings', '감정', '느낀 감정과 강도를 적으세요.'),
        ('physical', '신체 반응', '몸에서 느낀 변화와 감각을 적으세요.'),
        ('actions', '행동', '실제로 한 행동과 피한 행동을 적으세요.'),
        ('result', '결과', '행동 이후 관찰하거나 내담자가 보고한 변화를 적으세요.'),
        ('assumptions', '중간 신념', '내담자가 표현한 규칙이나 가정을 살펴보세요.'),
        ('core_beliefs', '핵심 신념 가설', '반복되는 의미를 잠정적인 가설로 적고 예외도 검토하세요.'),
        ('cycle', '유지 과정', '사고와 행동의 단기·장기 결과를 비교하세요.'),
        ('intervention', '개입 계획', '함께 시도할 과제와 확인할 변화를 적으세요.'),
    ]),
    'person': ('인간중심 상담', [
        ('experience', '주관적 경험', '내담자의 시각에서 경험의 의미를 적으세요.'),
        ('self', '자기개념', '자신을 어떻게 묘사하는지 적으세요.'),
        ('ideal', '이상적 자기', '어떤 사람이 되고 싶은지 적으세요.'),
        ('conditions', '가치의 조건', '어떤 때에 인정받는다고 느끼는지 살펴보세요.'),
        ('incongruence', '경험과 자기개념의 불일치', '경험과 자신에 대한 인식이 어긋난 장면을 적으세요.'),
        ('facilitation', '상담 관계 및 촉진 방향', '자유로운 표현을 돕기 위해 관계에서 시도할 점을 적으세요.'),
    ]),
    'solution': ('해결중심 상담', [
        ('future', '원하는 미래', '바라는 변화가 나타난 하루의 모습을 적으세요.'),
        ('exceptions', '예외 상황', '문제가 덜했던 때에는 무엇이 달랐는지 적으세요.'),
        ('resources', '강점 및 자원', '이미 활용하고 있는 능력과 주변의 도움을 적으세요.'),
        ('scaling', '척도 질문', '척도의 양끝이 뜻하는 바와 내담자의 응답을 기록하세요.'),
        ('change', '작은 변화', '한 단계 나아갔을 때 알아차릴 수 있는 행동을 적으세요.'),
        ('practice', '구체적인 실천 계획', '언제 어디서 무엇을 시도할지 적으세요.'),
    ]),
    'dynamic': ('정신역동적 접근', [
        ('early', '초기 관계 경험', '중요한 사람과의 초기 경험을 출처와 함께 적으세요.'),
        ('conflict', '주요 갈등', '함께 나타나는 상반된 바람이나 감정을 살펴보세요.'),
        ('defenses', '방어기제에 대한 가설', '관찰한 반응이 어떤 기능을 할 수 있는지 잠정적으로 적으세요.'),
        ('patterns', '반복되는 관계 양상', '여러 관계에서 비슷하게 전개되는 장면을 적으세요.'),
        ('session_observation', '상담 관계에서의 관찰', '회기 중 실제로 오간 말과 행동을 적으세요.'),
        ('direction', '상담 방향', '함께 탐색할 관계 경험과 진행 속도를 적으세요.'),
    ]),
    'reality': ('현실치료', [
        ('wants', '욕구 및 바람', '내담자가 원하는 것과 중요하게 여기는 것을 적으세요.'),
        ('doing', '현재 행동', '지금 무엇을 하고 있는지 구체적으로 적으세요.'),
        ('evaluation', '자기평가', '현재 행동이 바람에 도움이 되는지 내담자의 평가를 적으세요.'),
        ('action_plan', '실천 계획', '스스로 선택하고 실행할 수 있는 행동과 점검일을 적으세요.'),
    ]),
    'free': ('자유 작성', [
        ('free_body', '자유 작성 본문', '원하는 순서와 형식으로 사례에 대한 이해와 계획을 정리하세요.'),
    ]),
}


def _section(key, title, items):
    return dict(id=key, title=title, fields=[
        dict(id=name, label=label, hint=hint, show_when=dict(field_id='approach', equals=key),
             type=('hypotheses' if name in ('core_beliefs', 'defenses') else
                   'rich_text' if name == 'free_body' else 'multiline'))
        for name, label, hint in items])


def _formulation(version):
    sections = [
        dict(id='method', title='상담 접근', fields=[
            dict(id='approach', type='single', label='작성 서식', dropdown=version >= 3, default='integrated', required=True,
                 hint='다른 서식에 쓴 내용도 함께 저장됩니다. 미리보기에는 선택한 서식과 공통 기록만 표시합니다.',
                 choices=[dict(id=k, label=v[0]) for k, v in APPROACHES.items()]),
        ]),
        dict(id='observations', title='공통 기록', fields=[
            dict(id='facts', type='multiline', label='관찰된 사실과 진술',
                 hint='직접 관찰한 사실과 다른 사람이 전한 내용을 구분하고 출처와 날짜를 적으세요.'),
            dict(id='confirmed', type='multiline', label='확인된 정보',
                 hint='상담자가 확인한 내용만 적으세요. 전해 들은 진술과 가설은 따로 기록합니다.'),
            dict(id='interpretation', type='multiline', label='상담자의 해석',
                 hint='기록을 어떻게 이해했는지, 다른 설명은 가능한지 적으세요.'),
        ]),
        *(_section(k, *v) for k, v in APPROACHES.items()),
        dict(id='review', title='공통 가설 검토', fields=[
            dict(id='hypotheses', type='hypotheses', label='상담 가설',
                 hint='검토할 설명을 하나씩 추가하세요. 참고자료에서 회기, 접수 면접 항목, 검사 결과를 연결할 수 있습니다.'),
        ]),
    ]
    return ReportForm(template_id='school.formulation', template_version=version, kind='formulation',
                      name='사례 개념화 보고서', sections=sections)


FORMULATION = _formulation(3)
FORMULATION_V2 = _formulation(2)
# 작성 당시 정의로만 대조한다. v1에는 없는 항목을 추정하거나 저장본에 추가하지 않는다.
_V2_FIELDS = {'confirmed', 'result', 'maintenance'}
FORMULATION_V1 = ReportForm(
    template_id=FORMULATION.template_id, template_version=1, kind='formulation', name=FORMULATION.name,
    sections=[section.model_copy(update={'fields': tuple(f for f in section.fields if f.id not in _V2_FIELDS)})
              for section in FORMULATION_V2.sections])
FORMULATION_FORMS = (FORMULATION_V1, FORMULATION_V2, FORMULATION)


def goal_candidate(data):
    """현재 서식의 목표·계획을 수동 검토용으로만 제공한다."""
    from maeumnarae.services.case_management.report_roles import roles_for
    roles = roles_for(data.definition)
    key = roles.get(GOAL_FIELDS.get(data.values.get(roles.get('approach'))))
    if key not in data.definition.visible_ids(data.values):
        return None
    for field in data.definition.fields():
        if field.id == key and not field.empty(data.values.get(key)):
            return key, next(field.texts(data.values[key]))
    return None
