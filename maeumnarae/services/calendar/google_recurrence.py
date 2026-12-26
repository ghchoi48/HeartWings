"""Google 반복 원본의 지역 시각을 기준으로 표시 기간에 겹치는 회차만 만든다."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import re
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr

from maeumnarae.core.dates import KST
from maeumnarae.core.google_api_models import GoogleApiCalendar, GoogleApiEvent

UTC = timezone.utc
_DAY = timedelta(days=1)
_DAYS = ('MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU')
_SIMPLE = {'FREQ', 'INTERVAL', 'BYDAY', 'WKST', 'COUNT', 'UNTIL'}
_MAX_COUNT = 10000
_MAX_ITEMS = 10000
WEB_EDIT = '이 범위는 마음나래에서 변경하기 어렵습니다. 구글 캘린더 웹에서 편집해 주세요.'
WEB_URL = 'https://calendar.google.com/calendar/'
EDIT_SCOPES = {'one': '이 일정만', 'following': '이 일정 및 이후 일정', 'all': '모든 일정'}


@dataclass(frozen=True, repr=False)
class GoogleOccurrence:
    calendar: GoogleApiCalendar
    event: GoogleApiEvent  # 일반 일정, 원본 또는 별도로 저장된 예외
    master: GoogleApiEvent | None
    original_start: date | datetime | None
    start: date | datetime
    end: date | datetime

    @property
    def is_exception(self):
        return self.event.recurring_event_id is not None

    @property
    def display_start(self):
        return self.start.astimezone(KST) if isinstance(self.start, datetime) else self.start

    @property
    def display_end(self):
        return self.end.astimezone(KST) if isinstance(self.end, datetime) else self.end


@dataclass(frozen=True, repr=False)
class GooglePeriod:
    # 화면 안에서만 유효한 번호는 items의 인덱스다. 원격 ID를 합성하지 않는다.
    items: tuple[GoogleOccurrence, ...]
    warning: str = ''


def _require(condition):
    if not condition:
        raise ValueError(WEB_EDIT)


def _local(value, zone):
    return value.astimezone(zone).replace(tzinfo=None) if zone else datetime.combine(value, time.min)


def _instant(local, zone):
    if not zone:
        return local.date()
    value = local.replace(tzinfo=zone, fold=0).astimezone(UTC)
    if _local(value, zone) == local:
        return value
    return None  # DST 전환으로 존재하지 않는 지역 시각


def _parse(value, zone, *, until=False):
    if not zone:
        _require(re.fullmatch(r'[0-9]{8}', value))
        return date.fromisoformat(value)
    _require(re.fullmatch(r'[0-9]{8}T[0-9]{6}Z?', value))
    if value.endswith('Z'):
        return datetime.fromisoformat(value)
    _require(not until)
    result = _instant(datetime.fromisoformat(value), zone)
    _require(result is not None)
    return result


def _dates(line, zone):
    head, values = line.split(':', 1)
    kind, *params = head.split(';')
    _require(kind in ('RDATE', 'EXDATE'))
    if not zone:
        _require(params in ([], ['VALUE=DATE']))
    else:
        if 'VALUE=DATE-TIME' in params:
            params.remove('VALUE=DATE-TIME')
        if params:
            _require(len(params) == 1 and params[0].startswith('TZID=') and 'Z' not in values)
            zone = ZoneInfo(params[0][5:])
    return kind, {_parse(value, zone) for value in values.split(',')}


def _rule(line, zone, *, simple=False):
    _require(line.startswith('RRULE:'))
    parts = {}
    for item in line[6:].split(';'):
        key, value = item.split('=')
        _require(key not in parts and value)
        parts[key] = value
    _require(parts.keys() <= (_SIMPLE if simple else _SIMPLE | {'BYMONTH', 'BYMONTHDAY', 'BYSETPOS'}))
    freq = parts['FREQ']
    _require(freq in ('DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'))
    _require(parts.get('WKST', 'MO') in _DAYS)
    for key in ('INTERVAL', 'COUNT'):
        if key in parts:
            _require(re.fullmatch('[1-9][0-9]{0,4}', parts[key]) and int(parts[key]) <= _MAX_COUNT)
    if 'UNTIL' in parts:
        _require('COUNT' not in parts)
        _parse(parts['UNTIL'], zone, until=True)
    if 'BYDAY' in parts:
        _require(not simple or freq == 'WEEKLY')
        days = parts['BYDAY'].split(',')
        _require(len(days) <= 53)
        for day in days:
            _require(day[-2:] in _DAYS and (len(day) == 2 or (
                freq in ('MONTHLY', 'YEARLY') and re.fullmatch('-?[1-9][0-9]?', day[:-2])
                and abs(int(day[:-2])) <= 53)))
    for key, limit in (('BYMONTH', 12), ('BYMONTHDAY', 31), ('BYSETPOS', 366)):
        if key in parts:
            values = parts[key].split(',')
            _require(len(values) <= limit and not (key == 'BYMONTHDAY' and freq == 'WEEKLY'))
            _require(all(re.fullmatch('-?[1-9][0-9]{0,2}', v) and abs(int(v)) <= limit for v in values))
            _require(key != 'BYMONTH' or '-' not in parts[key])
    return parts


def _line(parts):
    return 'RRULE:' + ';'.join(f'{k}={v}' for k, v in parts.items())


def _rules(lines, zone, *, simple=False):
    _require(0 < len(lines) <= 64 and sum(map(len, lines)) <= 16384)
    rules, additions, exclusions = [], set(), set()
    for line in lines:
        _require(line.isascii() and line.isprintable() and ' ' not in line)
        if line.startswith('RRULE:'):
            rules.append(_rule(line, zone, simple=simple))
        else:
            kind, values = _dates(line, zone)
            (additions if kind == 'RDATE' else exclusions).update(values)
    _require(len(rules) <= (1 if simple else 8))
    return rules, additions, exclusions


def validate_recurrence(lines, start, name):
    """허용한 속성과 값만 통과시킨다. 원래 문자열을 재작성하지 않는다."""
    try:
        timed = isinstance(start, datetime)
        zone = ZoneInfo(name) if timed else None
        _require(type(start) is date or timed and not start.microsecond)
        rules, additions, _ = _rules(lines, zone, simple=True)
        _require(rules or additions)
        for rule in rules:
            if 'BYDAY' in rule:
                _require(_DAYS[_local(start, zone).weekday()] in rule['BYDAY'].split(','))
            if 'UNTIL' in rule:
                _require(_parse(rule['UNTIL'], zone, until=True) >= start)
    except Exception:
        raise ValueError(WEB_EDIT) from None


def _anchor(first, lower, parts):
    """무기한 규칙에서도 시작일부터 매번 순회하지 않도록 같은 주기의 직전으로 건너뛴다."""
    if lower <= first or 'COUNT' in parts:
        return first
    step = int(parts.get('INTERVAL', 1))
    freq = parts['FREQ']
    if freq in ('DAILY', 'WEEKLY'):
        days = step * (7 if freq == 'WEEKLY' else 1)
        return first + _DAY * (days * max(0, (lower - first).days // days - 1))
    months = step * (12 if freq == 'YEARLY' else 1)
    distance = (lower.year - first.year) * 12 + lower.month - first.month
    for index in range(distance // months - 1, 0, -1):
        years, month = divmod(first.month - 1 + index * months, 12)
        try:
            return first.replace(year=first.year + years, month=month + 1)
        except ValueError:
            continue  # 31일 또는 2월 29일의 기준 날짜를 임의로 앞당기지 않는다.
    return first


def _starts(parts, start, zone, lower, upper):
    first = _local(start, zone)
    stop = _local(upper, zone) + _DAY
    anchor = _anchor(first, _local(lower, zone) - _DAY, parts)
    options = parts.copy()
    # dateutil이 존재하지 않는 지역 시각을 횟수에 넣지 않도록 여기서 직접 센다.
    count = int(options.pop('COUNT', 0))
    until = _parse(options.pop('UNTIL'), zone, until=True) if 'UNTIL' in options else None
    options.setdefault('WKST', 'MO')
    if stop < anchor or (until and until < lower):
        return
    if until:
        stop = min(stop, _local(until, zone) + _DAY)
    _require((stop - anchor).days <= 366 * 500 or parts['FREQ'] in ('MONTHLY', 'YEARLY'))
    options['UNTIL'] = stop.isoformat(timespec='seconds').replace('-', '').replace(':', '')
    for index, local in enumerate(rrulestr(_line(options), dtstart=anchor)):
        _require(index < 20000)
        # 첫 회차에 명시된 오프셋은 DST 종료일의 두 번째 시각도 그대로 보존한다.
        value = start if local == first else _instant(local, zone)
        if value is None:
            continue
        if value >= upper or (until and value > until):
            break
        if value >= lower:
            yield value
        if count:
            count -= 1
            if not count:
                break


def _zone(master):
    return None if master.all_day else ZoneInfo(master.start_zone)


def split_rules(master, original):
    """단순 규칙 하나를 자른다. COUNT는 이전 유효 회차만 빼고 UNTIL은 포함 경계다."""
    try:
        zone = _zone(master)
        _require(original > master.start_value and len(master.recurrence) == 1)
        rule = _rule(master.recurrence[0], zone, simple=True)
        head = rule.copy()
        if 'COUNT' in rule:
            used = sum(1 for _ in _starts(rule, master.start_value, zone, master.start_value, original))
            remaining = int(rule['COUNT']) - used
            _require(used and remaining > 0)
            head['COUNT'], rule['COUNT'] = str(used), str(remaining)
        else:
            if zone:
                cutoff = original.astimezone(UTC) - timedelta(seconds=1)
                head['UNTIL'] = cutoff.strftime('%Y%m%dT%H%M%SZ')
            else:
                head['UNTIL'] = (original - _DAY).strftime('%Y%m%d')
        return (_line(head),), (_line(rule),)
    except Exception:
        raise ValueError(WEB_EDIT) from None


def _expand(master, lower, upper):
    zone = _zone(master)
    rules, dates, excluded = _rules(master.recurrence, zone)
    dates.add(master.start_value)
    for rule in rules:
        dates.update(_starts(rule, master.start_value, zone, lower, upper))
        _require(len(dates) <= _MAX_ITEMS)
    return {day for day in dates - excluded if lower < day < upper}


def occurrences(calendar, events, *, start, end):
    """입력은 한 캘린더의 캐시다. 원래 시작으로 기본 회차를 제거하고 실제 기간으로 표시한다."""
    if type(start) is not date or type(end) is not date or not 0 < (end - start).days <= 366:
        raise ValueError('조회 기간을 확인해 주세요.')
    first, last = (datetime.combine(day, time.min, KST).astimezone(UTC) for day in (start, end))
    masters = {e.remote_event_id: e for e in events if e.recurrence}
    exceptions = {}
    warning = ''
    for event in events:
        _require(event.api_calendar_id == calendar.id)
        if event.recurring_event_id:
            key = event.recurring_event_id, event.original_start
            if key in exceptions:
                warning = '일부 반복 일정이 겹칩니다. 구글 캘린더 웹에서 확인해 주세요.'
                if exceptions[key].status == 'cancelled':
                    continue
            exceptions[key] = event

    result = []
    for event in events:
        if event.status == 'cancelled':
            continue
        lower, upper = (start, end) if event.all_day else (first, last)
        if event.recurrence:
            length = event.end_value - event.start_value
            try:
                days = _expand(event, lower - length, upper)
            except Exception:
                warning = '일부 반복 일정을 표시할 수 없습니다. 구글 캘린더 웹에서 확인해 주세요.'
                continue
            for day in days:
                if (event.remote_event_id, day) not in exceptions:
                    result.append(GoogleOccurrence(calendar, event, event, day, day, day + length))
        elif event.start_value < upper and event.end_value > lower:
            master = masters.get(event.recurring_event_id)
            key = event.recurring_event_id, event.original_start
            if event.recurring_event_id and (not master or exceptions[key] is not event):
                continue
            result.append(GoogleOccurrence(calendar, event, master, event.original_start,
                                           event.start_value, event.end_value))
        if len(result) > _MAX_ITEMS:
            warning = '일정이 많아 모두 표시할 수 없습니다. 조회 기간을 줄여 주세요.'
            result = result[:_MAX_ITEMS]
            break

    def order(item):
        when = item.start if isinstance(item.start, datetime) else datetime.combine(item.start, time.min, KST)
        return when, item.event.id

    return GooglePeriod(tuple(sorted(result, key=order)), warning)
