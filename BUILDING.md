# 마음나래 개발 및 빌드 가이드

소스에서 화면과 기능을 확인하려면 [개발용 실행](#개발용-실행)까지 진행하세요. 배포 파일을 만들려면 이어서 테스트와 패키징을 진행합니다. 완성된 Windows 앱의 설치와 사용법은 [README](README.md)에 있습니다.

## 소스 준비

**저장소에서 개발할 때**는 Git으로 소스를 내려받습니다.

```sh
git clone https://github.com/ghchoi48/HeartWings.git
cd HeartWings
```

**특정 릴리스를 다시 빌드할 때**는 해당 운영체제와 CPU에 맞는 `*-sources.zip`을 빈 폴더에 풀고 그 폴더로 이동합니다. Git은 필요 없습니다. ZIP 안의 `release/build-environment.json`에서 Python 버전, 운영체제, CPU와 네이티브 라이브러리 정보를 먼저 확인하세요.

이후 명령은 모두 `main.py`가 있는 폴더에서 실행합니다.

## 운영체제와 가상환경 준비

저장소에서 시작할 때는 Python 3.14를 권장합니다. [빌드 스크립트](scripts/build_desktop.py)는 실행 중인 운영체제와 CPU에 맞춰 패키지를 만듭니다. 여러 플랫폼에 배포하려면 각 환경에서 별도로 빌드하세요.

| 환경 | 실행 및 패키징에 필요한 항목 |
| --- | --- |
| Windows x64 | Tcl/Tk를 포함한 x64 Python과 WebView2 Runtime. 설치 파일을 만들려면 Inno Setup 6.3 이상이 필요합니다. |
| macOS | 대상 CPU에 맞는 Python. DMG 생성 시 `hdiutil`로 이미지를 마운트하고 AppleScript로 Finder 창을 설정하므로 로그인한 데스크톱에서 실행합니다. |
| Linux | 데스크톱 창에 GTK 3, PyGObject, WebKit2GTK가 필요합니다. 배포판에 맞는 개발 패키지와 컴파일 도구를 준비하세요. |

**Windows PowerShell**

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS · Linux**

```sh
python3.14 -m venv .venv
source .venv/bin/activate
```

### 의존성 설치

아래에서 목적에 맞는 **한 가지**를 선택합니다. 배포용으로는 새 가상환경을 사용하세요. 빌드 스크립트는 현재 환경에서 조회되는 모든 Python 패키지 버전을 기록합니다.

| 목적 | 가상환경에서 실행할 명령 |
| --- | --- |
| 저장소에서 앱 실행과 테스트 | `python -m pip install -r requirements/desktop.txt` |
| 저장소에서 실행 파일까지 빌드 | `python -m pip install -r requirements/build.txt setuptools` |
| 릴리스 소스 ZIP에서 환경 재구성 | `python -m pip install -r release/requirements-rebuild.txt` |

[build.txt](requirements/build.txt)는 [desktop.txt](requirements/desktop.txt)와 PyInstaller를, `desktop.txt`는 [base.txt](requirements/base.txt)와 pywebview를 포함합니다. 릴리스 ZIP의 패키지 목록은 해당 빌드 환경 전용입니다. 패키지 다운로드에는 인터넷 연결이 필요하며 시스템 라이브러리와 설치 도구는 별도로 준비합니다.

- `sqlcipher3` 설치 중 컴파일 오류가 나면 Python 버전·OS·CPU에 맞는 wheel이 있는지 확인하세요. 직접 컴파일하려면 SQLCipher 헤더와 라이브러리, C 컴파일러가 필요합니다.
- Linux에서 GTK 모듈을 찾지 못하면 시스템 의존성을 먼저 확인한 뒤 가상환경에 `python -m pip install 'pywebview[gtk]'`로 GTK 지원을 설치하세요.

### 로컬 언어 모델

**설정 → AI → 언어 모델(LLM) → 언어 모델 가속**에서 자동(권장), GPU, CPU를 선택합니다. 자동은 GPU 사용이 불가능하거나 모델 로딩·생성 도중 가속 오류가 나면 CPU로 전환합니다. GPU를 직접 선택하면 실패 시 안내합니다. 설정은 음성 인식과 별개이며 채팅과 일지 초안에 함께 적용됩니다.

- Apple Silicon에서는 [requirements/base.txt](requirements/base.txt)가 llama-cpp-python 0.3.35를 소스에서 빌드합니다. Xcode 명령줄 도구가 필요합니다. 이 버전의 macOS arm64 배포 wheel에서는 압축 해제 오류를 확인했습니다.
- Windows x64와 Linux x86-64에서 소스 실행 시 의존성 설치 후 `python packaging/llama_vulkan.py`를 실행하면 가상환경에 Vulkan 모듈이 추가됩니다. 데스크톱 빌드 시에는 [PyInstaller 설정](packaging/maeumnarae.spec)에서 자동으로 준비합니다. [준비 스크립트](packaging/llama_vulkan.py)는 같은 버전의 공식 Vulkan wheel에서 SHA-256을 확인한 실행 모듈만 추출합니다. 처음 준비할 때 인터넷이 필요합니다. 그래픽 드라이버와 Vulkan 로더는 배포하지 않습니다.
- 런타임을 갱신할 때는 Vulkan 모듈 버전과 검증값, [등록 코드](maeumnarae/services/system/llama_gpu.py), [라이선스 고지](resources/licenses/manifest.json)를 함께 확인하세요. 배포 전 GPU 사용 가능 환경에서 진행 표시와 실제 레이어 할당을 확인하고, Vulkan 로더가 없는 PC에서도 CPU 실행을 확인하세요.

GGUF 가중치는 빌드에 포함하지 않습니다. **설정 → AI → 언어 모델(LLM)**에서 모델을 설치하면 [모델 목록](maeumnarae/services/language_models.py)에 고정된 버전의 파일과 라이선스를 받아 크기와 SHA-256을 확인합니다. 배포 전에는 일반 교무용 PC에서도 각 모델로 채팅과 초안 작성을 시험하세요. 가상 일지의 본문과 축어록을 사용해 화자와 사실관계를 확인하고, 생성 중지와 취소 시 원문이 그대로인지 확인합니다.

### 음성 인식 가속

**설정 → AI → 음성 모델 → 음성 인식 가속**의 기본값은 **자동(권장)**입니다. Windows에서는 Vulkan과 Direct3D 12 순서로, Linux에서는 Vulkan으로 GPU 초기화를 시도합니다. Apple Silicon이 탑재된 macOS 14 이상에서는 Metal을 먼저 시도하고, macOS에서 Metal을 쓸 수 없으면 Core ML을 시도합니다. GPU를 초기화할 수 없거나 인식 도중 GPU 연산이 실패하면 CPU로 전환합니다. 화자 분리는 CPU로 처리합니다. WebGPU로 Whisper와 Cohere를 실행할 때도 토큰 디코딩에는 CPU를 사용합니다.

- Vulkan은 호환 그래픽 드라이버와 Vulkan 로더가 필요합니다. Linux에서는 `libvulkan.so.1`을 확인하세요. [ONNX Runtime WebGPU 플러그인 설치 조건](https://pypi.org/project/onnxruntime-ep-webgpu/0.6.0/)을 참고하세요.
- [패키징 설정](packaging/maeumnarae.spec)은 WebGPU 플러그인에서 실행 모듈만 가져옵니다. Windows용 wheel에 별도로 들어 있는 미리 보기 Agility SDK와 셰이더 컴파일러, 그래픽 드라이버는 배포 대상에서 제외합니다. 의존성을 변경하면 [서드파티 고지](resources/licenses/THIRD_PARTY_NOTICES.md)도 대조하세요.
- [Cohere Transcribe 2.0](https://huggingface.co/sakurasui/cohere-transcribe-2.0-sherpa-onnx-int8)과 [Cohere Transcribe 2.0 Nano](https://huggingface.co/sakurasui/cohere-transcribe-2.0-nano-sherpa-onnx-int8)는 커뮤니티에서 배포한 ONNX 변환본을 사용합니다. [설치 목록](maeumnarae/services/transcription.py)에 고정한 버전에서는 sherpa-onnx의 `use_itn=False`가 `verbatim` 모드에 해당합니다. 모델을 갱신할 때는 디코더 입력 형식과 모드 매핑도 확인하세요.
- ARM64에서는 ONNX Runtime 1.28의 `MatMulNBits` 초기화 문제를 피하기 위해 Cohere 디코더에서만 가중치 사전 처리를 끕니다. 이 설정에는 Python용 ONNX Runtime이 필요하므로 Apple Silicon에서 Cohere를 사용하려면 macOS 14 이상이 필요합니다.
- 배포 전에는 짧은 테스트 녹음으로 각 모델의 **자동(권장)** 및 **CPU** 결과와 진행 화면의 가속 방식을 확인하세요. Vulkan 지원 기기에서 **GPU (Vulkan)**을 직접 선택해 변환을 확인하고 GPU를 사용할 수 없는 환경에서는 자동 전환을 확인하세요.

## 개발용 실행

다음 명령은 저장소 안의 `dev.db`를 엽니다. 처음에는 새 비밀번호를 정하고 가상의 학생과 상담 기록으로 시험하세요.

```sh
python main.py --browser --db ./dev.db
```

브라우저에서 <http://127.0.0.1:8080>을 엽니다. 소스의 Python 파일을 수정하면 자동으로 다시 로드됩니다. 포트가 사용 중이면 `--port 8081`을 추가하고, 브라우저를 직접 열려면 `--no-open`을 추가하세요.

터미널에서 `Ctrl+C`로 종료한 뒤 같은 자료를 데스크톱 창에서 확인합니다.

```sh
python main.py --db ./dev.db
```

캘린더 목록의 **구글 계정 연결** 버튼은 기본적으로 숨겨집니다. 데스크톱이나 브라우저에서 새 계정 연결을 시험하려면 실행 명령에 `--show-google-connect`를 추가하세요. 이 옵션은 버튼 표시만 제어합니다. 실제 연결에는 Google OAuth 설정이 별도로 필요합니다.

> [!IMPORTANT]
> `--db`를 생략하면 사용자 데이터 폴더에서 소스 실행은 `dev.db`, 패키징한 앱은 `maeumnarae.db`를 엽니다. 직접 빌드한 앱도 설치본의 자료를 열 수 있으므로 테스트할 때는 DB 경로를 명시하세요. DB 옆의 보안 설정 파일도 함께 유지하세요.

### 수정할 코드 찾기

| 작업 | 시작점 |
| --- | --- |
| 실행 옵션과 창 설정 | [application.py](maeumnarae/application.py) |
| 첫 실행과 메뉴 이동 | [views/shell](maeumnarae/views/shell/) |
| 학생 관리와 상담 일지 | [views/students](maeumnarae/views/students/), [views/journals](maeumnarae/views/journals/) |
| 데이터 조회와 저장 | [repositories](maeumnarae/repositories/), [core/live_database.py](maeumnarae/core/live_database.py) |
| 보고서 출력과 백업·복원 | [services/reports](maeumnarae/services/reports/), [services/data_management](maeumnarae/services/data_management/) |

## 테스트

```sh
python -m unittest discover -s tests -q
python main.py --verify-distribution keyslots --verification-report build/source-check.json
```

두 번째 명령은 임시 DB를 만들고 비밀번호 변경, 복구 키를 통한 비밀번호 재설정과 재접속을 검사합니다. 성공하면 종료 코드는 0이고 보고서에 `"status": "passed"`, `"frozen": false`가 기록됩니다.

macOS나 Linux에서 임시 경로에 문제가 있어 새 테스트 DB를 만들지 못하면 다음처럼 별도 폴더를 지정하고 위 검사를 다시 실행하세요.

```sh
mkdir -p build/test-tmp
export TMPDIR="$PWD/build/test-tmp"
```

## 데스크톱 패키지 생성

Google 계정 연결을 제공하려면 빌드 전에 해당 OS의 Desktop app **공개 Client ID**만 지정합니다. Windows PowerShell에서는 `$env:MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID = '<공개 Client ID>'`, macOS에서는 `export MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID='<공개 Client ID>'`를 사용합니다. Windows 태그 빌드는 GitHub Actions 저장소 변수 `GOOGLE_CLIENT_ID_WINDOWS`를 사용합니다. 소스 ZIP에서 재빌드할 때도 별도로 지정합니다.

설치본은 번들의 `google-desktop-id.txt`만 읽습니다. ID를 생략하면 오프라인 일정과 주소 구독을 사용할 수 있습니다. Secret과 OAuth JSON은 제공하지 마세요. 배포 전 전용 시험 계정에서 최초 승인과 재실행 후 토큰 갱신을 모두 확인하세요.

실행용 의존성만 설치했다면 먼저 빌드용 패키지를 설치하세요. Windows에서 설치 컴파일러를 찾지 못하면 `ISCC.exe`가 있는 폴더를 PATH에 추가하거나 `ISCC_PATH`에 실행 파일의 전체 경로를 지정합니다.

```sh
python scripts/build_desktop.py
```

스크립트는 [프로그램 정보](maeumnarae/core/program_info.py)에서 버전을 읽고 [PyInstaller 설정](packaging/maeumnarae.spec)으로 앱을 만든 다음 운영체제별 배포 파일을 생성합니다. 빌드 전후에 소스·리소스 또는 Python 환경이 달라지면 중단되므로 변경을 마친 뒤 다시 실행하세요.

| 환경 | 배포 형식 | 설치하지 않고 별도 DB로 실행 |
| --- | --- | --- |
| Windows PowerShell | Inno Setup `-setup.exe` | `& .\dist\maeumnarae\maeumnarae.exe --db .\build\test.db` |
| macOS | `.dmg` | `./dist/마음나래.app/Contents/MacOS/maeumnarae --db ./build/test.db` |
| Linux | `.tar.gz` | `./dist/maeumnarae/maeumnarae --db ./build/test.db` |

Windows와 Linux에서는 실행 파일과 함께 `dist/maeumnarae/` 폴더 전체를 유지합니다. Windows 설치 프로그램은 업데이트 시 기존 설치 폴더의 `_internal`과 `maeumnarae.exe`를 교체합니다. 기존 설치를 유지하면서 시험하려면 표의 명령으로 실행하세요.

### 소스 묶음만 확인하기

```sh
python scripts/build_desktop.py --sources-only
```

결과는 `dist/source-preview/`에 저장되며 상태는 `source-only-unverified`입니다. 이 명령은 실행 파일을 만들지 않습니다. [소스 수집 코드](packaging/release_sources.py)는 Git 추적 여부와 관계없이 지정된 폴더에서 파일을 수집하므로 개인 자료나 로컬 테스트 파일이 ZIP에 들어가지 않았는지 확인하세요.

## 배포 전 검증

1. 위 표의 실행 명령에서 `--db`와 그 경로를 `--verify-distribution keyslots --verification-report build/bundle-check.json`으로 바꿔 실행합니다. 보고서에서 **`"status": "passed"`와 `"frozen": true`**를 모두 확인하세요.
2. 별도 DB로 앱을 열어 가상 학생 등록, 상담 일지 저장과 재조회, 백업 내보내기와 복원을 확인합니다. 설치·업데이트 동작은 별도 테스트 환경에서 확인하세요.
3. `dist/release/`에서 이번 빌드의 **배포 파일**, **`*-sources.zip`**, **`*-release.json`**을 함께 선택합니다. JSON의 `status`가 `paired-build`인지 확인하고 `artifacts_sha256`과 `source_archive_sha256`을 실제 파일의 SHA-256과 대조합니다.

`paired-build`는 같은 빌드에서 실행 파일과 소스가 생성됐다는 뜻입니다. 운영체제별 설치 테스트와 코드 서명·공증 여부는 별도로 확인하세요.
