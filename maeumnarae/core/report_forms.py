"""항목식 보고서의 작성 당시 서식과 값. 화면·저장·검색·복원에서 공유한다."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StringConstraints, model_serializer, model_validator,
)

from maeumnarae.core.models import InputModel
from maeumnarae.core.rich_text import clean_html, editor_text

MAX_JSON_BYTES = 1024 * 1024
MAX_TEXT = 200000
ReportKind = Literal['intake', 'formulation', 'closing']
Identifier = Annotated[str, StringConstraints(pattern=r'^[a-zA-Z0-9_.:-]{1,100}$', strip_whitespace=False)]
Positive = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
VersionOne = Annotated[int, Field(strict=True, ge=1, le=1)]
Text = Annotated[str, StringConstraints(strip_whitespace=False, max_length=MAX_TEXT)]
Label = Annotated[str, StringConstraints(min_length=1, max_length=200)]

EVIDENCE_ROLES = {'support': '가설을 뒷받침하는 기록', 'against': '가설과 일치하지 않는 기록', 'related': '관련 기록'}


Fingerprint = Annotated[str, StringConstraints(pattern=r'^[a-f0-9]{64}$')]


class ImportSource(InputModel):
    """학생·사례·목표 ID와 생성 시각으로 같은 번호를 재사용한 다른 원본을 구분한다."""
    source: Literal['intake', 'formulation', 'family', 'student', 'summary', 'goals', 'goal']
    key: Positive
    created: str = Field(min_length=1, max_length=80)
    fields: tuple[Identifier, ...] = Field(max_length=8)
    fingerprint: Fingerprint

    @model_validator(mode='after')
    def check_location(self):
        datetime.fromisoformat(self.created)
        if self.source not in ('intake', 'formulation') and len(self.fields) != 1:
            raise ValueError('원본 항목을 확인하세요.')
        return self


class ImportTrace(InputModel):
    # 문구나 행을 추가하면 한 항목에 여러 출처가 남을 수 있다.
    sources: tuple[ImportSource, ...] = Field(min_length=1)
    target: Fingerprint


class EvidenceLink(InputModel):
    role: Literal['support', 'against', 'related']
    source: Literal['intake', 'journal', 'test']
    key: Positive | Literal['legacy_html', 'structured']
    created: str = Field(min_length=1, max_length=80)
    field_id: Identifier | None = None
    title: str = Field(min_length=1, max_length=500)
    fingerprint: Fingerprint

    @model_validator(mode='after')
    def check_target(self):
        if (self.source == 'intake') != isinstance(self.key, str) or (
                self.field_id is not None and self.key != 'structured'):
            raise ValueError('근거의 종류와 원본 위치를 확인하세요.')
        return self


class Hypothesis(InputModel):
    model_config = ConfigDict(str_strip_whitespace=False)
    content: Text = ''
    supporting: Text = ''
    conflicting: Text = ''
    questions: Text = ''
    reviewed_on: Text = ''
    revised_on: Text = ''
    links: tuple[EvidenceLink, ...]

    def lines(self):
        for label, text in [('가설 내용', self.content), ('뒷받침하는 기록', self.supporting),
                            ('일치하지 않는 기록', self.conflicting), ('추가 확인이 필요한 사항', self.questions),
                            ('검토일', self.reviewed_on), ('수정일', self.revised_on)]:
            if text.strip():
                yield label, text
        for link in self.links:
            yield EVIDENCE_ROLES[link.role], link.title


Value = (Text | StrictInt | StrictFloat | StrictBool | tuple[Text, ...] | tuple[dict[Identifier, Text], ...]
         | tuple[Hypothesis, ...] | None)
FieldType = Literal['text', 'multiline', 'rich_text', 'single', 'multiple', 'checkbox',
                    'date', 'number', 'scale', 'list', 'table', 'linked', 'hypotheses']


class NamedItem(InputModel):
    """선택지와 표 열은 표시 문구 대신 ID로 값을 연결한다."""
    id: Identifier
    label: Label


class ShowWhen(InputModel):
    field_id: Identifier
    equals: Identifier | StrictBool


class FormField(NamedItem):
    model_config = ConfigDict(allow_inf_nan=False)
    type: FieldType
    hint: str = Field(default='', max_length=1000)
    order: StrictInt = 0
    required: StrictBool = False
    searchable: StrictBool = False
    printable: StrictBool = True
    default: Value = None
    show_when: ShowWhen | None = None
    choices: tuple[NamedItem, ...] = Field(default=(), max_length=200)
    dropdown: StrictBool = False
    role: Identifier | None = None
    initial_choice: Identifier | None = None
    columns: tuple[NamedItem, ...] = Field(default=(), max_length=200)
    max_length: int = Field(default=MAX_TEXT, strict=True, gt=0, le=MAX_TEXT)
    minimum: StrictInt | None = None
    maximum: StrictInt | None = None
    step: StrictInt = Field(default=1, gt=0, le=2**53 - 1)

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        # 이전 정의의 바이트 크기와 저장 한도를 유지한다.
        result = handler(self)
        if self.role is None:
            result.pop('role', None)
        if self.initial_choice is None:
            result.pop('initial_choice', None)
        if not self.dropdown:
            result.pop('dropdown', None)
        if self.step == 1:
            result.pop('step', None)
        if self.printable:
            result.pop('printable', None)
        return result

    @model_validator(mode='after')
    def check_spec(self):
        if self.initial_choice is not None and (self.type != 'single' or self.initial_choice not in self.options):
            raise ValueError('기본 선택값을 확인하세요.')
        if self.dropdown and self.type != 'single':
            raise ValueError('드롭다운은 객관식 질문에만 사용할 수 있습니다.')
        if bool(self.choices) != (self.type in ('single', 'multiple')):
            raise ValueError('선택 항목에만 선택지를 지정하세요.')
        if bool(self.columns) != (self.type == 'table'):
            raise ValueError('표에는 열 정의가 필요합니다.')
        for items in (self.choices, self.columns):
            if len({item.id for item in items}) != len(items):
                raise ValueError('선택지 또는 표 열의 ID가 중복됩니다.')
        if self.type == 'scale' and (self.minimum is None or self.maximum is None):
            raise ValueError('척도의 최솟값과 최댓값을 지정하세요.')
        if self.minimum is not None or self.maximum is not None:
            if self.type not in ('scale', 'number'):
                raise ValueError('숫자와 척도에만 범위를 지정하세요.')
            if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
                raise ValueError('허용 범위를 확인하세요.')
        if self.step != 1:
            if self.type != 'scale':
                raise ValueError('간격은 선형 배율에만 지정하세요.')
            if (self.maximum - self.minimum) % self.step:
                raise ValueError('최댓값과 최솟값의 차이가 간격의 배수가 되도록 설정하세요.')
        if self.type == 'linked' and self.default is not None:
            raise ValueError('연동 정보는 문서를 만들 때 지정하세요.')
        if self.type == 'hypotheses' and (self.default is not None or self.searchable):
            raise ValueError('가설은 기본값과 검색 대상에서 제외하세요.')
        self.check(self.default)
        return self

    @property
    def options(self):
        return {choice.id: choice.label for choice in self.choices}

    def check(self, value: Value):
        """미입력과 필수 검사는 분리한다. 숨은 값도 형식과 길이 검사를 거친다."""
        if value is None:
            return
        if self.type in ('text', 'multiline', 'rich_text', 'linked'):
            valid = isinstance(value, str) and len(value) <= self.max_length
            if valid and self.type == 'text':
                valid = '\r' not in value and '\n' not in value
        elif self.type == 'date':
            try:
                valid = isinstance(value, str) and (not value or date.fromisoformat(value).isoformat() == value)
            except ValueError:
                valid = False
        elif self.type == 'checkbox':
            valid = type(value) is bool
        elif self.type in ('number', 'scale'):
            valid = type(value) is int or (self.type == 'number' and type(value) is float)
            valid = valid and (self.minimum is None or value >= self.minimum)
            valid = valid and (self.maximum is None or value <= self.maximum)
            if self.type == 'scale':
                valid = valid and (value - self.minimum) % self.step == 0
        elif self.type == 'single':
            valid = isinstance(value, str) and value in self.options
        elif self.type == 'multiple':
            valid = (isinstance(value, tuple) and all(isinstance(v, str) for v in value)
                     and len(set(value)) == len(value) and set(value) <= self.options.keys())
        elif self.type == 'list':
            valid = isinstance(value, tuple) and all(isinstance(v, str) and len(v) <= self.max_length for v in value)
        elif self.type == 'hypotheses':
            valid = isinstance(value, tuple) and all(isinstance(row, Hypothesis) for row in value)
            if valid:
                for row in value:
                    for day in (row.reviewed_on, row.revised_on):
                        if day and date.fromisoformat(day).isoformat() != day:
                            raise ValueError('검토일과 수정일을 확인하세요.')
        else:
            columns = {column.id for column in self.columns}
            valid = isinstance(value, tuple) and all(
                isinstance(row, dict) and row.keys() <= columns
                and all(len(cell) <= self.max_length for cell in row.values()) for row in value)
        if not valid:
            raise ValueError('보고서 항목의 형식, 길이 또는 허용 값을 확인하세요.')

    def texts(self, value: Value):
        """값을 작성 당시 표시 의미로 풀어 쓴다. 안내·제목·링크 주소는 포함하지 않는다."""
        if value is None:
            return
        if self.type == 'rich_text':
            yield editor_text(value)
        elif self.type == 'single':
            yield self.options[value]
        elif self.type == 'multiple':
            options = self.options
            for key in value:
                yield options[key]
        elif self.type == 'checkbox':
            yield '예' if value else '아니요'
        elif self.type == 'list':
            yield from value
        elif self.type == 'hypotheses':
            for row in value:
                for _, text in row.lines():
                    yield text
        elif self.type == 'table':
            for row in value:
                for column in self.columns:
                    yield row.get(column.id, '')
        else:
            yield str(value)

    def empty(self, value: Value):
        return not any(text.strip() for text in self.texts(value))


class ReportSection(InputModel):
    id: Identifier
    title: Label
    order: StrictInt = 0
    fields: tuple[FormField, ...] = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=1000)
    detailed: StrictBool = False
    show_when: ShowWhen | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        result = handler(self)
        if not self.description:
            result.pop('description', None)
        if not self.detailed:
            result.pop('detailed', None)
        if self.show_when is None:
            result.pop('show_when', None)
        return result


def _ordered(items):
    # 같은 순서 값은 선언 순서를 유지한다.
    return tuple(sorted(items, key=lambda item: item.order))


def _check_sections(sections):
    if len({s.id for s in sections}) != len(sections):
        raise ValueError('섹션 ID가 중복됩니다.')
    fields = [f for s in sections for f in s.fields]
    if len(fields) > 200 or len({f.id for f in fields}) != len(fields):
        raise ValueError('항목은 중복 없는 ID로 200개까지 지정하세요.')
    # 앞서 선언한 선택 항목만 참조하면 순환이 없다. 출력 순서와는 독립적이다.
    roles = [field.role for field in fields if field.role]
    if len(set(roles)) != len(roles):
        raise ValueError('같은 역할은 한 항목에만 지정하세요.')
    previous = {}
    for field in (item for section in sections for item in (section, *section.fields)):
        if rule := field.show_when:
            source = previous.get(rule.field_id)
            if not source or not (
                (source.type == 'checkbox' and type(rule.equals) is bool)
                or (source.type in ('single', 'multiple') and rule.equals in source.options)
            ):
                raise ValueError('표시 조건의 기준 항목과 선택값을 확인하세요.')
        if isinstance(field, FormField):
            previous[field.id] = field
    return sections


Sections = Annotated[tuple[ReportSection, ...], Field(min_length=1, max_length=200), AfterValidator(_check_sections)]


class ReportForm(InputModel):
    template_id: Identifier
    template_version: Positive
    name: Label
    kind: ReportKind
    layout_version: VersionOne = 1
    sections: Sections

    def fields(self):
        for section in self.sections:
            yield from section.fields

    def visible_ids(self, values):
        visible = set()

        def matches(rule):
            if rule:
                source = values.get(rule.field_id)
                if rule.field_id not in visible or source is None:
                    return False
                return rule.equals in source if isinstance(source, (tuple, list)) else rule.equals == source
            return True

        for section in self.sections:
            if matches(section.show_when):
                for field in section.fields:
                    if matches(field.show_when):
                        visible.add(field.id)
        return visible

    def ordered(self):
        for section in _ordered(self.sections):
            yield section, _ordered(section.fields)


def _length(value):
    if isinstance(value, str):
        return len(value)
    if isinstance(value, tuple):
        if value and isinstance(value[0], Hypothesis):
            return sum(len(text) for row in value for _, text in row.lines())
        return sum(len(v) if isinstance(v, str) else sum(map(len, v.values())) for v in value)
    return 0


class FormData(InputModel):
    """기본값과 연동 값은 처음 한 번만 복사한다. 읽을 때는 저장된 정의와 값만 사용한다."""
    model_config = ConfigDict(str_strip_whitespace=False, allow_inf_nan=False)
    definition: ReportForm
    values: dict[Identifier, Value]
    origins: dict[Identifier, ImportTrace] = Field(default_factory=dict)

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        result = handler(self)
        if not self.origins:
            result.pop('origins', None)
        return result

    @classmethod
    def new(cls, form: ReportForm, *, linked: dict[str, str] | None = None):
        linked = linked or {}
        if linked.keys() - {f.id for f in form.fields() if f.type == 'linked'}:
            raise ValueError('지정할 수 없는 연동 항목입니다.')
        defaults = {f.id: clean_html(f.default) if f.type == 'rich_text' else f.default
                    for f in form.fields() if f.default is not None}
        defaults.update({f.id: f.initial_choice for f in form.fields() if f.initial_choice is not None})
        return cls(definition=form, values={**defaults, **linked})

    @model_validator(mode='after')
    def validate_values(self):
        fields = {field.id: field for field in self.definition.fields()}
        if any(k not in fields or fields[k].type not in ('multiline', 'text', 'table', 'number', 'date')
               for k in self.origins):
            raise ValueError('가져온 항목의 위치를 확인하세요.')
        if self.values.keys() - fields.keys():
            raise ValueError('서식에 없는 보고서 항목입니다.')
        if sum(map(_length, self.values.values())) > MAX_TEXT:
            raise ValueError('보고서 본문은 20만 자까지 저장할 수 있습니다.')
        for key, value in self.values.items():
            fields[key].check(value)
        # 빈 행도 표시할 때 입력 요소가 생긴다. 희소한 표의 모든 빈 열까지 센다.
        cells = sum(len(value) * (len(fields[key].columns) or 1)
                    for key, value in self.values.items() if isinstance(value, tuple))
        cells += sum(5 + len(row.links) for key, rows in self.values.items()
                     if fields[key].type == 'hypotheses' for row in rows or ())
        if cells > 10000:
            raise ValueError('보고서의 반복 항목과 표 셀이 너무 많습니다.')
        if len(self.model_dump_json().encode()) > MAX_JSON_BYTES:
            raise ValueError('보고서 데이터 크기가 너무 큽니다.')
        return self

    def updated(self, changes, *, origins=None):
        fields = {field.id: field for field in self.definition.fields()}
        if any(key not in fields or fields[key].type == 'linked' for key in changes):
            raise ValueError('편집할 수 없는 항목입니다.')
        values = dict(self.values)
        for key, value in changes.items():
            if fields[key].type == 'rich_text' and isinstance(value, str):
                fields[key].check(value)
                value = clean_html(value)
            values[key] = value
        return FormData(definition=self.definition, values=values,
                        origins=self.origins if origins is None else origins)

    def visible_sections(self):
        visible = self.definition.visible_ids(self.values)
        for section, fields in self.definition.ordered():
            if shown := tuple(f for f in fields if f.id in visible):
                yield section, shown

    def missing(self):
        return tuple(f.id for _, fields in self.visible_sections() for f in fields
                     if f.required and f.empty(self.values.get(f.id)))

    def texts(self, *, searchable_only=False):
        for _, fields in self.visible_sections():
            for field in fields:
                if not searchable_only or field.searchable:
                    yield from field.texts(self.values.get(field.id))
