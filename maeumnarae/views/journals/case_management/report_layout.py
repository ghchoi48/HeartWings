"""작성 영역의 높이를 창에 맞추고 목차와 자료를 따로 스크롤한다."""

from nicegui import ui

from maeumnarae.core.rich_text import editor_text
from maeumnarae.views.journals.case_management.report_fields import ReportFields

CSS = '''
.case-writer.nicegui-card { display:flex; flex-flow:column nowrap; padding:0; gap:0;
    width:100%; height:100dvh; overflow:hidden; --line:color-mix(in srgb,currentColor 16%,transparent); }
.case-writer .q-btn.text-primary:not(.bg-primary) { color:var(--app-primary-accent, var(--q-primary)) !important; }
.case-writer [role=alert] { color:#b91c1c; overflow-wrap:anywhere; max-height:16vh; overflow:auto; }
body.body--dark .case-writer [role=alert] { color:#fca5a5; }
.case-writer .writer-bar { flex:none; align-items:center; width:100%; padding:.6rem 1rem;
    gap:.5rem; border-bottom:1px solid var(--line); }
.case-writer .writer-grid { display:flex; position:relative; width:100%; min-height:0; flex:1; }
.case-writer .writer-grid > * { overflow:auto; overflow-wrap:anywhere; padding:1.25rem; }
.case-writer .outline-pane { width:clamp(12rem,17vw,18rem); border-right:1px solid var(--line); }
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
.case-writer .closing-row { gap:.75rem; padding-block:.75rem; border-top:1px solid var(--line); }
.case-writer .closing-row > .q-btn { grid-column:1/-1; justify-self:end; }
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
    .case-writer .writer-grid > aside { display:none; position:absolute; inset-block:0; z-index:4;
        max-width:95%; box-shadow:0 4px 14px #0002; }
    .case-writer .reference-pane { right:0; }
    .case-writer .outline-pane { left:0; }
    .case-writer .writer-grid > aside.open-pane { display:block; }
}
@media (min-width:1101px) {
    .case-writer .writer-grid > aside.closed-pane { display:none; }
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
        root.querySelectorAll('.open-pane').forEach(el => el.classList.remove('open-pane'));
        if (window.matchMedia('(max-width:1100px)').matches) {{
            pane.classList.toggle('open-pane', !visible);
        }} else {{
            pane.classList.toggle('closed-pane', visible);
        }}
    }}''')


def jump(target):
    # ID는 NiceGUI가 발급한 숫자만 사용한다. 입력값은 자바스크립트에 넣지 않는다.
    ui.run_javascript(f'''(() => {{
        const group = document.getElementById("c{target.id}");
        if (!group) return;
        group.closest('.case-writer').querySelector('.outline-pane').classList.remove('open-pane');
        group.scrollIntoView({{block:"start"}});
        const input = group.querySelector('input,textarea,[contenteditable=true]') ||
                      group.querySelector('[tabindex="0"]') || group;
        input.focus({{preventScroll:true}});
    }})()''')


class Outline:
    def __init__(self, region, content, changed):
        self.region = region
        self.content = content
        self.changed = changed
        self.buttons = {}
        self.sections = {}
        self.last_values = {}

    def build(self):
        self.region.clear()
        self.buttons.clear()
        self.sections.clear()
        self.last_values.clear()
        view = self.content.content
        with self.region:
            ui.label('목차').classes('text-lg font-bold')
            if isinstance(view, ReportFields):
                for section, fields in view.form.ordered():
                    with ui.column().classes('w-full gap-1') as block:
                        self.sections[block] = fields
                        ui.label(section.title).classes('text-sm font-semibold text-slate-500')
                        for field in fields:
                            self.item(field.id, field.label, view.groups[field.id])
                            if field.id in view.controls:
                                view.controls[field.id].on_value_change(self.changed)
            else:
                free = self.content.editor.mode == 'legacy_html'
                if free:
                    self.item('body', '보고서 본문', view)
                    view.on_value_change(self.changed)
                else:
                    ui.button('보고서 보기', icon='visibility', on_click=lambda: jump(view)).props('flat dense')

    def item(self, key, label, target):
        target.props('tabindex=-1')
        button = ui.button(label, color=None, on_click=lambda: jump(target)).props(
            'flat dense align=left').classes('w-full')
        with button:
            self.buttons[key] = button, ui.tooltip('미작성')

    def mark(self, key, filled, visible=True):
        button, tip = self.buttons[key]
        button.set_visibility(visible)
        icon = 'check_circle' if filled else 'radio_button_unchecked'
        if button.icon != icon:
            button.set_icon(icon)
            tip.text = '작성함' if filled else '미작성'
            button.props['aria-label'] = f'{button.text} · {tip.text}'
            if filled:
                button.classes(add='text-primary')
            else:
                button.classes(remove='text-primary')

    def refresh(self):
        view = self.content.content
        if isinstance(view, ReportFields):
            for block, fields in self.sections.items():
                block.set_visibility(any(view.groups[f.id].visible for f in fields))
                for field in fields:
                    control = view.controls.get(field.id)
                    value = control.value if control is not None else self.content.editor.data.values.get(field.id)
                    visible = view.groups[field.id].visible
                    if self.last_values.get(field.id) != (value, visible):
                        self.last_values[field.id] = value, visible
                        self.mark(field.id, not field.empty(value), visible)
        elif self.content.editor.mode == 'legacy_html':
            self.mark('body', bool(editor_text(view.value or '')))
