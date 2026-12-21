"""캘린더 설정과 사용자 일정, 상담·자문·특별교육·교육/행사 일정의 통합 조회."""
from collections import OrderedDict
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from threading import Lock

from maeumnarae.core.dates import KST
from maeumnarae.core.database import Database, DatabaseError, DatabaseOpenError, NotFoundError
from maeumnarae.services.calendar.calendar_holidays import HOLIDAY_CALENDAR_ID, HOLIDAY_COLOR, korean_holidays
from maeumnarae.services.calendar.fullcalendar_events import CalendarEventSummary
from maeumnarae.core.models import Calendar, CalendarInput, CalendarEvent, CalendarEventInput
from maeumnarae.repositories.shared._support import input_values, now_text, utc_text, values
from maeumnarae.repositories.reports.reporting_repo import ReportingRepository
from maeumnarae.repositories.calendar.google_calendar_repo import GoogleCalendarRepository
from maeumnarae.services.calendar.school_calendar import NEIS_CALENDAR_ID, NEIS_COLOR, NEIS_NAME


class CalendarRepository:
    def __init__(self, database: Database):
        self.database = database
        self._periods = OrderedDict()
        self._period_lock = Lock()

    def prepared_period(self, first, last):
        """UI-thread lookup; an in-flight read must never block the initial grid."""
        if not self._period_lock.acquire(blocking=False):
            return None
        try:
            if not self.database.is_locked:
                return self._periods.get((self.database.shared_write_revision, first, last))
        finally:
            self._period_lock.release()

    def local_period(self, first: date, last: date, *, force=False):
        """Read or reuse the local calendars and events for a full-calendar period."""
        with self._period_lock:
            if self.database.is_locked:
                self._periods.clear()
                raise DatabaseOpenError('DB가 잠겨 있습니다.')
            key = (self.database.shared_write_revision, first, last)
            if not force and key in self._periods:
                self._periods.move_to_end(key)
                return self._periods[key]
            with self.database.session() as connection:
                key = (self.database.shared_write_revision, first, last)
                calendars = self.list(connection=connection)
                ids = [c.id for c in calendars if c.visible and c.source != 'holidays']
                events = [CalendarEventSummary.from_event(event) for event in
                          self.events(first, last, ids, connection=connection, include_details=False)]
            holidays = korean_holidays(first, last) if any(c.visible and c.source == 'holidays' for c in calendars) else {}
            result = calendars, events, holidays
            self._periods[key] = result
            self._periods.move_to_end(key)
            if len(self._periods) > 3:
                self._periods.popitem(last=False)
            return result

    def list(self, *, connection=None) -> list[Calendar]:
        with self.database.session() if connection is None else nullcontext(connection) as connection:
            calendars = [Calendar.model_validate(dict(row)) for row in connection.execute(
                "SELECT * FROM calendars ORDER BY CASE source WHEN 'counseling' THEN 0 ELSE 1 END, id")]
            calendars = [item.model_copy(update={'name': '상담 일정'}) if item.source == 'counseling' else item
                         for item in calendars]
            visible = connection.execute("SELECT visible FROM calendar_preferences WHERE name='holidays'").fetchone()['visible']
            neis = connection.execute("SELECT visible FROM calendar_preferences WHERE name='neis'").fetchone()
            calendars.extend(GoogleCalendarRepository(self.database).calendars(connection=connection))
            calendars.append(Calendar(id=HOLIDAY_CALENDAR_ID, name='대한민국 공휴일', color=HOLIDAY_COLOR,
                                      source='holidays', visible=bool(visible)))
            calendars.append(Calendar(id=NEIS_CALENDAR_ID, name=NEIS_NAME, color=NEIS_COLOR,
                                      source='neis', visible=bool(neis['visible']) if neis else False))
            return calendars

    def create(self, value: CalendarInput) -> Calendar:
        data = values(CalendarInput.model_validate(value.model_dump()))
        with self.database.session(write=True, topic='calendar') as connection:
            cursor = connection.execute("INSERT INTO calendars (name, color, source) VALUES (:name, :color, 'custom')", data)
            row = connection.execute('SELECT * FROM calendars WHERE id=?', (cursor.lastrowid,)).fetchone()
            return Calendar.model_validate(dict(row))

    def update(self, calendar_id: int, value: CalendarInput):
        data = values(CalendarInput.model_validate(value.model_dump()))
        with self.database.session(write=True, topic='calendar') as connection:
            cursor = connection.execute(
                "UPDATE calendars SET name=:name, color=:color WHERE id=:id AND source='custom'",
                {**data, 'id': calendar_id})
            if not cursor.rowcount:
                raise NotFoundError('수정할 사용자 캘린더를 찾을 수 없습니다.')

    def delete(self, calendar_id: int):
        with self.database.session(write=True, topic='calendar') as connection:
            target = connection.execute(
                "SELECT id FROM calendars WHERE id=? AND source='custom'", (calendar_id,)).fetchone()
            if target is None:
                raise NotFoundError('삭제할 사용자 캘린더를 찾을 수 없습니다.')
            connection.execute('DELETE FROM calendar_events WHERE calendar_id=?', (calendar_id,))
            connection.execute('DELETE FROM calendars WHERE id=?', (calendar_id,))

    def set_visible(self, calendar_id: int, visible: bool):
        if calendar_id <= -3:
            GoogleCalendarRepository(self.database).set_visible(-calendar_id - 2, visible)
            return
        with self.database.session(write=True, topic='calendar') as connection:
            if calendar_id == NEIS_CALENDAR_ID:
                connection.execute("INSERT INTO calendar_preferences (name, visible) VALUES ('neis', ?) "
                                   "ON CONFLICT(name) DO UPDATE SET visible=excluded.visible", (int(visible),))
                return
            if calendar_id == HOLIDAY_CALENDAR_ID:
                connection.execute("UPDATE calendar_preferences SET visible=? WHERE name='holidays'", (int(visible),))
                return
            cursor = connection.execute('UPDATE calendars SET visible=? WHERE id=?', (int(visible), calendar_id))
            if not cursor.rowcount:
                raise NotFoundError('캘린더를 찾을 수 없습니다.')

    def custom_event(self, calendar_id, event_id):
        with self.database.session() as connection:
            row = connection.execute('''SELECT e.id, e.calendar_id, e.title, e.starts_at, e.duration_minutes,
                    e.all_day, e.location, e.content, e.author, c.name AS calendar_name, c.source, c.color
                FROM calendar_events e JOIN calendars c ON c.id=e.calendar_id
                WHERE e.id=? AND c.id=? AND c.visible=1 AND c.source='custom' ''',
                (event_id, calendar_id)).fetchone()
            return CalendarEvent.model_validate(dict(row)) if row else None

    def events(self, start: date, end: date, calendar_ids: list[int], status=None, *,
               connection=None, include_details=True) -> list[CalendarEvent]:
        params = ReportingRepository._params(start, end, status)
        if not calendar_ids:
            return []
        slots = ','.join(f':calendar_{i}' for i in range(len(calendar_ids)))
        params.update({f'calendar_{i}': value for i, value in enumerate(calendar_ids)})
        author = 'e.author' if include_details else "''"
        location = 'e.location' if include_details else "''"
        content = 'e.content' if include_details else "''"
        with self.database.session() if connection is None else nullcontext(connection) as connection:
            rows = connection.execute(f'''SELECT e.id AS id, e.calendar_id AS calendar_id, e.title, e.starts_at,
                    e.duration_minutes, NULL AS status, c.source, c.name AS calendar_name, c.color,
                    '' AS student_name, {author} AS author, '' AS display_name, NULL AS owner_id,
                    {location} AS location, {content} AS content, e.all_day
                FROM calendar_events e JOIN calendars c ON c.id=e.calendar_id
                WHERE c.id IN ({slots}) AND e.starts_at<:end
                    AND julianday(e.starts_at) + e.duration_minutes / 1440.0 > julianday(:start)
                    AND :status IS NULL
                UNION ALL
                SELECT e.id, c.id AS calendar_id, e.title, e.starts_at,
                    e.duration_minutes, e.status, c.source, '상담 일정' AS calendar_name, c.color,
                    s.name AS student_name, {author},
                    CASE WHEN EXISTS (SELECT 1 FROM case_followups f WHERE f.counseling_id=e.id)
                         THEN '추수 상담 · ' || s.name ELSE s.name END AS display_name, s.id AS owner_id, '' AS location, '' AS content, 0 AS all_day
                FROM counseling e JOIN students s ON s.id=e.student_id
                    JOIN calendars c ON c.source='counseling'
                WHERE c.id IN ({slots}) AND e.starts_at<:end
                    AND julianday(e.starts_at) + e.duration_minutes / 1440.0 > julianday(:start)
                    AND (:status IS NULL OR e.status=:status)
                UNION ALL
                SELECT e.id, c.id, e.title, e.starts_at, e.duration_minutes,
                    e.status, 'group' AS source, '상담 일정', c.color,
                    '', {author}, g.name, g.id, '', '', 0
                FROM group_counseling_logs e JOIN counseling_groups g ON g.id=e.group_id
                    JOIN calendars c ON c.source='counseling'
                WHERE c.id IN ({slots}) AND e.starts_at<:end
                    AND julianday(e.starts_at) + e.duration_minutes / 1440.0 > julianday(:start)
                    AND (:status IS NULL OR e.status=:status)
                UNION ALL
                SELECT e.id, c.id, e.title, e.starts_at, e.duration_minutes,
                    e.status, 'consultation' AS source, '상담 일정', c.color,
                    '', {author}, t.name, t.id, '', '', 0
                FROM consultations e JOIN teachers t ON t.id=e.teacher_id
                    JOIN calendars c ON c.source='counseling'
                WHERE c.id IN ({slots}) AND e.starts_at<:end
                    AND julianday(e.starts_at) + e.duration_minutes / 1440.0 > julianday(:start)
                    AND (:status IS NULL OR e.status=:status)
                UNION ALL
                SELECT e.id, c.id, e.title, e.starts_at, e.duration_minutes,
                    e.status, 'special_education' AS source, '상담 일정', c.color,
                    s.name, {author}, s.name, s.id, '', '', 0
                FROM special_education_logs e JOIN students s ON s.id=e.student_id
                    JOIN calendars c ON c.source='counseling'
                WHERE c.id IN ({slots}) AND e.starts_at<:end
                    AND julianday(e.starts_at) + e.duration_minutes / 1440.0 > julianday(:start)
                    AND (:status IS NULL OR e.status=:status)
                ORDER BY starts_at, calendar_id, source, id''', params).fetchall()
            events = [CalendarEvent.model_validate(dict(row)) for row in rows]
            if status is None:
                education_rows = connection.execute(f'''SELECT e.id, e.title, e.event_date, e.event_time,
                    e.duration_minutes, {location} AS location, {author} AS author, c.id AS calendar_id, c.color
                    FROM education_events e JOIN calendars c ON c.source='counseling'
                    WHERE c.id IN ({slots}) AND e.event_date BETWEEN :education_start AND :education_end''',
                    {**params, 'education_start': (start - timedelta(days=1)).isoformat(),
                     'education_end': end.isoformat()}).fetchall()
                for row in education_rows:
                    all_day = not row['event_time']
                    begins = datetime.combine(date.fromisoformat(row['event_date']),
                                              time.fromisoformat(row['event_time']) if not all_day else time.min, KST)
                    # A missing time is shown as an all-day entry; a missing duration
                    # uses the smallest interval so it does not imply an invented end time.
                    duration = 1440 if all_day else row['duration_minutes'] or 1
                    if begins >= datetime.fromisoformat(params['end']) or (
                            begins + timedelta(minutes=duration) <= datetime.fromisoformat(params['start'])):
                        continue
                    events.append(CalendarEvent(
                        id=row['id'], calendar_id=row['calendar_id'], title=row['title'],
                        starts_at=begins, duration_minutes=duration, all_day=all_day,
                        source='education_event', calendar_name='상담 일정', color=row['color'],
                        display_name=row['title'], location=row['location'], author=row['author']))
            return sorted(events, key=lambda e: (e.starts_at, e.calendar_id, e.source, e.id))

    def reschedule(self, entry: CalendarEvent, start: datetime, end: datetime):
        """Update only the timing of the original event, checking the displayed version."""
        tables = {'custom': 'calendar_events', 'counseling': 'counseling',
                  'group': 'group_counseling_logs', 'consultation': 'consultations',
                  'special_education': 'special_education_logs'}
        custom = entry.source == 'custom'
        if entry.source not in tables or not custom and entry.status != 'scheduled':
            raise DatabaseError('이 일정은 캘린더에서 변경할 수 없습니다.')
        duration, remainder = divmod(end - start, timedelta(minutes=1))
        if (duration < 1 or remainder or not 2 <= start.year <= 9998 or not 2 <= end.year <= 9998
                or not custom and duration > 1440):
            raise DatabaseError('일정 날짜와 소요 시간을 확인해 주세요.')
        if entry.all_day and (start.astimezone(KST).time() != time.min or duration % 1440):
            raise DatabaseError('종일 일정은 날짜 단위로 변경해 주세요.')
        condition = ("calendar_id=:calendar AND all_day=:all_day AND EXISTS (SELECT 1 FROM calendars "
                     "WHERE id=:calendar AND source='custom')" if custom else "status='scheduled'")
        with self.database.session(write=True, topic='calendar' if custom else 'journal') as connection:
            cursor = connection.execute(
                f'UPDATE {tables[entry.source]} SET starts_at=:start, duration_minutes=:duration, updated_at=:now '
                f'WHERE id=:id AND starts_at=:original AND duration_minutes=:old_duration AND {condition}',
                dict(start=utc_text(start), duration=duration, now=now_text(), id=entry.id,
                     original=utc_text(entry.starts_at), old_duration=entry.duration_minutes,
                     calendar=entry.calendar_id, all_day=entry.all_day))
            if not cursor.rowcount:
                raise DatabaseError('일정이 변경되었거나 삭제되었습니다. 최신 일정을 확인해 주세요.')

    def save_event(self, value: CalendarEventInput, entry_id: int | None = None):
        data = input_values(value, CalendarEventInput)
        data['now'] = now_text()
        with self.database.session(write=True, topic='calendar') as connection:
            target = connection.execute("SELECT id FROM calendars WHERE id=? AND source='custom'", (value.calendar_id,)).fetchone()
            if target is None:
                raise NotFoundError('일정을 등록할 사용자 캘린더를 찾을 수 없습니다.')
            if entry_id is None:
                connection.execute('''INSERT INTO calendar_events
                    (calendar_id, title, starts_at, duration_minutes, location, content, all_day, created_at, updated_at)
                    VALUES (:calendar_id, :title, :starts_at, :duration_minutes, :location, :content, :all_day, :now, :now)''', data)
            else:
                data['id'] = entry_id
                cursor = connection.execute('''UPDATE calendar_events SET title=:title, starts_at=:starts_at,
                    duration_minutes=:duration_minutes, location=:location, content=:content, all_day=:all_day, updated_at=:now
                    WHERE id=:id AND calendar_id=:calendar_id''', data)
                if not cursor.rowcount:
                    raise NotFoundError('일정을 찾을 수 없습니다.')
