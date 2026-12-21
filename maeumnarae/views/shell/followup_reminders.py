"""잠금 해제된 창에서만, 학생 정보가 없는 당일 안내를 한 번씩 표시한다."""

from nicegui import run, ui

from maeumnarae.core.database import DatabaseError
from maeumnarae.core.dates import today_kst


class FollowupReminders:
    def __init__(self, home, active):
        self.home = home
        self.active = active
        self.checked = None
        self.shown = set()
        self.generation = home.database.session_generation

    def live(self):
        db = self.home.database
        return self.active() and not db.is_locked and self.generation == db.session_generation

    async def check(self):
        if not self.live():
            return
        day = today_kst()
        key = day, self.home.database.topic_versions(('journal',))
        if self.checked == key:
            return
        try:
            due = await run.io_bound(self.home.followup_reminders, day)
        except DatabaseError:
            return
        if not self.live() or today_kst() != day:
            return
        if not self.checked or self.checked[0] != day:
            self.shown.clear()
        self.checked = key
        if due - self.shown:
            self.shown.update(due)
            ui.notify('오늘 확인할 일정이 있습니다. 캘린더를 확인하세요.', icon='event', timeout=8000)
