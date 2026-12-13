"""실제 말풍선 높이와 검토 화면의 스크롤 위치에 맞춰 발화를 표시한다."""
from bisect import bisect_left, bisect_right
from itertools import accumulate, islice

from nicegui import ui


INITIAL_ROWS = 12
OVERSCAN = 3
ESTIMATED_HEIGHT = 112

# 인라인 카드와 대화상자가 서로 다른 스크롤 영역을 사용한다.
WATCH_VIEWPORT = '''vnode => {
    const list = vnode.el;
    let parent = list.parentElement;
    while (parent && !/auto|scroll/.test(getComputedStyle(parent).overflowY)) {
        parent = parent.parentElement;
    }
    const scroller = parent || window;
    let frame, previous, atEnd = false;
    const measure = () => {
        frame = null;
        if (!list.isConnected || !list.getClientRects().length) return;
        const rows = [...list.children].filter(e => e.classList.contains('transcript-message-block'));
        if (!rows.length) return;
        const box = parent?.getBoundingClientRect();
        const top = Math.max(0, box?.top ?? 0);
        const bottom = Math.min(innerHeight, box?.bottom ?? innerHeight);
        if (bottom <= top) return;
        const scroll = parent || document.scrollingElement;
        if (atEnd && list.dataset.end === list.dataset.count) {
            scroll.scrollTop = scroll.scrollHeight;
            atEnd = false;
        }
        const offset = list.getBoundingClientRect().top;
        const heights = {};
        const visible = [];
        for (const row of rows) {
            const rect = row.getBoundingClientRect();
            heights[row.id] = rect.height;
            if (rect.bottom > top && rect.top < bottom) visible.push(row.id);
        }
        const key = JSON.stringify([heights, visible, bottom - top, visible.length ? 0 : Math.floor(offset / 50)]);
        if (key === previous) return;
        previous = key;
        emit({top: top - offset, bottom: bottom - offset, heights, count: +list.dataset.count});
    };
    const schedule = () => { frame ??= requestAnimationFrame(measure); };
    const onScroll = () => {
        const scroll = parent || document.scrollingElement;
        atEnd = scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop < 1
            && list.dataset.end !== list.dataset.count;
        schedule();
    };
    const resize = new ResizeObserver(schedule);
    const observe = () => {
        resize.disconnect();
        resize.observe(list);
        if (parent) resize.observe(parent);
        for (const row of list.children) resize.observe(row);
        schedule();
    };
    const changes = new MutationObserver(observe);
    changes.observe(list, {childList: true});
    scroller.addEventListener('scroll', onScroll, {passive: true});
    window.addEventListener('resize', schedule);
    observe();
    list.stopTranscriptWatch = () => {
        cancelAnimationFrame(frame);
        resize.disconnect();
        changes.disconnect();
        scroller.removeEventListener('scroll', onScroll);
        window.removeEventListener('resize', schedule);
    };
}'''


class TranscriptWindow:
    def __init__(self, segments, build, remove):
        self.segments = segments
        self.build = build
        self.remove = remove
        self.blocks = {}
        self.heights = {}
        self.capacity = INITIAL_ROWS
        self.container = ui.element('div').classes('transcript-messages w-full min-w-0 max-w-full')
        self.container.on('vnodeMounted', self.viewport, js_handler=WATCH_VIEWPORT)
        self.container.on('vnodeBeforeUnmount', js_handler='vnode => vnode.el.stopTranscriptWatch?.()')
        self.update_offsets()

    def update_offsets(self):
        heights = (self.heights.get(id(row), ESTIMATED_HEIGHT) for row in self.segments)
        self.offsets = list(accumulate(heights, initial=0))

    def viewport(self, event):
        data = event.args
        if data['count'] != len(self.segments):
            return
        changed = False
        for key, block in self.blocks.items():
            height = data['heights'].get(block.html_id)
            if height and self.heights.get(key) != height:
                self.heights[key] = height
                changed = True
        if changed:
            self.update_offsets()
        first = bisect_right(self.offsets, data['top']) - 1
        end = bisect_left(self.offsets, data['bottom'])
        self.capacity = end - first + 2 * OVERSCAN
        self.show(first - OVERSCAN, end + OVERSCAN)

    def inserted(self, index, row):
        self.update_offsets()
        first = max(self.first, index + 1 - self.capacity)
        self.show(first, min(self.end + 1, first + self.capacity), editing=row)

    def deleted(self, row):
        self.heights.pop(id(row), None)
        self.update_offsets()
        # 마지막 구간에서는 다음 발화 대신 앞의 발화를 가져온다.
        first = self.first - 1 if self.end > len(self.segments) else self.first
        self.show(first, self.end)

    def show(self, first=0, end=INITIAL_ROWS, editing=None):
        self.first = max(0, min(first, len(self.segments)))
        self.end = max(self.first, min(len(self.segments), end))
        rows = self.segments[self.first:self.end]
        keep = {id(row) for row in rows}
        for key in self.blocks.keys() - keep:
            block = self.blocks.pop(key)
            self.remove(block)
            block.delete()

        with self.container:
            for index, row in enumerate(rows):
                if id(row) in self.blocks:
                    continue
                block = self.build(row, row is editing)
                # 화면 배치에만 말풍선 이외의 요소를 건너뛴다.
                if index < len(self.blocks):
                    positions = (i for i, child in enumerate(self.container)
                                 if 'transcript-message-block' in child.classes)
                    block.move(self.container, next(islice(positions, index, None)))
                self.blocks[id(row)] = block

        self.container.props['data-count'] = len(self.segments)
        self.container.props['data-end'] = self.end
        self.container.props['data-first'] = self.first
        self.container.style(f'padding-top: {self.offsets[self.first]}px; '
                             f'padding-bottom: {self.offsets[-1] - self.offsets[self.end]}px')
