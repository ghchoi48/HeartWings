"""창마다 하나의 쓰기 잠금을 사용한다. 두 원본의 임시본과 정식 수정 번호는 독립적이다."""

import asyncio
from time import monotonic
from uuid import uuid4

from nicegui import run, ui

from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.dates import KST
from maeumnarae.repositories.journals.report_draft_repo import ReportDraftRepository

IDLE_SECONDS = 1.5
MAX_SECONDS = 15


class ReportAutosave:
    def __init__(self, view):
        self.view = view
        self.lock = asyncio.Lock()
        self.repo = ReportDraftRepository(view.cases.database, view.case, student=view.student)
        self.drafts = {}
        self.first = self.last = self.saved_at = None
        self.title_source = None
        self.label = ui.label().classes('text-sm').props('role=status')
        self.timer = ui.timer(0.5, self.tick)

    def show(self, message):
        if self.view.live():
            stamp = self.saved_at.astimezone(KST).strftime('%m.%d %H:%M:%S') if self.saved_at else ''
            if stamp:
                message += f' · {stamp}' if message == '임시저장 완료' else f' · 마지막 임시저장 {stamp}'
            self.label.text = message

    def changed(self):
        if not self.view.live():
            return
        self.last = monotonic()
        if self.first is None:
            self.first = self.last
        if self.view.title.value != self.view.initial_title:
            self.title_source = self.title_source or self.view.editor.source
        else:
            self.title_source = None
        if not self.lock.locked():
            self.show('임시저장 대기')

    async def tick(self):
        view = self.view
        if not view.live():
            self.timer.cancel()
            return
        if self.first is None or self.lock.locked() or view.saving or view.confirming:
            return
        now = monotonic()
        if now - self.last >= IDLE_SECONDS or now - self.first >= MAX_SECONDS:
            await self.flush()

    async def flush(self):
        async with self.lock:
            if not self.view.live():
                return False
            # 대기 시작점을 먼저 비워 I/O 중 들어오는 입력에 독립된 저장 기한을 준다.
            self.first = None
            self.show('임시저장 중…')
            try:
                view = self.view
                title = view.title.value if view.title.value != view.initial_title else None
                # 사례명만 편집했다면 임시본 하나로 충분하다. 본문이 있다면 거기에 함께 기록한다.
                sources = [s for s in view.status if view.document_changed(s)]
                if not sources and title is not None:
                    sources.append(self.title_source or view.editor.source)
                for source in sources:
                    if not view.live():
                        return False
                    await self._write(source, title)
                # 대체할 임시본의 저장이 끝난 뒤에만 실행 취소한 사본을 정리한다.
                for source in self.drafts.keys() - set(sources):
                    if not view.live() or self.first is not None:
                        break
                    old = self.drafts[source]
                    await run.io_bound(self.repo.discard, view.kind, source, old.session_id, old.revision)
                    if view.live():
                        self.drafts.pop(source)
            except (DatabaseError, OSError, ValueError) as error:
                if self.view.live():
                    if isinstance(error, ConflictError):
                        self.view.conflict = True
                        self.show('임시저장 실패 · 다른 창의 변경을 확인하세요')
                    else:
                        self.show('임시저장 실패 · 입력과 저장 공간을 확인하세요')
                        if isinstance(error, (DatabaseError, OSError)) and self.first is None:
                            self.first = self.last = monotonic()
                return False
            if not self.view.live():
                return False
            self.show('임시저장 대기' if self.first is not None else
                      '임시저장 완료' if self.drafts else '변경 없음')
            return True

    async def _write(self, source, title):
        view = self.view
        old = self.drafts.get(source)
        status = view.progress_for(source)
        value = view.body.snapshot(source, status)
        if old and old.case_title == title and old.status == status and old.html == value.html and old.data == value.data:
            return
        saved = await run.io_bound(self.repo.save_draft, value, old.session_id if old else uuid4().hex,
                                   base_revision=view.editor.revision_for(source),
                                   revision=old.revision if old else 0, case_title=title)
        if view.live():
            self.drafts[source] = saved
            self.saved_at = saved.updated_at

    def committed(self, source, first_save, drop_other):
        self.drafts.pop(source, None)
        self.title_source = None
        if first_save:
            self.repo = ReportDraftRepository(self.view.cases.database, self.view.case)
            self.view.history.count = 0
            self.view.history.update_count()
        if drop_other:
            self.drafts.clear()
        for mode, draft in self.drafts.items():
            if first_save or draft.case_title is not None:
                self.drafts[mode] = draft.model_copy(update=dict(case_id=self.view.case.id, student_id=None,
                                                                 revision=draft.revision + 1, case_title=None))
        if self.view.unsaved():
            self.changed()
        else:
            self.first = None
        self.show('임시저장 대기' if self.first is not None else '정식 저장 완료')

    async def discard(self):
        async with self.lock:
            if self.view.live() and self.drafts:
                await run.io_bound(self.repo.discard_all, tuple(self.drafts.values()))
                self.drafts.clear()
            self.first = None
