"""DB와 독립적인 기기별 화면 설정 및 테마 적용."""

import json
import logging
from collections.abc import Callable
from pathlib import Path

from nicegui import ui

from maeumnarae.core.colors import contrasting_text_color, normalize_color
from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.core.settings_store import SettingsStore
from maeumnarae.core.desktop import update_native_icon, update_native_zoom
from maeumnarae.core.app_fonts import FONTS, FONT_FAMILIES, font_face_css

MODES = {'auto': '자동 (기본값)', 'dark': '다크', 'light': '라이트'}
ZOOM_LEVELS = range(75, 141, 5)

DEFAULT_PRIMARY = '#076A62'
PRIMARY_PRESETS = {
    '마음나래': DEFAULT_PRIMARY, 'Wee Green': '#349E49',
    '청록': '#24756b', '파랑': '#3875f6', '보라': '#5f43ce',
    '장미': '#be185d',
}


class DisplaySettings:
    def __init__(self, path: Path | None = None):
        self.path = path
        self.store = SettingsStore(path)
        self.values = {'mode': 'auto', 'zoom': 100, 'font': 'NotoSansKR-VariableFont_wght.ttf', 'primary': DEFAULT_PRIMARY}
        if path and path.exists():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if isinstance(data, dict):
                    if color := normalize_color(data.get('primary')):
                        self.values['primary'] = color
                    if data.get('mode') in MODES:
                        self.values['mode'] = data['mode']
                    if type(data.get('zoom')) is int and data['zoom'] in ZOOM_LEVELS:
                        self.values['zoom'] = data['zoom']
                    elif 'zoom' not in data and type(data.get('size')) is int and 12 <= data['size'] <= 22:
                        self.values['zoom'] = round(data['size'] / 16 * 100 / ZOOM_LEVELS.step) * ZOOM_LEVELS.step
                    if data.get('font') in FONTS:
                        self.values['font'] = data['font']
            except (OSError, ValueError, TypeError):
                logging.getLogger(__name__).warning('화면 설정을 읽을 수 없어 기본값을 사용합니다.')
        self.dark_mode = None
        self.primary_listeners: list[Callable[[str], None]] = []

    def lock_title(self, database: Path) -> str:
        """같은 경로의 DB가 교체되면 이전 학교명을 표시하지 않는다."""
        try:
            entry = self.store.read().get(f'lock_title:{database.name}')
            if isinstance(entry, dict) and entry.get('file_id') == database.stat().st_ino:
                title = entry.get('title')
                if isinstance(title, str) and len(title) <= 120:
                    return title
        except (OSError, ValueError):
            logging.getLogger(__name__).warning('잠금 화면의 기관명을 읽을 수 없습니다.')
        return ''

    def save_lock_title(self, database: Path, title: str) -> None:
        try:
            if self.lock_title(database) != title:
                entry = {'file_id': database.stat().st_ino, 'title': title}
                self.store.update(lambda data: data.update({f'lock_title:{database.name}': entry}))
        except (OSError, ValueError):
            logging.getLogger(__name__).warning('잠금 화면의 기관명을 저장할 수 없습니다.')

    def install(self) -> None:
        ui.add_css(font_face_css())
        self.dark_mode = ui.dark_mode({'auto': None, 'dark': True, 'light': False}[self.values['mode']])
        palette = (RESOURCE_ROOT / 'workspace-palette.js').read_text(encoding='utf-8')
        ui.add_head_html(f'<script>{palette}</script>')
        ui.add_css(RESOURCE_ROOT / 'workspace.css')
        ui.add_css(RESOURCE_ROOT / 'inputs.css')
        ui.add_css(RESOURCE_ROOT / 'roster.css')
        ui.on('app_theme_changed', lambda e: update_native_icon(e.args is True))
        ui.run_javascript('''
            (() => {
                window.appThemeObserver?.disconnect();
                let previous;
                const update = () => {
                    const dark = document.body.classList.contains('body--dark');
                    const name = dark ? 'icon-dark' : 'icon';
                    document.querySelectorAll('link[rel~="icon"]').forEach(link => {
                        link.href = '/app-assets/' + name + '.ico';
                    });
                    document.querySelectorAll('.app-logo img').forEach(img => {
                        img.src = '/app-assets/' + (dark ? 'logo-dark.png' : 'logo.png');
                    });
                    if (previous !== dark) {
                        emitEvent('app_theme_changed', dark);
                        previous = dark;
                    }
                };
                window.appThemeObserver = new MutationObserver(update);
                window.appThemeObserver.observe(document.body, {attributes: true, attributeFilter: ['class']});
                update();
            })();
        ''')
        self.apply_typography()
        self.apply_zoom()
        self.apply_primary()

    def apply_primary(self) -> None:
        color = self.values['primary']
        ui.colors(primary=color)
        text_color = contrasting_text_color(color)
        ui.run_javascript(f'applyWorkspaceTheme({json.dumps(color)}, {json.dumps(text_color)})')
        for listener in self.primary_listeners:
            listener(color)

    def apply_typography(self) -> None:
        ui.run_javascript(
            f'document.documentElement.style.setProperty("--app-font", '
            f'{json.dumps(FONT_FAMILIES[self.values["font"]])});'
        )

    def apply_zoom(self) -> None:
        factor = self.values['zoom'] / 100
        if not update_native_zoom(factor):
            ui.run_javascript(
                f'document.documentElement.style.setProperty("--app-zoom", "{factor}");'
                'window.dispatchEvent(new Event("resize"));'
            )

    def change(self, key: str, value) -> None:
        if key == 'primary' and (color := normalize_color(value)):
            self.values[key] = color
            self.apply_primary()
        elif key == 'mode' and value in MODES:
            self.values[key] = value
            if self.dark_mode is not None:
                self.dark_mode.value = {'auto': None, 'dark': True, 'light': False}[value]
        elif key == 'font' and value in FONTS:
            self.values[key] = value
            self.apply_typography()
        elif key == 'zoom' and isinstance(value, (int, float)) and value in ZOOM_LEVELS:
            self.values[key] = int(value)
            self.apply_zoom()
        else:
            return
        if self.path:
            try:
                self.store.update(lambda data: data.update({key: self.values[key]}))
            except (OSError, ValueError):
                ui.notify('화면에는 적용했지만 설정을 저장하지 못했습니다. 저장 폴더의 권한을 확인해 주세요.', type='negative')

    def build_controls(self) -> None:
        ui.select(MODES, label='화면 모드', value=self.values['mode'],
                  on_change=lambda e: self.change('mode', e.value)).props(
            'outlined hint="자동 모드는 기기의 화면 모드를 따릅니다."').classes('w-full')
        ui.select(FONTS, label='폰트 설정', value=self.values['font'],
                  on_change=lambda e: self.change('font', e.value)).props(
            'outlined hint="앱에 포함된 글꼴을 사용합니다."').classes('w-full')
        with ui.column().classes('w-full gap-1'):
            with ui.row().classes('w-full items-center justify-between'):
                ui.label('화면 배율').classes('field-caption')
                zoom_label = ui.label(f'{self.values["zoom"]}%').classes('slider-value')

            slider = ui.slider(min=ZOOM_LEVELS[0], max=ZOOM_LEVELS[-1], step=ZOOM_LEVELS.step,
                               value=self.values['zoom'],
                               on_change=lambda e: zoom_label.set_text(f'{e.value:g}%')).props(
                'aria-label="화면 배율" track-size=6px thumb-size=20px').classes('field-slider')
            # 드래그 중 슬라이더 자체가 움직이지 않도록 놓을 때 적용한다.
            slider.on('change', lambda e: self.change('zoom', e.args))
            ui.label(f'축소 {ZOOM_LEVELS[0]}% · 기본 100% · 확대 {ZOOM_LEVELS[-1]}%').classes('text-sm text-slate-500')
        self._color_control()
        ui.label('변경 사항은 즉시 적용되고 자동으로 저장됩니다.').classes('text-sm text-slate-500')

    def _color_control(self):
        buttons = {}

        def show_color(color: str):
            code.error = None
            code.value = color.upper()
            picker.set_color(color)
            for preset, button in buttons.items():
                selected = preset.lower() == color.lower()
                button.set_icon('check' if selected else None)
                button.props['aria-pressed'] = str(selected).lower()

        def pick_color(value):
            color = normalize_color(value)
            if color is None:
                code.error = '#076A62처럼 색상 코드를 입력하세요.'
                return
            if color != self.values['primary'].lower():
                self.change('primary', color)
            show_color(color)

        with ui.column().classes('w-full color-control'):
            with ui.row().classes('w-full items-end'):
                code = ui.input('기본 색상', placeholder='#076A62').props(
                    'outlined maxlength=7 spellcheck=false').classes('grow min-w-40')
                code.on('keydown.enter', lambda: pick_color(code.value))
                code.on('blur', lambda: pick_color(code.value))
                with ui.button('색상 선택', icon='palette').classes('color-preview'):
                    picker = ui.color_picker(on_pick=lambda e: pick_color(e.color))
                    picker.q_color.props('format-model=hex')
            with ui.element('div').classes('swatch-list'):
                for name, color in PRIMARY_PRESETS.items():
                    with ui.column().classes('items-center gap-2'):
                        buttons[color] = ui.button(color=None, on_click=lambda color=color: pick_color(color)).props(
                            f'round aria-label="기본 색상 {name}"').style(
                            f'background-color: {color}; color: {contrasting_text_color(color)};')
                        ui.label(name).classes('text-sm')
            ui.label('버튼과 선택한 항목, 화면 배경에 적용됩니다. 글자색은 배경에 맞춰 조절됩니다.').classes('text-sm text-slate-500')
            show_color(self.values['primary'])
