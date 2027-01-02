"""보고서 항목별 확대 작성과 장문 편집 도구."""

from nicegui import ui


def expand_button():
    ui.element('span').classes('writer-count text-sm text-slate-600 ml-auto')
    ui.button(icon='open_in_full', color=None).props(
        'flat round dense aria-label="확대 작성"').classes('writer-expand shrink-0').tooltip('확대 작성')
    ui.button('확대 종료', icon='close_fullscreen', color=None).props(
        'flat dense').classes('writer-return shrink-0').tooltip('확대 종료 (Esc)')


# 원래 입력 요소와 패널의 열림 상태를 유지한다. 화면 배치와 표시용 속성만 바꾼다.
WRITING = """
    const main = el.querySelector('.writer-main');
    const expanded = () => main.querySelector('[data-expanded]');
    const field = group => group.querySelector('textarea, [contenteditable=true]');
    function count(group) {
        const input = field(group);
        const text = input.value ?? (input.innerHTML === '<br>' ? '' : input.innerText);
        group.querySelector('.writer-count').textContent = Array.from(text.replace(/\\r/g, '')).length.toLocaleString('ko-KR') + '자';
    }
    let previousTop = 0;
    el.exitWriting = () => {
        const group = expanded();
        if (!group) return false;
        group.removeAttribute('data-expanded');
        main.scrollTop += group.getBoundingClientRect().top - previousTop;
        if (!group.contains(document.activeElement) || document.activeElement.closest('.writer-return'))
            field(group).focus({preventScroll:true});
        return true;
    };
    const actions = '.writer-expand,.writer-return';
    el.addEventListener('mousedown', e => {
        if (e.target.closest(actions)) e.preventDefault();
    }, options);
    el.addEventListener('click', e => {
        const button = e.target.closest(actions);
        if (!button || composing) return;
        if (button.matches('.writer-return')) el.exitWriting();
        else {
            const group = button.closest('.writer-long');
            const box = main.getBoundingClientRect();
            previousTop = Math.max(box.top, Math.min(box.top + box.height / 3, group.getBoundingClientRect().top));
            group.setAttribute('data-expanded', '');
            main.scrollTop = 0;
            count(group);
            field(group).focus({preventScroll:true});
        }
    }, options);
    // 서식 도구는 Tab 한 번으로 진입하고 좌우 화살표로 이동한다.
    main.addEventListener('keydown', e => {
        if (composing || e.isComposing || !['ArrowLeft','ArrowRight'].includes(e.key)) return;
        const toolbar = e.target.closest('.q-editor__toolbar');
        if (!toolbar) return;
        const tools = [...toolbar.querySelectorAll('a.q-btn:not(.disabled)')];
        const i = tools.indexOf(e.target);
        if (i < 0) return;
        e.preventDefault();
        const next = tools[(i + (e.key === 'ArrowRight' ? 1 : -1) + tools.length) % tools.length];
        e.target.tabIndex = -1;
        next.tabIndex = 0;
        next.focus();
    }, options);
    main.addEventListener('input', e => {
        const group = e.target.closest('[data-expanded]');
        if (group) count(group);
    }, options);
"""


CSS = """
.case-writer:has([data-expanded]) :is(.writer-grid > aside,.writer-bar:not(.writer-header)),
.case-writer .writer-long:not([data-expanded]) :is(.writer-count,.writer-return),
.case-writer [data-expanded] .writer-expand,
.case-writer:has([data-expanded]) .writer-paper > :not(.writer-content),
.case-writer:has([data-expanded]) .writer-content > :not([data-expanded],:has([data-expanded])),
.case-writer .report-section:has([data-expanded]) > :not([data-expanded]) { display:none !important; }
.case-writer:has([data-expanded]) .writer-paper { max-width:64rem; }
.case-writer .report-section:has([data-expanded]) { display:block; padding:0; background:transparent; border:0; }
.case-writer .writer-expand,
.case-writer .writer-long-heading:not(:has(.writer-expand)) .review-flag { margin-inline-start:auto; }
.case-writer .writer-long-heading { width:100%; flex-wrap:nowrap; align-items:center; gap:.35rem; }
.case-writer .writer-long-heading > :first-child { min-width:0; overflow-wrap:anywhere; }
.case-writer .writer-count { white-space:nowrap; }
.case-writer .writer-paper .writer-long .q-field.q-textarea textarea.q-field__native {
    font-size:1rem; line-height:1.75;
    max-height:60dvh; overflow-y:auto !important; }
.case-writer .writer-paper .writer-long .q-editor__content {
    font-size:1rem; line-height:1.85;
    max-height:65dvh; overflow-y:auto; }
.case-writer .writer-paper [data-expanded] :is(textarea.q-field__native,.q-editor__content) {
    min-height:max(10rem,calc(100dvh - 15rem)) !important;
    max-height:max(10rem,calc(100dvh - 15rem)) !important; }
.case-writer .writer-paper [data-expanded] textarea.q-field__native {
    min-height:max(10rem,calc(100dvh - 13rem)) !important;
    max-height:max(10rem,calc(100dvh - 13rem)) !important; }
.case-writer [data-expanded] .writer-long-heading {
    position:sticky; top:-1.25rem; background:var(--app-surface,white); z-index:3; }
.case-writer [data-expanded] .q-editor__toolbars-container { position:static; }
.case-writer .writer-paper :is(textarea,.q-editor__content) {
    caret-color:currentColor; overflow-wrap:anywhere; scroll-margin-block:2rem; }
body.body--dark .case-writer .writer-paper :is(textarea,.q-editor__content,.q-editor__content *)::selection {
    color:var(--app-surface); background:var(--app-primary-accent); }
"""
