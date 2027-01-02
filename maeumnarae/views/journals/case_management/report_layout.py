"""작성 영역의 높이를 창에 맞추고 목차와 자료를 따로 스크롤한다."""

from nicegui import ui

from maeumnarae.core.case_models import MARK_LABELS
from maeumnarae.core.rich_text import editor_text
from maeumnarae.views.journals.case_management.report_fields import ReportFields
from maeumnarae.views.journals.case_management.report_position import token

CSS = '''
.q-dialog__inner > .case-writer.nicegui-card { position:relative; display:flex; flex-flow:column nowrap; padding:10px 0 0; gap:0;
    width:100%; height:100dvh; overflow:hidden; --line:color-mix(in srgb,currentColor 16%,transparent); }
.case-writer > .writer-top-drag { position:absolute; inset:0 0 auto; padding-top:inherit; user-select:none; }
.case-writer .q-btn.text-primary:not(.bg-primary) { color:var(--app-primary-accent, var(--q-primary)) !important; }
.case-writer [role=alert] { color:#b91c1c; overflow-wrap:anywhere; max-height:16vh; overflow:auto; }
body.body--dark .case-writer [role=alert] { color:#fca5a5; }
.case-writer .writer-bar { flex:none; align-items:center; width:100%; padding:.3rem 1rem;
    gap:.5rem; border-bottom:1px solid var(--line); }
.case-writer .writer-identity { width:clamp(9rem,19vw,19rem); }
.case-writer .writer-identity .font-bold { font-size:1.125rem; line-height:1.35; }
.case-writer .writer-status { width:clamp(8rem,17vw,18rem); }
.case-writer .writer-bar .q-btn { white-space:nowrap; padding-inline:.65rem; }
.case-writer .writer-modes { min-width:0; max-width:100%; flex:0 1 auto; }
.case-writer .writer-modes > :first-child { flex:none; }
.case-writer .writer-modes [data-pending] .q-btn__content > span::before { content:'● '; font-size:.75em; }
.case-writer .writer-modes .q-btn__content { display:block; min-width:0; overflow:hidden; text-overflow:ellipsis; }
.case-writer .writer-bar [aria-expanded=true] { color:var(--app-primary-accent,var(--q-primary)); }
.case-writer .writer-grid { display:flex; position:relative; width:100%; min-height:0; flex:1; }
.case-writer .writer-grid > * { overflow:auto; overflow-wrap:anywhere; padding:1.25rem; }
.case-writer .outline-pane { width:clamp(12rem,17vw,18rem); border-right:1px solid var(--line); }
.case-writer .writer-grid > .outline-pane { padding:.8rem; overflow:hidden; }
.case-writer .outline-content { height:100%; flex-wrap:nowrap; }
.case-writer .outline-list { min-height:0; overflow:auto; flex:1; flex-wrap:nowrap; }
.case-writer .outline-list > * { flex:none; }
.case-writer .outline-list summary { display:list-item; list-style-position:inside; }
.case-writer .outline-filters .q-btn { flex:1; padding-inline:0; font-size:var(--type-small,.875rem); }
.case-writer .outline-pane .q-btn { box-sizing:border-box; }
.case-writer .outline-list .q-btn__content { flex-wrap:nowrap; overflow-wrap:anywhere; text-align:left; }
.case-writer .outline-list .q-btn__content .block { min-width:0; }
.case-writer .outline-list .q-btn[aria-current],
.case-writer .outline-filters .q-btn[aria-pressed=true] {
    color:var(--app-primary-accent,var(--q-primary));
    background:color-mix(in srgb,currentColor 10%,transparent); font-weight:600; }
.case-writer .outline-list .q-btn[aria-current] { box-shadow:inset 3px 0 currentColor; }
.case-writer .outline-list .q-btn:not([data-empty]) .q-icon { color:var(--app-primary-accent,var(--q-primary)); }
.case-writer .reference-pane { width:clamp(19rem,25vw,27rem); border-left:1px solid var(--line); }
.case-writer .writer-main { flex:1; min-width:0; }
.case-writer .writer-paper { max-width:58rem; margin:auto; line-height:1.75; }
.case-writer .writer-paper .q-editor__content { padding:1rem; font-size:1rem; line-height:1.85; }
.case-writer .writer-paper .report-free .q-editor__content { min-height:calc(100dvh - 17rem) !important; }
.case-writer .writer-paper .q-editor__toolbars-container { position:sticky; top:-1.25rem;
    z-index:2; background:var(--app-surface,white); }
.case-writer .writer-paper .report-single-body textarea { min-height: max(12rem,calc(100dvh - 24rem)); }
.case-writer .writer-paper .report-multiline textarea { font-size:1rem; line-height:1.75; }
.case-writer .report-section { padding:1rem; border-bottom:1px solid var(--line); }
.case-writer .writer-paper .nicegui-html > section { display:flow-root; padding:0 1rem 1rem; }
.case-writer :nth-child(even of .report-section:not(.hidden)),
.case-writer .writer-paper .nicegui-html > section:nth-of-type(even) {
    background-color:color-mix(in srgb,var(--app-primary-accent,var(--q-primary)) 6%,transparent);
}
.case-writer .outline-pane .q-btn, .case-writer .reference-pane .q-btn { text-align:left; }
.case-writer .nicegui-html :is(h1,h2,h3) { line-height:1.4; font-weight:600; margin:1em 0 .4em; }
.case-writer .nicegui-html h1 { font-size:1.5rem; }
.case-writer .nicegui-html h2 { font-size:1.25rem; }
.case-writer .nicegui-html h3 { font-size:1.05rem; }
.case-writer .nicegui-html :is(th,td) { padding:.5rem; border:1px solid var(--line); }
.case-writer :focus-visible { outline:2px solid var(--app-primary-accent,var(--q-primary)); outline-offset:2px; }
.case-writer .closing-section > * { min-width:0; }
.case-writer :is(.closing-basic,.closing-summary,.closing-comparison,.closing-row) {
    display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:1rem; }
.case-writer .closing-section > :is(:first-child,.closing-actions),
.case-writer :is(.field-custom,.field-student,.field-consultations,.cell-goal,.cell-criteria,.cell-points,.cell-evidence) {
    grid-column:1/-1; }
.case-writer .repeat-row { border-top:1px solid var(--line); padding-block:.65rem; min-width:0; }
.case-writer .repeat-row:not(.closing-row) > .q-field { min-width:min(100%,10rem); }
.case-writer .cell-points { container-type:inline-size; }
.case-writer .score-row { display:grid; grid-template-columns:minmax(0,1fr) 6rem auto; }
@container (max-width:26rem) {
    .case-writer .score-row { grid-template-columns:minmax(0,1fr) 6rem; }
    .case-writer .score-row > :last-child { grid-column:1/-1; }
}
.case-writer .closing-row { gap:.75rem; padding-block:.75rem; border-top:1px solid var(--line); }
.case-writer .closing-row > .repeat-actions { grid-column:1/-1; justify-self:end; }
.case-writer .closing-custom .cell-name { grid-column:1/-1; }
.case-writer .closing-compare { width:100%; table-layout:fixed; }
.case-writer .closing-compare th:first-child { width:23%; }
.case-writer .closing-compare td { vertical-align:top; }
.case-writer .closing-goal { border-top:1px solid var(--line); padding-block:.75rem; }
.case-writer .closing-goal > div { margin-block:.45rem; }
.case-writer .closing-graph { font-size:.9rem; font-variant-numeric:tabular-nums; }
.case-writer .closing-graph > div { display:grid; grid-template-columns:44% 1fr minmax(3em,auto);
    align-items:center; gap:.6rem; padding-block:.35rem; border-bottom:1px solid var(--line); }
.case-writer .closing-graph > div > div { background:var(--line); height:.6rem; }
.case-writer .closing-graph > div > div > span { display:block; height:100%; min-width:2px;
    background:var(--app-primary-accent,var(--q-primary)); }
.case-writer .closing-graph strong { text-align:right; overflow-wrap:anywhere; max-width:7em; }
@media (max-width:650px) {
    .case-writer :is(.closing-basic,.closing-summary,.closing-plans,.closing-outcomes) { grid-template-columns:1fr; }
    .case-writer .closing-comparison { gap:.6rem; }
}
@media (max-width:1100px) {
    .case-writer .writer-bar { padding-inline:.6rem; gap:.25rem; }
    .case-writer .writer-bar .q-btn { padding-inline:.4rem; }
    .case-writer .writer-modes { max-width:30vw; }
    .case-writer .writer-grid > aside { display:none; position:absolute; inset-block:0; z-index:4;
        max-width:95%; box-shadow:0 4px 14px #0002; }
    .case-writer .reference-pane { right:0; }
    .case-writer .outline-pane { left:0; }
    .case-writer .writer-grid > aside.open-pane { display:block; }
}
@media (min-width:1101px) {
    .case-writer .writer-grid > aside.closed-pane { display:none; }
}
@media (max-width:800px) {
    .case-writer .writer-header .widget-field { flex-basis:50%; }
    .case-writer .writer-status { flex:1; min-width:6rem; }
    .case-writer .writer-modes { max-width:100%; }
}
@media (max-width:700px) {
    .case-writer .writer-grid > * { padding:.75rem; }
    .case-writer .writer-bar { padding:.35rem .5rem; gap:.25rem; }
    .case-writer .writer-bar .q-btn { padding:.25rem .4rem; }
}
'''


