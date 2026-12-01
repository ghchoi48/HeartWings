"""열려 있는 DB의 전체 캘린더에서 재사용할 월별 일정."""
from nicegui import background_tasks, run

from maeumnarae.core.database import DatabaseError
from maeumnarae.services.calendar.calendar_dates import shift_month, visible_days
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
    def __init__(self, repository):
        self.repository = repository
        self.database = repository.database
        self.periods = []
        self.snapshots = {}
        self.task = None

    def get(self, period):
        entry = self.snapshots.get(period)
        if entry and not self.database.is_locked and entry[0] == self.database.shared_write_revision:
            return entry[1]
        return None

    def prepare(self, anchor):
        self.periods = month_periods(anchor)
        self.snapshots = {p: s for p, s in self.snapshots.items() if p in self.periods}
        if (not self.database.is_locked and (self.task is None or self.task.done())
                and any(self.get(period) is None for period in self.periods)):
            self.task = background_tasks.create(self._prepare())

    def stop(self):
        self.periods.clear()
        self.snapshots.clear()
        if self.task is not None:
            self.task.cancel()

    def read(self, period, *, force=False):
        calendars, local, holidays = self.repository.local_period(*period, force=force)
        google, _ = load_google_events(self.database, calendars, *period, cache_only=True)
        school, _ = load_school_events(self.database, calendars, *period, cache_only=True)
        return calendars, local, holidays, google + school

    async def _prepare(self):
        try:
            while self.periods and not self.database.is_locked:
                target = self.periods
                missing = [p for p in target if self.get(p) is None]
                if not missing:
                    return
                # Publish the current month before waiting for a linked calendar.
                revision = self.database.shared_write_revision
                first = missing[0]
                snapshot = await run.io_bound(self.read, first)
                if snapshot is None:
                    return
                if first in self.periods:
                    self.snapshots[first] = revision, snapshot
                if self.periods != target or self.database.is_locked:
                    continue
                calendars = snapshot[0]
                start, end = min(missing)[0], max(missing)[1]
                if any(c.visible and c.source == 'google_ics' for c in calendars):
                    await run.io_bound(load_google_events, self.database, calendars, start, end)
                if self.periods != target or self.database.is_locked:
                    continue
                if any(c.visible and c.source == 'neis' for c in calendars):
                    await run.io_bound(load_school_events, self.database, calendars, start, end)
                for period in target:
                    if self.periods != target or self.database.is_locked:
                        break
                    if self.get(period) is None:
                        revision = self.database.shared_write_revision
                        snapshot = await run.io_bound(self.read, period)
                        if snapshot is None:
                            return
                        if period in self.periods:
                            self.snapshots[period] = revision, snapshot
        except DatabaseError:
            # The foreground loader retries and reports failures for the visible period.
            return
