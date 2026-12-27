# 1단계 CLI 배포용. 각 대상 OS/CPU에서 별도 빌드한다.
from pathlib import Path
import runpy
from PyInstaller.utils.hooks import collect_all, copy_metadata

root = Path(SPECPATH).parent
runpy.run_path(str(root / 'packaging' / 'verify_certifi.py'), run_name='__main__')
data, binaries, hidden = collect_all('sqlcipher3')
resource_data = runpy.run_path(str(root / 'packaging/release_sources.py'))['resource_data']
data += [(str(root / 'resources' / 'icons' / 'logo.png'), 'resources/icons')]
data += resource_data(root, 'resources/fonts/SpoqaHanSansNeo')
data += resource_data(root, 'resources/licenses')
model_data, model_binaries, model_hidden = collect_all('pydantic')
a = Analysis(
    [str(root / 'init_db.py')], pathex=[str(root)],
    binaries=binaries + model_binaries,
    datas=data + model_data + copy_metadata('python-calamine') + [(str(root / 'LICENSE'), '.')],
    hiddenimports=hidden + model_hidden + [
        'sqlcipher3.dbapi2', 'sqlcipher3._sqlite3',
        'maeumnarae.repositories.students.student_repo', 'maeumnarae.repositories.journals.counseling_repo',
    ],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True,
          name='maeumnarae-data', console=True)
coll = COLLECT(exe, a.binaries, a.datas, name='maeumnarae-data')
