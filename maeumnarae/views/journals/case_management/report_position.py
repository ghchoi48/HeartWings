"""보고서 원본과 독립적인 기기별 작성 위치. 화면에서 받은 문자열은 저장하지 않는다."""

from hashlib import sha256
import json

from nicegui import run, ui

from maeumnarae.core.report_forms import FormData
from maeumnarae.core.settings_store import SettingsStore


def token(*parts):
    return sha256(json.dumps(parts, default=str).encode()).hexdigest()


def _key(view):
    return token(view.cases.database.path, view.student.id, view.student.created_at,
                 view.case.id, view.case.created_at, view.kind)


def _form(view):
    if isinstance(view.editor.data, FormData):
        form = view.editor.data.definition
        return token(form.template_id, form.template_version)
    return None


def _store(view):
    return SettingsStore(view.cases.database.path.parent / 'report-positions.json')


def read_position(view):
    if not view.case:
        return None
    try:
        item = _store(view).read().get(_key(view))
        if not isinstance(item, dict) or item.get('form') != _form(view):
            return None
        mode = item.get('mode')
        if mode == 'structured' and not isinstance(view.editor.data, FormData):
            return None
        if mode not in ('legacy_html', 'structured'):
            return None
        if not all(type(item.get(k)) is bool for k in ('outline', 'reference', 'detail')):
            return None
        if type(item.get('scroll')) is not int or not 0 <= item['scroll'] <= 10_000_000:
            return None
        return item
    except (OSError, ValueError, RecursionError):
        return None


async def capture(view):
    if not view.card.client.has_socket_connection:
        return None
    return await ui.run_javascript(f"""(() => {{
        const root = document.getElementById('c{view.card.id}');
        if (!root) return null;
        const visible = selector => {{
            const pane = root.querySelector(selector);
            return matchMedia('(max-width:1100px)').matches
                ? pane.classList.contains('open-pane') : !pane.classList.contains('closed-pane');
        }};
        return {{
            field:root.writerField,
            scroll:Math.round(root.writerScroll || 0),
            outline:visible('.outline-pane'),
            reference:visible('.reference-pane')
        }};
    }})()""", timeout=0.6)


async def remember(view):
    if not view.case or not view.live():
        return
    try:
        state = await capture(view)
        if not isinstance(state, dict) or not view.live():
            return
        structured = view.editor.source == 'structured'
        field = None
        if structured and isinstance(view.editor.data, FormData):
            field = next((token(f.id) for f in view.editor.data.definition.fields()
                          if token(f.id) == state.get('field')), None)
        key = _key(view)
        position = dict(mode=view.editor.source, form=_form(view), detail=view.detailed, field=field,
                        outline=state.get('outline') is True, reference=state.get('reference') is True,
                        scroll=0 if structured else max(0, min(10_000_000, int(state.get('scroll', 0)))))

        def update(data):
            data.pop(key, None)
            data[key] = position
            while len(data) > 300:
                del data[next(iter(data))]

        await run.io_bound(_store(view).update, update)
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        # 웹뷰 종료·설정 파일 오류는 보고서 저장 및 닫기와 무관하다.
        return


def restore(view, item):
    # 처음 열린 창에만 적용한다. 이후 임시본·버전 복원과 서식 전환은 건드리지 않는다.
    target = None
    if item['mode'] == 'structured':
        target = next((group.id for key, group in view.body.content.groups.items()
                       if token(key) == item.get('field') and group.visible), None)
    options = dict(target=target, scroll=item['scroll'], outline=item['outline'], reference=item['reference'])
    view.dialog.on('show', js_handler=f"""() => {{
        const root = document.getElementById('c{view.card.id}');
        if (!root) return;
        const pos = {json.dumps(options)};
        const narrow = matchMedia('(max-width:1100px)').matches;
        for (const side of ['outline','reference']) {{
            const pane = root.querySelector('.' + side + '-pane');
            pane.classList.toggle('closed-pane', !pos[side]);
            pane.classList.toggle('open-pane', narrow && pos[side]);
        }}
        const main = root.querySelector('.writer-main');
        const group = document.getElementById('c' + pos.target);
        if (group?.offsetHeight) root.querySelector('.outline-list')?.locate?.(group);
        else main.scrollTop = pos.scroll;
    }}""")
