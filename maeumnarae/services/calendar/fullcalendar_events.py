"""FullCalendar에 전달하는 표시 정보와 한국 시간 범위."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache

from maeumnarae.core.dates import KST
from maeumnarae.core.models import CalendarEvent
from maeumnarae.core.colors import contrasting_text_color
from maeumnarae.services.reports.reporting import STATUS_LABELS


JOURNAL_ICONS = {
    'counseling': ('edit_note', '개인상담'),
    'group': ('groups', '집단상담'),
    'special_education': ('menu_book', '특별교육'),
    'education_event': ('event', '교육/행사'),
    'consultation': ('forum', '자문'),
}


@dataclass(frozen=True, slots=True)
class CalendarEventSummary:
    id: int
    calendar_id: int
    source: str
    title: str
    starts_at: datetime
    duration_minutes: int
    all_day: bool
    color: str
    status: str | None
    owner_id: int | None

    @classmethod
    def from_event(cls, entry: CalendarEvent):
        return cls(id=entry.id, calendar_id=entry.calendar_id, source=entry.source,
                   title=event_name(entry), starts_at=entry.starts_at, duration_minutes=entry.duration_minutes,
                   all_day=entry.all_day, color=entry.color, status=entry.status,
                   owner_id=entry.owner_id if entry.source in ('group', 'consultation') else None)


def event_name(entry: CalendarEvent | CalendarEventSummary, *, hide_names: bool = False) -> str:
    """큰 캘린더와 홈 위젯에서 같은 일정 이름을 표시한다."""
    if hide_names and entry.source in JOURNAL_ICONS:
        return ''
    if isinstance(entry, CalendarEventSummary):
        return entry.title
    if entry.source == 'special_education':
        return entry.student_name
    if entry.source == 'custom':
        return entry.title
    return entry.display_name or entry.student_name or entry.title


def event_key(entry):
    return f'{entry.calendar_id}:{entry.source}:{entry.id}'


def event_icons(entry):
    icons = []
    if entry.source == 'google_ics':
        icons.append(('link', '구독 캘린더 · 읽기 전용'))
    if entry.source == 'google_api':
        icons.append(('cloud', '구글 캘린더'))
        if entry.read_only:
            icons.append(('lock', '읽기 전용'))
    if entry.status:
        icons.append(({'scheduled': 'schedule', 'completed': 'check_circle',
                       'cancelled': 'cancel'}[entry.status], STATUS_LABELS[entry.status]))
    if entry.source in JOURNAL_ICONS:
        icons.append(JOURNAL_ICONS[entry.source])
    return icons


# 동일한 캘린더의 수천 개 회차에 공통인 색상만 보관한다.
_contrast = lru_cache(maxsize=128)(contrasting_text_color)


def calendar_event(entry, hide_names=False):
    start = entry.starts_at.astimezone(KST)
    end = start + timedelta(minutes=entry.duration_minutes)
    return {
        'id': event_key(entry), 'title': event_name(entry, hide_names=hide_names),
        'start': start.date().isoformat() if entry.all_day else start.isoformat(),
        'end': end.date().isoformat() if entry.all_day else end.isoformat(),
        'allDay': entry.all_day, 'color': entry.color,
        'contrastColor': _contrast(entry.color),
        'editable': entry.source == 'custom' or entry.status == 'scheduled' and entry.source in
                    ('counseling', 'group', 'consultation', 'special_education'),
        'extendedProps': {'icons': event_icons(entry), 'isCounselingEvent': entry.source in JOURNAL_ICONS},
    }


def calendar_moment(value, all_day):
    if all_day:
        return datetime.combine(date.fromisoformat(value), time.min, KST)
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError('시간대를 확인해 주세요.')
    return moment.astimezone(KST)


def inclusive_days(start, end):
    first, stop = date.fromisoformat(start[:10]), date.fromisoformat(end[:10])
    if not (1 <= (stop - first).days <= 42):
        raise ValueError('잘못된 캘린더 조회 기간입니다.')
    return first, stop - timedelta(days=1)
