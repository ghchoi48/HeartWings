"""선택한 구글 캘린더의 운영 DB 저장소. 네트워크와 로컬 일정에 접근하지 않는다."""

import json
import secrets
from contextlib import contextmanager
from datetime import date, datetime, time, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import get_args

from pydantic import SecretBytes

from maeumnarae.core.database import ConflictError, Database, DatabaseError, NotFoundError
from maeumnarae.core.dates import KST
from maeumnarae.core.google_api_models import (
    GoogleAccount, GoogleApiCalendar, GoogleApiEvent, GoogleCalendarInput, GoogleEventInput, GoogleSplit, SyncError,
)
from maeumnarae.services.data_management.backup_catalog import database_id

_CHANGED = '연결 정보가 바뀌었습니다. 캘린더를 다시 확인해 주세요.'
_ACCOUNT = '''SELECT id,subject,label,db_scope,client_id,granted_scopes,auth_revision,state
              FROM google_api_accounts WHERE db_scope=? AND client_id=?'''
_EVENT_FIELDS = ('etag', 'status', 'event_type', 'all_day', 'start_value', 'end_value', 'start_zone',
                 'end_zone', 'summary', 'location', 'description', 'recurrence_json', 'recurring_event_id',
                 'original_start', 'can_edit')
_UPSERT = f"""INSERT INTO google_api_events(api_calendar_id,remote_event_id,{','.join(_EVENT_FIELDS)})
    VALUES (?,?,{','.join('?' for _ in _EVENT_FIELDS)})
    ON CONFLICT(api_calendar_id,remote_event_id) DO UPDATE SET
    {','.join(f'{key}=excluded.{key}' for key in _EVENT_FIELDS)}"""


def _event_values(value):
    if isinstance(value, GoogleApiEvent):
        raise ValueError('저장된 일정을 다른 캘린더에 복사할 수 없습니다.')
    event = GoogleEventInput.model_validate(value)
    data = event.model_dump()
    data['recurrence_json'] = json.dumps(event.recurrence) if event.recurrence else None
    for key in ('start_value', 'end_value', 'original_start'):
        if data[key] is not None:
            data[key] = data[key].isoformat()
    if event.status == 'cancelled':
        if not event.recurring_event_id:
            return event.remote_event_id, None
        # 취소 회차는 다시 표시되지 않도록 식별 정보만 보관한다.
        data.update(summary='', location='', description='', etag=None, start_zone=None, end_zone=None)
    return event.remote_event_id, tuple(data[key] for key in _EVENT_FIELDS)


def _event(row):
    data = dict(row)
    rules = data.pop('recurrence_json')
    data['recurrence'] = json.loads(rules) if rules else ()
    for key in ('all_day', 'can_edit'):
        data[key] = bool(data[key])
    return GoogleApiEvent.model_validate(data)


class GoogleSyncBatch:
    """첫 페이지 이후에는 일회용 키를 쓰는 별도 SQLCipher 파일에서 원격 ID별로 합친다."""

    def __init__(self, calendar):
        self.calendar = calendar
        self.cancelled = Event()
        self._first = {}
        self._directory = self._stage = None

    def append(self, events):
        page = dict(_event_values(event) for event in events)
        if not page:
            return
        if not self._stage and not self._first:
            self._first = page
            return
        if not self._stage:
            self._directory = TemporaryDirectory(prefix='heartwings-sync-')
            path = Path(self._directory.name) / 'changes.db'
            self._stage = Database._from_dek(secrets.token_bytes(32), path, create=True)
            with self._stage.session(write=True) as con:
                con.execute(f"CREATE TABLE changes(remote_id TEXT PRIMARY KEY,{','.join(_EVENT_FIELDS)})")
            self._stage._existing_only = True
        with self._stage.session(write=True) as con:
            # 일반 삭제만 status가 NULL이다. 취소 회차는 원본과 원래 시각을 보존한다.
            empty = (None,) * len(_EVENT_FIELDS)
            con.executemany(f"INSERT OR REPLACE INTO changes VALUES (?,{','.join('?' for _ in empty)})",
                            ((key, *(values or empty)) for part in (self._first, page)
                             for key, values in part.items()))
        self._first.clear()

    @contextmanager
    def rows(self):
        if self._stage:
            with self._stage.session() as con:
                yield (con.execute('SELECT * FROM changes WHERE status IS NOT NULL'),
                       (row[0] for row in con.execute('SELECT remote_id FROM changes WHERE status IS NULL')))
        else:
            yield (((key, *values) for key, values in self._first.items() if values is not None),
                   (key for key, values in self._first.items() if values is None))

    @property
    def empty(self):
        return self._stage is None and not self._first

    def check(self, calendar):
        if self.cancelled.is_set() or self.calendar != calendar:
            raise ConflictError(_CHANGED)

    def close(self):
        self.cancelled.set()
        self._first.clear()
        if self._stage:
            self._stage.lock()
        if self._directory:
            self._directory.cleanup()


