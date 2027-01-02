"""사례 저장 형식. 원본과 백업을 읽을 때 같은 규칙으로 검사한다."""

import json
from datetime import date, datetime
from typing import Annotated, Literal, get_args

from pydantic import ConfigDict, Field, StrictBool, StrictInt, TypeAdapter, model_validator

from maeumnarae.core.models import AuthoredRecord, InputModel
from maeumnarae.core.report_forms import (
    MAX_JSON_BYTES, FormData, Identifier, Positive, ReportForm, ReportKind, Sections, Text, VersionOne,
)
from maeumnarae.core.relationship_maps import Ecomap, Genogram, MapKind
from maeumnarae.core.rich_text import editor_text

ReportFormat = Literal['legacy_html', 'structured']
WorkState = Literal['writing', 'review', 'complete']
FieldMark = Literal['later', 'na']
WORK_LABELS = {'writing': '작성 중', 'review': '검토 필요', 'complete': '작성 완료'}
MARK_LABELS = {'later': '나중에 검토', 'na': '해당 없음'}
HTML_FIELDS = {'intake': 'intake_html', 'formulation': 'report_html', 'closing': 'closing_html'}


class CaseStamp(AuthoredRecord):
    case_id: Positive
    revision: Positive
    created_at: datetime
    updated_at: datetime


class DiagramRecord(AuthoredRecord):
    revision: Positive
    created_at: datetime
    updated_at: datetime
    kind: MapKind
    data: Genogram | Ecomap = Field(discriminator='kind')

    @model_validator(mode='before')
    @classmethod
    def stored_keys(cls, row):
        # 저장된 항목의 키를 새로 만들면 다시 읽을 때마다 연결 대상이 달라진다.
        data = row.get('data') if isinstance(row, dict) else None
        if isinstance(data, dict):
            if 'version' not in data or any(
                    not isinstance(data.get(key), (list, tuple)) or any(not isinstance(item, dict) or 'id' not in item
                                                              for item in data[key])
                    for key in ('nodes', 'links')):
                raise ValueError('사례 도식의 버전과 항목 식별자를 확인하세요.')
        return row

    @model_validator(mode='after')
    def check_kind(self):
        if self.kind != self.data.kind:
            raise ValueError('사례 도식의 종류가 다릅니다.')
        return self


class CaseDiagram(DiagramRecord):
    case_id: Positive


class StudentGenogram(DiagramRecord):
    student_id: Positive
    kind: Literal['genogram']
    data: Genogram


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
    completed_count: int
    last_completed: datetime | None
    scheduled_count: int
    report_states: dict[ReportKind, dict[ReportFormat, WorkState]] = Field(default_factory=dict)

    def report_label(self, kind):
        states = self.report_states.get(kind, {}).values()
        return next((WORK_LABELS[s] for s in ('review', 'writing', 'complete') if s in states), '미작성')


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


class ReportReview(InputModel):
    version: VersionOne
    state: WorkState = 'writing'
    marks: dict[Identifier, FieldMark] = Field(default_factory=dict, max_length=200)

    def mark(self, field, value):
        marks = dict(self.marks)
        if value:
            marks[field.id] = value
        else:
            marks.pop(field.id, None)
        result = ReportReview(version=1, state=self.state, marks=marks)
        result.check_field(field)
        return result

    def check_field(self, field):
        if field.type == 'linked':
            raise ValueError('자동 표시 항목은 검토 상태를 지정할 수 없습니다.')
        if field.required and self.marks.get(field.id) == 'na':
            raise ValueError('필수 항목은 해당 없음으로 표시할 수 없습니다.')

    def encoded(self):
        return self.model_dump_json() if self.state != 'writing' or self.marks else None


class CaseReportInput(InputModel):
    kind: ReportKind
    format: ReportFormat
    template_id: Identifier | None = None
    template_version: Positive | None = None
    schema_version: VersionOne | None = None
    data: ReportBody | None = None
    html: Text | None = None
    review: ReportReview = ReportReview(version=1)

    @classmethod
    def from_form(cls, data: FormData, *, review=None):
        form = data.definition
        return cls(kind=form.kind, format='structured', schema_version=1,
                   template_id=form.template_id, template_version=form.template_version, data=data,
                   review=review or ReportReview(version=1))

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
            if self.review.state == 'complete' and self.data.missing():
                raise ValueError('필수 항목을 입력한 뒤 작성 완료를 선택하세요.')
        if self.review.marks:
            by_id = {f.id: f for f in self.data.definition.fields()} if isinstance(self.data, FormData) else {}
            for key in self.review.marks:
                if key not in by_id:
                    raise ValueError('검토 표시가 보고서 항목과 일치하지 않습니다.')
                self.review.check_field(by_id[key])
        return self


