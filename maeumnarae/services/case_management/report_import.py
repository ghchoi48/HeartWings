"""현재 사례의 정식 기록을 역할이 일치하는 항목에만 제안한다. 가져온 사본은 저장하지 않는다."""

import hashlib
import json
from dataclasses import dataclass

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.report_forms import FormData, ImportSource, ImportTrace
from maeumnarae.repositories.journals.case_reference_repo import report_items
from maeumnarae.repositories.journals.closing_repo import ClosingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.case_management.closing import goal_rows
from maeumnarae.services.case_management.intake import family_rows, missing_family, student_summary
from maeumnarae.services.case_management.report_roles import BASIC_INFO, SUMMARY, roles_for, summary_targets


@dataclass(frozen=True)
class ImportItem:
    source: str
    value: str | int | list[dict[str, str]]
    append: bool = False
    origin: ImportSource | None = None


# 대상 역할, 원본 역할 순서. 숨겨진 상담 접근의 항목은 읽거나 채우지 않는다.
MAPPING = {
    'formulation': {
        'intake': {
            'presenting_problem': ('presenting_problem',),
            'current': ('presenting_problem',),
            'facts': ('statements', 'initial_observation'),
            'strengths': ('strengths', 'protective_resources'),
            'protective': ('protective_resources',),
        },
    },
    'closing': {
        'intake': {
            'referral': ('referral_route', 'referral_types', 'referral_other'),
            'initial_concern': ('presenting_problem',),
        },
        'formulation': {'understanding': ('understanding', 'synthesis')},
    },
}
SOURCES = {'intake': '접수면접', 'formulation': '사례개념화 보고서'}


def student_family(database, student):
    current = StudentRepository(database).get(student.id)
    if not current or current.created_at != student.created_at:
        raise DatabaseError('학생 정보를 다시 확인해 주세요.')
    return current


def fingerprint(value):
    # 수치 입력기는 정수를 실수로 반환하기도 한다. 튜플과 표의 키 순서 차이도 정규화한다.
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(encoded.encode()).hexdigest()


def source_for(kind, owner, fields, value):
    return ImportSource(source=kind, key=owner.id, created=owner.created_at.isoformat(),
                        fields=tuple(fields), fingerprint=fingerprint(value))


def trace_for(field, value, source, previous=None):
    if field.type == 'table':
        value = [{c.id: row.get(c.id, '') for c in field.columns} for row in value]
    sources = previous.sources if previous else ()
    # 같은 원본을 다시 가져오면 가장 최근에 확인한 상태만 남긴다.
    others = [s for s in sources if (s.source, s.key, s.created, s.fields) !=
              (source.source, source.key, source.created, source.fields)]
    return ImportTrace(sources=(*others, source), target=fingerprint(value))


def initial_values(data, items):
    fields = {f.id: f for f in data.definition.fields()}
    origins = {key: trace_for(fields[key], item.value, item.origin)
               for key, item in items.items() if item.origin and not fields[key].empty(item.value)}
    return data.updated({key: item.value for key, item in items.items()}, origins=origins)


def family_item(student):
    rows = family_rows(student)
    return ImportItem('학생 정보 · 가족 구성원', rows, True, source_for('family', student, ('family_members',), rows))


def student_item(student):
    value = ' '.join(student_summary(student).splitlines())
    return ImportItem('학생 정보', value, False, source_for('student', student, ('student',), value))


def new_document(database, case, form, student):
    """최초 학생 정보는 읽기 전용으로 고정하고 기존 가족·집계 초깃값을 유지한다."""
    linked = {f.id: student_summary(student) for f in form.fields() if f.type == 'linked'}
    data = FormData.new(form, linked=linked)
    roles = roles_for(form)
    if 'family_members' in roles:
        item = family_item(student_family(database, student))
        if item.value:
            try:
                data = initial_values(data, {roles['family_members']: item})
            except ValueError:
                return data, '가족 정보가 표의 입력 한도를 초과했습니다. 열과 글자 수 설정을 확인하세요.'
    if form.kind == 'closing' and roles.keys() & (BASIC_INFO | SUMMARY):
        items = summary_items(roles, ClosingRepository(database, case).summary(), case) if case else {}
        if 'student' in roles:
            items[roles['student']] = student_item(student)
        try:
            data = initial_values(data, items)
        except ValueError:
            return data, '집계 자료의 형식 또는 분량을 확인해 주세요. 빈 서식에서 필요한 항목을 다시 불러올 수 있습니다.'
    return data, ''


