"""구글 API 전용 저장 모델. 로컬 일정과 구독 입력 모델을 사용하지 않는다."""

from datetime import date, datetime, timezone
from typing import Annotated, Literal

from pydantic import AwareDatetime, ConfigDict, Field, StrictBool, field_validator, model_validator

from maeumnarae.core.models import InputModel

Identifier = Annotated[str, Field(min_length=1, pattern=r'^\S+$')]
SyncError = Literal['network', 'permission', 'auth', 'limit', 'invalid', 'server']


class _PrivateModel(InputModel):
    model_config = ConfigDict(hide_input_in_errors=True, str_strip_whitespace=False, revalidate_instances='always')

    def __repr_args__(self):
        # 예외·디버그 출력에 원격 식별자, 일정 내용, 동기화 값을 넣지 않는다.
        return ()


class GoogleAccount(_PrivateModel):
    id: int
    subject: Identifier
    label: str
    db_scope: str
    client_id: Identifier
    granted_scopes: str
    auth_revision: int
    state: Literal['connected', 'reconnect']
    session_generation: int


class GoogleCalendarInput(_PrivateModel):
    remote_id: Identifier
    name: str = Field(min_length=1)
    color: str = Field(pattern=r'^#[0-9a-fA-F]{6}$')
    time_zone: Identifier
    access_role: Literal['reader', 'writerWithoutPrivateAccess', 'writer', 'owner']

    @field_validator('remote_id')
    @classmethod
    def actual_id(cls, value):
        if value == 'primary':
            raise ValueError('캘린더를 다시 선택해 주세요.')
        return value


class GoogleApiCalendar(GoogleCalendarInput):
    id: int
    account: GoogleAccount
    visible: bool
    sync_enabled: bool
    revision: int
    sync_token: str | None
    query_version: int
    last_success_at: AwareDatetime | None
    error_code: SyncError | None

    @property
    def sync_status(self):
        if not self.visible or not self.sync_enabled:
            return 'paused'
        if self.error_code:
            return 'error'
        return 'ready' if self.sync_token else 'pending'


class GoogleEventInput(_PrivateModel):
    remote_event_id: Identifier
    etag: str | None = None
    status: Literal['confirmed', 'tentative', 'cancelled'] = 'confirmed'
    event_type: Identifier = 'default'
    all_day: StrictBool = False
    start_value: datetime | date | None = None
    end_value: datetime | date | None = None
    start_zone: Identifier | None = None
    end_zone: Identifier | None = None
    summary: str = ''
    location: str = ''
    description: str = ''
    recurrence: tuple[str, ...] = ()
    recurring_event_id: Identifier | None = None
    original_start: datetime | date | None = None
    can_edit: StrictBool = False

    @field_validator('start_value', 'end_value', 'original_start', mode='before')
    @classmethod
    def normalized_time(cls, value):
        if value is None or type(value) is date:
            return value
        if isinstance(value, str):
            try:
                if len(value) == 10:
                    return date.fromisoformat(value)
                value = datetime.fromisoformat(value)
            except ValueError:
                raise ValueError('일정 날짜와 시간을 확인해 주세요.') from None
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError('시간대가 포함된 시각이 필요합니다.')
        return value.astimezone(timezone.utc)

    @model_validator(mode='after')
    def check_event(self):
        if (self.recurring_event_id is None) != (self.original_start is None):
            raise ValueError('반복 일정의 원래 시작일을 확인해 주세요.')
        if self.recurring_event_id and (self.recurrence or self.remote_event_id == self.recurring_event_id):
            raise ValueError('반복 일정 정보를 확인해 주세요.')
        if self.status == 'cancelled':
            if self.start_value or self.end_value or self.recurrence or self.can_edit:
                raise ValueError('취소된 일정의 정보를 확인해 주세요.')
        else:
            expected = date if self.all_day else datetime
            if (type(self.start_value) is not expected or type(self.end_value) is not expected
                    or self.start_value >= self.end_value):
                raise ValueError('일정의 시작과 종료를 확인해 주세요.')
        return self


class GoogleApiEvent(GoogleEventInput):
    id: int
    api_calendar_id: int


class GoogleSplit(_PrivateModel):
    """두 변경의 결과를 연결하는 최소 정보. 원문이나 미전송 초안을 보관하지 않는다."""

    api_calendar_id: int
    parent_id: Identifier
    parent_etag: str
    head_rule: str
    tail_id: Identifier
    tail_digest: str
    tail_etag: str | None = None
    phase: Literal['creating', 'trimming', 'reverting'] = 'creating'


class GoogleEventWrite(_PrivateModel):
    """구글 전용 입력. 변경하지 않는 값은 None, 글을 지울 때는 빈 문자열을 쓴다."""

    model_config = ConfigDict(strict=True)
    summary: str | None = None
    location: str | None = None
    description: str | None = None
    start: date | AwareDatetime | None = None
    end: date | AwareDatetime | None = None
    start_zone: Identifier | None = None
    end_zone: Identifier | None = None
    recurrence: tuple[str, ...] | None = None

    @model_validator(mode='after')
    def check_range(self):
        if type(self.start) is not type(self.end):
            raise ValueError('시작과 종료를 같은 형식으로 입력해 주세요.')
        if not isinstance(self.start, datetime) and (self.start_zone or self.end_zone):
            raise ValueError('시간이 있는 일정에만 시간대를 지정할 수 있습니다.')
        if self.start is not None:
            first, last = self.start, self.end
            if isinstance(first, datetime):
                first, last = first.astimezone(timezone.utc), last.astimezone(timezone.utc)
            if first >= last:
                raise ValueError('종료는 시작보다 늦어야 합니다.')
        return self
