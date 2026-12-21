"""사례 저장 형식. 원본과 백업을 읽을 때 같은 규칙으로 검사한다."""

import json
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictBool, StrictInt, TypeAdapter, model_validator

from maeumnarae.core.models import AuthoredRecord, InputModel
from maeumnarae.core.report_forms import (
    MAX_JSON_BYTES, FormData, Identifier, Positive, ReportForm, ReportKind, Sections, Text, VersionOne,
)
from maeumnarae.core.rich_text import editor_text

ReportStatus = Literal['not_started', 'in_progress', 'completed']
ReportFormat = Literal['legacy_html', 'structured']
HTML_FIELDS = {'intake': 'intake_html', 'formulation': 'report_html', 'closing': 'closing_html'}


class CaseStamp(AuthoredRecord):
    case_id: Positive
    revision: Positive
    created_at: datetime
    updated_at: datetime


class CaseStateInput(InputModel):
    status: Literal['intake', 'active', 'paused', 'closed', 'follow_up'] | None = None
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


class CaseSummary(CaseStateInput):
    id: Positive
    student_id: Positive
    title: str
    created_at: datetime
    updated_at: datetime
    revision: int
    intake: ReportStatus | None
    formulation: ReportStatus | None
    closing: ReportStatus | None
    structured_intake: ReportStatus | None = None
    structured_formulation: ReportStatus | None = None
    structured_closing: ReportStatus | None = None
    completed_count: int
    last_completed: datetime | None
    scheduled_count: int


class CaseState(CaseStateInput, CaseStamp):
    pass


class ReportField(InputModel):
    id: Identifier
    label: str = Field(min_length=1, max_length=200)
    hint: str = Field(default='', max_length=1000)
    searchable: StrictBool = False


FlatFields = Annotated[tuple[ReportField, ...], Field(max_length=200)]


class ReportDefinition(InputModel):
    definition: FlatFields

    @model_validator(mode='after')
    def unique_fields(self):
        if len({field.id for field in self.definition}) != len(self.definition):
            raise ValueError('서식 항목 번호가 중복됩니다.')
        return self


class ReportData(ReportDefinition):
    """1단계의 평면 서식. 입력 유형을 추정하거나 새 정의로 덮어쓰지 않는다."""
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


ReportBody = ReportData | FormData
REPORT_BODY = TypeAdapter(ReportBody)


def report_search_text(content: ReportBody | str) -> str:
    if isinstance(content, str):
        return editor_text(content)
    return '\n'.join(text for text in content.texts(searchable_only=True) if text.strip())


class CaseReportInput(InputModel):
    kind: ReportKind
    format: ReportFormat
    status: ReportStatus | None = None
    template_id: Identifier | None = None
    template_version: Positive | None = None
    schema_version: VersionOne | None = None
    data: ReportBody | None = None
    html: Text | None = None

    @classmethod
    def from_form(cls, data: FormData, *, status: ReportStatus | None = None):
        form = data.definition
        return cls(kind=form.kind, format='structured', status=status, schema_version=1,
                   template_id=form.template_id, template_version=form.template_version, data=data)

    @model_validator(mode='after')
    def check_source(self):
        fields = (self.template_id, self.template_version, self.schema_version, self.data)
        if self.format == 'legacy_html':
            if self.html is None or any(v is not None for v in fields):
                raise ValueError('기존 자유서식은 HTML 원문만 사용합니다.')
        elif self.html is not None or any(v is None for v in fields):
            raise ValueError('항목별 보고서의 서식과 버전, 내용을 확인하세요.')
        elif isinstance(self.data, FormData):
            form = self.data.definition
            if (self.kind, self.template_id, self.template_version) != (form.kind, form.template_id, form.template_version):
                raise ValueError('보고서 종류 또는 서식 버전이 원본과 다릅니다.')
            if self.status == 'completed' and self.data.missing():
                raise ValueError('작성 완료 전에 필수 항목을 입력하세요.')
        return self


class CaseReport(CaseReportInput, CaseStamp):
    pass


class ReportDraft(CaseReport):
    session_id: Identifier
    base_revision: int = Field(ge=0, strict=True)


class CaseTemplateInput(ReportDefinition):
    definition: FlatFields | Sections
    template_id: Identifier
    kind: ReportKind
    name: str = Field(min_length=1, max_length=200)
    schema_version: VersionOne = 1


class CaseTemplate(CaseTemplateInput, AuthoredRecord):
    template_version: Positive
    created_at: datetime
    updated_at: datetime

    def form(self) -> ReportForm:
        return ReportForm(template_id=self.template_id, template_version=self.template_version,
                          kind=self.kind, name=self.name, sections=self.definition)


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
