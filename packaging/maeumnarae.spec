# 각 대상 OS/CPU의 가상환경에서 빌드한다. 사용자 DB/로그는 절대 포함하지 않는다.
import os
import platform
import sys
import runpy
from pathlib import Path

import nicegui
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, copy_metadata

root = Path(SPECPATH).parent
_, app_version = runpy.run_path(str(root / 'scripts/build_desktop.py'))['windows_metadata']()
runpy.run_path(str(root / 'packaging' / 'verify_certifi.py'), run_name='__main__')
app_icon = root / 'resources' / 'icons' / ('icon.icns' if sys.platform == 'darwin' else 'icon.ico')
datas = [(str(Path(nicegui.__file__).parent), 'nicegui')]
datas += runpy.run_path(str(root / 'maeumnarae/core/google_client.py'))['bundle_data'](workpath)
resource_data = runpy.run_path(str(root / 'packaging/release_sources.py'))['resource_data']
datas += resource_data(root)
datas += resource_data(root, 'website/privacy')
datas += [(str(root / 'LICENSE'), '.')]
datas += [(str(root / 'maeumnarae/views/calendar/fullcalendar.js'), 'maeumnarae/views/calendar')]
map_views = 'maeumnarae/views/journals/case_management'
datas += [(str(root / map_views / 'relationship_x6.js'), map_views)]
datas += collect_data_files('webview')
datas += collect_data_files('holidays')
datas += copy_metadata('holidays')
datas += collect_data_files('tzdata')
datas += copy_metadata('icalendar') + copy_metadata('recurring-ical-events') + copy_metadata('x-wr-timezone')
datas += copy_metadata('nicegui') + copy_metadata('pywebview')
datas += copy_metadata('sqlcipher3') + copy_metadata('python-calamine')
datas += collect_data_files('pypdfium2') + collect_data_files('pypdfium2_raw')
datas += copy_metadata('pypdfium2')
binaries = collect_dynamic_libs('sqlcipher3') + collect_dynamic_libs('pypdfium2_raw')
binaries += collect_dynamic_libs('sherpa_onnx')
binaries += collect_dynamic_libs('llama_cpp')
# Vulkan 로더를 시스템 필수 의존성으로 묶지 않고 GPU를 사용할 때만 로드한다.
vulkan = runpy.run_path(str(root / 'packaging' / 'llama_vulkan.py'))['prepare'](root / 'build' / 'llama-vulkan')
if vulkan:
    binaries = [(src, dst) for src, dst in binaries if Path(src).name != vulkan.name]
    datas.append((str(vulkan), 'llama_cpp/lib'))
datas += copy_metadata('llama-cpp-python') + copy_metadata('diskcache')
if sys.platform != 'darwin' or (platform.machine() == 'arm64' and int(platform.release().split('.')[0]) >= 23):
    from onnxruntime_ep_webgpu import get_library_path
    # Keep the provider next to its Python helper. Do not redistribute the
    # preview Agility SDK, SDK layers, or shader compiler from the Windows wheel.
    binaries.append((get_library_path(), 'onnxruntime_ep_webgpu'))
    for package in ('onnxruntime', 'onnxruntime-ep-webgpu', 'kaldi-native-fbank'):
        datas += copy_metadata(package)
for package in ('sherpa-onnx', 'sherpa-onnx-core', 'av', 'numpy'):
    datas += copy_metadata(package)
hidden = ['sqlcipher3.dbapi2', 'sqlcipher3._sqlite3', 'webview', 'webview.dom',
          'nicegui.native.native_mode', 'multiprocessing', 'uvicorn.logging']
if sys.platform == 'darwin':
    hidden += ['webview.platforms.cocoa', 'AppKit', 'Foundation', 'WebKit', 'objc', 'Quartz', 'Security']
elif sys.platform == 'win32':
    hidden += ['webview.platforms.winforms', 'webview.platforms.edgechromium']
else:
    hidden += ['webview.platforms.gtk', 'gi']

a = Analysis([str(root / 'main.py')], pathex=[str(root)], datas=datas, binaries=binaries,
             hiddenimports=hidden, excludes=['pytest', 'playwright', 'nicegui.testing'])
pyz = PYZ(a.pure)
splash_targets = []
splash_binaries = []
if sys.platform == 'win32' and os.environ.get('MAEUMNARAE_SKIP_SPLASH') != '1':
    splash = Splash(str(root / 'resources' / 'icons' / 'splash.png'),
                    binaries=a.binaries, datas=a.datas, text_pos=None,
                    minify_script=True, always_on_top=False)
    splash_targets = [splash]
    splash_binaries = splash.binaries
exe = EXE(pyz, a.scripts, *splash_targets, [], exclude_binaries=True, name='maeumnarae', console=False,
          argv_emulation=False, target_arch=None, codesign_identity=None, icon=str(app_icon))
coll = COLLECT(exe, a.binaries, a.datas, splash_binaries, name='maeumnarae')
if sys.platform == 'darwin':
    app = BUNDLE(coll, name='마음나래.app', bundle_identifier='org.maeumnarae.desktop',
                 icon=str(app_icon),
                 info_plist={'CFBundleName': '마음나래', 'CFBundleDisplayName': '마음나래',
                             'CFBundleShortVersionString': app_version, 'CFBundleVersion': app_version,
                             'NSHighResolutionCapable': True})
