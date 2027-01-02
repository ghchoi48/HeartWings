"""편집기 자체의 실행 취소 기록을 이용하는 참고자료 삽입."""

import json

from nicegui import ui


FOCUS = """event => {
    const group = event.target.closest('[data-report-field]');
    if (!group || event.target.closest('.report-help,.writer-expand,.writer-return,.q-editor__toolbar')) return;
    const control = event.target.closest('.q-editor') || event.target;
    emit({group:group.id, control:control?.id});
}"""


# 선택 내용은 현재 편집 요소에만 묶어 둔다. 항목을 다시 그리면 이전 위치는 사용할 수 없다.
TRACK = """({el}) => {
    const positions = new WeakMap();
    const isRich = node => node.isContentEditable;
    const value = node => isRich(node) ? node.innerHTML : node.value;
    let composing = false;
    el.addEventListener('compositionstart', () => composing = true);
    el.addEventListener('compositionend', () => composing = false);
    el.addEventListener('input', e => positions.delete(e.target));
    el.addEventListener('focusout', e => {
        const node = e.target;
        positions.delete(node);
        if (composing) return;
        if (isRich(node)) {
            const selection = window.getSelection();
            if (!selection.rangeCount) return;
            const range = selection.getRangeAt(0);
            if (!node.contains(range.commonAncestorContainer)) return;
            positions.set(node, {value:value(node), start:range.startContainer, end:range.endContainer,
                                 from:range.startOffset, to:range.endOffset});
        } else if (node.selectionStart != null) {
            positions.set(node, {value:value(node), from:node.selectionStart, to:node.selectionEnd});
        }
    });
    el.insertReference = (id, action, text, before) => {
        const control = document.getElementById(id);
        const node = control?.matches('textarea,input') ? control : control?.querySelector('[contenteditable=true]');
        if (composing || !node?.offsetHeight || !el.contains(node) || node.closest('[inert]') ||
            node.disabled || node.readOnly) return 'unavailable';
        const rich = isRich(node);
        const saved = positions.get(node);
        const append = action === 'append';
        if (!rich && value(node) !== before) return 'changed';
        if (!append && (!saved || saved.value !== value(node))) return 'missing';
        let range;
        if (rich) {
            range = document.createRange();
            if (append) {
                range.selectNodeContents(node);
                range.collapse(false);
            } else {
                if (!node.contains(saved.start) || !node.contains(saved.end)) return 'missing';
                try {
                    range.setStart(saved.start, saved.from);
                    range.setEnd(saved.end, saved.to);
                } catch { return 'missing'; }
                if (action === 'replace' && range.collapsed) return 'selection';
                if (action === 'cursor') range.collapse(false);
            }
        } else {
            const end = append ? node.value.length : saved.to;
            const start = action === 'replace' ? saved.from : end;
            if (action === 'replace' && start === end) return 'selection';
            if (node.maxLength >= 0 && node.value.length + text.length - (end-start) > node.maxLength)
                return 'length';
        }
        node.focus({preventScroll:true});
        if (document.activeElement !== node) return 'unavailable';
        if (rich) {
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
        } else {
            const end = append ? node.value.length : saved.to;
            node.setSelectionRange(action === 'replace' ? saved.from : end, end);
        }
        // 리치텍스트도 문구를 HTML로 해석하지 않고 브라우저의 실행 취소 단위로 편집한다.
        if (!document.execCommand('insertText', false, text)) return 'unavailable';
        el.closest('.case-writer').querySelector('.reference-pane').classList.remove('open-pane');
        node.scrollIntoView({block:'nearest'});
        return 'ok';
    };
}"""


async def edit_at_position(region, control, action, text, before):
    args = json.dumps([f'c{control.id}', action, text, before])
    result = await ui.run_javascript(
        f"document.getElementById('c{region.id}')?.insertReference?.(...{args})", timeout=3)
    if result == 'ok':
        return None
    return {
        'selection': '본문에서 교체할 문장을 먼저 선택해 주세요.',
        'missing': '위치를 확인할 수 없습니다. 본문에서 커서나 선택 범위를 다시 지정해 주세요.',
        'changed': '입력 내용이 바뀌었습니다. 위치를 다시 지정해 주세요.',
        'length': '항목에 넣을 수 있도록 문구를 줄여 주세요.',
    }.get(result, '현재 위치에 삽입할 수 없습니다. 작성 항목을 다시 선택해 주세요.')
