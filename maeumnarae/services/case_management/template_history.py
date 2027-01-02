"""서식 편집 중에만 보관하는 기록. 작성 미리보기와 저장된 서식 버전은 포함하지 않는다."""

import json
from contextlib import contextmanager
from time import monotonic


def item_key(item):
    return ('fields' in item, item['id']) if item else None


class TemplateHistory:
    MAX_STEPS = 50
    MAX_BYTES = 8 * 1024 * 1024

    def __init__(self, draft):
        self.draft = draft
        self.past = []
        self.future = []
        self.group = None
        self.last_input = 0

    def snapshot(self, selected):
        # 빈 이름 등 저장 전의 미완성 설정도 그대로 되돌릴 수 있어야 한다.
        data = json.dumps(self.draft.data, ensure_ascii=False, separators=(',', ':')).encode()
        return data, item_key(selected)

    def trim(self, stack):
        while stack and (len(stack) > self.MAX_STEPS or
                         sum(len(data) for data, _ in self.past + self.future) > self.MAX_BYTES):
            stack.pop(0)

    @contextmanager
    def edit(self, selected, group=None):
        now = monotonic()
        merge = group is not None and self.group == group and now - self.last_input < 1.2
        if not merge:
            before = self.snapshot(selected)
        yield
        # 이동이나 삭제가 거부되면 기존 다시 실행 기록도 그대로 남긴다.
        self.future.clear()
        if not merge:
            self.past.append(before)
            self.trim(self.past)
        self.group, self.last_input = group, now

    def restore(self, selected, *, redo=False):
        source, target = (self.future, self.past) if redo else (self.past, self.future)
        if not source:
            return selected
        data, focus = source.pop()
        target.append(self.snapshot(selected))
        self.trim(target)
        self.group = None
        state = json.loads(data)
        # 같은 ID의 객체를 재사용해 영향 없는 미리보기 입력란을 유지한다.
        current = {item_key(item): item for item in self.draft.items()}

        def reuse(item):
            existing = current.get(item_key(item))
            if existing is None:
                return item
            existing.clear()
            existing.update(item)
            return existing

        sections = state.pop('sections')
        for section in sections:
            section['fields'] = [reuse(field) for field in section['fields']]
        self.draft.sections[:] = [reuse(section) for section in sections]
        self.draft.data.clear()
        self.draft.data.update(state, sections=self.draft.sections)
        return next((item for item in self.draft.items() if item_key(item) == focus), None)
