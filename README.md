# 마음나래 · HeartWings

마음나래는 학생별 상담 기록과 일정, 통계를 관리하는 학교 상담용 데스크톱 앱입니다. 화면은 Python과 NiceGUI로 구성하고, 상담 기록과 첨부파일은 사용자 컴퓨터의 SQLCipher 데이터베이스(DB)에 저장합니다. 소스에서 바로 실행해 화면과 기능을 수정한 뒤, PyInstaller로 내 운영체제에서 쓸 실행 파일을 만들 수 있습니다.

완성된 앱의 다운로드와 사용법은 [마음나래 홈페이지](https://ghchoi48.github.io/HeartWings/)에서 볼 수 있습니다.

## 1. 개발 환경 준비하기

Git과 Python 3.14를 준비하고 저장소를 내려받습니다. 이후 명령은 모두 저장소 최상위 폴더에서 실행합니다.

```sh
git clone https://github.com/ghchoi48/HeartWings.git
cd HeartWings
```

**Windows PowerShell**에서는 Tcl/Tk가 포함된 x64 Python으로 가상환경을 만듭니다. 데스크톱 창을 열려면 WebView2 Runtime이 필요합니다.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS · Linux**에서는 다음과 같이 가상환경을 만듭니다. Linux에서 데스크톱 창을 사용하려면 GTK 3, PyGObject, WebKit2GTK가 필요합니다.

```sh
python3.14 -m venv .venv
source .venv/bin/activate
```

가상환경에서 실행에 필요한 패키지를 설치합니다. `requirements/desktop.txt`에는 공통 패키지 목록인 `requirements/base.txt`와 데스크톱 창을 띄우는 pywebview가 포함되어 있습니다.

```sh
python -m pip install -r requirements/desktop.txt
```

설치 중 `sqlcipher3` 컴파일 오류가 발생하면 현재 Python 버전·운영체제·CPU에 맞는 wheel이 있는지 확인하세요. 소스에서 컴파일하려면 SQLCipher 헤더와 라이브러리, C 컴파일러가 필요합니다. [운영체제별 빌드 환경](BUILDING.md)

## 2. 개발용 DB로 실행하기

다음 명령은 저장소 안의 `dev.db`를 사용합니다. 처음 열면 4글자 이상의 DB 비밀번호와 학교 정보를 입력하세요. 가상의 학생과 상담 일지를 하나 등록해 두면 코드를 바꾼 뒤 같은 기록으로 동작을 확인할 수 있습니다.

```sh
python main.py --browser --db ./dev.db
```

브라우저 주소는 `http://127.0.0.1:8080`입니다. 소스에서 브라우저 모드로 실행하면 Python 파일을 저장할 때 앱이 자동으로 다시 로드됩니다. 포트를 바꾸려면 실행 명령에 `--port 8081`을 추가하세요.

데스크톱 창에서도 확인하려면 터미널에서 `Ctrl+C`로 앱을 종료하고 같은 DB로 다시 실행합니다.

```sh
python main.py --db ./dev.db
```

`--db`를 생략하면 설치본과 같은 사용자 데이터 폴더의 기본 DB를 엽니다. 수정본을 시험할 때는 개발용 DB 경로를 계속 지정하세요.

## 3. 코드 수정하고 확인하기

첫 수정으로 홈 화면의 메모 안내 문구를 바꿔 보세요. 브라우저 모드에서 홈에 메모 위젯을 추가하고, [memo.py](maeumnarae/widgets/memo.py)의 `rich_text_editor`에 전달하는 `placeholder` 값을 수정합니다. 파일을 저장한 뒤 빈 메모에 새 문구가 표시되는지 확인하세요.

| 바꾸려는 부분 | 먼저 열어 볼 곳 |
| --- | --- |
| 학생 목록, 상담 일지, 캘린더 화면 | [views/](maeumnarae/views/) 아래의 `students/`, `journals/`, `calendar/` |
| 홈 위젯의 내용과 배치 | [widgets/](maeumnarae/widgets/)와 [views/home/](maeumnarae/views/home/) |
| 학생·일지의 조회 및 저장 | [repositories/](maeumnarae/repositories/) 아래의 기능별 모듈 |
| 명부 가져오기, PDF 내보내기, 학교 정보 연동 | [services/](maeumnarae/services/) 아래의 `students/`, `reports/`, `school/` |
| 암호화 DB 초기화와 앱 실행 옵션 | [database.py](maeumnarae/core/database.py)와 [application.py](maeumnarae/application.py) |

울산형 상담기록 XLSB 가져오기 코드를 수정했다면 다음 회귀 테스트로 저장소에 포함된 합성 자료의 변환 결과를 확인할 수 있습니다.

```sh
python -m unittest discover -s tests -p test_calamine_xlsb.py
```

## 4. 수정본 빌드하기

실행할 컴퓨터와 같은 운영체제·CPU 환경에서 빌드합니다. Windows 설치 프로그램을 만들려면 Inno Setup 6.3 이상을 설치하고, `ISCC.exe`를 PATH에 추가하거나 `ISCC_PATH`에 실행 파일의 전체 경로를 지정하세요.

```sh
python -m pip install -r requirements/build.txt
python -m pip install setuptools
python scripts/build_desktop.py
```

빌드가 끝나면 아래 명령으로 같은 개발용 DB를 열어 수정한 기능을 확인하세요. Windows에서는 실행 파일과 함께 생성된 `dist/maeumnarae/` 폴더 전체가 필요합니다.

| 운영체제 | 저장소 최상위 폴더에서 빌드한 앱 실행 |
| --- | --- |
| Windows PowerShell | `& .\dist\maeumnarae\maeumnarae.exe --db .\dev.db` |
| macOS | `./dist/마음나래.app/Contents/MacOS/maeumnarae --db ./dev.db` |
| Linux | `./dist/maeumnarae/maeumnarae --db ./dev.db` |

배포용 파일은 `dist/release/`에 생성됩니다. 수정본을 배포할 때는 해당 빌드의 설치 파일 또는 앱 압축 파일, 소스 ZIP, 해시를 기록한 `*-release.json`을 함께 제공하세요. 릴리스 소스로 같은 환경을 구성하는 방법과 패키지 검증 명령은 [빌드 안내](BUILDING.md)에 있습니다.

## 라이선스와 문의

마음나래 소스에는 [MIT 라이선스](LICENSE)가 적용됩니다. 수정본에 포함하는 라이브러리와 글꼴의 배포 조건은 [서드파티 라이선스 목록](resources/licenses/README.md)과 [고지 및 소스 안내](resources/licenses/THIRD_PARTY_NOTICES.md)에서 확인하세요.

빌드 오류를 제보할 때는 운영체제·CPU, Python 버전, 실행한 명령과 오류 메시지를 함께 알려주세요. 문의는 ghchoi48@aiep.gbe.kr 또는 [GitHub Issues](https://github.com/ghchoi48/HeartWings/issues)로 받습니다.
