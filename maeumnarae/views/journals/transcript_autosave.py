"""축어록 편집 중의 지연 저장과 즉시 저장."""
import asyncio
from copy import deepcopy
from typing import TYPE_CHECKING

from nicegui import background_tasks, run

if TYPE_CHECKING:
    from .transcript_view import TranscriptView


def schedule_save(view: 'TranscriptView') -> None:
    if view.save_task is not None and not view.save_task.done():
        return
    ticket = view.ticket

    async def save_after_input():
        await asyncio.sleep(0.3)
        await view.flush_changes(ticket)

    view.save_task = background_tasks.create(save_after_input(), name='축어록 자동 저장')


async def flush_changes(view: 'TranscriptView', ticket: int) -> None:
    # 일지 연결·삭제와 같은 잠금 안에서 대기 중에 바뀐 초안까지 확인한다.
    async with view.save_lock:
        while ticket == view.ticket and view.draft is not None and view.has_unsaved_changes():
            draft = view.draft
            snapshot = deepcopy(draft)
            key = await run.io_bound(view.repo.save, view.owner, view.created_at, snapshot)
            if ticket != view.ticket or view.draft is not draft:
                return
            draft.id = key
            draft.revision = snapshot.revision + 1
            # 저장 중의 입력은 다음 반복에서 새 revision으로 저장한다.
            view.saved_state = (snapshot.title, snapshot.roles, snapshot.segments)
            if snapshot.id is None:
                await view.reload()