def writer_bar():
    with ui.row().classes('writer-bar relative isolate') as bar:
        # 드래그 영역의 자식은 클릭이 차단되므로 입력란과 버튼 뒤에 별도 배경을 둔다.
        ui.element('div').classes('pywebview-drag-region absolute inset-0 -z-10')
    return bar


def panel_button(name, icon, pane):
    button = ui.button(name, icon=icon, color=None).props(f'flat dense aria-label="{name} 접기/펼치기"')
    button.tooltip(f'{name} 접기/펼치기')
    button.on('vnodeMounted', js_handler=f'''({{el}}) => {{
        const panel = el.closest('.case-writer').querySelector('.{pane}');
        el.panelObserver = new ResizeObserver(() => el.setAttribute('aria-expanded', panel.offsetWidth > 0));
        el.panelObserver.observe(panel);
    }}''')
    button.on('vnodeBeforeUnmount', js_handler='({el}) => el.panelObserver?.disconnect()')
    button.on('click', js_handler=f'''event => {{
        const root = event.currentTarget.closest('.case-writer');
        const pane = root.querySelector('.{pane}');
        const visible = pane.offsetWidth > 0;
        if (window.matchMedia('(max-width:600px)').matches) {{
            root.querySelectorAll('.open-pane').forEach(el => el.classList.remove('open-pane'));
        }}
        if (window.matchMedia('(max-width:1100px)').matches) {{
            pane.classList.toggle('open-pane', !visible);
        }} else {{
            pane.classList.toggle('closed-pane', visible);
        }}
    }}''')


