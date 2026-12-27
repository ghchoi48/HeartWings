"""두 캘린더 화면에서 공유하는 구글 표시 자료. 원격 키와 상세는 Python에만 둔다."""

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from itertools import count
from urllib.parse import unquote, urlsplit

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.core.google_api_models import GoogleAccount, GoogleApiCalendar
from maeumnarae.repositories.calendar.google_calendar_repo import validate_url
from maeumnarae.services.calendar._google_oauth import SCOPES
from maeumnarae.services.calendar.fullcalendar_events import CalendarEventSummary
from maeumnarae.services.calendar.google_api import GoogleApiError
from maeumnarae.services.calendar.google_api_events import WRITE_ROLES
from maeumnarae.services.calendar.google_recurrence import GoogleOccurrence
from maeumnarae.services.calendar.google_series_editor import read_period

# 월 이동·목록 교체 전의 클릭이 같은 순번의 다른 일정으로 연결되지 않게 한다.
_keys = count(1)


def writable(calendar):
    return (calendar.sync_status == 'ready' and calendar.access_role in WRITE_ROLES
            and calendar.account.state == 'connected' and set(SCOPES).issubset(calendar.account.granted_scopes.split()))


def subscription_ids(database):
    with database.session() as con:
        urls = con.execute('SELECT url FROM google_calendar_subscriptions')
        result = set()
        for row in urls:
            try:
                segment = urlsplit(validate_url(row['url'])).path.split('/')[3]
                result.add(unquote(segment, errors='strict'))
            except ValueError:
                continue
        return frozenset(result)


@dataclass(frozen=True, slots=True, repr=False)
class GoogleSummary(CalendarEventSummary):
    occurrence: GoogleOccurrence = field(repr=False)
    read_only: bool

    def __repr__(self):
        return 'GoogleSummary()'

    @classmethod
    def build(cls, item, warning):
        event, calendar = item.event, item.calendar
        start, end = item.display_start, item.display_end
        if event.all_day:
            start, end = (datetime.combine(day, time.min, KST) for day in (start, end))
        precise = all(not (dt.second or dt.microsecond) for dt in (start, end))
        editable = (event.event_type == 'default' and item.master.event_type == 'default' and not warning
                    if item.master else event.can_edit)
        return cls(next(_keys), calendar.id, 'google_api', event.summary or '(제목 없음)', start,
                   (end - start).total_seconds() / 60, event.all_day, calendar.color, None, None,
                   item, not (writable(calendar) and editable and precise))


@dataclass(frozen=True, repr=False)
class GoogleDisplay:
    accounts: tuple[GoogleAccount, ...] = ()
    calendars: tuple[GoogleApiCalendar, ...] = ()
    subscriptions: frozenset[str] = frozenset()
    splits: frozenset[int] = frozenset()
    warning: str = ''

    def status(self, syncing=False, last_success=None):
        if any(a.state == 'reconnect' for a in self.accounts):
            return '구글 계정을 다시 연결해 주세요.'
        active = [c for c in self.calendars if c.visible and c.sync_enabled]
        if syncing:
            return '동기화 중'
        if self.warning:
            return self.warning
        if not active:
            return '동기화 중지됨' if self.calendars else ''
        for item in active:
            if item.error_code:
                if item.error_code == 'network':
                    return '인터넷 연결을 확인해 주세요. ' + ('저장된 일정만 볼 수 있습니다.' if item.last_success_at
                                                  else '연결 후 일정을 불러올 수 있습니다.')
                return str(GoogleApiError(item.error_code))
        if any(c.sync_status == 'pending' or not c.last_success_at for c in active):
            return '동기화 대기 중'
        elapsed = datetime.now(KST) - min(last_success(c) if last_success else c.last_success_at for c in active)
        minutes = int(elapsed.total_seconds() // 60)
        if minutes < 1:
            return '방금 동기화됨'
        if minutes < 60:
            return f'{minutes}분 전 동기화됨'
        return f'{minutes // 60}시간 전 동기화됨'


def read_google_display(service, calendars, first, last):
    if service is None:
        return GoogleDisplay(), []
    repo = service.repo
    try:
        accounts = tuple(repo.accounts())
        selected = tuple(c for a in accounts if a.state == 'connected' for c in repo.calendars(a))
        subscriptions = (subscription_ids(repo.database) if accounts and any(c.source == 'google_ics' for c in calendars)
                         else frozenset())
        summaries, splits, warning = [], set(), ''
        for calendar in selected:
            if not calendar.visible:
                continue
            period = read_period(repo, calendar, first, last + timedelta(days=1))
            if period.warning:
                warning = period.warning
                if repo.pending_split(calendar):
                    splits.add(calendar.id)
            summaries.extend(GoogleSummary.build(item, period.warning) for item in period.items)
        return GoogleDisplay(accounts, selected, subscriptions, frozenset(splits), warning), summaries
    except (DatabaseError, ValueError, OverflowError):
        # 잠금·세대 교체·복원 검사 중에도 오프라인 일정은 독립적으로 표시한다.
        return GoogleDisplay(warning='구글 일정을 불러오지 못했습니다. 새로고침해 주세요.'), []
