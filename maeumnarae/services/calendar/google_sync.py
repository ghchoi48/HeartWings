"""열린 운영 DB의 선택된 Google 캘린더만 동기화한다. 화면과 로컬 일정은 참조하지 않는다."""

import asyncio
from collections import defaultdict
import random
import time
from weakref import WeakSet

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.google_api_models import GoogleApiCalendar, GoogleApiEvent
from maeumnarae.repositories.calendar.google_api_repo import GoogleSyncBatch
from maeumnarae.services.calendar._google_oauth import ConnectionFailed
from maeumnarae.services.calendar.google_api import GoogleApiClient, GoogleApiError
from maeumnarae.services.calendar.google_auth import GoogleAuthError, GoogleAuthService
from maeumnarae.services.calendar.google_event_editor import GoogleEventEditor, GoogleWriteResult
from maeumnarae.services.calendar.google_series_editor import GoogleSeriesEditor, check_split, read_period

QUERY_VERSION = 1
REFRESH_SECONDS = 180
_TICK = 10
_sessions = WeakSet()


def _error_code(error):
    if isinstance(error, ConnectionFailed):
        return 'network'
    if isinstance(error, GoogleAuthError):
        return 'auth'
    if isinstance(error, GoogleApiError):
        if error.code in ('network', 'timeout'):
            return 'network'
        if error.code in ('permission', 'missing', 'gone'):
            return 'permission'
        if error.code in ('limit', 'quota'):
            return 'limit'
        if error.code in ('server', 'auth'):
            return error.code
    return 'invalid'


class _Schedule:
    """한 NiceGUI 루프에서 같은 운영 DB 세대를 연 창들의 요청과 다음 시각을 공유한다."""

    def __init__(self):
        self.slots = asyncio.Semaphore(4)
        self.jobs = {}
        self.locks = defaultdict(asyncio.Lock)
        self.due = {}
        self.success_times = {}
        self.retry_after = {}
        self.next_scan = 0
        self.last_wake = None

    def completed(self, item, retry_after):
        delay = REFRESH_SECONDS
        failures = 0
        if item.error_code in ('network', 'server', 'limit'):
            failures = min(5, self.due.get(item.id, (0, 0, 0))[2] + 1)
            delay = min(REFRESH_SECONDS, 15 * 2 ** (failures - 1) + random.uniform(0, 5))
        now = time.monotonic()
        if retry_after:
            self.retry_after[item.id] = now + retry_after
        deadline = now + max(delay, retry_after)
        self.due[item.id] = (item.revision, deadline, failures)
        if item.last_success_at:
            self.success_times[item.id] = item.last_success_at
        self.next_scan = min(self.next_scan, deadline)


