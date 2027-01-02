"""개인 서식 편집과 교환. 사례·보고서·학생·작성자 정보는 교환 모델에서 받지 않는다."""

import json
import re
from copy import deepcopy
from uuid import uuid4

from pydantic import Field, ValidationError, model_validator

from maeumnarae.core.case_models import CaseTemplateInput, decode_json
from maeumnarae.core.models import InputModel
from maeumnarae.core.report_forms import MAX_TEXT, Label, ReportForm, ReportKind, Sections
from maeumnarae.services.case_management.intake import BASIC, INTAKE
from maeumnarae.services.case_management.report_roles import BUILTINS, CATALOG, roles_for

KINDS = {kind: form.name for kind, form in BUILTINS.items()}
TYPES = dict(text='단답형', multiline='장문형', rich_text='서식 있는 글', single='객관식 질문', multiple='체크박스',
             checkbox='예 / 아니요', date='날짜', number='숫자', scale='선형 배율', list='목록', table='표',
             linked='학생 정보 자동 표시', hypotheses='상담 가설')
FIXED_SECTIONS = {'intake': ('basic',), 'closing': ('basic', 'summary'), 'formulation': ()}
FIXED_MESSAGE = '고정 섹션과 소속 항목은 변경하거나 이동할 수 없습니다.'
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
        if self.kind != 'intake' and any(s.detailed for s in self.sections):
            raise ValueError('상세 접수 설정은 접수 면접에서만 사용할 수 있습니다.')
        for f in fields:
            if not f.role:
                continue
            spec = CATALOG[self.kind].get(f.role)
            if not spec or spec.type != f.type:
                raise ValueError(f'‘{f.label}’의 항목 역할과 입력 형식을 확인하세요.')
            if f.role == 'custom' and len(f.columns) != len(spec.columns):
                raise ValueError('전후 비교표는 항목, 상담 전, 상담 후 열만 사용합니다.')
            if not {c.id for c in spec.columns} <= {c.id for c in f.columns}:
                raise ValueError(f'‘{f.label}’의 연동에 필요한 표 열을 모두 연결하세요.')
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
    def from_form(cls, form: ReportForm, description='', *, include_initial=False):
        # 사용자 입력과 연결되는 기본값도 복제·공유하지 않는다.
        roles = {fid: role for role, fid in roles_for(form).items()}
        sections = []
        for section, fields in form.ordered():
            items = []
            for field in fields:
                item = field.model_dump(exclude={'default', 'order'})
                if field.id in roles:
                    item['role'] = roles[field.id]
                if include_initial and field.type == 'single' and field.default is not None:
                    item['initial_choice'] = field.default
                items.append(item)
            sections.append(dict(id=section.id, title=section.title, description=section.description,
                                 fields=items, show_when=section.show_when,
                                 detailed=section.detailed or (form == INTAKE and section.id not in BASIC)))
        return cls(kind=form.kind, name=form.name, description=description, sections=sections)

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
        raise TemplateError('서식 파일을 읽을 수 없습니다. 마음나래에서 서식을 다시 내보낸 후 가져오세요.') from None
    if not isinstance(document, dict) or document.get('format') != FORMAT:
        raise TemplateError('마음나래에서 내보낸 사례 보고서 서식 파일을 선택하세요.')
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
        self._fixed = []

    def pin_sections(self):
        """편집과 가져오기에만 적용한다. 작성 당시의 보고서 정의는 변경하지 않는다."""
        kind = self.data['kind']
        keys = FIXED_SECTIONS[kind]
        if not keys or self._fixed:
            return
        original = BlankTemplate.from_form(BUILTINS[kind])
        pinned = [s.model_dump(mode='json', exclude_defaults=True) for s in original.sections if s.id in keys]
        fixed_fields = {f['id']: f for section in pinned for f in section['fields']}
        taken = set()
        remaining = []
        for section in self.sections:
            extra = []
            for field in section['fields']:
                key = field.get('role')
                if kind == 'intake' and field['type'] == 'linked':
                    key = 'student_snapshot'
                if not key and section['id'] in keys and field['id'] in fixed_fields:
                    key = field['id']
                if not key and kind == 'intake' and section['title'] == '기본 정보':
                    key = next((k for k, spec in fixed_fields.items() if spec['label'] == field['label']), None)
                spec = fixed_fields.get(key)
                if spec and field['type'] == spec['type'] and key not in taken:
                    taken.add(key)
                    spec['id'] = field['id']
                    continue
                extra.append(field)
            if extra or not section['fields']:
                remaining.append(dict(section, fields=extra))

        # 보존할 사용자 항목의 ID와 조건 참조를 변경하지 않는다.
        for section in remaining:
            if section['id'] in keys:
                section['id'] = uuid4().hex
            if any(section['title'] == fixed['title'] for fixed in pinned):
                section['title'] += ' (추가 항목)'
        field_ids = {f['id'] for s in remaining for f in s['fields']}
        for section in pinned:
            for field in section['fields']:
                if field['id'] in field_ids:
                    field['id'] = uuid4().hex
                field_ids.add(field['id'])
        self.sections[:] = pinned + remaining
        self._fixed = deepcopy(pinned)

    @property
    def fixed_count(self):
        return len(self._fixed)

    def is_fixed(self, item):
        return any(item is s or any(item is f for f in s['fields']) for s in self.sections[:self.fixed_count])

    def check_fixed(self):
        if self.sections[:self.fixed_count] != self._fixed:
            raise TemplateError(FIXED_MESSAGE)

    def fields(self):
        return [f for s in self.sections for f in s['fields']]

    def validate(self):
        self.check_fixed()
        return validate_template(self.data)

    def items(self):
        for section in self.sections:
            yield section
            yield from section['fields']

    def sources(self, target):
        for field in self.items():
            if field is target:
                break
            if field.get('type') in ('single', 'multiple', 'checkbox'):
                yield field

    def check_order(self):
        self.check_fixed()
        for field in self.items():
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
                   for f in self.items() if (rule := f.get('show_when')))

    def duplicate(self, item, *, manual_student=False):
        if self.is_fixed(item):
            raise TemplateError(FIXED_MESSAGE)
        count = len(item['fields']) if 'fields' in item else 1
        if len(self.fields()) + count > 200 or ('fields' in item and len(self.sections) >= 200):
            raise TemplateError('섹션과 항목은 각각 200개까지 추가할 수 있습니다.')
        copy = deepcopy(item)
        key = 'title' if 'fields' in item else 'label'
        copy[key] = copy[key][:195] + ' (복사)'
        copy['id'] = uuid4().hex
        # 선택지 ID는 항목 안에서만 고유하다. 다른 항목의 같은 ID와 섞지 않는다.
        ids, options = {}, {}
        for field in copy.get('fields', [copy]):
            if field['type'] == 'linked':
                if not manual_student:
                    raise TemplateError('학생 정보 자동 표시 항목은 한 번만 사용할 수 있습니다.')
                field['type'] = 'multiline'
            if field is not copy:
                new_id = uuid4().hex
                ids[field['id']] = new_id
                field['id'] = new_id
            field.pop('role', None)
            for option in field.get('choices', []) + field.get('columns', []):
                old = option['id']
                option['id'] = uuid4().hex
                options[field['id'], old] = option['id']
                if field.get('initial_choice') == old:
                    field['initial_choice'] = option['id']
            if rule := field.get('show_when'):
                rule['field_id'] = ids.get(rule['field_id'], rule['field_id'])
                rule['equals'] = options.get((rule['field_id'], rule['equals']), rule['equals'])
        return copy

    def set_slot(self, field, option, slot):
        """선택지 역할을 바꿔도 기존 기본값과 표시 조건은 같은 선택지를 가리킨다."""
        old = option['id']
        new = slot or uuid4().hex
        if field.get('initial_choice') == old:
            field['initial_choice'] = new
        for item in self.items():
            rule = item.get('show_when')
            if rule and rule['field_id'] == field['id'] and rule['equals'] == old:
                rule['equals'] = new
        option['id'] = new

    def insert_section(self, section_id):
        """기본 섹션을 새 ID로 가져오되 기존 선택 항목과 연결된 조건은 유지한다."""
        if self.fixed_count and section_id in FIXED_SECTIONS[self.data['kind']]:
            raise TemplateError(FIXED_MESSAGE)
        form = BUILTINS[self.data['kind']]
        blank = BlankTemplate.from_form(form, include_initial=True)
        source = next(s for s in blank.sections if s.id == section_id)
        section = source.model_dump(mode='json', exclude_defaults=True)
        if len(self.sections) >= 200 or len(self.fields()) + len(section['fields']) > 200:
            raise TemplateError('서식에 추가할 수 있는 항목 수를 초과합니다.')
        existing = {f['role']: f['id'] for f in self.fields() if f.get('role')}
        if any(f.get('role') in existing for f in section['fields']):
            raise TemplateError('이미 연결한 역할이 있습니다. 기존 항목의 역할을 해제한 뒤 추가하세요.')
        if any(f['type'] == 'linked' for f in section['fields']) and any(f['type'] == 'linked' for f in self.fields()):
            raise TemplateError('학생 정보 자동 표시는 한 번만 사용할 수 있습니다.')
        section['id'] = uuid4().hex
        for field in section['fields']:
            new_id = uuid4().hex
            existing[field['id']] = new_id
            field['id'] = new_id
            if rule := field.get('show_when'):
                if rule['field_id'] not in existing:
                    raise TemplateError('먼저 상담 접근 섹션을 추가하세요.')
                rule['field_id'] = existing[rule['field_id']]
                source_field = next(f for f in self.fields() + section['fields'] if f['id'] == rule['field_id'])
                if rule['equals'] not in {o['id'] for o in source_field['choices']}:
                    raise TemplateError('상담 접근 항목에서 해당 접근 방식을 선택지에 연결하세요.')
        if form.kind == 'formulation' and section['fields'][0].get('show_when'):
            section['show_when'] = section['fields'][0]['show_when']
            for field in section['fields']:
                field.pop('show_when', None)
        self.sections.append(section)
        return section
