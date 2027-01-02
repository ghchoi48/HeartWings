# 마음나래 서드파티 고지 및 소스 안내

마음나래 자체 코드는 별도 표시된 부분을 제외하고 MIT 라이선스입니다.
포함된 서드파티 구성요소의 저작권은
각 권리자에게 있으며 각자의 라이선스가 적용됩니다. 원문 목록은
[manifest.json](manifest.json), 라이브러리 원문은 `libraries/`, 폰트 원문은 `fonts/`에 있습니다.
프로그램의 설정 → 프로그램 정보에서도 등록된 고지를 확인할 수 있습니다.

키 관리 모듈은 cryptography 51.0.1을 사용합니다. [BSD-3-Clause 고지](libraries/cryptography-bsd.txt)를 수록합니다. Windows x64 검증 환경에서 이 모듈은 OpenSSL 4.1.1을 사용합니다. [OpenSSL Apache-2.0 원문](libraries/openssl-4-1-1.txt). 다른 플랫폼과 wheel의 네이티브 구성요소는 해당 빌드에서 다시 확인합니다.

FullCalendar Standard 7.1.5와 Breezy 테마 및 한국어 로캘을 로컬로 배포합니다. Preact, @full-ui/headless-calendar 및 Temporal 관련 패키지의 고지를 함께 수록합니다. [라이선스 원문](libraries/fullcalendar-7.1.5.txt)

AntV X6 3.1.8의 공식 UMD 번들을 변경 없이 로컬로 배포합니다. [라이선스 원문](libraries/x6-3.1.8.txt)에 X6, dom-align, lodash-es, Mousetrap, tslib 및 빌드용 utility-types의 고지를 수록합니다.

## 캘린더

구글 계정 연결과 일정 통신에는 기존 [HTTPX](libraries/httpx.txt), 반복 일정 계산에는 [python-dateutil](libraries/python-dateutil.txt)을 사용합니다. 시간대 자료 [tzdata 2026.6](libraries/tzdata.txt)의 저작권 표시와 Apache License 2.0 원문을 포함합니다. 주소 구독에 사용한 라이브러리와 동봉 소스는 [캘린더 라이브러리 안내](GOOGLE_CALENDAR_SOURCES.md)에서 확인할 수 있습니다.

## 음성 인식과 GPU 가속

음성 인식 및 화자 분리에 [sherpa-onnx와 sherpa-onnx-core](python/sherpa-onnx/LICENSE.txt)를 사용합니다. [ONNX Runtime](libraries/onnxruntime.txt)과 [WebGPU 실행 모듈](libraries/onnxruntime-ep-webgpu.txt)의 MIT 라이선스 및 각 배포본의 제3자 고지를 함께 수록합니다. WebGPU 고지에 Dawn과 Tint의 저작권 표시가 포함됩니다.

음성 특징을 추출하는 [kaldi-native-fbank](libraries/kaldi-native-fbank.txt)의 Apache-2.0 원문과 KISS FFT, pybind11 고지를 함께 수록합니다. ONNX Runtime의 설치 의존성인 [FlatBuffers](libraries/flatbuffers.txt)와 [Protocol Buffers](libraries/protobuf.txt)의 원문도 확인할 수 있습니다.

그래픽 드라이버에는 각 제조사의 이용 조건이 적용됩니다. 음성 모델 파일은 사용자가 선택해 별도로 내려받습니다. 각 모델의 이용 조건과 배포처는 설정 → AI → 음성 모델 → 모델 정보 및 이용 조건에서 확인할 수 있습니다.

언어 모델은 [llama-cpp-python](libraries/llama-cpp-python.txt)과 [llama.cpp / ggml](libraries/llama-cpp.txt)로 실행합니다. [JSON for Modern C++](libraries/llama-cpp-json.txt)와 [DiskCache](libraries/diskcache.txt)의 고지도 포함합니다. 채팅과 초안 작성에는 디스크 캐시를 사용하지 않습니다.