def report_item(report, keys, target, texts, labels):
    source = SOURCES[report.kind]
    value = '\n'.join(texts[k] for k in keys)
    if target == 'facts' and len(keys) > 1:
        value = '\n\n'.join(f'{labels[k]}\n{texts[k]}' for k in keys)
    title = ' · '.join([source, *(labels[k] for k in keys)])
    origin = ImportSource(source=report.kind, key=report.case_id, created=report.created_at.isoformat(),
                          fields=tuple(keys), fingerprint=fingerprint(value))
    return ImportItem(title, value, True, origin)


def mapped_items(report, roles, mapping):
    if not report or not isinstance(report.data, FormData):
        return {}
    data = report.data
    ids = roles_for(data.definition)
    wanted = {ids[r] for target, sources in mapping.items() if target in roles for r in sources if r in ids}
    texts = {key: text for key, _, text in report_items(data, only=wanted)}
    labels = {f.id: f.label for f in data.definition.fields()}
    items = {}
    for target, origins in mapping.items():
        if target in roles:
            keys = [ids[role] for role in origins if ids.get(role) in texts]
            if keys:
                items[roles[target]] = report_item(report, keys, target, texts, labels)
    return items


def summary_items(roles, values, case):
    items = {}
    by_id = {fid: role for role, fid in roles.items()}
    for key, value in summary_targets(roles, values).items():
        role = by_id[key]
        source = '상담일지 집계'
        if role in ('case_title', 'counselor'):
            source = '사례·학교 정보'
        elif role == 'tests':
            source = '연결한 심리검사'
        elif role == 'consultations':
            source = '연결한 교사 자문'
        # 집계 시각 자체는 원본 기록이 아니다.
        origin = source_for('summary', case, (role,), value) if role != 'as_of' else None
        items[key] = ImportItem(source, value, origin=origin)
    return items


def goal_items(roles, histories, case=None):
    plans, outcomes = [], []
    for history in histories:
        plan, rows = goal_rows(history)
        plans.append(plan)
        outcomes.extend(rows)
    return {roles[role]: ImportItem('상담 목표와 평가', rows, True,
                                    source_for('goals' if case else 'goal', case or histories[0].goal, (role,), rows))
            for role, rows in [('plans', plans), ('outcomes', outcomes)] if rows and role in roles}


def collect(database, case, student, kind, roles):
    """roles에는 현재 작성 가능한 목적지만 전달한다. 임시본·자유서식은 자동 매핑하지 않는다."""
    if case and case.student_id != student.id:
        raise DatabaseError('학생과 상담 사례가 일치하지 않습니다.')
    items = {}
    if kind == 'intake' and 'family_members' in roles:
        item = family_item(student_family(database, student))
        if item.value:
            items[roles['family_members']] = item
    if not case:
        return items
    repo = ClosingRepository(database, case)
    for source, mapping in MAPPING.get(kind, {}).items():
        if roles.keys() & mapping.keys():
            items.update(mapped_items(repo.get(source, 'structured'), roles, mapping))
    if kind == 'closing':
        if roles.keys() & {'plans', 'outcomes'}:
            items.update(goal_items(roles, repo.goal_histories(), case))
        if roles.keys() & (BASIC_INFO | SUMMARY):
            items.update(summary_items(roles, repo.summary(), case))
    return items


def append_rows(role, existing, incoming):
    if role == 'family_members':
        return existing + missing_family(incoming, existing)
    # 사용자 서식에 열을 더한 경우에도 원본에 있는 열만 대조한다.
    return existing + [row for row in incoming
                       if not any(all(old.get(k, '') == v for k, v in row.items()) for old in existing)]
