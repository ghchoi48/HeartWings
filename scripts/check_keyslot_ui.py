"""Local Chrome screen checks using only a temporary synthetic database/profile.

Run with the project Python. No real application settings or database are opened.
"""
import asyncio
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def serve(folder, port, mode='keyslots'):
    from nicegui import app, ui
    from maeumnarae.core.live_database import open_live_database
    from maeumnarae.views.settings.display_settings import DisplaySettings
    from maeumnarae.views.settings.password_settings_view import build_password_settings
    from maeumnarae.views.settings.recovery_settings_view import build_forgot_password

    db = open_live_database('synthetic screen password', Path(folder) / 'screen.db', create=True,
                            legacy=mode == 'migration')
    if mode == 'restore':
        from maeumnarae.services.data_management import independent_backup
        sample = independent_backup.create(db, Path(folder) / 'backups' / 'sample.mnbak',
                                           'synthetic restore password', kind='personal')
    app.on_shutdown(db.lock)
    app.add_static_files('/app-fonts', str(ROOT / 'resources' / 'fonts'))

    @ui.page('/')
    def page():
        display = DisplaySettings(Path(folder) / 'display.json')
        display.values['mode'] = 'light'
        display.install()
        if mode in ('onboarding', 'migration'):
            with ui.header().classes('items-center flex-nowrap') as header:
                ui.button('Theme', on_click=display.dark_mode.toggle)
                with ui.row().classes('order-last'):
                    ui.button(icon='minimize', color=None).props('flat dense aria-label="최소화"')
        else:
            ui.button('Theme', on_click=display.dark_mode.toggle)
        if mode == 'onboarding':
            from maeumnarae.views.shell.onboarding_view import OnboardingView
            OnboardingView(Path(folder) / 'new.db', lambda opened: opened.lock(), header=header).build()
        elif mode == 'migration':
            from maeumnarae.views.shell.security_update_view import show_security_update
            show_security_update(db, lambda opened: opened.lock(), header=header)
        elif mode == 'restore':
            from maeumnarae.views.data_management.backup_restore_view import BackupRestoreView
            view = BackupRestoreView(db, 'full', lambda: view.working, lambda value: view.apply_busy(value),
                                     auto_detect=True)
            view.build(show_backup=False)
            ui.button('Select sample', on_click=lambda: view.select_backup(sample.name))
        elif mode == 'backup':
            from maeumnarae.views.data_management.independent_backup_view import IndependentBackupView
            view = IndependentBackupView(db, preview=True)
            ui.button('상담 데이터 백업', on_click=lambda: view.open('counseling_school'))
            ui.button('개인 데이터 백업', on_click=lambda: view.open('personal'))
        else:
            build_password_settings(db)
            build_forgot_password(db.path)

    ui.run(host='127.0.0.1', port=int(port), show=False, reload=False)


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