class VersionNote(InputModel):
    change_reason: str = Field(default='', max_length=500)
    counseling_id: Positive | None = None


class CaseReport(CaseReportInput, CaseStamp, VersionNote):
    pass


class ReportDraft(CaseReportInput, AuthoredRecord):
    case_id: Positive | None = None
    student_id: Positive | None = None
    case_title: str | None = Field(default=None, max_length=200)
    session_id: Identifier
    base_revision: int = Field(ge=0, strict=True)
    revision: Positive
    created_at: datetime
    updated_at: datetime

    @model_validator(mode='after')
    def check_owner(self):
        if (self.case_id is None) == (self.student_id is None):
            raise ValueError('임시본의 학생 또는 사례를 확인하세요.')
        return self


class CaseTemplateInput(ReportDefinition):
    description: str = Field(default='', max_length=1000)
    definition: FlatFields | Sections
    template_id: Identifier
    kind: ReportKind
    name: str = Field(min_length=1, max_length=200)
    schema_version: VersionOne = 1


class CaseTemplate(CaseTemplateInput, AuthoredRecord):
    is_default: Annotated[StrictInt, Field(ge=0, le=1)] = 0
    template_version: Positive
    created_at: datetime
    updated_at: datetime

    def form(self) -> ReportForm:
        return ReportForm(template_id=self.template_id, template_version=self.template_version,
                          kind=self.kind, name=self.name, sections=self.definition)


GoalText = Annotated[str, Field(max_length=2000)]
ScaleLimit = Annotated[StrictInt, Field(ge=-(2**31), le=2**31 - 1)]
GoalArea = Literal['교우관계', '의사소통', '정서조절', '불안과 긴장', '학교 적응', '자기이해', '학습 동기', '갈등 해결', '도움 요청', '기타']
GOAL_AREAS = get_args(GoalArea)


class GoalTemplateInput(InputModel):
    """개인 서식의 허용 항목만 정의한다. 목표나 사례의 원본 모델은 받지 않는다."""
    name: str = Field(min_length=1, max_length=100)
    area: GoalArea
    goal: str = Field(min_length=1, max_length=2000)
    indicator: GoalText = ''
    intervention: GoalText = ''
    evaluation: Literal['narrative', 'ten', 'custom', 'binary', 'frequency'] = 'narrative'
    direction: Literal['higher', 'lower'] | None = None

    @model_validator(mode='after')
    def check_direction(self):
        if self.evaluation in ('narrative', 'binary') and self.direction is not None:
            raise ValueError('수치로 평가할 때만 개선 방향을 설정하세요.')
        return self


class GoalTemplate(GoalTemplateInput):
    template_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    template_version: Positive


class GoalCriteria(InputModel):
    goal: str = Field(min_length=1, max_length=2000)
    method: GoalText = ''
    baseline: GoalText = ''
    target: GoalText = ''
    scale: GoalText = ''

    desired_change: GoalText = ''
    agreed_goal: GoalText = ''
    indicator: GoalText = ''
    intervention: GoalText = ''
    set_on: date | None = None
    review_on: date | None = None
    evaluation: Literal['legacy', 'narrative', 'ten', 'custom', 'binary', 'frequency'] = 'legacy'
    evidence: GoalText = ''
    scale_min: ScaleLimit | None = None
    scale_max: ScaleLimit | None = None
    direction: Literal['higher', 'lower'] | None = None

    @property
    def bounds(self):
        return {'ten': (0, 10), 'custom': (self.scale_min, self.scale_max),
                'binary': (0, 1), 'frequency': (0, 2**31 - 1)}.get(self.evaluation)

    def validate_score(self, score):
        if score is None or self.evaluation == 'legacy':
            return
        if not self.bounds or not self.bounds[0] <= score <= self.bounds[1]:
            raise ValueError('평가 방식과 척도 범위에 맞는 값을 입력하세요.')

    @model_validator(mode='after')
    def check_criteria(self):
        if self.evaluation == 'custom':
            if self.scale_min is None or self.scale_max is None or self.scale_min >= self.scale_max:
                raise ValueError('척도 최솟값은 최댓값보다 작아야 합니다.')
        elif self.scale_min is not None or self.scale_max is not None:
            raise ValueError('사용자 지정 척도에만 범위를 입력하세요.')
        if self.target and self.bounds:
            self.validate_score(int(self.target))
        return self


