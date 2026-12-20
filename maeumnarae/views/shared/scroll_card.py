"""카드 본문과 분리된 상하 스크롤 그림자."""

from nicegui import ui


def shadow_scroll() -> ui.element:
    """부모 프레임에 그림자를 그린다. 첫 자식은 본문 전체 높이를 갖는다."""
    scroll = ui.element('div').classes('card-scroll w-full min-w-0 overflow-y-auto')
    scroll.on('vnodeMounted', js_handler='''({el}) => {
        const frame = el.parentElement;
        const update = () => {
            const max = Math.max(0, el.scrollHeight - el.clientHeight);
            const top = Math.max(0, Math.min(max, el.scrollTop));
            frame.style.setProperty('--shadow-top', Math.min(1, top / 10));
            frame.style.setProperty('--shadow-bottom', Math.min(1, (max - top) / 10));
        };
        const observer = new ResizeObserver(update);
        observer.observe(el);
        observer.observe(el.firstElementChild);
        el.addEventListener('scroll', update, {passive: true});
        el.stopCardShadows = () => {
            observer.disconnect();
            el.removeEventListener('scroll', update);
        };
        update();
    }''')
    scroll.on('vnodeBeforeUnmount', js_handler='({el}) => el.stopCardShadows?.()')
    return scroll


def scroll_card(content_classes: str = 'p-5', *, card_classes: str = '') -> ui.column:
    """스크롤 위치와 그림자를 유지하면서 내용을 교체할 수 있는 컬럼을 반환한다."""
    with ui.card().classes(f'scroll-frame w-full min-w-0 rounded-2xl p-0 {card_classes}'), shadow_scroll():
        return ui.column().classes(f'card-body w-full flex-nowrap {content_classes}')