# 스크롤과 포커스 추적은 창 안에서만 처리한다. 본문과 목차는 NiceGUI의 숫자 ID로 연결한다.
_TRACK = """({el}) => {
    const root = el.closest('.case-writer');
    const main = root.querySelector('.writer-main');
    const pane = root.querySelector('.outline-pane');
    const items = [...el.querySelectorAll('[data-target]')];
    const groups = items.map(item => document.getElementById(item.dataset.target));
    let current = -1, timer, jumpTop = null, composing = false;
    function select(index, reveal = false) {
        if (index === current && !reveal) return;
        items[current]?.removeAttribute('aria-current');
        current = index;
        const item = items[index];
        root.writerField = item?.dataset.place;
        if (!item) return;
        item.setAttribute('aria-current', 'location');
        if (!el.offsetWidth || item.classList.contains('hidden')) return;
        const section = item.closest('details');
        if (section) section.open = true;
        const box = item.getBoundingClientRect(), list = el.getBoundingClientRect();
        if (box.top < list.top) el.scrollTop -= list.top - box.top;
        else if (box.bottom > list.bottom) el.scrollTop += box.bottom - list.bottom;
    }
    function track() {
        timer = null;
        const bottom = main.scrollTop + main.clientHeight >= main.scrollHeight - 1;
        const line = bottom ? Infinity : main.getBoundingClientRect().top + Math.min(64, main.clientHeight / 5);
        let index = -1;
        for (let i = 0; i < groups.length; i++) {
            if (!groups[i]?.offsetHeight) continue;
            if (groups[i].getBoundingClientRect().top > line && index !== -1) break;
            index = i;
            if (main.scrollTop <= 0) break;
        }
        select(index);
    }
    function go(group, focus = true) {
        if (composing || !group?.offsetHeight) return;
        clearTimeout(timer);
        timer = null;
        if (focus) pane.classList.remove('open-pane');
        group.scrollIntoView({block:'start'});
        jumpTop = main.scrollTop;
        const input = group.querySelector('input:not([disabled]):not([type=hidden]),textarea:not([disabled]),[contenteditable=true]')
            || group.querySelector(':is([tabindex="0"],button):not([disabled],.report-help,.review-flag)') || group;
        if (focus) input.focus({preventScroll:true});
        select(groups.indexOf(group), true);
    }
    const controller = new AbortController();
    const options = {signal:controller.signal};
    main.addEventListener('focusin', e => {
        const index = groups.indexOf(e.target.closest('[data-report-field]'));
        if (index >= 0) {
            clearTimeout(timer);
            timer = null;
            select(index, true);
        }
    }, options);
    root.addEventListener('compositionstart', () => composing = true, options);
    root.addEventListener('compositionend', () => composing = false, options);
    root.writerScroll = main.scrollTop;
    main.addEventListener('scroll', () => {
        root.writerScroll = main.scrollTop;
        if (main.scrollTop === jumpTop) return;
        jumpTop = null;
        if (!timer) timer = setTimeout(track, 80);
    }, {...options, passive:true});
    pane.addEventListener('click', e => {
        const item = e.target.closest('[data-target]');
        if (item) go(groups[items.indexOf(item)]);
        if (!e.target.closest('.outline-next')) return;
        for (let n = 1; n <= items.length; n++) {
            const i = (current + n) % items.length;
            if (items[i].matches('[data-empty]:not(.hidden)')) { go(groups[i]); break; }
        }
    }, options);
    const resize = new ResizeObserver(() => select(current, true));
    resize.observe(pane);
    const changes = new MutationObserver(records => {
        if (!groups[current]?.offsetHeight) track();
        else if (records.some(r => r.target === items[current])) select(current, true);
    });
    for (const item of items) changes.observe(item, {attributes:true, attributeFilter:['class']});
    const frame = requestAnimationFrame(track);
    el.go = go;
    el.locate = group => go(group, false);
    el.cleanup = () => {
        controller.abort();
        resize.disconnect();
        changes.disconnect();
        clearTimeout(timer);
        cancelAnimationFrame(frame);
    };
}"""