async def check(folder, port, debug_port, mode='keyslots'):
    import aiohttp
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
        for _ in range(150):
            try:
                async with session.get(f'http://127.0.0.1:{port}/') as response:
                    response.raise_for_status()
                async with session.get(f'http://127.0.0.1:{debug_port}/json') as response:
                    targets = await response.json()
                target = next(t for t in targets if t['type'] == 'page')
                break
            except (aiohttp.ClientError, TimeoutError, StopIteration):
                await asyncio.sleep(.2)
        else:
            raise RuntimeError('Local browser/server did not start')
        async with session.ws_connect(target['webSocketDebuggerUrl']) as ws:
            sequence = 0

            async def cdp(method, **params):
                nonlocal sequence
                sequence += 1
                identifier = sequence
                await ws.send_json(dict(id=identifier, method=method, params=params))
                while True:
                    message = await asyncio.wait_for(ws.receive_json(), 20)
                    if message.get('id') == identifier:
                        if 'error' in message:
                            raise RuntimeError(message['error'])
                        return message.get('result', {})

            async def js(expression):
                result = await cdp('Runtime.evaluate', expression=expression, returnByValue=True)
                if 'exceptionDetails' in result:
                    raise RuntimeError(result['exceptionDetails'])
                return result['result'].get('value')

            async def check_lock():
                assert await js("""(() => {
                    const locks = document.querySelectorAll('button[aria-label="DB 잠금"]');
                    const minimize = document.querySelector('header button[aria-label="최소화"]');
                    if (locks.length !== 1 || !locks[0].closest('header') || !minimize) return false;
                    const a = locks[0].getBoundingClientRect(), b = minimize.getBoundingClientRect();
                    return a.width > 0 && a.right <= b.left && b.left - a.right < 32 &&
                        Math.abs(a.y + a.height / 2 - b.y - b.height / 2) < 3;
                })()""")

            async def click(text):
                found = await js('''(() => {const b = [...document.querySelectorAll('button')]
                    .find(e => e.querySelector('.block')?.textContent.trim() === %s && e.getClientRects().length);
                    if (!b) return false; b.click(); return true;})()''' % json.dumps(text))
                assert found, text
                await asyncio.sleep(.5)

            await cdp('Emulation.setDeviceMetricsOverride', width=375, height=667, deviceScaleFactor=1, mobile=False)
            await cdp('Browser.setDownloadBehavior', behavior='allow', downloadPath=folder)
            await cdp('Page.navigate', url=f'http://127.0.0.1:{port}/')
            async def capture(theme):
                if '--screenshots' in sys.argv:
                    output = ROOT / 'build' / 'keyslot-ui'
                    output.mkdir(parents=True, exist_ok=True)
                    data = await cdp('Page.captureScreenshot', format='png')
                    (output / f'{mode}-{theme}.png').write_bytes(base64.b64decode(data['data']))

            ready = {'onboarding': 'DB 비밀번호 설정', 'restore': 'Select sample', 'backup': '상담 데이터 백업', 'migration': '보안 시스템 업데이트'}
            for _ in range(100):
                if await js("document.body?.innerText.includes(%s)" % json.dumps(ready.get(mode, '비밀번호를 잊으셨나요?'))):
                    break
                await asyncio.sleep(.1)
            await asyncio.sleep(1)
            results = []
            for theme in ('light', 'dark'):
                if theme == 'dark':
                    await click('Theme')
                if mode == 'onboarding':
                    if theme == 'light':
                        for field in (0, 1):
                            await js(f"document.querySelectorAll('input[type=password]')[{field}].focus()")
                            await cdp('Input.insertText', text='testpass')
                        await asyncio.sleep(.3)
                        await click('다음')
                        guide = Path(folder) / '마음나래-복구-키.pdf'
                        for _ in range(100):
                            if await js("document.body.innerText.includes('복구 키 PDF 내려받기')"):
                                break
                            await asyncio.sleep(.1)
                        await asyncio.sleep(.6)
                        assert not guide.exists()
                        disabled = "[...document.querySelectorAll('button')].find(e=>e.innerText.includes('DB 만들기')).disabled"
                        assert await js(disabled)
                    assert not (Path(folder) / 'new.db').exists()
                    assert await js("""document.body.innerText.includes('2 / 5') &&
                        document.documentElement.scrollWidth <= innerWidth + 1 &&
                        document.querySelector('.q-tab-panel').scrollWidth <= document.querySelector('.q-tab-panel').clientWidth + 1""")
                    await capture(theme)
                    if theme == 'dark':
                        await click('복구 키 PDF 내려받기')
                        for _ in range(100):
                            if guide.is_file():
                                break
                            await asyncio.sleep(.1)
                        assert guide.read_bytes().startswith(b'%PDF-')
                        assert await js(disabled)
                        await js("document.querySelector('.q-tab-panel .q-checkbox').click()")
                        await asyncio.sleep(.3)
                        assert not await js(disabled)
                        await click('DB 만들기')
                        for _ in range(100):
                            if await js("document.body.innerText.includes('3 / 5')"):
                                break
                            await asyncio.sleep(.1)
                        assert (Path(folder) / 'new.db.keyslots.json').is_file()
                        assert await js("document.body.innerText.includes('3 / 5')")
                        await check_lock()
                    continue
                if mode == 'migration':
                    await check_lock()
                    assert await js("""document.body.innerText.includes('마음나래 보안 시스템 업데이트') &&
                        !document.body.innerText.includes('나중에 진행') &&
                        document.querySelectorAll('input[type=password]').length === 2 &&
                        document.documentElement.scrollWidth <= innerWidth + 1""")
                    await capture(theme)
                    if theme == 'dark':
                        for field in (0, 1):
                            await js(f"document.querySelectorAll('input[type=password]')[{field}].focus()")
                            await cdp('Input.insertText', text='testpass')
                        await asyncio.sleep(.3)
                        await click('보안 시스템 업데이트')
                        guide = Path(folder) / '마음나래-복구-키.pdf'
                        for _ in range(150):
                            if await js("document.body.innerText.includes('복구 키 PDF 내려받기')"):
                                break
                            await asyncio.sleep(.1)
                        disabled = "[...document.querySelectorAll('button')].find(e=>e.innerText.includes('업데이트 완료')).disabled"
                        assert not guide.exists() and await js(disabled)
                        await click('복구 키 PDF 내려받기')
                        for _ in range(100):
                            if guide.is_file():
                                break
                            await asyncio.sleep(.1)
                        assert await js(disabled)
                        await js("document.querySelector('.q-checkbox').click()")
                        await asyncio.sleep(.3)
                        assert not await js(disabled)
                        assert guide.read_bytes().startswith(b'%PDF-')
                        assert await js('''!document.querySelector('input[type=file]') &&
                            [...document.querySelectorAll('input[type=password]')].every(e=>!e.value && !e.getClientRects().length) &&
                            document.documentElement.scrollWidth <= innerWidth + 1''')
                        await click('업데이트 완료')
                        for _ in range(150):
                            if (Path(folder) / 'screen.db.before-keyslots' / 'previous.db').is_file():
                                break
                            await asyncio.sleep(.1)
                        else:
                            raise AssertionError('Migration did not finish')
                    continue
                if mode == 'restore':
                    await click('파일로 복원')
                    assert await js("!!document.querySelector('.q-dialog input[type=file]')")
                    await click('닫기')
                    await click('Select sample')
                    for _ in range(50):
                        if await js("document.activeElement.type==='password'"):
                            break
                        await asyncio.sleep(.1)
                    assert await js("document.activeElement.type==='password' && !document.activeElement.value")
                    await cdp('Input.insertText', text='synthetic restore password')
                    await asyncio.sleep(.25)
                    await click('백업 내용 확인')
                    for _ in range(80):
                        if await js("document.body.innerText.includes('복원 미리보기')"):
                            break
                        await asyncio.sleep(.1)
                    assert await js("document.body.innerText.includes('현재 마음나래 비밀번호와 복구 키는 그대로 유지됩니다.')")
                    assert await js("document.body.innerText.includes('개인 데이터') && !document.body.innerText.includes('스키마')")
                    await capture(theme)
                    metrics = await js('''(() => {const c=document.querySelector('.q-dialog .q-card'), r=c.getBoundingClientRect();
                        return {overflow:c.scrollWidth>c.clientWidth+1, viewport:r.left>=0 && r.right<=innerWidth,
                        color:getComputedStyle(c).color, background:getComputedStyle(c).backgroundColor};})()''')
                    assert not metrics['overflow'] and metrics['viewport'], metrics
                    await js("document.querySelector('.q-dialog input[type=password]:not([disabled])').focus()")
                    await cdp('Input.dispatchKeyEvent', type='keyDown', key='Tab', code='Tab', windowsVirtualKeyCode=9)
                    await cdp('Input.dispatchKeyEvent', type='keyUp', key='Tab', code='Tab', windowsVirtualKeyCode=9)
                    assert await js("!!document.activeElement.closest('.q-dialog')")
                    print(json.dumps(dict(theme=theme, restore=True, **metrics)), flush=True)
                    await click('닫기')
                    continue
                if mode == 'backup':
                    for advanced in (False, True):
                        label = '개인 데이터' if advanced else '상담 데이터'
                        await click(f'{label} 백업')
                        assert await js("""document.activeElement.type==='password' &&
                            [...document.querySelectorAll('.q-dialog input[type=password]')].every(e=>!e.value) &&
                            !document.body.innerText.includes('백업할 데이터') &&
                            document.querySelectorAll('.q-dialog .q-radio').length===2""")
                        assert await js(f"""document.body.innerText.includes('{label} 백업 생성') &&
                            document.body.innerText.includes('백업 설정 요약 · {label}')""")
                        if not advanced:
                            await capture(theme)
                        await cdp('Input.insertText', text='synthetic cancelled backup password')
                        if advanced:
                            await js("[...document.querySelectorAll('.q-dialog .q-checkbox')].find(e=>e.innerText.includes('복구 키 만들기')).click()")
                            await asyncio.sleep(.3)
                            assert await js("""[...document.querySelectorAll('.q-dialog input[type=password]')]
                                .filter(e=>e.getClientRects().length).length===2""")
                            await js("document.querySelectorAll('.q-dialog input[type=password]')[1].focus()")
                            await cdp('Input.insertText', text='synthetic cancelled backup password')
                            await asyncio.sleep(.3)
                            disabled = "[...document.querySelectorAll('.q-dialog button')].find(e=>e.innerText.includes('부분 백업 생성')).disabled"
                            assert await js(disabled)
                            await click('복구 키 PDF 내려받기')
                            assert await js(disabled)
                            await js("[...document.querySelectorAll('.q-dialog .q-checkbox')].find(e=>e.innerText.includes('저장했습니다')).click()")
                            await asyncio.sleep(.3)
                            assert not await js(disabled)
                            assert any(Path(folder).glob('마음나래-백업-복구-키-*.pdf'))
                        await js("window.previousFocus=document.activeElement")
                        metrics = await js("""(() => {const c=document.querySelector('.q-dialog .q-card'), r=c.getBoundingClientRect();
                            return {overflow:c.scrollWidth>c.clientWidth+1, viewport:r.left>=0 && r.right<=innerWidth,
                            color:getComputedStyle(c).color, background:getComputedStyle(c).backgroundColor};})()""")
                        assert not metrics['overflow'] and metrics['viewport'], metrics
                        await cdp('Input.dispatchKeyEvent', type='keyDown', key='Tab', code='Tab', windowsVirtualKeyCode=9)
                        await cdp('Input.dispatchKeyEvent', type='keyUp', key='Tab', code='Tab', windowsVirtualKeyCode=9)
                        assert await js("document.activeElement!==window.previousFocus && !!document.activeElement.closest('.q-dialog')")
                        print(json.dumps(dict(theme=theme, advanced=advanced, **metrics)), flush=True)
                        await click('닫기')
                    continue
                if theme == 'light':
                    await js("""[...document.querySelectorAll('.q-expansion-item .q-item')]
                        .find(e=>e.innerText.includes('상세 보안 설정')).click()""")
                    await asyncio.sleep(.4)
                for label in ('비밀번호 변경', '복구 키 만들기', '비밀번호를 잊으셨나요?', '암호화 키 교체(보안 강화)'):
                    await click(label)
                    active = await js("document.activeElement.tagName")
                    assert active == 'INPUT', (label, 'initial focus', active)
                    assert await js("document.activeElement.value === ''"), (theme, label, 'reopened input must be empty')
                    if label.startswith('암호화'):
                        assert await js("""[...document.querySelectorAll('.q-dialog input[type=password]')]
                            .filter(e=>e.getClientRects().length).length===3""")
                    if label == '복구 키 만들기':
                        await cdp('Input.dispatchKeyEvent', type='keyDown', key='a', code='KeyA', modifiers=2, windowsVirtualKeyCode=65)
                        await cdp('Input.dispatchKeyEvent', type='keyUp', key='a', code='KeyA', modifiers=2, windowsVirtualKeyCode=65)
                        await cdp('Input.insertText', text='synthetic screen password')
                        assert await js("document.activeElement.value==='synthetic screen password'"), 'credential input'
                        await asyncio.sleep(.3)
                        await click('복구 키 PDF 받기')
                        for _ in range(100):
                            if await js("document.body.innerText.includes('보관 확인 및 등록')"):
                                break
                            await asyncio.sleep(.1)
                        assert await js("document.body.innerText.includes('보관 확인 및 등록')"), 'enrollment did not advance'
                    assert not await js("!!document.querySelector('.q-dialog input[type=file]')")
                    metrics = await js("""(() => {const card=document.querySelector('.q-dialog .q-card');
                        const r=card.getBoundingClientRect();
                        return {overflow:card.scrollWidth>card.clientWidth+1,
                            viewport:r.left>=0 && r.right<=innerWidth,
                            color:getComputedStyle(card).color, background:getComputedStyle(card).backgroundColor};})()""")
                    assert not metrics['overflow'] and metrics['viewport'], (theme, label, metrics)
                    if label != '복구 키 만들기':
                        await cdp('Input.insertText', text='synthetic cancelled input')
                    # Tab must move focus and stay within the modal.
                    before = await js('document.activeElement.outerHTML')
                    await cdp('Input.dispatchKeyEvent', type='keyDown', key='Tab', code='Tab', windowsVirtualKeyCode=9)
                    await cdp('Input.dispatchKeyEvent', type='keyUp', key='Tab', code='Tab', windowsVirtualKeyCode=9)
                    assert await js("!!document.activeElement.closest('.q-dialog')")
                    assert before != await js('document.activeElement.outerHTML')
                    results.append(dict(theme=theme, dialog=label, **metrics))
                    print(json.dumps(results[-1], ensure_ascii=False), flush=True)
                    await click('취소')
                    assert await js("[...document.querySelectorAll('.q-dialog input')].every(e=>!e.value)")


