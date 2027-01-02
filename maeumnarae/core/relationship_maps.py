"""학생별 가계도와 사례별 생태도 원본. 표시명과 접수 표의 행 번호는 연결 키로 쓰지 않는다."""

from typing import Annotated, Literal
from uuid import uuid4

from pydantic import ConfigDict, Field, model_serializer, model_validator

from maeumnarae.core.models import InputModel
from maeumnarae.core.report_forms import Identifier, MAX_JSON_BYTES, Positive, Text, VersionOne

TITLES = {'genogram': '가계도', 'ecomap': '생태도'}
CENTER = 'center'
CENTERS = {'client': '내담자', 'family': '가족'}
RESOURCES = dict(family='가족', school='학교', friend='친구', teacher='교사', community='지역사회',
                 medical='의료기관', counseling='상담기관', welfare='복지기관', leisure='여가 및 취미',
                 online='온라인 관계망', other='기타')
KINSHIP = dict(none='구조 관계 없음', parent='부모 → 자녀', married='혼인', divorced='이혼', separated='별거',
               sibling='형제자매', remarried='재혼', adopted='양부모 → 입양 자녀', other='기타', unknown='미상')
QUALITY = dict(none='정서 관계 없음', normal='일반', close='친밀', fused='밀착', distant='소원', conflict='갈등',
               cutoff='정서적 단절', fused_conflict='밀착과 갈등', support='지지', unknown='미상')
PARENT_KINDS = {'parent', 'adopted'}
PARTNER_KINDS = {'married', 'remarried', 'divorced', 'separated'}
TIES = dict(normal='일반', support='지지', conflict='갈등', both='지지와 갈등', unknown='미상')
STRENGTH = dict(unknown='미상', weak='약함', medium='보통', strong='강함')
DIRECTION = dict(unknown='미상', forward='시작 → 끝', reverse='시작 ← 끝', both='양방향')
SYMBOLS = dict(unknown='미지정', male='남성', female='여성')
LIFE = dict(unknown='미상', alive='생존', deceased='사망')
MapKind = Literal['genogram', 'ecomap']
Side = Literal['top', 'right', 'bottom', 'left']
Coordinate = Annotated[int, Field(strict=True, ge=-30000, le=30000)]


def new_id():
    return uuid4().hex


class Item(InputModel):
    id: Identifier = Field(default_factory=new_id)


class Vertex(Item):
    model_config = ConfigDict(str_strip_whitespace=False)
    name: Text = ''
    memo: Text = ''
    position: tuple[Coordinate, Coordinate] | None = None
    # 복사 당시 접수 정식본의 수정 번호와 1부터 시작하는 행 순서. 외래 키가 아니다.
    source: tuple[Positive, Positive] | None = None


class Member(Vertex):
    age: int | None = Field(default=None, strict=True, ge=0, le=150)
    birth_order: int | None = Field(default=None, strict=True, ge=1, le=100)
    symbol: Literal['unknown', 'male', 'female'] = 'unknown'
    life: Literal['unknown', 'alive', 'deceased'] = 'unknown'
    relationship: Text = ''
    cohabitation: Text = ''
    characteristics: Text = ''

    @model_serializer(mode='wrap')
    def omit_missing_numbers(self, serialize):
        # 확장 필드가 없을 때 기존 형식과 1 MiB 경계의 원본 크기를 유지한다.
        data = serialize(self)
        if self.age is None:
            data.pop('age', None)
        if self.birth_order is None:
            data.pop('birth_order', None)
        return data

    @model_validator(mode='before')
    @classmethod
    def read_legacy_member(cls, value):
        # 이전 저장본의 세대 값은 읽을 때만 허용하고 다시 기록하지 않는다.
        if isinstance(value, dict) and 'generation' in value:
            return {key: item for key, item in value.items() if key != 'generation'}
        return value


class Resource(Vertex):
    category: Literal['school', 'friend', 'family', 'teacher', 'community', 'medical', 'counseling',
                      'welfare', 'leisure', 'online', 'other']
    characteristics: Text = ''

    @model_serializer(mode='wrap')
    def omit_empty_characteristics(self, serialize):
        data = serialize(self)
        if not self.characteristics:
            data.pop('characteristics', None)
        return data


class Link(Item):
    start: Identifier
    end: Identifier
    start_side: Side | None = None
    end_side: Side | None = None


