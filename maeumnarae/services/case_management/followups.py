"""추수 상담의 날짜 계산과 일지에 반영할 입력."""

from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import Field, model_validator

from maeumnarae.core.dates import KST
from maeumnarae.core.models import InputModel

STATUSES = dict(scheduled='예정', completed='완료', postponed='연기', cancelled='취소')
INTERVALS = {'1w': '1주 후', '2w': '2주 후', '1m': '1개월 후', '3m': '3개월 후'}


def quick_date(base: date, interval: str) -> date:
    if interval not in INTERVALS:
        raise ValueError('날짜 간격을 확인하세요.')
    amount = int(interval[0])
    if interval.endswith('w'):
        return base + timedelta(weeks=amount)
    year, month = divmod(base.year * 12 + base.month - 1 + amount, 12)
    return date(year, month + 1, min(base.day, monthrange(year, month + 1)[1]))


class Appointment(InputModel):
    starts_at: datetime
    duration_minutes: int = Field(ge=1, le=1440)
    method: str = Field(default='', max_length=100)
    status: Literal['scheduled', 'completed', 'postponed', 'cancelled'] = 'scheduled'

    @model_validator(mode='after')
    def check_time(self):
        if self.starts_at.utcoffset() is None or not 2 <= self.starts_at.astimezone(KST).year <= 9998:
            raise ValueError('한국 날짜와 시각을 확인하세요.')
        return self


class PlanDetails(InputModel):
    plan: str = Field(default='', max_length=20000)
    reminder: bool = False
    notes: str = Field(default='', max_length=20000)
    result: str = Field(default='', max_length=20000)