def main():
    mode = next((name for name in ('restore', 'backup', 'migration', 'onboarding') if '--' + name in sys.argv), 'keyslots')
    chrome = Path(os.environ.get('PROGRAMFILES', 'C:/Program Files')) / 'Google/Chrome/Application/chrome.exe'
    if sys.platform == 'darwin':
        chrome = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
    if not chrome.is_file():
        raise SystemExit('Chrome is required for this optional screen check')
    with TemporaryDirectory(prefix='heartwings-screen-') as folder:
        port, debug = free_port(), free_port()
        children = []
        with open(Path(folder) / 'process.log', 'w', encoding='utf-8') as log:
            try:
                flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
                children.append(subprocess.Popen([sys.executable, __file__, '--serve', folder, str(port), mode],
                    cwd=ROOT, stdout=log, stderr=log, creationflags=flags))
                children.append(subprocess.Popen([str(chrome), '--headless=new', '--disable-gpu', '--no-first-run',
                    '--no-default-browser-check', f'--remote-debugging-port={debug}',
                    f'--user-data-dir={Path(folder) / "profile"}', 'about:blank'],
                    stdout=log, stderr=log, creationflags=flags))
                asyncio.run(check(folder, port, debug, mode))
            finally:
                for child in reversed(children):
                    child.terminate()
                    child.wait(timeout=15)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == '--serve':
        serve(*sys.argv[2:])
    else:
        main()