class GoogleSyncService:
    """DB를 연 루프에서 start, 수동 refresh 또는 sync, 잠금·창 종료 시 stop을 사용한다."""

    def __init__(self, database, client_id=None, *, transport=None):
        self._loop = asyncio.get_running_loop()
        self._db = database
        self._transport = transport
        self._closed = False
        self._wake = asyncio.Event()
        self._runner = None
        self._tasks = set()
        self._edits = {}
        self._bind(client_id)
        _sessions.add(self)
        self._unsubscribe = database.on_lock(self._locked)

    def _bind(self, client_id):
        self._auth = GoogleAuthService(self._db, client_id, transport=self._transport, session_check=self._check)
        self.repo = self._auth.repo
        self._key = (self._loop, self._db._state, self.repo.scope, self.repo.client_id, self.repo.generation)
        peer = next((s for s in _sessions if s is not self and s._key == self._key and not s._closed), None)
        self._schedule = peer._schedule if peer else _Schedule()

    def _check(self):
        if (self._closed or self._db.is_locked or self._db.session_generation != self.repo.generation
                or self._db._state.pending_restores):
            raise DatabaseError('지금은 구글 일정을 새로고침할 수 없습니다.')

    def _locked(self):
        # DB 잠금은 작업 스레드에서도 발생한다.
        try:
            self._loop.call_soon_threadsafe(self.stop)
        except RuntimeError:
            pass  # 앱 종료로 루프가 이미 닫혔다.

    def start(self):
        if not self._closed and self._runner is None:
            self._runner = self._loop.create_task(self._run())

    def _cancel_jobs(self):
        for task in self._tasks:
            if not task.cancelling():
                task.cancel()

    def stop(self):
        if self._closed:
            return
        self._closed = True
        self._unsubscribe()
        if self._runner:
            self._runner.cancel()
        self._cancel_jobs()
        self._auth.close()
        if not self._tasks:
            _sessions.discard(self)

    async def close(self):
        self.stop()
        tasks = list(self._tasks)
        if self._runner:
            tasks.append(self._runner)
        await asyncio.gather(*tasks, return_exceptions=True)

    def wake(self):
        """온라인 전환·절전 복귀 알림을 한 번으로 합친다."""
        schedule = self._schedule
        now = time.monotonic()
        if self._closed or (schedule.last_wake is not None and now - schedule.last_wake < _TICK):
            return
        schedule.last_wake = now
        schedule.due.clear()
        schedule.next_scan = 0
        self._wake.set()

    async def _run(self):
        while not self._closed:
            if self._db.is_locked:
                self.stop()
                return
            if self._db.session_generation != self.repo.generation:
                # 암호 변경 뒤 현재 창만 열린 경우에도 이전 세대의 응답은 폐기한다.
                self._cancel_jobs()
                await asyncio.gather(*self._tasks, return_exceptions=True)
                self._auth.close()
                try:
                    self._bind(self.repo.client_id)
                except GoogleAuthError:
                    self.stop()
                    return
            if self._schedule.next_scan <= time.monotonic():
                await self._scan(automatic=True)
            before = time.time()
            try:
                delay = max(0, self._schedule.next_scan - time.monotonic())
                await asyncio.wait_for(self._wake.wait(), min(_TICK, delay))
            except TimeoutError:
                pass
            self._wake.clear()
            # macOS에서는 절전 중 monotonic 시계가 멈출 수 있다.
            if time.time() - before > _TICK + 5:
                self.wake()

    async def _scan(self, *, automatic):
        schedule = self._schedule
        if automatic:
            schedule.next_scan = time.monotonic() + REFRESH_SECONDS
        try:
            self._check()
            targets = await asyncio.to_thread(self.repo.sync_targets)
            self._check()
        except Exception:
            schedule.next_scan = time.monotonic() + _TICK
            return []
        if automatic:
            selected = {item.id for item in targets}
            for key in schedule.success_times.keys() - selected:
                del schedule.success_times[key]
            for key in schedule.due.keys() - selected:
                del schedule.due[key]
            for key in schedule.retry_after.keys() - selected:
                del schedule.retry_after[key]
        tasks = []
        for item in targets:
            if self._throttled(item):
                continue
            if automatic and item.id in schedule.due:
                revision, deadline, _ = schedule.due[item.id]
                if revision == item.revision and deadline > time.monotonic():
                    schedule.next_scan = min(schedule.next_scan, deadline)
                    continue
            tasks.append(self._job(item))
        return tasks

    def _throttled(self, item):
        schedule = self._schedule
        deadline = schedule.retry_after.get(item.id, 0)
        if deadline > time.monotonic():
            schedule.next_scan = min(schedule.next_scan, deadline)
            return True
        schedule.retry_after.pop(item.id, None)
        return False

    def last_success(self, calendar):
        return self._schedule.success_times.get(calendar.id, calendar.last_success_at)

    @property
    def syncing(self):
        return bool(self._schedule.jobs)

    @property
    def auth(self):
        self._check()
        return self._auth

    async def calendar_choices(self, account):
        return await GoogleApiClient(self.auth, account, transport=self._transport).list_calendars()

    def selection_changed(self):
        self._schedule.next_scan = 0
        self._wake.set()

    async def request_refresh(self):
        """화면은 요청 등록까지만 기다리고 커밋된 결과를 DB 변경으로 받는다."""
        await self._scan(automatic=False)

    async def refresh(self):
        """수동 전체 새로고침. 한 계정의 실패나 해제는 다른 작업에 전파하지 않는다."""
        tasks = await self._scan(automatic=False)
        results = await asyncio.gather(*(asyncio.shield(t) for t in tasks), return_exceptions=True)
        if self._closed or self._db.is_locked or self._db.session_generation != self.repo.generation:
            return ()
        return tuple(item for item in results if isinstance(item, GoogleApiCalendar))

    async def sync(self, calendar: GoogleApiCalendar):
        """한 캘린더만 새로고침한다. 화면 하나가 대기를 취소해도 공유 요청은 계속한다."""
        self._check()
        active = self._schedule.jobs.get(calendar.id)
        if (not calendar.visible or not calendar.sync_enabled or calendar.account.db_scope != self.repo.scope
                or calendar.account.client_id != self.repo.client_id
                or calendar.account.session_generation != self.repo.generation
                or (active and active[0] != calendar.account) or self._throttled(calendar)):
            return None
        result = await asyncio.shield(self._job(calendar))
        self._check()
        return result

    async def edit(self, calendar: GoogleApiCalendar, event: GoogleApiEvent | None = None):
        """명시적으로 선택한 대상과 편집을 시작할 때의 원본을 고정한다."""
        self._check()
        return await GoogleEventEditor.open(self, calendar, event)

    async def occurrences(self, calendar, *, start, end):
        """화면의 한국 날짜 범위만 전개한다. 네트워크 요청을 시작하지 않는다."""
        self._check()
        result = await asyncio.to_thread(read_period, self.repo, calendar, start, end)
        self._check()
        return result

    async def edit_occurrence(self, calendar, item, *, scope):
        self._check()
        return await GoogleSeriesEditor.open(self, calendar, item, scope)

    async def check_split(self, calendar, *, finish=False):
        """기본은 재조회다. 사용자가 확인하면 검증된 분할의 남은 작업만 마친다."""
        async def inspect(api, repo, current):
            return await check_split(api, repo, current, finish=finish is True)

        return await self._run_edit(calendar, inspect)

    async def accept_web_changes(self, calendar, *, confirmed=False):
        """웹에서 직접 정리한 경우 전체 조회 성공 뒤에만 분할 보호를 해제한다."""
        async def refresh(api, repo, current):
            split = await asyncio.to_thread(repo.pending_split, current)
            if confirmed is not True or not split:
                raise GoogleApiError('input')
            latest = await self._download(api, current, full=True)
            updated, _ = await asyncio.to_thread(repo.commit_changes, latest, [], split=split)
            return updated

        return await self._run_edit(calendar, refresh)

    async def _run_edit(self, calendar, operation):
        async def run():
            async with self._schedule.locks[calendar.id]:
                self._check()
                current = await asyncio.to_thread(self.repo.current_calendar, calendar)
                if self._throttled(current):
                    raise GoogleApiError('limit')
                api = GoogleApiClient(self._auth, current.account, transport=self._transport)
                try:
                    result = await operation(api, self.repo, current)
                except (GoogleApiError, ConnectionFailed) as error:
                    if _error_code(error) == 'network':
                        await asyncio.to_thread(self.repo.record_error, current, 'network')
                        raise
                    if error.retry_after:
                        self._schedule.retry_after[current.id] = time.monotonic() + error.retry_after
                    if error.code == 'permission' and error.status:
                        await asyncio.to_thread(self.repo.record_error, current, 'permission')
                    raise
                self._check()
                # 단건 변경만 증분으로 확인한다. 회차를 열어 조회만 한 경우 예약을 유지한다.
                if isinstance(result, GoogleWriteResult):
                    self._schedule.next_scan = 0
                    self._schedule.due.pop(current.id, None)
                    self._wake.set()
                return result

        self._check()
        task = self._loop.create_task(run())
        self._tasks.add(task)
        self._edits[task] = calendar.account
        try:
            return await task
        finally:
            self._tasks.discard(task)
            self._edits.pop(task, None)
            if self._closed and not self._tasks:
                _sessions.discard(self)

    def _job(self, calendar):
        jobs = self._schedule.jobs
        if calendar.id in jobs:
            return jobs[calendar.id][1]
        task = self._loop.create_task(self._sync(calendar))
        jobs[calendar.id] = calendar.account, task
        self._tasks.add(task)

        def finished(done):
            self._tasks.discard(done)
            jobs.pop(calendar.id, None)
            if self._closed and not self._tasks:
                _sessions.discard(self)
            if done.cancelled() or done.exception() or done.result() is None:
                self._schedule.next_scan = min(self._schedule.next_scan, time.monotonic() + _TICK)

        task.add_done_callback(finished)
        return task

    async def _download(self, api, calendar, *, full):
        batch = GoogleSyncBatch(calendar)

        async def local(operation, *args, **kwargs):
            # to_thread 취소만으로 작업 스레드는 멈추지 않는다. 롤백 후 임시 파일을 정리한다.
            worker = self._loop.create_task(asyncio.to_thread(operation, *args, **kwargs))
            try:
                await asyncio.wait({worker})
                return worker.result()
            except asyncio.CancelledError:
                batch.cancelled.set()
                await asyncio.gather(worker, return_exceptions=True)
                raise

        try:
            token = await api.download_events(calendar, lambda page: local(batch.append, page), incremental=not full)
            self._check()
            return await local(self.repo.commit_sync, calendar, batch, full=full, next_token=token,
                               query_version=QUERY_VERSION)
        finally:
            await asyncio.to_thread(batch.close)

    async def _sync(self, calendar):
        async with self._schedule.locks[calendar.id], self._schedule.slots:
            api = GoogleApiClient(self._auth, calendar.account, transport=self._transport)
            full = not calendar.sync_token or calendar.query_version != QUERY_VERSION
            expired = False
            denied = False
            retry_after = 0
            try:
                self._check()
                try:
                    result = await self._download(api, calendar, full=full)
                except GoogleApiError as error:
                    if error.code == 'expired' and not full:
                        expired = True
                    elif error.code in ('permission', 'missing', 'gone'):
                        # 실제 권한이나 시간대가 바뀌었을 때만 선택 정보를 조건부 갱신한다.
                        denied = True
                        await self._auth.check_access(calendar.account, calendar)
                        current = await api.get_calendar(calendar.remote_id)
                        if (current.access_role, current.time_zone) == (calendar.access_role, calendar.time_zone):
                            raise
                        calendar = await asyncio.to_thread(self.repo.save_calendar, calendar.account, current,
                                                           expected=calendar)
                    else:
                        raise
                    result = await self._download(api, calendar, full=True)
            except DatabaseError:
                return None
            except Exception as error:
                if isinstance(error, GoogleApiError):
                    retry_after = error.retry_after
                try:
                    # 목록 재확인 중 통신이 끊겨도 권한을 잃은 캐시를 다시 보여 주지 않는다.
                    code = 'permission' if denied else _error_code(error)
                    result = await asyncio.to_thread(self.repo.record_error, calendar, code, expired=expired)
                except Exception:
                    return None  # 잠금·해제 또는 더 최신 변경이 있으면 실패 기록도 남기지 않는다.
            self._schedule.completed(result, retry_after)
            return result


def start_google_sync(database):
    """인증 설정이 없는 설치본·이전 형식 DB는 기존대로 오프라인에서 실행한다."""
    try:
        service = GoogleSyncService(database)
    except GoogleAuthError:
        return None
    service.start()
    return service


def cancel_account_sync(account):
    for service in list(_sessions):
        for task, owner in service._edits.items():
            if owner == account and not task.cancelling():
                task.cancel()
        for owner, task in service._schedule.jobs.values():
            if owner == account and not task.cancelling():
                task.cancel()


async def shutdown_google_sync():
    await asyncio.gather(*(service.close() for service in list(_sessions)))
