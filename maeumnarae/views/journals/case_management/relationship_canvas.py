"""고정 SVG 기호에 이스케이프한 텍스트만 넣는다. 이동 한 번은 이력 한 건이다."""

from html import escape

from nicegui import ui

from maeumnarae.core.relationship_maps import CENTER, CENTERS, Genogram, Member
from maeumnarae.services.case_management.relationship_maps import GRID, PORTS, brief, scene

CSS = '''
.formulation-map.relationship-map.nicegui-card {
    width:1180px; height:94dvh; --conflict:#a03829; --plain:#536980; --support:var(--accent);
    --rule:color-mix(in srgb,var(--ink) 16%,transparent);
}
body.body--dark .formulation-map.relationship-map { --conflict:#ff9985; --plain:#a8bdd3; }
.relationship-map .map-bar { width:100%; padding:10px 16px; align-items:center; gap:8px;
    flex:none; border-bottom:1px solid var(--rule); }
.relationship-map .map-bar [aria-pressed=true] {background:var(--canvas);box-shadow:inset 0 -3px var(--accent)}
.relationship-map .map-window { cursor:grab; touch-action:none; user-select:none; min-height:180px; }
.relationship-map .map-size { background-position:center;
    background-image:radial-gradient(var(--rule) .9px,transparent 1px); }
.relationship-map .map-window:active {cursor:grabbing}
.relationship-map .map-tree {width:max-content; padding:0}
.relationship-map .map-tree svg {display:block; overflow:visible}
.relationship-map svg text {fill:var(--ink); font-size:14px; text-anchor:middle}
.relationship-map svg .caption {font-weight:700; font-size:16px}
.q-dialog:has(.relationship-map[data-masked]) .q-dialog__backdrop {background:#101b2c;opacity:1}
.relationship-map .map-window[data-masked] svg {pointer-events:none}
.relationship-map svg .pin {cursor:move}
.relationship-map svg [role=button] {cursor:pointer}
.relationship-map svg [role=button]:is(:focus-visible,:hover) .map-outline {stroke:var(--accent);stroke-width:3}
.relationship-map svg .map-outline {fill:var(--paper);stroke:var(--wire);stroke-width:1.5}
.relationship-map svg .main .map-outline {stroke:var(--accent);stroke-width:2.5}
.relationship-map svg .main .caption {fill:var(--accent)}
.relationship-map svg .port {opacity:0;cursor:crosshair;fill:var(--accent);stroke:var(--paper);stroke-width:1.5}
.relationship-map svg .map-vertex:is(:hover,.drop-target) .port {opacity:1}
.relationship-map svg .port:hover, .relationship-map svg .port.active {stroke:var(--accent);fill:var(--paper);stroke-width:3}
.relationship-map svg .port-hit {fill:transparent;cursor:crosshair}
.relationship-map svg .port-hit:hover + .port {stroke:var(--accent);fill:var(--paper)}
.relationship-map svg .drop-target .map-outline {stroke:var(--accent);stroke-width:3;fill:var(--canvas)}
.relationship-map svg .pending-link {pointer-events:none;stroke:var(--accent);stroke-width:2.5;stroke-dasharray:7 4}
.relationship-map .map-window[data-masked] .port {display:none}
.relationship-map svg .relation text {fill:currentColor; font-size:13px; font-weight:700}
.relationship-map .map-legend {font-size:13px;line-height:1.7;white-space:pre-wrap;border-top:1px solid var(--rule)}
.relationship-map .map-list {flex:1;min-height:170px;overflow:auto;overflow-wrap:anywhere}
@media(max-width:640px) {
    .relationship-map .map-bar {padding:6px 10px; gap:4px}
    .relationship-map .map-legend {font-size:12px}
}
'''

