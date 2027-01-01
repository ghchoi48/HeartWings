(() => {
    if (window.__maeumnaraeNativeDrag) return;
    window.__maeumnaraeNativeDrag = true;

    const startMove = window.pywebview.api.start_window_move;
    let origin = null;
    let dragged = false;

    document.addEventListener('mousedown', event => {
        origin = null;
        dragged = false;
        if (!event.target.closest('.pywebview-drag-region')) return;
        // Windows는 운영체제의 창 맞춤을 사용하고, 그 외에는 pywebview가 창을 옮긴다.
        if (startMove || event.button !== 0) event.stopPropagation();
        if (event.button !== 0) return;
        if (!event.target.closest('button')) event.preventDefault();
        origin = {x: event.screenX, y: event.screenY};
    }, true);

    document.addEventListener('mousemove', event => {
        if (!origin) return;
        if (!(event.buttons & 1)) { origin = null; return; }
        if (Math.abs(event.screenX - origin.x) < 4 && Math.abs(event.screenY - origin.y) < 4) {
            event.stopPropagation();
            return;
        }
        origin = null;
        dragged = true;
        startMove?.();
    }, true);
    document.addEventListener('mouseup', () => { origin = null; }, true);
    window.addEventListener('blur', () => { origin = null; });

    // 창과 함께 움직인 버튼 위에서 놓아도 클릭되지 않게 한다. 키보드 입력은 허용한다.
    function suppressDragClick(event) {
        if (!dragged || !event.detail || !event.target.closest('.pywebview-drag-region')) return;
        event.preventDefault();
        event.stopImmediatePropagation();
    }
    document.addEventListener('click', suppressDragClick, true);
    document.addEventListener('dblclick', suppressDragClick, true);
})();