def jump(target):
    # 저장 중 적용한 inert가 해제되고 오류 문구가 표시된 후 이동한다.
    ui.run_javascript(f'''requestAnimationFrame(() => {{
        const group = document.getElementById("c{target.id}");
        const list = group?.closest('.case-writer').querySelector('.outline-list');
        const root = group?.closest('.case-writer');
        const expanded = root?.querySelector('[data-expanded]');
        if (expanded && expanded !== group) root.exitWriting();
        if (list?.go) list.go(group);
        else group?.scrollIntoView({{block:'start'}});
    }})''')


class Outline:
    def __init__(self, region, content, changed):
        self.region = region.classes('outline-content')
        self.content = content
        self.changed = changed
        self.buttons = {}
        self.sections = {}
        self.last_values = {}
        self.status = {}

    def build(self):
        self.region.clear()
        self.marks = {}
        self.labels = {}
        self.buttons.clear()
        self.sections.clear()
        self.last_values.clear()
        self.status.clear()
        self.filter = '전체'
        view = self.content.content
        with self.region:
            if not isinstance(view, ReportFields) and self.content.editor.mode != 'legacy_html':
                ui.label('목차').classes('text-lg font-bold')
                ui.button('보고서 보기', icon='visibility', on_click=lambda: jump(view)).props('flat dense')
                return
            with ui.column().classes('w-full gap-1'):
                ui.label('목차').classes('text-lg font-bold')
                self.total = ui.label().classes('text-sm font-medium')
                self.progress = ui.linear_progress(show_value=False, size='5px').props('rounded aria-label="전체 입력률"')
                self.required = ui.label().classes('text-sm text-slate-600')
                self.mark_counts = ui.label().classes('text-sm empty:hidden')
                filters = ('전체', '미입력', '필수', '검토') if isinstance(view, ReportFields) else ('전체', '미입력', '필수')
                with ui.row().classes('w-full gap-0 no-wrap outline-filters'):
                    self.filters = {name: ui.button(name, color=None, on_click=lambda n=name: self.set_filter(n))
                                    .props('dense flat') for name in filters}
                    if '검토' in self.filters:
                        self.filters['검토'].props('aria-label="검토 필요"').tooltip('나중에 검토할 항목만 보기')
                self.next = ui.button('다음 미입력', icon='arrow_downward').props('flat dense').classes(
                    'outline-next w-full')
            with ui.column().classes('outline-list w-full gap-2') as listing:
                listing.on('vnodeMounted', js_handler=_TRACK)
                listing.on('vnodeBeforeUnmount', js_handler='({el}) => el.cleanup?.()')
                self.empty = ui.label().classes('text-sm text-slate-600 empty:hidden').props('role=status')
                if isinstance(view, ReportFields):
                    for section, fields in view.form.ordered():
                        with ui.element('details').props('open').classes('w-full') as block:
                            self.sections[block] = fields
                            with ui.element('summary').classes('text-sm font-semibold py-1 cursor-pointer'):
                                ui.label(section.title).classes('inline')
                            for field in fields:
                                self.item(field.id, field.label, view.groups[field.id])
                                if field.id in view.controls:
                                    view.controls[field.id].on_value_change(self.changed)
                else:
                    self.item('body', '보고서 본문', view)
                    view.on_value_change(self.changed)

    def item(self, key, label, target):
        self.labels[key] = label
        target.props('tabindex=-1 data-report-field=true')
        button = ui.button(label, color=None).props(
            f'flat dense align=left data-target=c{target.id} data-place={token(key)}').classes('w-full')
        with button:
            self.buttons[key] = button, ui.tooltip()

    def set_filter(self, name):
        self.filter = name
        self.display()

    def display(self):
        for name, button in self.filters.items():
            button.props(f'aria-pressed={str(self.filter == name).lower()}')
        entered = total = required = required_entered = 0
        later = excluded = 0
        shown = set()
        has_next = False
        for key, (filled, visible, mandatory) in self.status.items():
            button, tip = self.buttons[key]
            editable = filled is not None
            mark = self.marks.get(key)
            if visible:
                later += mark == 'later'
                excluded += mark == 'na'
            if visible and editable and mark != 'na':
                total += 1
                entered += filled
                required += mandatory
                required_entered += mandatory and filled
            show = visible and (self.filter == '전체' or
                                (self.filter == '필수' and mandatory) or
                                (self.filter == '검토' and mark == 'later') or
                                (self.filter == '미입력' and filled is False and mark != 'na'))
            if show:
                shown.add(key)
                has_next |= filled is False and mark != 'na'
            button.set_visibility(show)
            icon = 'info_outline' if not editable else 'check_circle' if filled else 'radio_button_unchecked'
            icon = {'later': 'schedule', 'na': 'do_not_disturb_on'}.get(mark, icon)
            label = self.labels[key] + (f' · {MARK_LABELS[mark]}' if mark else '')
            hint = ('필수 · ' if mandatory else '') + (
                '자동 표시' if not editable else '입력됨' if filled else '미입력')
            if button.icon != icon or tip.text != hint or button.text != label:
                button.text = label
                button.set_icon(icon)
                button.props.set_bool('data-empty', filled is False and mark != 'na')
                tip.text = hint
                button.props['aria-label'] = f'{label} · {hint}'
        self.mark_counts.text = ' · '.join(text for count, text in (
            (later, f'검토 필요 {later}개'), (excluded, f'해당 없음 {excluded}개')) if count)
        for block, fields in self.sections.items():
            block.set_visibility(any(f.id in shown for f in fields))
        self.total.text = f'전체 {entered}/{total} 입력됨' if total else '입력 대상 없음'
        self.required.text = f'필수 {required_entered}/{required} 입력됨' if required else '필수 항목 없음'
        self.progress.value = entered / total if total else 0
        self.next.set_enabled(has_next)
        messages = {'전체': '표시할 항목이 없습니다.', '필수': '필수 항목이 없습니다.', '미입력': '미입력 항목이 없습니다.'}
        messages['검토'] = '나중에 검토할 항목이 없습니다.'
        self.empty.text = '' if shown else messages[self.filter]

    def refresh(self):
        view = self.content.content
        status = {}
        if isinstance(view, ReportFields):
            for fields in self.sections.values():
                for field in fields:
                    key = field.id
                    visible = view.groups[key].visible
                    if key not in view.controls:
                        status[key] = None, visible, False
                        continue
                    value = view.controls[key].value
                    if key not in self.last_values or self.last_values[key] != value:
                        self.last_values[key] = value
                        filled = not field.empty(value)
                    else:
                        filled = self.status[key][0]
                    status[key] = filled, visible, field.required
        elif self.content.editor.mode == 'legacy_html':
            status['body'] = bool(editor_text(view.value or '')), True, False
        else:
            return
        marks = self.content.editor.review.marks
        if status != self.status or not status or self.marks != marks:
            self.marks = marks
            self.status = status
            self.display()