# 드래그 중에는 SVG만 변경한다. 놓을 때 한 번만 서버에 이동을 전송한다.
DRAG_PREVIEW = '''(svg, node) => {
    const key=node.dataset.key;
    const point=el=>{
        const m=el.transform.baseVal.getItem(0).matrix;
        return [m.e,m.f];
    };
    const nodes=new Map([...svg.querySelectorAll('.map-vertex')].map(n=>[n.dataset.key,point(n)]));
    const origin=nodes.get(key);
    const originals=[];
    const edges=[...svg.querySelectorAll('.relation')].map(el=>{
        const {start,end,from,to}=el.dataset;
        const label=el.querySelector('g');
        if (start!==key && end!==key) return {fixed:point(label)};
        const paths=el.querySelectorAll('path'), tips=el.querySelectorAll('polygon');
        originals.push([label,'transform',label.getAttribute('transform')]);
        for (const path of paths) originals.push([path,'d',path.getAttribute('d')]);
        for (const tip of tips) originals.push([tip,'points',tip.getAttribute('points')]);
        return {start,end,from,to,label,paths,tips};
    });
    // relationship_maps.wire와 같은 순서로 꺾임 후보와 설명 위치를 고른다.
    const length=([x,y],[u,v])=>Math.abs(x-u)+Math.abs(y-v);
    function route({start,end,from,to}, points) {
        const [x,y]=nodes.get(start), [u,v]=nodes.get(end);
        const dx=u-x, dy=v-y;
        if (!from || !to) {
            if (!dy && points.some(([a,b])=>a>Math.min(x,u) && a<Math.max(x,u) && Math.abs(b-y)<52))
                return [[x,y-52],[x,y-80],[u,v-80],[u,v-52]];
            if (!dx && points.some(([a,b])=>b>Math.min(y,v) && b<Math.max(y,v) && Math.abs(a-x)<82))
                return [[x+82,y],[x+156,y],[u+156,v],[u+82,v]];
            const t=Math.min(.45,1/Math.max(Math.abs(dx)/82,Math.abs(dy)/52,1));
            return [[x+dx*t,y+dy*t],[u-dx*t,v-dy*t]];
        }
        const port=(x,y,side)=>{
            const [a,b]=side.split(',').map(Number);
            return [[x+a,y+b],[x+a+24*Math.sign(a),y+b+24*Math.sign(b)]];
        };
        const [first,a]=port(x,y,from), [last,b]=port(u,v,to);
        const [ax,ay]=a, [bx,by]=b;
        const options=[[[ax,by]],[[bx,ay]]];
        for (const m of [(ax+bx)/2,Math.min(x,u)-108,Math.max(x,u)+108]) options.push([[m,ay],[m,by]]);
        for (const m of [(ay+by)/2,Math.min(y,v)-78,Math.max(y,v)+78]) options.push([[ax,m],[bx,m]]);
        let best, hits=Infinity, distance=Infinity;
        for (const bends of options) {
            const path=[a,...bends,b];
            let count=0, total=0;
            for (let i=1;i<path.length;i++) {
                const [l,t]=path[i-1], [r,h]=path[i];
                total+=length(path[i-1],path[i]);
                for (const [px,py] of points)
                    if (Math.min(l,r)-78<px && px<Math.max(l,r)+78 &&
                        Math.min(t,h)-48<py && py<Math.max(t,h)+48) count++;
            }
            if (count<hits || (count===hits && total<distance)) {
                best=path; hits=count; distance=total;
            }
        }
        return [first,...best.filter((p,i)=>!i || length(p,best[i-1])),last];
    }
    function caption(path,points,labels) {
        let a=path[0], b=path[1];
        for (let i=2;i<path.length;i++) {
            if (length(path[i-1],path[i])>length(a,b)) [a,b]=[path[i-1],path[i]];
        }
        const x=(a[0]+b[0])/2;
        const y=(a[1]+b[1])/2-(Math.abs(a[0]-b[0])>Math.abs(a[1]-b[1]) ? 19 : 0);
        for (const offset of [0,28,-28,56,-56]) {
            const v=y+offset;
            if (points.every(([px,py])=>Math.abs(px-x)>142 || Math.abs(py-v)>62) &&
                labels.every(([px,py])=>Math.abs(px-x)>132 || Math.abs(py-v)>25)) return [x,v];
        }
        return [x,y];
    }
    let lastX=0,lastY=0;
    return (dx,dy)=>{
        if (dx===lastX && dy===lastY) return;
        lastX=dx; lastY=dy;
        if (!dx && !dy) {
            node.style.translate='';
            for (const [el,attr,value] of originals) el.setAttribute(attr,value);
            return;
        }
        node.style.translate=dx+'px '+dy+'px';
        nodes.set(key,[origin[0]+dx,origin[1]+dy]);
        const points=[...nodes.values()], labels=[];
        for (const edge of edges) {
            if (edge.fixed) { labels.push(edge.fixed); continue; }
            const path=route(edge,points);
            const line='M'+path.join(' L');
            for (const el of edge.paths) el.setAttribute('d',line);
            for (const tip of edge.tips) {
                const reverse=tip.dataset.tip==='start';
                const [x,y]=path.at(reverse?0:-1), [u,v]=path.at(reverse?1:-2);
                const scale=12/Math.max(1,Math.hypot(x-u,y-v));
                const a=(x-u)*scale, b=(y-v)*scale;
                tip.setAttribute('points',[[x,y],[x-a+b/2,y-b-a/2],[x-a-b/2,y-b+a/2]].join(' '));
            }
            const pos=caption(path,points,labels);
            edge.label.setAttribute('transform','translate('+pos+')');
            labels.push(pos);
        }
    };
}'''