class CaseGoalInput(GoalCriteria):
    position: int = Field(default=0, ge=0, strict=True)
    status: Literal['planned', 'active', 'achieved', 'paused', 'revised', 'ended'] = 'active'


class CaseGoal(CaseGoalInput, CaseStamp):
    id: Positive


class GoalChange(InputModel):
    id: Positive
    case_id: Positive
    goal_id: Positive
    related_goal_id: Positive | None
    action: Literal['edit', 'successor', 'subgoal']
    changed_at: datetime
    reason: str = Field(max_length=500)
    before: CaseGoalInput
    after: CaseGoalInput

    @property
    def changed_fields(self):
        return tuple(key for key in CaseGoalInput.model_fields
                     if getattr(self.before, key) != getattr(self.after, key))

    @model_validator(mode='after')
    def check_change(self):
        if self.changed_at.utcoffset() is None:
            raise ValueError('변경 시각의 시간대를 확인하세요.')
        if self.action == 'edit':
            if self.related_goal_id is not None or not self.changed_fields:
                raise ValueError('수정된 목표 내용을 확인하세요.')
        elif self.related_goal_id is None or self.related_goal_id <= self.goal_id:
            raise ValueError('새로 만든 목표에만 연결할 수 있습니다.')
        return self


class GoalReviewInput(InputModel):
    goal_id: Positive
    reviewed_on: date
    counseling_id: Positive | None = None
    score: StrictInt | None = Field(default=None, ge=-(2**63), le=2**63 - 1)
    notes: str = Field(default='', max_length=20000)

    evaluator: Literal['unknown', 'client', 'counselor', 'other'] = 'unknown'
    change: str = Field(default='', max_length=20000)
    intervention: str = Field(default='', max_length=20000)
    next_plan: str = Field(default='', max_length=20000)


class GoalReview(GoalReviewInput, CaseStamp):
    id: Positive
    criteria: GoalCriteria

    @model_validator(mode='after')
    def check_measurement(self):
        self.criteria.validate_score(self.score)
        return self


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
    request_key: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    method: str = Field(default='', max_length=100)
    reminder: bool = False  # 기존 DB와 백업을 읽기 위한 필드
    postponed: bool = False
    notes: str = Field(default='', max_length=20000)
    result: str = Field(default='', max_length=20000)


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


class CaseConsultation(AuthoredRecord):
    case_id: Positive
    consultation_id: Positive
    created_at: datetime


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('파일에 중복된 항목이 있습니다.')
    return result


def decode_json(value):
    if not isinstance(value, str) or len(value.encode()) > MAX_JSON_BYTES:
        raise ValueError('사례 데이터 크기 또는 형식이 잘못되었습니다.')
    return json.loads(value, object_pairs_hook=_unique_fields)


_RECORDS = {
    'case_diagrams': CaseDiagram, 'student_genograms': StudentGenogram,
    'case_consultations': CaseConsultation,
    'case_states': CaseState, 'case_reports': CaseReport, 'case_report_versions': CaseReport,
    'case_report_drafts': ReportDraft, 'case_templates': CaseTemplate, 'case_goals': CaseGoal,
    'case_goal_reviews': GoalReview, 'case_goal_changes': GoalChange,
    'case_followups': Followup, 'case_evidence': CaseEvidence,
}


def case_record(table, row):
    """저장소 조회 및 복원용. 현재 자유서식의 본문은 호출자가 기존 열에서 읽는다."""
    data = dict(row)
    if table == 'case_goal_changes':
        before = decode_json(data.pop('before_json'))
        changes = decode_json(data.pop('changes_json'))
        if not isinstance(before, dict) or before.keys() != CaseGoalInput.model_fields.keys() or not isinstance(changes, dict):
            raise ValueError('목표 변경 이력의 항목을 확인하세요.')
        data.update(before=before, after={**before, **changes})
    if 'review_json' in data:
        review = data.pop('review_json')
        if review is not None:
            data['review'] = decode_json(review)
    for field in ('data', 'definition', 'criteria'):
        if field + '_json' in data:
            encoded = data.pop(field + '_json')
            data[field] = decode_json(encoded) if encoded is not None else None
    if table == 'case_reports' and data['format'] == 'legacy_html':
        data.setdefault('html', '')
    return _RECORDS[table].model_validate(data)
