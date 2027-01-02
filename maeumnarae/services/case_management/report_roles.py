"""저장된 역할을 실제 항목 ID에 연결한다. 구버전 기본 서식은 원본 정의와 일치할 때만 해석한다."""

from maeumnarae.services.case_management.closing import CLOSING, CLOSING_FORMS, COUNTS, DIMENSIONS
from maeumnarae.services.case_management.formulation import FORMULATION, FORMULATION_FORMS, GOAL_FIELDS
from maeumnarae.services.case_management.intake import INTAKE

BUILTINS = {form.kind: form for form in (INTAKE, FORMULATION, CLOSING)}
BASIC_INFO = {'student', 'case_title', 'started_on', 'closed_on', 'counselor'}
SUMMARY = {'as_of', 'period', 'methods', 'tests', *COUNTS}
COMPARISON = {'custom', *(f'{dim}_{side}' for dim in DIMENSIONS for side in ('before', 'after'))}
INTAKE_ROLES = {'strengths', 'protective_resources', 'client_expectations', 'initial_observation', 'initial_plan',
                'family_members', 'referral_route', 'referral_types', 'referral_other', 'presenting_problem', 'statements'}
CLOSING_ROLES = BASIC_INFO | SUMMARY | COMPARISON | {
    'events', 'difficulties', 'plans', 'outcomes', 'referral', 'initial_concern', 'understanding', 'follow_up'}
FORMULATION_ROLES = {'approach', 'confirmed', 'facts', 'interpretation', 'hypotheses', 'presenting_problem',
                     'understanding', 'synthesis', 'background', 'environment', 'maintenance', 'strengths', 'plan',
                     'current', 'predisposing', 'precipitating', 'perpetuating', 'protective', 'situation', 'thoughts', 'feelings', 'physical',
                     'actions', 'result', 'cycle', 'core_beliefs', *GOAL_FIELDS.values()}
ROLE_KEYS = {'intake': INTAKE_ROLES, 'closing': CLOSING_ROLES, 'formulation': FORMULATION_ROLES}
CATALOG = {kind: {f.id: f for f in form.fields() if f.id in ROLE_KEYS[kind]}
           for kind, form in BUILTINS.items()}


def is_builtin_form(form):
    return form == INTAKE or form in FORMULATION_FORMS or form in CLOSING_FORMS


def roles_for(form):
    if not form:
        return {}
    catalog = CATALOG[form.kind]
    legacy = is_builtin_form(form)
    roles = {}
    for field in form.fields():
        key = field.id if legacy else field.role
        spec = catalog.get(key)
        if spec and spec.type == field.type and {c.id for c in spec.columns} <= {c.id for c in field.columns}:
            roles[key] = field.id
    return roles


def summary_targets(roles, values):
    return {roles[k]: value for k, value in values.items() if k in roles and k in BASIC_INFO | SUMMARY}


def closing_actions(roles):
    """각 도구는 연결된 대상이 있는 섹션에서만 표시한다."""
    groups = {'basic': BASIC_INFO, 'summary': SUMMARY, 'intake': {'referral', 'initial_concern'},
              'formulation': {'understanding'}, 'goals': {'plans'}, 'assessment': {'outcomes'},
              'support_plan': {'follow_up'}}
    return {action: {roles[k] for k in keys if k in roles} for action, keys in groups.items()}