DOWN = '''e => {
    if (e.button !== 0 || !e.isPrimary || e.currentTarget.drag) return;
    const view=e.currentTarget, node=e.target.closest('[data-key]'), tree=view.querySelector('.map-tree');
    if (tree.querySelector('svg')?.restoreMove) return;
    const d=view.drag={node, key:node?.dataset.key, x:e.clientX, y:e.clientY, left:view.scrollLeft,
        top:view.scrollTop, scale:tree.getBoundingClientRect().width/tree.offsetWidth, id:e.pointerId};
    const port=e.target.closest('[data-side]');
    view.ignoreDouble=!!node;
    if (port) {
        const svg=port.ownerSVGElement;
        d.side=port.dataset.side;
        d.line=document.createElementNS(svg.namespaceURI,'line');
        d.line.setAttribute('class','pending-link');
        const rect=port.getBoundingClientRect();
        const point=(x,y)=>new DOMPoint(x,y).matrixTransform(svg.getScreenCTM().inverse());
        const start=point(rect.left+rect.width/2,rect.top+rect.height/2);
        d.line.setAttribute('x1',start.x);
        d.line.setAttribute('y1',start.y);
        d.track=(x,y)=>{
            const hit=document.elementFromPoint(x,y);
            const target=hit?.closest('.map-vertex');
            d.target?.classList.remove('drop-target');
            d.snap?.classList.remove('active');
            d.target=target && target!==node && svg.contains(target) ? target : null;
            if (d.target) {
                d.target.classList.add('drop-target');
                let best=Infinity;
                for (const candidate of d.target.querySelectorAll('.port')) {
                    const r=candidate.getBoundingClientRect();
                    const distance=Math.hypot(x-r.left-r.width/2,y-r.top-r.height/2);
                    if (distance<best) {
                        best=distance;
                        d.snap=candidate;
                    }
                }
                d.snap.classList.add('active');
                const r=d.snap.getBoundingClientRect();
                x=r.left+r.width/2;
                y=r.top+r.height/2;
            }
            const end=point(x,y);
            d.line.setAttribute('x2',end.x);
            d.line.setAttribute('y2',end.y);
        };
        d.track(e.clientX,e.clientY);
        svg.append(d.line);
    } else if (node?.classList.contains('pin')) {
        const grid=Number(view.dataset.grid), svg=node.ownerSVGElement;
        const center=node.transform.baseVal.getItem(0).matrix;
        const x=center.e-svg.width.baseVal.value/2, y=center.f-svg.height.baseVal.value/2;
        const snap=(origin,delta)=>Math.round((origin+delta/d.scale)/grid)*grid-origin;
        d.offset=(dx,dy)=>({dx:snap(x,dx),dy:snap(y,dy)});
        d.preview=(''' + DRAG_PREVIEW + ''')(svg,node);
    }
    view.setPointerCapture(e.pointerId);
    e.preventDefault();
}'''
MOVE = '''e => {
    const view=e.currentTarget, d=view.drag;
    if (!d || e.pointerId !== d.id) return;
    const x=e.clientX-d.x, y=e.clientY-d.y;
    if (Math.hypot(x,y)>=4) view.ignoreDouble=true;
    if (d.line) d.track(e.clientX,e.clientY);
    else if (!d.node) view.scrollTo(d.left-x,d.top-y);
    else if (d.offset) {
        const {dx,dy}=d.offset(x,y);
        if (Math.hypot(x,y)<4) d.preview(0,0);
        else d.preview(dx,dy);
    }
}'''
UP = '''e => {
    const view=e.currentTarget, d=view.drag;
    if (!d || e.pointerId !== d.id) return;
    view.drag=null;
    if (!d.node) return;
    if (d.line) {
        if (e.type==='pointerup') d.track(e.clientX,e.clientY);
        d.line.remove();
        d.target?.classList.remove('drop-target');
        d.snap?.classList.remove('active');
        if (e.type==='pointerup' && d.target)
            emit({start:d.key,end:d.target.dataset.key,start_side:d.side,end_side:d.snap.dataset.side});
        return;
    }
    if (e.type!=='pointerup') { d.preview?.(0,0); return; }
    const x=e.clientX-d.x, y=e.clientY-d.y;
    if (Math.hypot(x,y)<4) { d.preview?.(0,0); emit({key:d.key}); }
    else if (d.offset) {
        const {dx,dy}=d.offset(x,y);
        d.preview(dx,dy);
        if (!dx && !dy) return;
        const svg=d.node.ownerSVGElement;
        // 서버가 이동을 거절하거나 연결이 끊기면 기존 그림을 복구한다.
        svg.restoreMove=()=>{ d.preview(0,0); delete svg.restoreMove; };
        setTimeout(()=>{ if (svg.isConnected) svg.restoreMove?.(); },2000);
        emit({key:d.key,dx,dy});
    }
}'''
DOUBLE = '''e => {
    const view=e.currentTarget;
    if (view.ignoreDouble || view.hasAttribute('data-masked') || e.button!==0 ||
        document.elementFromPoint(e.clientX,e.clientY)?.closest('[data-key]')) return;
    const svg=view.querySelector('.map-tree svg');
    if (!svg) return;
    const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
    emit({x:Math.round(p.x-svg.width.baseVal.value/2),y:Math.round(p.y-svg.height.baseVal.value/2)});
}'''
KEY = '''e => {
    const item=e.target.closest('[data-key]');
    if (!item) return;
    const offset={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if (offset && item.classList.contains('pin')) {
        e.preventDefault();
        const step=Number(e.currentTarget.dataset.grid)*(e.shiftKey ? 2 : 1);
        emit({key:item.dataset.key,dx:offset[0]*step,dy:offset[1]*step,focus:true});
    } else if (e.key==='Enter' || e.key===' ') {
        e.preventDefault(); emit({key:item.dataset.key});
    }
}'''


