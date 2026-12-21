"""개인 서식 편집과 교환. 사례·보고서·학생·작성자 정보는 교환 모델에서 받지 않는다."""

import json
import re
from uuid import uuid4

from pydantic import Field, ValidationError, model_validator

from maeumnarae.core.case_models import CaseTemplateInput, decode_json
from maeumnarae.core.models import InputModel
from maeumnarae.core.report_forms import MAX_TEXT, Label, ReportForm, ReportKind, Sections
from maeumnarae.services.case_management.closing import CLOSING
from maeumnarae.services.case_management.formulation import FORMULATION
from maeumnarae.services.case_management.intake import INTAKE

BUILTINS = {form.kind: form for form in (INTAKE, FORMULATION, CLOSING)}
KINDS = {kind: form.name for kind, form in BUILTINS.items()}
TYPES = dict(text='한 줄', multiline='여러 줄', rich_text='서식 있는 글', single='하나 선택', multiple='여러 개 선택',
             checkbox='예 / 아니요', date='날짜', number='숫자', scale='척도', list='목록', table='표',
             linked='학생 정보 자동 표시', hypotheses='상담 가설')
MAX_BYTES = 256 * 1024
FORMAT = 'maeumnarae.case-template'
_UNSAFE = re.compile(r'[<>\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]')
_SIZE_ERROR = '서식 크기가 256KB를 초과합니다. 항목이나 안내 문구를 줄여 주세요.'


class TemplateError(ValueError):
    pass


class BlankTemplate(InputModel):
    kind: ReportKind
    name: Label
    description: str = Field(default='', max_length=1000)
    sections: Sections

    @model_validator(mode='after')
    def check_blank(self):
        fields = [f for section in self.sections for f in section.fields]
        if any(f.default is not None for f in fields):
            raise ValueError('입력값이 포함된 서식은 사용할 수 없습니다.')
        if sum(f.type == 'linked' for f in fields) > 1:
            raise ValueError('학생 정보 자동 표시는 한 번만 추가하세요.')
        if any(f.type == 'linked' and (f.searchable or f.max_length != MAX_TEXT) for f in fields):
            raise ValueError('학생 정보 자동 표시 항목은 통합검색이나 별도 길이 제한을 지원하지 않습니다.')
        if any(abs(n) > 2**53 - 1 for f in fields for n in (f.minimum, f.maximum) if n is not None):
            raise ValueError('숫자 범위가 너무 큽니다.')
        # 화면 표시 순서와 조건의 평가 순서를 일치시킨다.
        if any(s.order for s in self.sections) or any(f.order for f in fields):
            raise ValueError('섹션과 항목은 배열 순서대로 배치해 주세요.')
        if _UNSAFE.search(self.model_dump_json()):
            raise ValueError('HTML 기호를 사용할 수 없습니다.')
        return self

    @classmethod
    def from_form(cls, form: ReportForm, description=''):
        # 사용자 입력과 연결되는 기본값도 복제·공유하지 않는다.
        return cls(kind=form.kind, name=form.name, description=description, sections=[
            dict(id=s.id, title=s.title, fields=[
                f.model_dump(exclude={'default', 'order'}) for f in fields])
            for s, fields in form.ordered()])

    def form(self, template_id='preview', version=1):
        return ReportForm(template_id=template_id, template_version=version, kind=self.kind,
                          name=self.name, sections=self.sections)

    def as_input(self, template_id=None):
        return CaseTemplateInput(template_id=template_id or 'user.' + uuid4().hex, kind=self.kind,
                                 name=self.name, description=self.description, definition=self.sections)


def _check_tree(value, depth=0):
    if depth > 10:
        raise TemplateError('서식의 중첩 구조가 너무 깊습니다.')
    if isinstance(value, dict):
        if 'default' in value:
            raise TemplateError('기본 입력값은 서식 파일에 포함할 수 없습니다.')
        for key, item in value.items():
            if _UNSAFE.search(key):
                raise TemplateError('허용되지 않은 설정 이름입니다.')
            _check_tree(item, depth + 1)
    elif isinstance(value, list):
        if len(value) > 200:
            raise TemplateError('섹션, 항목, 선택지와 표 열은 각각 200개 이하로 구성하세요.')
        for item in value:
            _check_tree(item, depth + 1)
    elif isinstance(value, str) and _UNSAFE.search(value):
        raise TemplateError('HTML 기호나 제어 문자는 사용할 수 없습니다.')
    elif isinstance(value, float):
        raise TemplateError('서식 설정의 숫자는 정수만 사용할 수 있습니다.')


