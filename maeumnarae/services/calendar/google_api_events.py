"""Calendar v3의 허용 필드와 구글 전용 모델 사이에서만 변환한다."""

from datetime import date, datetime, timezone
import re
from zoneinfo import ZoneInfo

from maeumnarae.core.google_api_models import GoogleCalendarInput, GoogleEventInput, GoogleEventWrite
from maeumnarae.services.calendar.google_recurrence import validate_recurrence

READ_ROLES = ('reader', 'writerWithoutPrivateAccess', 'writer', 'owner')
WRITE_ROLES = ('writer', 'owner')
CALENDAR_FIELDS = 'id,summary,summaryOverride,backgroundColor,timeZone,accessRole,deleted,hidden'
_TIME = 'date,dateTime,timeZone'
EVENT_FIELDS = (f'id,etag,status,eventType,summary,location,description,start({_TIME}),end({_TIME}),'
                f'recurrence,recurringEventId,originalStartTime({_TIME}),locked,endTimeUnspecified,'
                'attendees(responseStatus),attendeesOmitted,organizer(self),privateCopy')
_INVALID = '구글 캘린더의 응답을 확인할 수 없습니다. 다시 불러와 주세요.'


def calendar_input(item) -> GoogleCalendarInput | None:
    try:
        if item.get('deleted') or item.get('hidden') or item['accessRole'] not in READ_ROLES:
            return None
        return GoogleCalendarInput(remote_id=item['id'], name=item.get('summaryOverride') or item['summary'],
                                   color=item.get('backgroundColor', '#4285f4'), time_zone=item['timeZone'],
                                   access_role=item['accessRole'])
    except Exception:
        raise ValueError(_INVALID) from None


def valid_etag(value):
    return isinstance(value, str) and re.fullmatch(r'"[!#-~]+"', value) is not None


def _time(item):
    if ('date' in item) == ('dateTime' in item):
        raise ValueError
    if 'date' in item:
        value = date.fromisoformat(item['date'])
        if value.isoformat() != item['date']:
            raise ValueError
        return value, None

    raw = item['dateTime']
    if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?', raw):
        raise ValueError
    value = datetime.fromisoformat(raw)
    name = item.get('timeZone')
    if value.tzinfo is None:
        # 오프셋이 없으면 DST 전환으로 사라지거나 두 번 나타나는 시각을 임의로 고르지 않는다.
        zone = ZoneInfo(name)
        first = value.replace(tzinfo=zone)
        if first.utcoffset() != first.replace(fold=1).utcoffset():
            raise ValueError
        value = first
    return value.astimezone(timezone.utc), name


def event_input(item, role: str) -> GoogleEventInput:
    """취소의 식별 정보만 남긴다. 날짜의 끝은 서버가 준 다음 날 그대로다."""
    try:
        parent = item.get('recurringEventId')
        original = _time(item['originalStartTime'])[0] if 'originalStartTime' in item else None
        if item.get('status') == 'cancelled' or set(item) == {'id'}:
            return GoogleEventInput(remote_event_id=item['id'], status='cancelled', recurring_event_id=parent,
                                    original_start=original, all_day=type(original) is date)
        start, start_zone = _time(item['start'])
        end, end_zone = _time(item['end'])
        rules = item.get('recurrence', ())
        kind = item.get('eventType', 'default')
        etag = item.get('etag')
        editable = not rules and not parent and editable_fields(item, role)
        return GoogleEventInput(
            remote_event_id=item['id'], etag=etag, status=item.get('status', 'confirmed'), event_type=kind,
            all_day=type(start) is date, start_value=start, end_value=end, start_zone=start_zone, end_zone=end_zone,
            recurrence=rules, recurring_event_id=parent, original_start=original, can_edit=bool(editable),
            summary=item.get('summary', ''), location=item.get('location', ''), description=item.get('description', ''),
        )
    except Exception:
        raise ValueError(_INVALID) from None


def editable_fields(item, role):
    return (role in WRITE_ROLES and valid_etag(item.get('etag')) and item.get('eventType', 'default') == 'default'
            and not item.get('locked') and not item.get('privateCopy')
            and not item.get('attendees') and not item.get('attendeesOmitted')
            and not item.get('endTimeUnspecified') and item.get('summary')
            and ('organizer' not in item or item['organizer'].get('self') is True))


def _wire_time(value, zone):
    if type(value) is date:
        return {'date': value.isoformat()}
    zone = zone or getattr(value.tzinfo, 'key', None)
    if zone:
        return {'dateTime': value.astimezone(ZoneInfo(zone)).isoformat(), 'timeZone': zone}
    return {'dateTime': value.astimezone(timezone.utc).isoformat()}


def event_body(value: GoogleEventWrite, *, create=False, current: GoogleEventInput | None = None):
    """생성에는 시작·종료가 필요하다. 수정에는 명시한 값만 보낸다."""
    try:
        if type(value) is not GoogleEventWrite:
            raise ValueError
        value = GoogleEventWrite.model_validate(value)
        body = {}
        for key in ('summary', 'location', 'description'):
            text = getattr(value, key)
            if text is not None and (current is None or text != getattr(current, key)):
                body[key] = text
        if value.start is not None:
            for key in ('start', 'end'):
                when = getattr(value, key)
                zone = getattr(value, key + '_zone')
                if current is not None:
                    previous = getattr(current, key + '_zone')
                    if when == getattr(current, key + '_value') and (not zone or zone == previous):
                        continue
                    zone = zone or previous
                body[key] = _wire_time(when, zone)
        if value.recurrence is not None:
            if current is not None and not current.recurrence:
                raise ValueError
            start = value.start if value.start is not None else current.start_value
            zone = body.get('start', {}).get('timeZone') or (current and current.start_zone)
            end_zone = body.get('end', {}).get('timeZone') or (current and current.end_zone)
            if isinstance(start, datetime) and (not zone or zone != end_zone):
                raise ValueError
            validate_recurrence(value.recurrence, start, zone)
            if current is None or current.recurrence != value.recurrence:
                body['recurrence'] = list(value.recurrence)
        if (not body and current is None) or (create and value.start is None):
            raise ValueError
        return body
    except Exception:
        raise ValueError('구글 일정의 입력 내용을 확인해 주세요.') from None
