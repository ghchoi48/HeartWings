"""한 클라이언트의 홈과 전체 캘린더가 함께 쓰는 월별 요약."""
import asyncio

from nicegui import background_tasks, run

from maeumnarae.core.dates import KST
from maeumnarae.core.database import DatabaseError
from maeumnarae.services.calendar.calendar_dates import shift_month, visible_days
from maeumnarae.services.calendar.google_display import read_google_display
from maeumnarae.services.calendar.google_calendar import load_google_events
from maeumnarae.services.calendar.school_calendar import load_school_events


def month_periods(anchor):
    periods = []
    for offset in (0, -1, 1, -2, 2, -3, 3):
        days = visible_days(shift_month(anchor, offset), 'month')
        period = days[0], days[-1]
        if period not in periods:
            periods.append(period)
    return periods


class CalendarWindow:
    def __init__(self, repository, google_sync=None):
        if google_sync and google_sync.repo.database is not repository.database:
            raise DatabaseError('구글 계정과 캘린더의 데이터베이스가 다릅니다.')
        self.google_sync = google_sync
        self.repository = repository
        self.database = repository.database
        self.periods = []
        self.snapshots = {}
        self.task = None
        self.pending = {}
        self.stopped = False

    def get(self, period):
        entry = self.snapshots.get(period)
        if entry and not self.database.is_locked and entry[0] == self.database.calendar_revision:
            return entry[1]
        return None

    def prepare(self, anchor):
        if self.stopped or self.database.is_locked:
            return
        periods = month_periods(anchor)
        if periods != self.periods:
            self.periods = periods
            self.snapshots = {p: s for p, s in self.snapshots.items() if p in self.periods}
        if ((self.task is None or self.task.done())
                and any(self.get(period) is None for period in self.periods)):
            self.task = background_tasks.create(self._prepare())

    def stop(self):
        self.stopped = True
        self.periods.clear()
        self.snapshots.clear()
        if self.task is not None:
            self.task.cancel()
        for task in self.pending.values():
            task.cancel()
        self.pending.clear()

    async def _shared(self, key, operation, *args, **kwargs):
        task = self.pending.get(key)
        if task is None or task.done():
            task = asyncio.create_task(run.io_bound(operation, *args, **kwargs))
            self.pending[key] = task

            def finished(result):
                if self.pending.get(key) is result:
                    del self.pending[key]
                if not result.cancelled():
                    result.exception()

            task.add_done_callback(finished)
        # Removing a card only cancels its own wait.
        return await asyncio.shield(task)

    def _remember(self, period, revision, snapshot):
        self.snapshots[period] = revision, snapshot
        # Keep the full calendar's rolling window plus a few independent home months.
        extra = [p for p in self.snapshots if p not in self.periods]
        for old in extra[:-3]:
            del self.snapshots[old]

    async def load(self, period, *, force=False, prefetch=False):
        """Return the revision together with the summaries it covers."""
        while not self.stopped and not self.database.is_locked:
            if prefetch and period not in self.periods:
                return None
            revision = self.database.calendar_revision
            cached = None if force else self.get(period)
            if cached is not None:
                return revision, cached
            snapshot = await self._shared(('read', period, revision, force), self.read, period, force=force)
            if snapshot is None or self.stopped or self.database.is_locked:
                return None
            if revision == self.database.calendar_revision:
                if not prefetch or period in self.periods:
                    self._remember(period, revision, snapshot)
                return revision, snapshot
        return None

    async def _linked(self, calendars, period, revision, force):
        sources = tuple((c.id, c.source, c.visible, c.name, c.color) for c in calendars)
        return await self._shared(('linked', period, revision, force, sources),
                                  self.linked_summaries, calendars, *period, force=force)

    async def refresh(self, period, loaded, *, force=False):
        if self.stopped or self.database.is_locked:
            return None
        if loaded[0] != self.database.calendar_revision:
            loaded = await self.load(period, force=force)
            if loaded is None:
                return None
        revision, snapshot = loaded
        calendars, local, holidays, _, google = snapshot
        result = await self._linked(calendars, period, revision, force)
        if result is None or self.stopped or self.database.is_locked:
            return None
        remote, message = result
        if revision != self.database.calendar_revision:
            # The feeds also commit cache writes. Re-read the committed summaries so
            # hides, deletions and edits during the download cannot be rolled back.
            fresh = await self.load(period)
            if fresh is None:
                return None
            revision, updated = fresh
            return revision, updated, message if updated[0] == calendars and updated[3] == remote else ''
        updated = calendars, local, holidays, remote, google
        if self.get(period) is snapshot:
            self._remember(period, revision, updated)
        return revision, updated, message

    def read(self, period, *, force=False):
        calendars, local, holidays = self.repository.local_period(*period, force=force)
        remote, _ = self.linked_summaries(calendars, *period, cache_only=True)
        google, items = read_google_display(self.google_sync, calendars, *period)
        return calendars, local + items, holidays, remote, google

    def linked_summaries(self, calendars, first, last, *, force=False, cache_only=False):
        summaries, messages = [], []
        for source, load in (('google_ics', load_google_events), ('neis', load_school_events)):
            if self.stopped or self.database.is_locked:
                break
            if not any(c.visible and c.source == source for c in calendars):
                continue
            events, message = load(self.database, calendars, first, last, force, cache_only=cache_only, summary_only=True)
            summaries.extend(events)
            if message:
                messages.append(message)
        return summaries, ' · '.join(messages)

    def event_detail(self, entry):
        if entry.source == 'custom':
            return self.repository.custom_event(entry.calendar_id, entry.id)
        loaders = {'google_ics': load_google_events, 'neis': load_school_events}
        calendars = [c for c in self.repository.list() if c.visible and c.id == entry.calendar_id]
        day = entry.starts_at.astimezone(KST).date()
        events, _ = loaders[entry.source](self.database, calendars, day, day, cache_only=True)
        return next((event for event in events if event.id == entry.id), None)

    async def _prepare(self):
        try:
            while self.periods and not self.database.is_locked:
                target = self.periods
                missing = [p for p in target if self.get(p) is None]
                if not missing:
                    return
                # Publish the current month before waiting for a linked calendar.
                first = missing[0]
                loaded = await self.load(first, prefetch=True)
                if self.periods != target or self.database.is_locked:
                    continue
                if loaded is None:
                    return
                revision, snapshot = loaded
                calendars = snapshot[0]
                start, end = min(missing)[0], max(missing)[1]
                if any(c.visible and c.source in ('google_ics', 'neis') for c in calendars):
                    await self._linked(calendars, (start, end), revision, False)
                for period in target:
                    if self.periods != target or self.database.is_locked:
                        break
                    if self.get(period) is None and await self.load(period, prefetch=True) is None:
                        if self.periods == target:
                            return
                        break
        except DatabaseError:
            # The foreground loader retries and reports failures for the visible period.
            return
