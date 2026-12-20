"""사례 저장 형식. 원본과 백업을 읽을 때 같은 규칙으로 검사한다."""

import json
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictBool, StrictInt, StringConstraints, model_validator

from maeumnarae.core.models import AuthoredRecord, InputModel

ReportKind = Literal['intake', 'formulation', 'closing']
ReportFormat = Literal['legacy_html', 'structured']
Identifier = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z0-9_.:-]{1,100}$', strip_whitespace=False)]
Positive = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
Text = Annotated[str, StringConstraints(strip_whitespace=False, max_length=200000)]
HTML_FIELDS = {'intake': 'intake_html', 'formulation': 'report_html', 'closing': 'closing_html'}
MAX_JSON_BYTES = 1024 * 1024


class CaseStamp(AuthoredRecord):
    case_id: Positive
    revision: Positive
    created_at: datetime
    updated_at: datetime


class CaseStateInput(InputModel):
    status: Literal['intake', 'active', 'closed', 'follow_up'] | None = None
    status_changed_on: date | None = None
    started_on: date | None = None
    closed_on: date | None = None

    @model_validator(mode='after')
    def check_dates(self):
        if (self.status is None) != (self.status_changed_on is None):
            raise ValueError('사례 상태와 변경일을 함께 입력하세요.')
        if self.started_on and self.closed_on and self.started_on > self.closed_on:
            raise ValueError('종결일이 시작일보다 빠릅니다.')
        return self


class CaseState(CaseStateInput, CaseStamp):
    pass


class ReportField(InputModel):
    id: Identifier
    label: str = Field(min_length=1, max_length=200)
    hint: str = Field(default='', max_length=1000)
    searchable: StrictBool = False


class ReportDefinition(InputModel):
    definition: tuple[ReportField, ...] = Field(max_length=200)

    @model_validator(mode='after')
    def unique_fields(self):
        if len({field.id for field in self.definition}) != len(self.definition):
            raise ValueError('서식 항목 번호가 중복됩니다.')
        return self


class ReportData(ReportDefinition):
    """v1은 표시 순서대로 저장한 항목 정의와 ID별 값만 허용한다."""
    model_config = ConfigDict(str_strip_whitespace=False, allow_inf_nan=False)
    values: dict[Identifier, Text | tuple[Text, ...] | StrictInt | StrictBool | None]

    @model_validator(mode='after')
    def check_values(self):
        if self.values.keys() - {field.id for field in self.definition}:
            raise ValueError('서식에 없는 보고서 항목입니다.')
        if sum(len(s) for s in self.texts()) > 200000:
            raise ValueError('보고서 본문은 20만 자까지 저장할 수 있습니다.')
        if len(self.model_dump_json().encode()) > MAX_JSON_BYTES:
            raise ValueError('보고서 데이터 크기가 너무 큽니다.')
        return self

    def texts(self, *, searchable_only=False):
        for field in self.definition:
            if searchable_only and not field.searchable:
                continue
            value = self.values.get(field.id)
            if isinstance(value, str):
                yield value
            elif isinstance(value, tuple):
                yield from value


class CaseReportInput(InputModel):
    kind: ReportKind
    format: ReportFormat
    status: Literal['not_started', 'in_progress', 'completed'] | None = None
    template_id: Identifier | None = None
    template_version: Positive | None = None
    schema_version: Literal[1] | None = None
    data: ReportData | None = None
    html: Text | None = None

    @model_validator(mode='after')
    def check_source(self):
        fields = (self.template_id, self.template_version, self.schema_version, self.data)
        if self.format == 'legacy_html':
            if self.html is None or any(v is not None for v in fields):
                raise ValueError('기존 자유서식은 HTML 원문만 사용합니다.')
        elif self.html is not None or any(v is None for v in fields):
            raise ValueError('항목별 보고서의 서식과 버전, 내용을 확인하세요.')
        return self


class CaseReport(CaseReportInput, CaseStamp):
    pass


class ReportDraft(CaseReport):
    session_id: Identifier
    base_revision: int = Field(ge=0, strict=True)


class CaseTemplateInput(ReportDefinition):
    template_id: Identifier
    kind: ReportKind
    name: str = Field(min_length=1, max_length=200)
    schema_version: Literal[1] = 1


class CaseTemplate(CaseTemplateInput, AuthoredRecord):
    template_version: Positive
    created_at: datetime
    updated_at: datetime


class GoalCriteria(InputModel):
    goal: str = Field(min_length=1, max_length=2000)
    method: str = Field(default='', max_length=2000)
    baseline: str = Field(default='', max_length=2000)
    target: str = Field(default='', max_length=2000)
    scale: str = Field(default='', max_length=2000)


class CaseGoalInput(GoalCriteria):
    position: int = Field(default=0, ge=0, strict=True)
    status: Literal['active', 'ended'] = 'active'


class CaseGoal(CaseGoalInput, CaseStamp):
    id: Positive


class GoalReviewInput(InputModel):
    goal_id: Positive
    reviewed_on: date
    counseling_id: Positive | None = None
    score: StrictInt | None = Field(default=None, ge=-(2**63), le=2**63 - 1)
    notes: str = Field(default='', max_length=20000)


class GoalReview(GoalReviewInput, CaseStamp):
    id: Positive
    criteria: GoalCriteria


class FollowupInput(InputModel):
    planned_on: date | None = None
    plan: str = Field(default='', max_length=20000)
    counseling_id: Positive | None = None

    @model_validator(mode='after')
    def check_plan(self):
        if not self.plan and not self.planned_on:
            raise ValueError('추수 상담 계획이나 예정일을 입력하세요.')
        return self


class Followup(FollowupInput, CaseStamp):
    id: Positive


class CaseEvidenceInput(InputModel):
    kind: ReportKind | None = None
    format: ReportFormat | None = None
    counseling_id: Positive | None = None
    test_id: Positive | None = None

    @model_validator(mode='after')
    def check_source(self):
        if (self.counseling_id is None) == (self.test_id is None):
            raise ValueError('일지 또는 검사 한 건을 선택하세요.')
        if (self.kind is None) != (self.format is None):
            raise ValueError('보고서 종류와 형식을 함께 선택하세요.')
        return self


class CaseEvidence(CaseEvidenceInput, AuthoredRecord):
    id: Positive
    case_id: Positive
    created_at: datetime


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('중복된 JSON 항목입니다.')
    return result


def decode_json(value):
    if not isinstance(value, str) or len(value.encode()) > MAX_JSON_BYTES:
        raise ValueError('사례 데이터 크기 또는 형식이 잘못되었습니다.')
    return json.loads(value, object_pairs_hook=_unique_fields)


_RECORDS = {
    'case_states': CaseState, 'case_reports': CaseReport, 'case_report_versions': CaseReport,
    'case_report_drafts': ReportDraft, 'case_templates': CaseTemplate, 'case_goals': CaseGoal,
    'case_goal_reviews': GoalReview, 'case_followups': Followup, 'case_evidence': CaseEvidence,
}


def case_record(table, row):
    """저장소 조회 및 복원용. 현재 자유서식의 본문은 호출자가 기존 열에서 읽는다."""
    data = dict(row)
    for field in ('data', 'definition', 'criteria'):
        if field + '_json' in data:
            encoded = data.pop(field + '_json')
            data[field] = decode_json(encoded) if encoded is not None else None
    if table == 'case_reports' and data['format'] == 'legacy_html':
        data.setdefault('html', '')
    return _RECORDS[table].model_validate(data)