def canvas(handler):
    ui.add_css(CSS)
    with ui.element('div').classes('map-window').props('tabindex=0 role=region aria-label="관계 도식"') as view:
        view.props(f'data-grid={GRID}')
        view.on('pointerdown', js_handler=DOWN)
        view.on('pointermove', js_handler=MOVE)
        view.on('pointerup', handler, js_handler=UP)
        view.on('pointercancel', js_handler=UP)
        view.on('lostpointercapture', js_handler=UP)
        view.on('dblclick', handler, js_handler=DOUBLE)
        view.on('keydown', handler, js_handler=KEY)
        with ui.element('div').classes('map-size'):
            tree = ui.html().classes('map-tree')
    return view, tree


def _short(text, limit=10):
    text = ' '.join(text.split())
    return escape(text[:limit-1]+'…' if len(text) > limit else text)


def _polygon(vertices):
    return ' '.join(f'{x:.2f},{y:.2f}' for x, y in vertices)


def _edge(w):
    path = 'M' + ' L'.join(f'{x} {y}' for x, y in w.path)
    dash = 'stroke-dasharray="8 5"' if w.dashed else ''
    attrs = f'data-start="{w.link.start}" data-end="{w.link.end}"'
    if w.link.start_side and w.link.end_side:
        for key, side in [('from', w.link.start_side), ('to', w.link.end_side)]:
            x, y = PORTS[side]
            attrs += f' data-{key}="{x},{y}"'
    yield (f'<g class="relation" role="button" tabindex="0" data-key="{w.link.id}" {attrs} color="var(--{w.tone})">'
           f'<path d="{path}" fill="none" stroke="transparent" stroke-width="18"/>'
           f'<path d="{path}" fill="none" stroke="currentColor" stroke-width="{w.width}" {dash}/>')
    for index, polygon in enumerate(w.arrows()):
        tip = 'end' if w.forward and index == 0 else 'start'
        yield f'<polygon data-tip="{tip}" points="{_polygon(polygon)}" fill="currentColor"/>'
    middle = w.caption
    width = len(w.label)*12+16
    yield (f'<g transform="translate({middle[0]} {middle[1]})">'
           f'<rect x="{-width/2}" y="-12" width="{width}" height="24" rx="7" fill="var(--paper)"/>'
           f'<text y="5">{w.label}</text></g></g>')


