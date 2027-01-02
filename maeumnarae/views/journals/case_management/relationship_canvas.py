"""두 X6 편집 화면이 사용하는 대화상자와 글 목록 스타일."""

CSS = '''
.formulation-map.relationship-map.nicegui-card {
    width:calc(97vw / var(--app-zoom,1)); max-width:calc(97vw / var(--app-zoom,1));
    height:calc(100dvh / var(--app-zoom,1) - 48px);max-height:calc(100dvh / var(--app-zoom,1) - 48px); overflow:auto;
    box-shadow:none;
    --ink:var(--app-ink,#203640); --paper:var(--app-surface,#fff); --accent:var(--app-primary-accent,#076a62);
    --canvas:var(--app-window,#f3f7f8); --conflict:#a03829;
    --rule:color-mix(in srgb,var(--ink) 16%,transparent);
}
body.body--dark .formulation-map.relationship-map { --conflict:#ff9985; --ink:var(--app-ink,#e2e8f0);
    --paper:var(--app-surface,#1e293b); --accent:var(--app-primary-accent,#68e0c8); --canvas:var(--app-window,#101b2c); }
.relationship-map .map-bar { width:100%; padding:10px 16px; align-items:center; gap:8px;
    flex:none; border-bottom:1px solid var(--rule); }
.relationship-map svg [role=button] {cursor:pointer}
.relationship-map .map-legend {font-size:13px;line-height:1.7;white-space:pre-wrap;border-top:1px solid var(--rule)}
.relationship-map .eco-key {display:flex; flex-wrap:wrap; gap:4px 16px; white-space:normal}
.relationship-map .eco-key span {display:inline-flex; align-items:center; gap:6px}
.relationship-map .eco-key svg {width:36px; height:18px; fill:none; stroke:currentColor; stroke-width:2}
.relationship-map .eco-key .support {stroke:var(--accent)}
.relationship-map .eco-key .conflict {stroke:var(--conflict)}
.relationship-map .map-list {flex:1;min-height:170px;overflow:auto;overflow-wrap:anywhere}
.relationship-map .map-side .text-lg.font-bold {font-size:var(--type-section,18px)}
.relationship-map .map-head {background:var(--paper);flex-wrap:nowrap}
.relationship-map .map-head .q-btn,.relationship-map .map-head [role=status] {flex-shrink:0}
.relationship-map .map-workspace {display:flex; flex:1; min-height:230px; width:100%; position:relative;container-type:size}
.relationship-map .map-stage {flex:1; min-width:0; overflow:hidden; background:var(--canvas)}
.relationship-map .map-side {width:clamp(338px,28%,390px); display:flex; flex-direction:column;
    background:var(--paper); color:var(--ink); border-left:1px solid var(--rule); animation:map-in .14s ease-out}
.relationship-map .map-scroll {flex:1; min-height:0; width:100%; flex-wrap:nowrap; overflow:auto; padding:8px 16px}
.relationship-map .map-context {width:100%; gap:8px; padding-bottom:12px; border-bottom:1px solid var(--rule)}
.relationship-map .map-context .q-btn {flex:1 0 44%}
.relationship-map .map-footer {align-items:center;gap:4px;padding:8px 12px;border-top:1px solid var(--rule)}
.relationship-map .map-bottom,.relationship-map .map-presets {border-top:1px solid var(--rule); border-bottom:0}
.relationship-map .map-tools,.relationship-map .map-presets {flex-wrap:nowrap; overflow-x:auto; overflow-y:hidden;white-space:nowrap;scrollbar-width:thin}
.relationship-map .map-tools > :not(.q-space),.relationship-map .map-presets > * {flex-shrink:0}
.relationship-map .map-hint {color:var(--ink); opacity:.84}
.relationship-x6 .map-start,.relationship-x6 .map-float {position:absolute; left:50%; top:50%; transform:translate(-50%,-50%);
    color:var(--x6-ink); text-align:center; background:var(--x6-paper); border:1px solid var(--rule); border-radius:14px}
.relationship-x6 .map-start {width:min(400px,94%); padding:20px; font-size:17px}
.relationship-x6 .map-start.has-center {top:calc(50% + 64px); transform:translateX(-50%)}
.relationship-x6 .map-start-links,.relationship-x6 .map-float {display:flex; justify-content:center; gap:4px}
.relationship-x6 .map-start-links {margin-top:12px; flex-wrap:wrap}
.relationship-x6 .map-float {transform:translateX(-50%); padding:3px; border-radius:10px; white-space:nowrap}
.relationship-x6 button {font:inherit; font-size:14px; font-weight:600; cursor:pointer; border-radius:8px;
    padding:8px; color:var(--x6-accent); background:transparent; border:0}
.relationship-x6 .map-start button:first-child {background:var(--x6-accent);color:var(--x6-paper)}
.relationship-x6 button:hover {background:var(--canvas)}
.relationship-x6 .x6-node:hover :is(.family-body,.eco-body) {stroke:var(--x6-accent);stroke-width:2}
.relationship-x6 .x6-edge:hover .diagram-hit {opacity:.18}
.relationship-x6 .x6-available-node :is(.family-body,.eco-body) {stroke-dasharray:5 3;stroke:var(--x6-accent)}
.relationship-map :is(button,.q-btn,.x6-cell):focus-visible {outline:2px solid var(--accent);outline-offset:1px}
@keyframes map-in {from {opacity:.4;transform:translateX(6px)}}
@media(prefers-reduced-motion:reduce){.relationship-map .map-side {animation:none}}
@media(max-width:1020px) {.relationship-map .map-hint {display:none}.relationship-map .map-bottom {justify-content:space-between}}
@container (max-width:780px) {.relationship-map .map-side {position:absolute;inset:0 0 0 auto;z-index:2;max-width:97%}}
@container (max-height:390px) {.relationship-x6 .map-start.has-center {padding:8px;top:auto;bottom:6px}
.relationship-x6 .map-start.has-center .map-start-links {display:none}}
@container (max-height:295px) {
    .relationship-x6 .map-start.has-center {font-size:14px; bottom:2px; padding:4px}
}
@media(max-width:640px) {
    .relationship-map .map-head .grow,.relationship-map .map-head .q-space {display:none}
    .relationship-map .map-head {justify-content:space-between}
    .relationship-map .map-bottom {overflow-x:auto; flex-wrap:nowrap}
    .relationship-map .map-bottom > * {flex-shrink:0}

    .relationship-map .map-bar {padding:6px 10px; gap:4px}
    .relationship-map .map-legend {font-size:12px}
}
'''

# 입력값을 받지 않는 고정 범례다. 색상 없이도 선 모양을 대조할 수 있다.
ECO_KEY = '''
<div class="eco-key">
  <span><svg aria-hidden="true"><path d="M1 9H35"/></svg>일반</span>
  <span><svg aria-hidden="true"><path class="support" d="M1 6H35M1 12H35"/></svg>지지</span>
  <span><svg aria-hidden="true"><path class="conflict" d="M1 9L6 4L12 14L18 4L24 14L30 4L35 9"/></svg>갈등</span>
  <span><svg aria-hidden="true"><path class="support" d="M1 2H35M1 16H35"/>
    <path class="conflict" d="M1 9L6 6L12 12L18 6L24 12L30 6L35 9"/></svg>지지와 갈등</span>
  <span><svg aria-hidden="true"><path d="M1 9H35" stroke-dasharray="3 4"/></svg>관계 미상</span>
  <span><svg aria-hidden="true"><path d="M1 3H35" stroke-width="1"/><path d="M1 8H35" stroke-width="3"/>
    <path d="M1 15H35" stroke-width="5"/></svg>약함·보통·강함</span>
  <span>? 강도 미상</span>
</div>
'''