사용자가 선택한 [Qwen3-4B Q4_K_M](https://huggingface.co/Qwen/Qwen3-4B-GGUF) 또는 [Qwen3-8B Q4_K_M](https://huggingface.co/Qwen/Qwen3-8B-GGUF) 공식 GGUF 파일과 해당 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) 원문을 함께 내려받습니다. 모델 가중치는 설치 프로그램에 포함하지 않습니다.

## 이 자료의 범위

이 문서는 저장소의 고지 자료입니다. 실제 설치본 전체에 대한 라이선스 점검 완료를
의미하지 않습니다. requirements에는 버전 범위와 고정 버전이 섞여 있고 OS마다 배포 구성요소가 다를 수 있습니다.
이번에 대조한 버전과 수록 원문은 다음과 같습니다. 현재 설치 환경 및 macOS arm64
검증용 빌드 기록을 기준으로 하며, 정식 릴리스 전체의 검증 완료를 의미하지 않습니다.

| 구성요소 | 고지 대상 버전 | 라이선스 및 범위 |
|---|---|---|
| Pydantic | 2.13.5 | MIT |
| Pillow | 12.3.0 | MIT-CMU; 설치 배포본 LICENSE의 부속 라이브러리 고지도 포함 |
| SQLCipher Community Edition | 4.19.0 | BSD-3-Clause; sqlcipher3 바인딩 및 연결 암호화 라이브러리와 별개 |
| FastAPI | 0.141.1 | MIT |
| Starlette | 1.6.0 | BSD-3-Clause |
| PyInstaller | 6.22.3 (참고 원문) | GPL-2.0-or-later 및 Bootloader 예외; 런타임 훅·추가 런타임 모듈은 Apache-2.0 |

원문은 저작권 표시를 포함해 그대로 보관했고 출처와 SHA-256은 manifest에 기록했습니다.
[버전 대조 기록](VERSION_AUDIT.md)에 추출 경로와 검증 범위를 기록했습니다.
의존성 설치 버전이나 기존 검증용 실행 파일을 변경한 것은 아닙니다.

## Python 전이 의존성

macOS arm64 검증용 실행 파일에서 식별한 Python 배포 패키지 69개에 대응하는 고지를
등록했습니다. 새로 추가한 54개 패키지의 LICENSE·NOTICE 등 원문은 `python/`,
화면 표시용 합본은 `libraries/`에 있습니다.
[포함 근거·수집 경로·재검증 방법](PYTHON_DEPENDENCY_AUDIT.md)을 참고하세요.

bidict 0.24.1 및 orjson 3.12.0의 MPL 대상 코드에 대응하는 공식 원본 소스도
`sources/`에 동봉합니다. 프로그램 정보의 각 항목에서 인터넷 없이 저장할 수 있습니다.
정확한 원본 URL과 해시는 manifest에 기록했습니다. 수정 배포 시에는 실제 수정한
대상 소스를 함께 제공해야 하며, 공식 원본만으로 수정본의 소스 제공을 대신하지 않습니다.

## python-calamine 0.10.0

울산형 XLSB 읽기에는 [python-calamine](libraries/python-calamine.txt)을 사용합니다.
[Windows x64](assets/evidence/python-calamine-win-amd64-sbom.json), [macOS arm64](assets/evidence/python-calamine-macos-arm64-sbom.json), [Linux x64](assets/evidence/python-calamine-linux-x86_64-sbom.json)의 CPython 3.14 wheel에 동봉된 구성 목록과 [Rust 의존성 고지](libraries/python-calamine-rust.txt)를 제공합니다.

## certifi — MPL-2.0

- 고지 버전: 2026.7.22
- [공식 원본 소스](https://files.pythonhosted.org/packages/a3/c2/24167ea9858356b47a87a50d39908bfdb72ceeefe0041586e704e5376b3a/certifi-2026.7.22.tar.gz)
- 소스 SHA-256: `741e2c3b351ddf169a738da9f2c048608ff7f2c5cc02f1ebc6b118bb090d5d55`
- 원문: [MPL-2.0](libraries/certifi.txt)

- [동봉된 원본 소스](sources/certifi-2026.7.22.tar.gz): 공식 소스 배포본을 수정 없이 보관합니다.

`requirements/base.txt`에서 certifi를 2026.7.22로 고정합니다. 코드와 CA 인증서 데이터를
수정하지 않는 배포를 기준으로 하며, 원본 소스는 MPL-2.0으로 제공됩니다.
설정 → 프로그램 정보 → 라이브러리 → certifi의 **동봉된 원본 소스 저장** 버튼으로
인터넷 연결 없이 소스를 받을 수 있습니다. CLI 배포물에는 `resources/licenses/sources/`에
같은 파일이 포함됩니다(PyInstaller 내부 리소스 디렉터리 기준).

데스크톱 및 CLI spec은 `packaging/verify_certifi.py`를 실행해 설치 버전,
동봉 소스의 SHA-256, 라이선스 원문, 설치된 코드·인증서 데이터의 일치를 검사합니다.
불일치하면 빌드를 중단합니다. 별도 실행: `python packaging/verify_certifi.py`.

certifi를 업데이트할 때는 requirements, manifest, 원문, 소스 배포본과 이 문서를 함께
갱신해야 합니다. 인증서 데이터의 보안 업데이트를 막기 위한 고정이 아닙니다.
MPL 대상 파일을 수정하는 배포로 바꾸는 경우 수정 소스도 제공하고 검증 정책과 안내를
갱신해야 합니다. 이 소스 제공은 마음나래 자체 코드의 MIT 라이선스를 변경하지 않습니다.
[Mozilla 공식 FAQ](https://www.mozilla.org/en-US/MPL/2.0/FAQ/)를 참고하세요.

## SQLCipher 및 네이티브 구성요소

SQLCipher Community Edition은 ZETETIC, LLC의 저작물입니다.
Windows x64에서 sqlcipher3 0.6.5와 SQLCipher 4.20.0 Community를 확인했습니다.
엔진의 OpenSSL은 3.6.0이며, Python TLS가 쓰는 [OpenSSL 3.5.9](https://github.com/openssl/openssl/blob/openssl-3.5.9/LICENSE.txt)의 라이선스 원문은 [4.1.1의 원문](libraries/openssl-4-1-1.txt)과 같습니다.
수록한 Community Edition 원문은 상용 에디션 계약을 대신하지 않습니다.
macOS 검증용 빌드의 SQLCipher 4.19.0 Community에는 OpenSSL 3.6.0이 정적으로 연결되어
있으며, Python TLS용 동적 OpenSSL 3.5.7과 구분하여 두 원문·저작권 고지를 수록했습니다.
다른 릴리스는 해당 빌드의 엔진·연결 라이브러리를 다시 확인해야 합니다.
[공식 에디션별 안내](https://www.zetetic.net/sqlcipher/license/)

## 네이티브·웹 자산 고지

CPython, OpenSSL, Zstandard, libuv, LibYAML 및 Rust 확장 내부 구성요소의 고지를 추가했습니다.
NiceGUI의 Vue·Quasar·AG Grid Community 외 웹 번들과 Google 웹 폰트도 포함합니다.
프로그램 정보의 라이브러리·폰트 항목에서 고지 전문을 읽을 수 있습니다.
[실제 파일별 근거와 검증 범위](NATIVE_WEB_AUDIT.md)를 참고하세요.

nh3 내부의 MPL 대상 cssparser·dtoa-short 원본 소스도 동봉하며 해당 항목에서 저장할 수 있습니다.
사용자가 수정한 경우에는 수정 소스도 함께 제공해야 합니다.

## 폰트와 설치 도구

번들 폰트와 파생 폰트는 각각의 OFL-1.1 원문을 유지하며 MIT로 재라이선스하지 않습니다.
현재 JournalSans·Ridi Batang 변환본의 이름·원 저작권 보존은 점검했습니다. 새 변환본은 다시 확인합니다.
Windows 설치 프로그램의 Inno Setup 번역 원문과 기존 라이선스는 저장소의
`packaging/languages/`에 있습니다. 실제 사용한 컴파일러 버전의 라이선스와 번역 파일
출처가 일치하는지 별도로 확인해야 합니다.

## 배포 전 남은 확인 사항

- OS별 실제 버전, 구성요소 목록과 위 참고 고지의 일치 여부
- 새 빌드의 JavaScript·CSS·아이콘 등이 이번 NiceGUI 스냅샷과 달라졌는지 여부
- 다른 OS의 네이티브 구성요소 확인. orjson macOS arm64 도구 체인·런타임 고지는
  [별도 점검 기록](ORJSON_TOOLCHAIN_AUDIT.md)에 따라 보완했으며, 새 빌드의 wheel이 달라지면 재확인
- LGPL/MPL 대상 소스의 실제 제공, 수정 내역, 재결합·재빌드 절차
- 설치된 앱과 CLI 번들에서 고지 원문과 소스 안내에 접근할 수 있는지 여부

- GridStack.js 12.3.3 (MIT), [license](libraries/gridstack-12.3.3.txt), [project](https://github.com/gridstack/gridstack.js).