def validate_template(data):
    """가져오기와 화면 편집 양쪽에서 닫힌 형식과 엔진의 조건 참조를 검사한다."""
    _check_tree(data)
    try:
        result = BlankTemplate.model_validate(data)
    except ValidationError as error:
        first = error.errors(include_input=False, include_url=False)[0]
        if first['type'] == 'value_error':
            raise TemplateError(str(first['ctx']['error'])) from None
        location = first['loc']
        if location == ('name',):
            raise TemplateError('서식 이름을 1~200자로 입력하세요.') from None
        if location == ('sections',):
            raise TemplateError('항목이 있는 섹션을 하나 이상 추가하세요.') from None
        if location and location[0] == 'sections' and len(location) >= 3:
            position = f'{location[1] + 1}번째 섹션'
            if location[2] == 'fields':
                if len(location) == 3:
                    raise TemplateError(f'{position}에 항목을 추가하거나 빈 섹션을 삭제하세요.') from None
                position += f'의 {location[3] + 1}번째 항목'
            raise TemplateError(f'{position}의 이름과 설정을 확인하세요.') from None
        raise TemplateError('서식의 문서 종류와 설정을 확인하세요.') from None
    if len(result.model_dump_json().encode()) > MAX_BYTES:
        raise TemplateError(_SIZE_ERROR)
    return result


def export_json(template: BlankTemplate) -> bytes:
    if type(template) is not BlankTemplate:
        raise TemplateError('빈 서식만 내보낼 수 있습니다.')
    data = template.model_dump(mode='json', exclude_defaults=True)
    validate_template(data)
    content = json.dumps(dict(format=FORMAT, version=1, template=data), ensure_ascii=False,
                         separators=(',', ':'), allow_nan=False).encode()
    if len(content) > MAX_BYTES:
        raise TemplateError(_SIZE_ERROR)
    return content


def import_json(content: bytes) -> BlankTemplate:
    if not isinstance(content, bytes) or len(content) > MAX_BYTES:
        raise TemplateError(_SIZE_ERROR)
    try:
        document = decode_json(content.decode('utf-8-sig'))
    except (ValueError, RecursionError):
        raise TemplateError('중복된 키가 없는 UTF-8 JSON 파일을 선택하세요.') from None
    if not isinstance(document, dict) or document.get('format') != FORMAT:
        raise TemplateError('마음나래 사례 서식 JSON 파일을 선택하세요.')
    if type(document.get('version')) is not int or document['version'] != 1:
        raise TemplateError('지원하지 않는 서식 버전입니다. 버전 1 파일을 선택하세요.')
    if set(document) != {'format', 'version', 'template'}:
        raise TemplateError('서식 파일에 허용되지 않은 정보가 있습니다.')
    return validate_template(document['template'])


def available_name(name, names):
    taken = set(names)
    if name not in taken:
        return name
    index = 1
    while True:
        suffix = ' (사본)' if index == 1 else f' (사본 {index})'
        candidate = name[:200 - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        index += 1


def named(label):
    return dict(id=uuid4().hex, label=label)


def new_field():
    return dict(**named('새 항목'), type='multiline')


def new_section():
    return dict(id=uuid4().hex, title='새 섹션', fields=[new_field()])


class TemplateDraft:
    """편집 중 빈 이름 등은 허용하되 조건을 깨뜨리는 재배치나 삭제는 되돌린다."""

    def __init__(self, kind, template=None):
        self.data = (template.model_dump(mode='json', exclude_defaults=True) if template else
                     dict(kind=kind, name='', sections=[new_section()]))
        self.sections = self.data['sections']

    def fields(self):
        return [f for s in self.sections for f in s['fields']]

    def validate(self):
        return validate_template(self.data)

    def sources(self, target):
        for field in self.fields():
            if field is target:
                break
            if field['type'] in ('single', 'multiple', 'checkbox'):
                yield field

    def check_order(self):
        for field in self.fields():
            rule = field.get('show_when')
            if rule and not any(f['id'] == rule['field_id'] for f in self.sources(field)):
                raise TemplateError('표시 조건의 기준 항목을 먼저 배치하거나 연결된 조건을 해제하세요.')

    def move(self, source, index, target, position):
        item = source.pop(index)
        target.insert(position, item)
        try:
            self.check_order()
        except TemplateError:
            target.remove(item)
            source.insert(index, item)
            raise

    def remove(self, items, item):
        index = items.index(item)
        items.remove(item)
        try:
            self.check_order()
        except TemplateError:
            items.insert(index, item)
            raise

    def referenced(self, field, option=None):
        return any(rule['field_id'] == field['id'] and (option is None or rule['equals'] == option['id'])
                   for f in self.fields() if (rule := f.get('show_when')))