class GoogleApiRepository:
    def __init__(self, database: Database, client_id: str, *, session_check=None):
        if not database.binding_id or not database.uses_keyslots or database.is_locked:
            raise DatabaseError('보안 설정을 마친 뒤 DB를 다시 열어 주세요.')
        if not client_id or client_id.split() != [client_id]:
            raise ValueError('구글 연결 설정을 확인해 주세요.')
        self.database = database
        self.client_id = client_id
        self.generation = database.session_generation
        self.scope = database_id(database)
        self._session_check = session_check

    @contextmanager
    def _session(self, *, write=False, metadata_only=False):
        topic = 'google_sync_metadata' if metadata_only else 'calendar'
        with self.database.session(write=write, topic=topic) as con:
            if self._session_check:
                self._session_check()
            if self.database.session_generation != self.generation or database_id(self.database) != self.scope:
                raise ConflictError(_CHANGED)
            if write:
                con.execute('PRAGMA secure_delete=ON')
            yield con
            if write and self._session_check:
                self._session_check()

    def _account(self, con, account_id):
        row = con.execute(_ACCOUNT + ' AND id=?', (self.scope, self.client_id, account_id)).fetchone()
        if not row:
            raise NotFoundError(_CHANGED)
        return GoogleAccount(**dict(row), session_generation=self.generation)

    def _check_account(self, con, account, *, connected=True):
        if (self._account(con, account.id) != account or
                (connected and account.state != 'connected')):
            raise ConflictError(_CHANGED)

    def accounts(self):
        with self._session() as con:
            return [GoogleAccount(**dict(row), session_generation=self.generation)
                    for row in con.execute(_ACCOUNT + ' ORDER BY id', (self.scope, self.client_id))]

    def check_account(self, account: GoogleAccount, *, connected=True):
        with self._session() as con:
            self._check_account(con, account, connected=connected)

    def save_account(self, subject, label, granted_scopes, refresh_token: SecretBytes, *, previous=None):
        """신규 연결 또는 같은 계정의 재연결. 다른 경로의 캐시는 이어받지 않는다."""
        if not isinstance(refresh_token, SecretBytes) or not refresh_token.get_secret_value():
            raise ValueError('구글 계정을 다시 연결해 주세요.')
        token = refresh_token.get_secret_value()
        with self._session(write=True) as con:
            if previous is not None:
                self._check_account(con, previous, connected=False)
                if previous.subject != subject:
                    raise ConflictError(_CHANGED)
                con.execute("""UPDATE google_api_accounts SET label=?,granted_scopes=?,refresh_token=?,
                               auth_revision=auth_revision+1,state='connected' WHERE id=?""",
                            (label, granted_scopes, token, previous.id))
                if previous.granted_scopes != granted_scopes:
                    con.execute('DELETE FROM google_api_calendars WHERE account_id=?', (previous.id,))
                else:
                    # 재연결 후에는 이전 권한으로 받은 일정과 동기화 값을 사용하지 않는다.
                    for row in con.execute('SELECT id FROM google_api_calendars WHERE account_id=?', (previous.id,)):
                        self._clear(con, row[0])
                return self._account(con, previous.id)
            old = con.execute('SELECT id,db_scope,client_id FROM google_api_accounts WHERE subject=?',
                              (subject,)).fetchone()
            if old:
                if (old['db_scope'], old['client_id']) == (self.scope, self.client_id):
                    raise ConflictError('이미 연결한 구글 계정입니다.')
                con.execute('DELETE FROM google_api_accounts WHERE id=?', (old['id'],))
            account_id = con.execute("""INSERT INTO google_api_accounts
                (subject,label,db_scope,client_id,granted_scopes,refresh_token,state)
                VALUES (?,?,?,?,?,?,'connected')""",
                (subject, label, self.scope, self.client_id, granted_scopes, token)).lastrowid
            return self._account(con, account_id)

    def refresh_token(self, account: GoogleAccount):
        with self._session() as con:
            self._check_account(con, account)
            token = con.execute('SELECT refresh_token FROM google_api_accounts WHERE id=?', (account.id,)).fetchone()[0]
            if not token:
                raise DatabaseError('구글 계정을 다시 연결해 주세요.')
            return SecretBytes(token)

    def rotate_refresh_token(self, account: GoogleAccount, previous: SecretBytes, replacement: SecretBytes):
        """자동 갱신은 연결 세대를 유지하되 늦게 도착한 응답의 덮어쓰기를 막는다."""
        if not isinstance(replacement, SecretBytes) or not replacement.get_secret_value():
            raise ValueError('구글 계정을 다시 연결해 주세요.')
        with self._session(write=True, metadata_only=True) as con:
            self._check_account(con, account)
            changed = con.execute('''UPDATE google_api_accounts SET refresh_token=?
                                     WHERE id=? AND refresh_token=?''',
                                  (replacement.get_secret_value(), account.id, previous.get_secret_value()))
            if changed.rowcount != 1:
                raise ConflictError(_CHANGED)

    def require_reconnect(self, account: GoogleAccount):
        with self._session(write=True) as con:
            self._check_account(con, account)
            con.execute('DELETE FROM google_api_calendars WHERE account_id=?', (account.id,))
            con.execute("""UPDATE google_api_accounts SET refresh_token=NULL,state='reconnect',
                           auth_revision=auth_revision+1 WHERE id=?""", (account.id,))
            return self._account(con, account.id)

    def disconnect_account(self, account: GoogleAccount):
        with self._session(write=True) as con:
            self._check_account(con, account, connected=False)
            con.execute('DELETE FROM google_api_accounts WHERE id=?', (account.id,))

    @staticmethod
    def _calendar(account, row):
        data = dict(row)
        if data.pop('account_id') != account.id:
            raise NotFoundError(_CHANGED)
        return GoogleApiCalendar(account=account, **data)

    def calendars(self, account: GoogleAccount):
        with self._session() as con:
            self._check_account(con, account)
            return [self._calendar(account, row) for row in con.execute(
                'SELECT * FROM google_api_calendars WHERE account_id=? ORDER BY id', (account.id,))]

    def sync_targets(self):
        with self._session() as con:
            accounts = {row['id']: GoogleAccount(**dict(row), session_generation=self.generation)
                        for row in con.execute(_ACCOUNT + " AND state='connected'", (self.scope, self.client_id))}
            if not accounts:
                return []
            rows = con.execute('''SELECT c.* FROM google_api_calendars c JOIN google_api_accounts a ON a.id=c.account_id
                                  WHERE a.db_scope=? AND a.client_id=? AND a.state='connected'
                                  AND c.visible=1 AND c.sync_enabled=1 ORDER BY c.id''', (self.scope, self.client_id))
            return [self._calendar(accounts[row['account_id']], row) for row in rows]

    def _get(self, con, account, calendar_id):
        row = con.execute('SELECT * FROM google_api_calendars WHERE account_id=? AND id=?',
                          (account.id, calendar_id)).fetchone()
        if not row:
            raise NotFoundError(_CHANGED)
        return self._calendar(account, row)

    def _check(self, con, calendar, *, sync=False):
        # BEGIN IMMEDIATE 이후 소유자, 세대, 권한, 표시, revision과 시작 토큰을 함께 비교한다.
        self._check_account(con, calendar.account)
        if (self._get(con, calendar.account, calendar.id) != calendar or
                (sync and not (calendar.visible and calendar.sync_enabled))):
            raise ConflictError(_CHANGED)

    def _display_calendar(self, con, calendar):
        # 빈 증분 뒤에도 화면의 선택은 유효하다. 통신·커밋에는 _check의 엄격한 비교를 유지한다.
        self._check_account(con, calendar.account)
        current = self._get(con, calendar.account, calendar.id)
        if calendar.model_copy(update=dict(sync_token=current.sync_token,
                                           last_success_at=current.last_success_at)) != current:
            raise ConflictError(_CHANGED)
        return current

    def check_calendar(self, calendar: GoogleApiCalendar):
        """통신 전후에 선택·표시 상태와 조회를 시작한 세대를 확인한다."""
        with self._session() as con:
            self._check(con, calendar, sync=True)

    def current_calendar(self, calendar: GoogleApiCalendar):
        """편집 중 동기화로 바뀐 세대만 다시 읽는다. 해제 후 같은 이름으로 연결해도 거부한다."""
        with self._session() as con:
            self._check_account(con, calendar.account)
            current = self._get(con, calendar.account, calendar.id)
            if current.remote_id != calendar.remote_id or not current.visible or not current.sync_enabled:
                raise ConflictError(_CHANGED)
            return current

    def save_calendar(self, account: GoogleAccount, value: GoogleCalendarInput, *, expected=None):
        with self._session(write=True) as con:
            self._check_account(con, account)
            return self._save_calendar(con, account, value, expected=expected)

    def save_calendars(self, account: GoogleAccount, values):
        """선택한 캘린더의 추가와 정보 갱신을 한 트랜잭션으로 처리한다."""
        with self._session(write=True) as con:
            self._check_account(con, account)
            return [self._save_calendar(con, account, value) for value in values]

    def _save_calendar(self, con, account, value, *, expected=None):
        if isinstance(value, GoogleApiCalendar):
            raise ValueError('저장된 캘린더를 다른 계정에 복사할 수 없습니다.')
        value = GoogleCalendarInput.model_validate(value)
        if expected is not None:
            if expected.account != account or expected.remote_id != value.remote_id:
                raise ConflictError(_CHANGED)
            self._check(con, expected, sync=True)
        previous = con.execute('SELECT * FROM google_api_calendars WHERE account_id=? AND remote_id=?',
                               (account.id, value.remote_id)).fetchone()
        args = (value.name, value.color, value.time_zone, value.access_role)
        if not previous:
            calendar_id = con.execute('''INSERT INTO google_api_calendars
                (account_id,remote_id,name,color,time_zone,access_role) VALUES (?,?,?,?,?,?)''',
                (account.id, value.remote_id, *args)).lastrowid
        else:
            calendar_id = previous['id']
            if previous['access_role'] != value.access_role:
                self._clear(con, calendar_id)
            elif previous['time_zone'] != value.time_zone:
                # 시간대 변경은 전체 조회가 끝날 때까지 마지막 정상본을 유지한다.
                con.execute('UPDATE google_api_calendars SET sync_token=NULL WHERE id=?', (calendar_id,))
            if args != tuple(previous[k] for k in ('name', 'color', 'time_zone', 'access_role')):
                con.execute('''UPDATE google_api_calendars SET name=?,color=?,time_zone=?,access_role=?,
                               revision=revision+1 WHERE id=?''', (*args, calendar_id))
        return self._get(con, account, calendar_id)

    def set_preferences(self, calendar: GoogleApiCalendar, *, visible: bool, sync_enabled: bool, color=None):
        if type(visible) is not bool or type(sync_enabled) is not bool:
            raise ValueError('캘린더 설정을 확인해 주세요.')
        with self._session(write=True) as con:
            self._display_calendar(con, calendar)
            color = calendar.color if color is None else color
            GoogleApiCalendar.model_validate(calendar.model_copy(update={'color': color}))
            if (visible, sync_enabled, color) != (calendar.visible, calendar.sync_enabled, calendar.color):
                con.execute('UPDATE google_api_calendars SET visible=?,sync_enabled=?,color=?,revision=revision+1 WHERE id=?',
                            (visible, sync_enabled, color, calendar.id))
            return self._get(con, calendar.account, calendar.id)

    def disconnect_calendar(self, calendar: GoogleApiCalendar):
        with self._session(write=True) as con:
            self._display_calendar(con, calendar)
            con.execute('DELETE FROM google_api_calendars WHERE id=?', (calendar.id,))

    @staticmethod
    def _clear(con, calendar_id):
        con.execute('DELETE FROM google_api_events WHERE api_calendar_id=?', (calendar_id,))
        con.execute('''UPDATE google_api_calendars SET sync_token=NULL,last_success_at=NULL,
                       error_code=NULL,revision=revision+1 WHERE id=?''', (calendar_id,))

    def clear_cache(self, calendar: GoogleApiCalendar):
        with self._session(write=True) as con:
            self._check(con, calendar)
            self._clear(con, calendar.id)
            return self._get(con, calendar.account, calendar.id)

    def record_error(self, calendar: GoogleApiCalendar, code: SyncError, *, expired=False):
        if code not in get_args(SyncError):
            raise ValueError('동기화 상태를 확인해 주세요.')
        with self._session(write=True) as con:
            self._check(con, calendar, sync=True)
            # 접근 거절 뒤 통신 오류가 나도 전체 조회 성공 전에는 이전 상세를 다시 노출하지 않는다.
            if calendar.error_code == 'permission':
                code = 'permission'
            expired = expired or code == 'permission'
            # 410 이후 전체 재조회까지 실패하면 만료된 토큰만 버리고 정상 캐시는 남긴다.
            if calendar.error_code != code or (expired and calendar.sync_token):
                con.execute('''UPDATE google_api_calendars SET error_code=?,revision=revision+1,
                               sync_token=CASE WHEN ? THEN NULL ELSE sync_token END WHERE id=?''',
                            (code, expired, calendar.id))
            return self._get(con, calendar.account, calendar.id)

    def commit_event(self, calendar: GoogleApiCalendar, event: GoogleEventInput):
        """단건 응답과 변경 번호만 반영한다. 목록의 토큰·성공 시각은 그대로 둔다."""
        return self.commit_changes(calendar, [event])

    @staticmethod
    def _split(con, calendar):
        row = con.execute('SELECT * FROM google_api_splits WHERE api_calendar_id=?', (calendar.id,)).fetchone()
        return GoogleSplit(**dict(row)) if row else None

    def pending_split(self, calendar):
        with self._session() as con:
            self._display_calendar(con, calendar)
            if not calendar.visible or calendar.error_code == 'permission':
                return None
            return self._split(con, calendar)

    def save_split(self, calendar, split: GoogleSplit, *, previous=None):
        with self._session(write=True) as con:
            self._check(con, calendar, sync=True)
            if (calendar.error_code or split.api_calendar_id != calendar.id
                    or self._split(con, calendar) != previous):
                raise ConflictError(_CHANGED)
            con.execute('''INSERT OR REPLACE INTO google_api_splits VALUES
                           (:api_calendar_id,:parent_id,:parent_etag,:head_rule,:tail_id,:tail_digest,:tail_etag,:phase)''',
                        split.model_dump())

    def has_exceptions(self, calendar, parent_id):
        with self._session() as con:
            self._check(con, calendar, sync=True)
            return con.execute('''SELECT 1 FROM google_api_events WHERE api_calendar_id=?
                                  AND recurring_event_id=? LIMIT 1''', (calendar.id, parent_id)).fetchone() is not None

    def commit_changes(self, calendar, events, *, split=None):
        """분할 결과 두 건과 복구 정보 해제를 한 번에 게시한다."""
        changes = [_event_values(event) for event in events]
        with self._session(write=True) as con:
            self._check(con, calendar, sync=True)
            if calendar.error_code == 'permission':
                raise ConflictError(_CHANGED)
            if split is not None:
                if self._split(con, calendar) != split:
                    raise ConflictError(_CHANGED)
                con.execute('DELETE FROM google_api_splits WHERE api_calendar_id=?', (calendar.id,))
            saved = None
            for remote_id, values in changes:
                if values is None:
                    con.execute('''DELETE FROM google_api_events WHERE api_calendar_id=?
                                   AND (remote_event_id=? OR recurring_event_id=?)''', (calendar.id, remote_id, remote_id))
                else:
                    con.execute(_UPSERT, (calendar.id, remote_id, *values))
                    saved = _event(con.execute('''SELECT * FROM google_api_events
                                                  WHERE api_calendar_id=? AND remote_event_id=?''',
                                               (calendar.id, remote_id)).fetchone())
            con.execute('UPDATE google_api_calendars SET revision=revision+1 WHERE id=?', (calendar.id,))
            return self._get(con, calendar.account, calendar.id), saved

    def commit_sync(self, calendar: GoogleApiCalendar, events, *, full: bool, next_token: str, query_version: int):
        """완료된 한 묶음만 게시한다. 네트워크 작업은 세션 밖에서 끝내야 한다."""
        if (not isinstance(next_token, str) or not next_token.strip() or type(full) is not bool
                or type(query_version) is not int or query_version < 1):
            raise ValueError('동기화 결과를 확인해 주세요.')
        if not full and (not calendar.sync_token or calendar.query_version != query_version):
            raise ConflictError('캘린더 전체를 다시 불러와 주세요.')
        if isinstance(events, GoogleSyncBatch):
            batch = events
        else:
            batch = GoogleSyncBatch(calendar)
            batch.append(events)
        metadata_only = not full and batch.empty and not calendar.error_code
        with batch.rows() as (updates, deletions), self._session(write=True, metadata_only=metadata_only) as con:
            batch.check(calendar)
            self._check(con, calendar, sync=True)
            con.set_progress_handler(lambda: int(batch.cancelled.is_set()), 10000)
            if full:
                con.execute('DELETE FROM google_api_events WHERE api_calendar_id=?', (calendar.id,))
            con.executemany(_UPSERT, ((calendar.id, *row) for row in updates))
            # 원본과 예외가 어느 순서로 들어와도 원본 삭제가 마지막에 적용된다.
            con.executemany('''DELETE FROM google_api_events WHERE api_calendar_id=?
                               AND (remote_event_id=? OR recurring_event_id=?)''',
                            ((calendar.id, key, key) for key in deletions))
            con.execute('''UPDATE google_api_calendars SET sync_token=?,query_version=?,last_success_at=?,
                           error_code=NULL,revision=revision+? WHERE id=?''',
                        (next_token, query_version, datetime.now(timezone.utc).isoformat(), int(not metadata_only),
                         calendar.id))
            batch.check(calendar)
            return self._get(con, calendar.account, calendar.id)

    def events(self, calendar: GoogleApiCalendar, *, start: date | None = None, end: date | None = None):
        """한국 날짜 기준 [시작, 종료). 반복 원본과 예외는 기간 밖 이동도 판별하도록 함께 읽는다."""
        query = 'SELECT e.* FROM google_api_events e WHERE e.api_calendar_id=?'
        args = [calendar.id]
        if start is not None or end is not None:
            if type(start) is not date or type(end) is not date or start >= end:
                raise ValueError('조회 기간을 확인해 주세요.')
            # 기간 밖으로 옮긴 회차와 취소 회차는 원래 시작과 원본의 길이로 찾는다.
            # julianday의 소수점 반올림에는 여유를 두고 최종 경계는 Python에서 비교한다.
            query += """ AND (recurrence_json IS NOT NULL
                OR (all_day=1 AND start_value<? AND end_value>?)
                OR (all_day=0 AND start_value<? AND end_value>?)
                OR (recurring_event_id IS NOT NULL AND EXISTS (
                    SELECT 1 FROM google_api_events p
                    WHERE p.api_calendar_id=e.api_calendar_id AND p.remote_event_id=e.recurring_event_id
                      AND e.original_start < CASE p.all_day WHEN 1 THEN ? ELSE ? END
                      AND julianday(e.original_start) + (julianday(p.end_value) - julianday(p.start_value))
                          >= julianday(CASE p.all_day WHEN 1 THEN ? ELSE ? END) - 0.000001)))"""
            args.extend((end.isoformat(), start.isoformat()))
            last, first = (datetime.combine(day, time.min, KST).astimezone(timezone.utc).isoformat()
                           for day in (end, start))
            args.extend((last, first, end.isoformat(), last, start.isoformat(), first))
        with self._session() as con:
            self._display_calendar(con, calendar)
            if not calendar.visible or calendar.error_code == 'permission':
                return []
            return [_event(row) for row in con.execute(query + ' ORDER BY id', args)]

    def event(self, calendar: GoogleApiCalendar, event_id: int):
        return self.display_event(calendar, event_id)[1]

    def display_event(self, calendar: GoogleApiCalendar, event_id: int):
        with self._session() as con:
            calendar = self._display_calendar(con, calendar)
            row = con.execute('SELECT * FROM google_api_events WHERE api_calendar_id=? AND id=?',
                              (calendar.id, event_id)).fetchone()
            if not calendar.visible or calendar.error_code == 'permission' or not row:
                raise NotFoundError('일정을 찾을 수 없습니다.')
            return calendar, _event(row)
