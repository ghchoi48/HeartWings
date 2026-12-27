"""본문은 NiceGUI 텍스트로만 표시하고, 크기와 스크롤은 현재 창 안에서 조절한다."""

from nicegui import ui

from maeumnarae.services.case_management.formulation_diagram import Diagram, NOTE

CSS = '''
.formulation-map.nicegui-card {
    --paper:#fff; --ink:#203640; --wire:#8da8ac; --accent:#11685e; --tentative:#88500e;
    --canvas:#f3f7f8; width:1020px; max-width:96vw; height:90dvh; max-height:96dvh;
    gap:0; padding:0; flex-wrap:nowrap; background:var(--paper); color:var(--ink);
}
body.body--dark .formulation-map {
    --paper:#1e293b; --ink:#e2e8f0; --wire:#7796a6; --accent:#68e0c8; --tentative:#ffcb86; --canvas:#101b2c;
}
.formulation-map .map-window { display:flex; flex:1; min-height:0; width:100%; overflow:auto; background:var(--canvas); }
.formulation-map :focus-visible { outline:2px solid var(--accent); outline-offset:-3px; }
.formulation-map .map-size { flex:none; overflow:hidden; margin:auto; }
.formulation-map .map-tree { position:relative; transform-origin:top left; width:860px; padding:22px; }
.formulation-map .map-row::before { content:""; position:absolute; left:50%; top:-9px; bottom:-9px;
    border-left:2px solid var(--wire); }
.formulation-map .map-row:first-child::before { top:50%; }
.formulation-map .map-row:last-child::before { bottom:50%; }
.formulation-map .map-row { position:relative; display:grid; grid-auto-columns:minmax(0,1fr);
    grid-auto-flow:column; column-gap:40px; }
.formulation-map .map-row + .map-row { margin-top:18px; }
.formulation-map .map-row:has(> :nth-child(2)) {
    background:linear-gradient(var(--wire),var(--wire)) center / 42px 2px no-repeat; }
.formulation-map .map-row:has(> :nth-child(2))::after { content:""; position:absolute; left:calc(50% - 4px);
    top:calc(50% - 4px); width:10px; height:10px; background:var(--wire); border-radius:50%; }
.formulation-map .map-node { position:relative; border:1.5px solid var(--wire); border-radius:10px;
    background:var(--paper); padding:13px 18px; font-size:16px; line-height:1.6; }
.formulation-map .map-heading { font-weight:700; margin-bottom:4px; }
.formulation-map .map-text { white-space:pre-wrap; overflow-wrap:anywhere; word-break:keep-all; }
.formulation-map .confirmed { border:2px solid var(--accent); }
.formulation-map .confirmed .map-heading { color:var(--accent); }
.formulation-map .hypothesis { border:2px dashed var(--tentative); }
.formulation-map .hypothesis .map-heading { color:var(--tentative); }
'''

# 실제 글꼴로 배치된 높이를 측정한다. 변환 전 크기가 스크롤 영역에 남지 않게 감싼다.
MOUNT = '''({el}) => {
    const view = el.querySelector('.map-window');
    const size = el.querySelector('.map-size');
    const tree = el.querySelector('.map-tree');
    const pan = el.classList.contains('relationship-map');
    let zoom = null, previous;
    let overview = false;
    const draw = () => {
        if (!view.clientWidth || !view.clientHeight || !tree.offsetHeight) return;
        const fit = Math.min(view.clientWidth / tree.offsetWidth, view.clientHeight / tree.offsetHeight, 1);
        const scale = zoom ?? (overview ? fit : previous?.scale ?? Math.max(.75, fit));
        if (pan) {
            size.style.boxSizing = 'content-box';
            size.style.padding = view.clientHeight + 'px ' + view.clientWidth + 'px';
            const spacing=Number(view.dataset.grid)*scale;
            size.style.backgroundSize=spacing<4 ? '0 0' : spacing+'px '+spacing+'px';
        }
        tree.style.transform = 'scale(' + scale + ')';
        size.style.width = Math.ceil(tree.offsetWidth * scale) + 'px';
        size.style.height = Math.ceil(tree.offsetHeight * scale) + 'px';
        if (pan) {
            const x=(view.clientWidth+tree.offsetWidth*scale)/2;
            const y=(view.clientHeight+tree.offsetHeight*scale)/2;
            if (!previous || overview) view.scrollTo(x,y);
            else view.scrollTo(x+(view.scrollLeft-previous.x)*scale/previous.scale,
                               y+(view.scrollTop-previous.y)*scale/previous.scale);
            previous={x,y,scale};
            overview=false;
        }
        el.querySelector('.map-percent').textContent = scale < .01 ? '<1%' : Math.round(scale*100) + '%';
        return scale;
    };
    el.querySelector('.map-fit').onclick = () => { overview = true; zoom = null; previous = null; draw(); if (!pan) view.scrollTo(0, 0); };
    el.querySelector('.map-plus').onclick = () => { zoom = Math.min(3, draw() + .2); draw(); };
    el.querySelector('.map-minus').onclick = () => {
        const scale = draw();
        zoom = Math.min(scale, Math.max(.05, scale - .2));
        draw();
    };
    el.mapObserver = new ResizeObserver(draw);
    el.mapObserver.observe(view);
    el.mapObserver.observe(tree);
}'''


def zoom_controls():
    ui.button(icon='remove', color=None).props('flat round dense aria-label="축소"').classes('map-minus')
    ui.label().classes('map-percent w-12 text-center tabular-nums').props('aria-live=polite')
    ui.button(icon='add', color=None).props('flat round dense aria-label="확대"').classes('map-plus')
    ui.button('전체보기', icon='fit_screen', color=None).props('flat dense').classes('map-fit')


def mount_viewport(card):
    ui.add_css(CSS)
    card.on('vnodeMounted', js_handler=MOUNT)
    card.on('vnodeBeforeUnmount', js_handler='({el}) => el.mapObserver?.disconnect()')


def show_diagram(diagram: Diagram, active):
    with ui.dialog() as dialog, ui.card().classes('formulation-map') as card:
        mount_viewport(card)
        ui.timer(.3, lambda: dialog.close() if not active() else None)
        with ui.row().classes('w-full items-center px-4 py-3 gap-2'):
            ui.label(diagram.title + ' 도식').classes('text-lg font-bold grow')
            zoom_controls()
            ui.button(icon='close', color=None, on_click=dialog.close).props('flat round dense aria-label="도식 닫기"')
        with ui.element('div').classes('map-window').props('tabindex=0 role=region aria-label="사례개념화 도식"'), \
                ui.element('div').classes('map-size'), ui.element('div').classes('map-tree'):
            for row in diagram.rows:
                with ui.element('div').classes('map-row'):
                    for node in row:
                        with ui.element('section').classes('map-node ' + node.role):
                            ui.label(node.title).classes('map-heading')
                            ui.label(node.text).classes('map-text')
        ui.label(NOTE).classes('px-5 py-3 text-sm')
    dialog.on('hide', dialog.delete)
    dialog.open()