def _node(node, i, point, main, center=''):
    x, y = point
    key = node.id if node else CENTER
    title = f'{i}. {_short(node.name.strip() or "이름 미입력", 8)}' if node else center
    label = _short(brief(node)) if node else '중심'
    kind = ('pin ' if node else '') + ('main' if main else '')
    yield (f'<g class="map-vertex {kind}" role="button" tabindex="0" data-key="{key}" transform="translate({x} {y})">'
           '<rect class="map-outline" x="-78" y="-48" width="156" height="96" rx="14"/>')
    if main:
        yield '<rect x="-73" y="-43" width="146" height="86" rx="10" fill="none" stroke="var(--accent)"/>'
    if isinstance(node, Member):
        yield '<g transform="translate(0 -24)" fill="none" stroke="var(--ink)" stroke-width="2">'
        yield {'male': '<rect x="-9" y="-9" width="18" height="18"/>', 'female': '<circle r="10"/>',
               'unknown': '<path d="M0 -11 L11 0 0 11 -11 0 Z"/>'}[node.symbol]
        if node.life == 'deceased':
            yield '<path d="M-12 -12 L12 12 M-12 12 L12 -12" stroke="var(--conflict)" stroke-width="3"/>'
        yield '</g>'
        if main:
            yield '<text x="44" y="-19">내담자</text>'
    y = 9 if isinstance(node, Member) else -3
    yield f'<text class="caption" y="{y}">{title}</text><text y="{y+22}">{label}</text>'
    for side, (cx, cy) in PORTS.items():
        for cls, radius in [('port-hit', 11), ('port', 5)]:
            yield f'<circle class="{cls}" data-side="{side}" cx="{cx}" cy="{cy}" r="{radius}"/>'
    yield '</g>'


def svg(data):
    points, wires, width, height = scene(data, interactive=True)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">']
    if not points:
        parts.append('<text class="caption" x="255" y="115">빈 곳을 더블클릭하거나 가족 정보를 불러오세요.</text>')
    for w in wires:
        parts.extend(_edge(w))
    family = isinstance(data, Genogram)
    if not family:
        parts.extend(_node(None, 0, points[CENTER], True, CENTERS[data.center]))
    for i, node in enumerate(data.nodes, 1):
        parts.extend(_node(node, i, points[node.id], family and node.id == data.client))
    return ''.join(parts) + '</svg>'
