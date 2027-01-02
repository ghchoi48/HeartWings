"""이번 확인에 필요한 현재 사례의 원본만 읽는다. 원문과 조회 결과는 저장하지 않는다."""

from dataclasses import dataclass
from functools import cache

from maeumnarae.core.database import DatabaseError, NotFoundError
from maeumnarae.core.report_forms import FormData, ImportSource
from maeumnarae.core.rich_text import editor_text
from maeumnarae.repositories.journals.case_reference_repo import report_items
from maeumnarae.repositories.journals.closing_repo import ClosingRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.case_management.report_import import (
    ImportItem, family_item, fingerprint, goal_items, report_item, student_item, summary_items,
)
from maeumnarae.services.case_management.report_roles import roles_for


SAME = '원본과 동일'
REMOTE = '원본 변경됨'
LOCAL = '현재 보고서에서 추가 수정됨'
BOTH = '원본과 현재 보고서 모두 변경됨'
MISSING = '원본 삭제 또는 연결 해제'
UNKNOWN = '출처 확인 불가'


@dataclass(frozen=True)
class SourceCheck:
    original: ImportSource
    latest: ImportItem | None = None
    error: str = ''

    def status(self, edited):
        if self.error:
            return self.error
        if self.latest.origin.fingerprint != self.original.fingerprint:
            return BOTH if edited else REMOTE
        return LOCAL if edited else SAME


def inspect_sources(database, case, student, form, origins):
    roles = {fid: role for role, fid in roles_for(form).items()}
    field_types = {field.id: field.type for field in form.fields()}
    repo = ClosingRepository(database, case) if case else None

    @cache
    def read(kind, legacy=False):
        # 한 번의 확인에서 같은 보고서·집계·목표 이력은 여러 항목이 공유한다.
        if kind == 'student':
            return StudentRepository(database).get(student.id)
        if kind == 'summary':
            return repo.summary()
        if kind == 'goals':
            return {h.goal.id: h for h in repo.goal_histories()}
        report = repo.get(kind, 'legacy_html' if legacy else 'structured')
        if not report:
            raise NotFoundError()
        if legacy:
            return report, editor_text(report.html), {}
        if not isinstance(report.data, FormData):
            raise ValueError
        wanted = {k for trace in origins.values() for s in trace.sources if s.source == kind for k in s.fields}
        return (report, {k: text for k, _, text in report_items(report.data, only=wanted)},
                {f.id: f.label for f in report.data.definition.fields()})

    def resolve(key, origin):
        role = roles.get(key)
        kind = origin.source
        if not role or (case and case.student_id != student.id):
            raise ValueError
        if kind in ('family', 'student'):
            if role != ('family_members' if kind == 'family' else 'student'):
                raise ValueError
            if origin.key != student.id or origin.created != student.created_at.isoformat():
                raise ValueError
            current = read('student')
            if not current or current.created_at != student.created_at:
                raise NotFoundError()
            item = family_item(current) if kind == 'family' else student_item(current)
            if not item.value:
                raise NotFoundError()
            return item
        if not repo:
            raise ValueError
        if kind != 'goal' and origin.key != case.id:
            raise ValueError
        if kind in ('intake', 'formulation'):
            if ((form.kind, kind) not in {('formulation', 'intake'), ('closing', 'intake'), ('closing', 'formulation')}
                    or field_types[key] != 'multiline'):
                raise ValueError
            report, texts, labels = read(kind, not origin.fields)
            if report.created_at.isoformat() != origin.created:
                raise NotFoundError()
            if not origin.fields:
                if not texts.strip():
                    raise NotFoundError()
                return ImportItem('기존 자유서식', texts, True,
                                  origin.model_copy(update={'fingerprint': fingerprint(texts)}))
            if any(k not in labels for k in origin.fields):
                raise NotFoundError()
            if any(k not in texts for k in origin.fields):
                visible = report.data.definition.visible_ids(report.data.values)
                if not visible.issuperset(origin.fields):
                    raise NotFoundError()
                texts = {k: texts.get(k, '') for k in origin.fields}
            return report_item(report, origin.fields, role, texts, labels)
        if kind != 'goal' and origin.created != case.created_at.isoformat():
            raise NotFoundError()
        if kind == 'summary':
            item = summary_items({role: key}, read('summary'), case)[key]
            if role == 'tests' and not item.value and item.origin.fingerprint != origin.fingerprint:
                raise NotFoundError()
            return item
        histories = read('goals')
        if not histories:
            raise NotFoundError()
        if kind == 'goal':
            current = histories.get(origin.key)
            if not current or current.goal.created_at.isoformat() != origin.created:
                raise NotFoundError()
            return goal_items({role: key}, [current])[key]
        return goal_items({role: key}, list(histories.values()), case)[key]

    def check(key, origin):
        try:
            item = resolve(key, origin)
            if not item.origin or item.origin.fields != origin.fields:
                raise ValueError
            return SourceCheck(origin, item)
        except NotFoundError:
            return SourceCheck(origin, error=MISSING)
        except (DatabaseError, ValueError, KeyError, OSError):
            return SourceCheck(origin, error=UNKNOWN)

    return {key: [check(key, origin) for origin in trace.sources] for key, trace in origins.items()}
