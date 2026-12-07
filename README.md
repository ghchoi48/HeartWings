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

### DB 백업 관리

설정의 **데이터·백업 → 백업·복원 → 이 컴퓨터에 보관된 백업**에서 각 열의 백업 버튼은
선택한 범위의 암호화 백업을 데이터 폴더의 `backups/`에 보관합니다. 다운로드는 요청하지 않습니다.
목록에서 생성 사유·시각·크기·버전과
생성 시 검증 상태를 확인하고, 다시 내보내거나 확인 후 삭제할 수 있습니다.
다운로드 요청은 실제 저장 완료를 뜻하지 않으므로 다운로드 폴더를 확인하세요.

업데이트·전체 복원·부분 복원 전 안전 백업도 같은 목록에 표시됩니다. 관리 정보는
DB 밖의 JSON 파일에 기록하므로 DB 복원 후에도 유지됩니다. 비밀번호와 상담 내용은
이 파일에 기록하지 않습니다. 기존 백업은 확인할 수 없는 생성 시각·버전·검증 상태를
추정하지 않습니다. 생성 시 검증 표시는 현재 파일을 다시 검사했다는 뜻은 아닙니다.

현재 앱의 전체 백업과 새 부분 백업(v3)의 내보내기·업로드 복원 한도는 512MB입니다. 이를 초과하는 수동 전체 백업은
다운로드하지 않으며, 자동 백업과 업데이트·복원 전 안전 백업은 크기와 관계없이
생성하되 지원 범위 밖이라고 표시합니다. 백업에는 백업 당시 비밀번호가 필요합니다.
구형 부분 백업(v1/v2)은 기존 256MB 한도로 계속 읽을 수 있습니다. 구형 부분 백업의
JSON 데이터는 호환 경로에서 메모리에 해석하므로 새 형식보다 메모리를 더 사용할 수 있습니다.
새 부분 백업(v3)은 행 단위로 처리하며 이전 앱 버전에서는 열 수 없습니다.

복원은 **파일 선택 → 검사·미리보기 → 최종 확인 → 복원** 순서로 진행합니다. 목록의
**복원** 버튼으로 보관 파일을 선택할 수도 있습니다. 미리보기에서 데이터 개수·용량,
교체·유지 범위와 복원 후 비밀번호를 확인하세요. 전체 복원은 백업 당시 비밀번호로,
부분 복원은 현재 비밀번호로 다시 엽니다. 검사 이후 현재 DB가 바뀌면 다시 검사해야 합니다.
검사한 암호화 임시 사본의 해시를 최종 확인하여 원본 파일이 바뀌어도 다른 파일을 적용하지 않습니다.

백업 전용 업로드는 제한된 크기의 버퍼와 비공개 임시 파일을 사용하고 다운로드는
파일 응답으로 전송합니다. 일반 첨부파일 업로드의 메모리 처리·256MB 총량 제한은 유지합니다.
작업 단계와 취소 버튼이 표시되며, 실제 DB 교체·부분 복원 트랜잭션에 들어가면 취소할 수
없습니다. 임시 사본은 취소·실패·화면 종료·다운로드 완료 후 정리합니다. 다운로드를 시작하지
않은 사본은 15분 후 만료됩니다. 비정상 종료 후에는 다음 DB 열기에서 운영체제 잠금이 풀린
앱 작업 폴더만 정리합니다. 저장 공간 확인은 사전 점검이며, 작업 중 공간이 소진되면 오류를 표시합니다.

자동 백업은 기본으로 켜져 있으며 최근 7개를 보관합니다. DB 관리에서 사용 여부와
보관 개수(1~30개)는 변경 즉시 저장됩니다. 자동 백업을 끄면 보관 개수와 확인·재시도 버튼이 비활성화됩니다. 잠금 해제 후 화면이 열릴 때와 이후 1분마다
필요 여부를 확인하며, DB·WAL 파일에 변경이 있으면 시스템의 현지 날짜 기준으로 하루
한 번 백업합니다. 파일 교체·체크포인트 등의 유지보수도 변경으로 간주할 수 있습니다.
DB가 잠겨 있거나 앱이 종료된 동안에는 실행하지 않으며 다음 사용 시 다시 확인합니다.
비밀번호는 별도로 저장하지 않습니다.

새 백업의 저장·검증과 실행 기록 저장이 성공한 뒤 해당 DB의 자동 백업만 정리합니다.
수동·업데이트 전·복원 전 백업, 다른 DB의 백업, 관리 정보를 확인할 수 없는 파일은
자동 삭제하지 않습니다. 보관 개수를 줄여도 설정 저장 즉시 삭제하지 않습니다.
최신 자동 백업 파일이 없어지거나 변경되면 하루 한 번 조건의 예외로 다시 생성합니다.

실패하면 마지막 성공 시점을 유지하고 15분 후 재시도합니다. DB 관리에서 실패 사유와
다음 재시도 시각을 확인하거나 **자동 백업 확인·재시도**를 누를 수 있습니다. 백업은
성공했지만 오래된 파일 정리에 실패한 경우에는 새 백업을 중복 생성하지 않고 정리를
재시도합니다. 설정·실행 기록은 DB별로 분리하여 앱 재시작과 DB 복원 후에도 유지합니다.

**설정 → 데이터·백업**의 보관된 백업은 개인 데이터·상담 데이터·전체 DB의 세 열로 표시됩니다.
개인·상담 데이터 백업도 이 컴퓨터에 보관되며 각 목록에서 복원하거나 내보낼 수 있습니다.
외부 장치에 보관하려면 원하는 백업의 **내보내기**를 누른 뒤 다운로드한 파일을 USB나 외장
장치로 옮기세요. 외부 폴더 전용 설정과 자동 복사는 사용하지 않으며, 기존 외부 사본은 보존합니다.

**백업 복구 점검**에서 로컬 또는 외부에 보관한 전체·부분 백업 파일과 해당 비밀번호를 입력하면
암호화 임시 DB의 복원·버전 이전·무결성을 검사합니다. 현재 DB와 원본 백업은 변경하지 않습니다.
마지막 점검 시각·앱 버전·성공 여부·실패 사유를 기록하며, 성공은 점검 당시의 파일에 대한 결과입니다.
원본 DB가 없는 새 설치에서는 첫 실행의 **백업으로 복원하기**로 전체 DB 백업을 선택하고
미리보기를 확인한 뒤 복원하세요. 검사 후 DB 파일이 새로 생기면 덮어쓰지 않고 중단합니다.
복원 후에는 백업 당시 비밀번호로 다시 엽니다.

백업 변경 후에는 다음 테스트를 실행합니다. 임시 DB만 사용합니다.

```sh
python -m unittest discover -s tests -p 'test_backup*.py'
python -m unittest discover -s tests -p 'test_automatic_backup*.py'
python -m unittest discover -s tests -p 'test_update_backup.py'
python -m unittest discover -s tests -p 'test_external_backup.py'
python -m unittest discover -s tests -p 'test_recovery_check.py'
```

대용량 검증은 macOS/Linux에서 별도로 실행합니다. 약 509MiB의 합성 녹음 DB로 전체·부분
백업과 복원을 수행하며 512MB 초과 거부와 추가 최대 RSS 256MiB 미만을 검사합니다.

```sh
RUN_LARGE_BACKUP_TESTS=1 python -m unittest discover -s tests -p 'test_backup_files_large.py'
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