class FamilyLink(Link):
    kind: Literal['none', 'unknown', 'parent', 'married', 'divorced', 'separated', 'sibling',
                  'remarried', 'adopted', 'other'] = 'unknown'
    quality: Literal['none', 'unknown', 'normal', 'close', 'fused', 'conflict', 'distant',
                     'cutoff', 'fused_conflict', 'support'] = 'unknown'

    @model_validator(mode='after')
    def check_layers(self):
        if self.kind == self.quality == 'none':
            raise ValueError('가족 구조 또는 정서 관계를 선택하세요.')
        return self


class ResourceLink(Link):
    kind: Literal['unknown', 'normal', 'support', 'conflict', 'both'] = 'unknown'
    strength: Literal['unknown', 'weak', 'medium', 'strong'] = 'unknown'
    direction: Literal['unknown', 'forward', 'reverse', 'both'] = 'unknown'


class _MapData(InputModel):
    version: VersionOne = 1
    nodes: tuple[Member | Resource, ...]
    links: tuple[FamilyLink | ResourceLink, ...]

    @model_validator(mode='after')
    def check_graph(self):
        keys = {node.id for node in self.nodes}
        if len(keys | {link.id for link in self.links} | {CENTER}) != len(self.nodes) + len(self.links) + 1:
            raise ValueError('구성원·자원·연결의 식별자가 중복됩니다.')
        sources = [n.source for n in self.nodes if n.source]
        if len(set(sources)) != len(sources):
            raise ValueError('같은 접수 버전에서 이미 불러온 행입니다.')
        if isinstance(self, Ecomap):
            keys.add(CENTER)
        elif isinstance(self, Genogram) and self.client is not None and self.client not in keys:
            raise ValueError('내담자를 다시 선택하세요.')
        pairs = set()
        parents = {key: [] for key in keys}
        for link in self.links:
            pair = frozenset((link.start, link.end))
            if len(pair) != 2 or not pair <= keys:
                raise ValueError('서로 다른 두 대상을 선택하세요.')
            if pair in pairs:
                raise ValueError('이미 연결된 두 대상입니다. 기존 연결을 수정하세요.')
            pairs.add(pair)
            if link.kind in PARENT_KINDS:
                parents[link.end].append(link.start)
        # 부모 관계만 방향을 갖는 비순환 그래프다. 지지 관계의 순환은 허용한다.
        visited, path = set(), set()

        def visit(key):
            if key in path:
                raise ValueError('부모와 자녀 관계가 순환합니다.')
            if key not in visited:
                path.add(key)
                for parent in parents[key]:
                    visit(parent)
                path.remove(key)
                visited.add(key)

        for key in parents:
            visit(key)
        if len(self.model_dump_json().encode()) > MAX_JSON_BYTES:
            raise ValueError('도식 데이터가 1 MiB를 넘습니다.')
        return self

    def updated(self, **changes):
        return type(self).model_validate({**self.model_dump(), **changes})


class Genogram(_MapData):
    kind: Literal['genogram'] = 'genogram'
    nodes: tuple[Member, ...] = Field(default=(), max_length=100)
    links: tuple[FamilyLink, ...] = Field(default=(), max_length=400)
    client: Identifier | None = None
    households: tuple[tuple[Identifier, ...], ...] = Field(default=(), max_length=100)

    @model_validator(mode='after')
    def check_households(self):
        keys = {n.id for n in self.nodes}
        seen = set()
        for members in self.households:
            group = frozenset(members)
            if len(group) < 2 or len(group) != len(members) or not group <= keys:
                raise ValueError('동거 집단에 서로 다른 구성원을 두 명 이상 선택하세요.')
            if group in seen:
                raise ValueError('이미 같은 동거 집단이 있습니다.')
            seen.add(group)
        return self

    @model_serializer(mode='wrap')
    def omit_missing_households(self, serialize):
        data = serialize(self)
        if not self.households:
            data.pop('households', None)
        return data


class Ecomap(_MapData):
    kind: Literal['ecomap'] = 'ecomap'
    nodes: tuple[Resource, ...] = Field(default=(), max_length=100)
    links: tuple[ResourceLink, ...] = Field(default=(), max_length=400)
    center: Literal['client', 'family'] = 'client'
