# Phase 07 통합 검증 및 배포 준비 보고서

2026-12-12 KST · Windows x64 · 기준 HEAD 1510217과 작업 트리의 Phase 00~06 변경 포함

**판정은 기본 전환 및 배포 보류다.** Windows에서 자동 회귀 95개가 통과했고, 시작 이미지를 제외한 검증용 GUI와 CLI 실행 파일, 설치 파일을 만들었다. 기존 사용자가 직접 수행하는 보안 시스템 업데이트, 실제 설치본 업그레이드, macOS 및 교직원 검증이 남아 있다. 이번 작업은 개발자의 코드 검토와 합성 시험이다. 독립 보안 감사, 침투 테스트, 현장 승인으로 해석할 수 없다. 사용자 DB에 접근하거나 원격 push·Release를 수행하지 않았다.

## 1. 최종 구조와 적용 범위

- [설계](DESIGN.md)와 [위협 모델](THREAT_MODEL.md)에 따라 운영 데이터는 SQLCipher에 저장한다. 새 방식은 무작위 256비트 DEK를 사용한다. 비밀번호는 Argon2id, 복구 키는 HKDF-SHA256을 거쳐 별도 AES-GCM 슬롯으로 키를 보호한다. DB 식별자, 세대, 슬롯 ID, 용도와 파일 인증값을 검사하고 DB 내부 행과 대조한다.
- 일반 비밀번호 변경은 같은 DEK를 유지한다. 복구 키 재발급·삭제는 예전 사본에 소급되지 않는다. 키 교체는 재인증, 이전 암호화 쌍 검증, 새 자료 확인, 전체 페이지 복사와 바인딩 갱신, 게시 및 재개, 세션 해제로 진행한다. 파일별 원자 교체와 저널로 중간 상태를 통제한다.
- 새 .mnbak는 매번 독립 DEK를 사용한다. 수동 백업의 비밀번호·선택적 전용 복구 키, 자동·복원 전 백업의 당시 운영 복구 키 또는 구형 비밀번호를 구분한다. 복원은 암호화된 임시 후보에 앱의 허용 스키마로 복사한 뒤 검사한다. 기존 대상은 자격을 유지하고 최초 복원은 새 비밀번호를 받는다.
- 일반 신규 설치는 기존 방식이다. 새 방식 신규 생성은 시험 옵션 `--keyslots`로 활성화한다. 기존 새 방식 DB는 옵션 없이 열린다. 첫 실행 전체 복원도 새 쌍을 만든다. 일반 앱에서 구형 원본을 자동 변환하지 않는다. 키 슬롯 DB의 초기화 기능은 여전히 차단돼 있다.

## 2. 코드 검토와 수정

`rg`로 maeumnarae의 Python 파일에서 `\._password\b`, `PRAGMA (key|rekey)`, `_dek`, `sqlite3.connect`, 로그·print·storage와 비밀번호·복구 키 참조, 파일 게시·재시작·초기화 호출을 추적했다. [이전 결정](DECISIONS.md)과 실제 모듈 경계를 대조했다.

| 검토 사항 | 결과와 조치 |
|---|---|
| 세션 무효화 | 슬롯 변경과 복원에서 다른 창은 세대 검사로 차단되지만 이전 비밀·임대를 보유할 수 있었다. 공유 임대의 클라이언트를 잠그고 키·비밀번호·임대 참조를 해제하는 공통 경로로 변경했다. 변경을 실행한 창만 필요한 경우 유지한다. 교체·복원·초기화에서는 실행 창도 잠근다. |
| 구형 비밀번호 처리 | Database._password 잔존 참조는 발견하지 못했다. database.py의 raw DEK와 구형 비밀번호용 PRAGMA key 두 경로, 구형 rekey를 유지했다. 구형 rekey 후 재검증은 기존 파일만 열어 경로 소실 시 빈 파일 생성을 막았다. |
| 누락과 제거 | 교체 전 보존 폴더만 남은 경로도 새 DB로 판단할 수 있었다. 신규 생성 판정에 폴더 검사를 추가했다. Inno의 선택 삭제 목록에는 키 파일이 없어 DB만 지워질 수 있었다. 보안 파일·진행 중 작업·최초 게시 폴더가 있으면 사용자 자료 삭제 선택을 생략하고 삭제 직전에도 다시 확인한다. 실제 제거 시험은 남아 있다. |
| 로그·오류·프론트엔드 | 설정과 백업 흐름에서 평문 키의 지속 저장이나 DEK를 UI에 전달하는 경로를 발견하지 못했다. CLI 발급은 대화형 터미널에 의도적으로 코드를 한 번 표시한다. NiceGUI 비밀번호와 발급 코드는 화면·통신·메모리에 일시적으로 존재한다. 취소·완료 시 입력 초기화를 확인했다. 일반 브라우저 기록, 클립보드, 확장 프로그램, 크래시 덤프 전반은 검증하지 않았다. |
| 키 복사와 백업 | SQLCipher 호출용 hex 문자열, 복원 대상 재암호화, 슬롯 재검증과 발급 중 일시 참조가 있다. 운영 자격으로 대상을 유지하는 전체 복원과 독립 백업 생성을 구분했다. 새 컨테이너마다 별도 키를 확인했다. 구형 호환 사본은 기존 비밀번호 방식이다. 파일 임시 DB에는 SQLCipher를 사용한다. 부분 백업의 일반 SQLite 메모리 연결은 스키마 산출용이다. |
| 메타데이터와 슬롯 | 식별 힌트만으로 인증을 승인하지 않는다. 정규 JSON·크기·고정 비용·타입을 KDF 전에 제한하고 슬롯 인증, 문서 MAC과 내부 바인딩을 확인한다. 마지막 비밀번호 슬롯 제거 금지, 복구 슬롯 제거 시 백업 보호 정보 제거, 실패 시 기존 자료 보존을 점검했다. |
| 불완전한 교체와 롤백 | 슬롯 변경은 내부 행을 기준으로 후보를 판별한다. 실제 키 교체는 게시 후 새 자격으로만 재개한다. 오래된 키 파일 단독 사용은 거부한다. 일관된 DB와 키 파일 전체를 과거 시점으로 되돌리면 외부 신뢰 기준 없이 판별하기 어렵다. 일반 변경 후 예전 DEK의 효력은 유지된다. |

합성 파일과 진단 추가 확인에서 첫 시도는 열린 임대 상태의 검사 중 종료 코드 1로 실패했다. DB를 잠근 뒤 임시 폴더의 파일을 읽고, 별도 프로세스에서 비밀번호·복구 키 개방과 틀린 키 오류를 발생시켰다. 파일 및 캡처한 표준 출력·오류에서 합성 비밀번호, 복구 코드, DEK 원문과 hex 일치를 찾지 못했다. SQLCipher의 인증 실패 페이지 진단은 출력된다. 이는 표본 검사이며 Python 문자열·운영체제 캐시의 완전한 소거를 보장하지 않는다.

## 3. 재현 명령과 호환성

저장소 루트의 Windows PowerShell에서 아래 python은 .venv/Scripts/python.exe다.

| 명령 | 실제 결과 |
|---|---|
| python -m unittest discover -s tests -p test_keyslot_integration.py -v | 초기 3개 통과, 13.579초. 보존 폴더 단독 시험 추가 후 전체 회귀에 포함 |
| python -m unittest discover -s tests -q | 중간 94개 133.964초, 최종 **95개 136.239초, OK, 종료 0** |
| python scripts/check_keyslot_ui.py 및 각각 --backup, --restore | 세 실행 모두 종료 0. 마지막 비밀번호 제목·안내 변경 뒤 기본 검사 재통과 |
| python scripts/measure_keyslots.py | 합성 변환·교체·전체/부분 복원 및 BLOB 길이 검사 종료 0 |
| python -m pip check | 충돌 없음 |
| python -m compileall -q maeumnarae tests scripts/measure_keyslots.py scripts/check_keyslot_ui.py 및 git diff --check | 통과. 일부 파일에 Git 줄바꿈 변환 경고 |

- **신규 사용자**. 발급·저장 확인 → 비밀번호 개방과 변경 → 복구 키로 재설정 → 자동 백업 → 키 교체 → 이전 자동 백업을 이전 복구 키로 복원 → 새 운영 복구 키 확인 → 수동 전체 백업·복원 → 다른 DB에 상담·학교 자료 인계까지 연결했다. 구 DEK, 이전 파일·비밀번호, 예전 복구 자료로 현재 DB 열기 실패도 확인했다.
- **기존 사용자**. 합성 SQLCipher 파일을 4자 비밀번호로 다시 열고 기존 전체 백업을 만들었다. 잠금 아래 내부 _prepare와 _resume(allow_legacy=True)을 호출해 비밀번호와 데이터를 유지했다. 복구 키 등록 후 구형 전체 백업 및 새 백업을 복원했다. 이 시험은 공개 GUI·CLI 변환 절차나 실제 구버전 설치본 업데이트의 증거가 아니다. 일반 재시작은 구형 변환 저널을 허용하지 않는다.
- **인수인계**. 상담·학교 부분 백업에서 학교와 녹음을 확인하고 받는 쪽 상담교사 이름, 개인 할 일, NEIS 키, 비밀번호·복구 슬롯 유지를 확인했다. 개인 자료의 범위별 제외는 독립 백업 시험과 함께 확인했다. 상담 본문에 사용자가 직접 적은 정보는 자동 분류하지 않는다.
- **호환성**. [시험표](TEST_MATRIX.md)의 합성 전체 스키마 1~9, 부분 v1/5, v2/6~9, v3/9 및 새 컨테이너 경로를 회귀했다. 일부 역사 버전은 정규화 후보 확인까지다. 모든 실물 버전·상호 조합을 복원한 결과는 아니다. 새 데이터 한도 512MiB, 구형 부분 v1/v2 한도 256MiB, 새 부분 행과 녹음 조각 한도 32MiB에 유의한다.
- **장애·입력**. 저널 게시·키 파일·DB 교체 직후 별도 프로세스 강제 종료와 재개, 저널 이상, 복원 실패와 변경된 후보, 공간·권한 모의 실패, DB 페이지와 키 파일 손상·분실, 잘못된 자격, 과거 키 파일, 변경된 컨테이너, 중복·절대·상위 경로·링크와 압축 항목, 과대 크기·KDF 비용, 다중 창·프로세스 임대를 시험했다. 압축 항목은 해제 전에 거부하는지 확인했다. 실제 대규모 압축 폭탄을 풀거나 물리 디스크를 고갈시키지 않았다.

## 4. 성능

Windows 11 10.0.26300 x64, Ryzen 5 7500F 6코어, OS 인식 RAM 15.65GiB, CPython 3.14.10, SQLCipher 4.20.0 Community, cryptography 51.0.1. 로컬 임시 경로에 녹음 64×1MiB, 단일 첨부 8MiB의 합성 BLOB을 넣었다. 원본은 77,365,248바이트다. 같은 프로세스에서 순차 측정했다. 복원은 검사와 기존 자료의 안전 백업을 포함한다.

| 작업 | 경과 초 | 프로세스 CPU 초 | 시작 → 관측 최고 작업 집합 MiB |
|---|---:|---:|---:|
| Argon2id 64MiB, 3회, 1 lane | 0.097 / 0.097 / 0.096 | 각 0.094 | 첫 실행 43.8 → 108.4 |
| 기존 DB 내부 변환 | 3.948 | 3.609 | 50.1 → 115.5 |
| 비밀번호 개방 | 0.441 | 0.438 | 50.9 → 115.1 |
| 일반 비밀번호 변경 | 0.416 | 0.391 | 50.9 → 115.3 |
| 키 교체 | 3.803 | 3.688 | 51.3 → 124.4 |
| 전체 백업 | 1.779 | 1.656 | 51.1 → 116.1 |
| 전체 복원 | 6.295 | 5.844 | 51.7 → 116.2 |
| 상담·학교 백업 | 2.574 | 2.219 | 52.2 → 170.7 |
| 상담·학교 복원 | 6.441 | 5.953 | 106.8 → 171.8 |

10ms 간격 작업 집합 표본으로 순간 최고치를 놓칠 수 있다. Argon2id 외에는 각 1회이며 GUI·WebView 메모리는 제외했다. KDF는 프로세스 안에서 직렬화한다. 부분 백업은 큰 첨부의 행 직렬화 비용이 커서 저사양 PC, 여러 대형 첨부와 한도 부근에서 추가 검증이 필요하다. 한 대의 값으로 학교 PC 전체의 상한을 정하지 않았다.

## 5. Windows 패키징 및 고지

PyInstaller 6.22.3과 Inno Setup 6을 사용했다. 기본 GUI spec은 설치된 Python에 Tcl 초기화 자료가 없어 Splash 단계에서 실패했다. 검증용 환경 변수로 시작 이미지 단계를 제외하고 재빌드했다. 일반 빌드의 기본값은 유지했다. 기존 dist 산출물과 분리한 폴더를 사용했다.

~~~powershell
$env:PYINSTALLER_CONFIG_DIR="$PWD\build\phase07-cache"
$env:MAEUMNARAE_SKIP_SPLASH='1'
python -m PyInstaller --distpath dist/phase07-final --workpath build/phase07 packaging/maeumnarae.spec
python -m PyInstaller --distpath dist/phase07-final --workpath build/phase07 packaging/maeumnarae-data.spec
python main.py --verify-distribution keyslots --verification-report build/phase07/source.json
dist/phase07-final/maeumnarae/maeumnarae.exe --verify-distribution keyslots --verification-report build/phase07/verified.json
python -c "from scripts.build_desktop import *; name,v=windows_metadata();subprocess.run([str(find_iscc()),'/Q',f'/DAppName={name}',f'/DAppVersion={v}',f'/DSourceRoot={ROOT}',f'/DBundleDir={ROOT}/dist/phase07-final/maeumnarae',f'/O{ROOT}/dist/phase07-final/installer','packaging/maeumnarae.iss'],check=True)"
~~~

- 원본 및 동결 GUI의 자체 검사에서 임시 DB 생성, Argon2id, 키 교체, 새 비밀번호와 복구 키로 재개방이 성공했다. 실제 GUI 창의 설치 후 실행은 미검증이다. CLI의 표준 입력 파이프 시도는 12초 시간 초과였다. 대화형 터미널에서 maeumnarae-data.exe --db <임시 경로> --keyslots로 생성하고 같은 경로를 옵션 없이 다시 열어 종료 0을 확인했다.
- 두 번들의 sqlcipher3 확장, cryptography의 _rust.pyd와 최신 manifest 바이트 일치를 확인했다. Argon2id는 cryptography 경로로 실행한다. 검증용 설치 파일은 dist/phase07-final/installer/maeumnarae-1.4.1-windows-x64-setup.exe, 140,971,841바이트, SHA-256 `90f4ec90ed23a37c57697c1760d643df060609127618593b84688af4f59f7513`이다. 기존 프로그램 버전 값을 사용했으며 배포 승인본이 아니다.
- [cryptography 51.0.1](https://pypi.org/project/cryptography/51.0.1/)의 설치 메타데이터는 Apache-2.0 OR BSD-3-Clause이고 기존 BSD 고지와 wheel 원문이 일치했다. [OpenSSL 4.1.1](https://github.com/openssl/openssl/blob/openssl-4.1.1/LICENSE.txt) 원문을 추가했다. Python TLS 3.5.9의 원문과 SHA-256이 같았다. SQLCipher의 공급자는 OpenSSL 3.6.0이다. sqlcipher3 0.6.5 wheel과 [SQLCipher 4.20.0](https://github.com/sqlcipher/sqlcipher/blob/v4.20.0/LICENSE.md) 고지도 대조했다. [고지 목록](../../../resources/licenses/THIRD_PARTY_NOTICES.md)과 manifest를 갱신했다. 모든 전이 Rust 라이브러리·타 플랫폼 및 법적 적합성 검토는 남아 있다.
- Inno의 프로그램 폴더는 LocalAppData/Programs/maeumnarae, 기본 사용자 자료는 LocalAppData/maeumnarae/data다. 업데이트 삭제 대상은 프로그램의 _internal이다. 일반 제거와 무인 제거는 기본적으로 자료를 유지한다. 기존 방식은 명시적 삭제 선택이 가능하다. 사용자 지정 DB를 프로그램 내부에 놓지 않는다. Windows Sandbox와 별도 시험 설치본이 없어 실설치·업데이트·제거·재설치와 WebView2 설치는 실행하지 않았다. macOS 앱·DMG와 Intel/Apple Silicon도 미검증이다.

## 6. 교직원 사용성 검토

개발자 자체 검토와 NiceGUI 자동화, 임시 Chrome 프로필 375×667 라이트·다크 검사다. 실제 일반 교직원·상담교사는 참여하지 않았다.

| 상황 | 확인한 내용과 조치 |
|---|---|
| 최초 설정 | 비밀번호와 복구 자료 확인 순서를 검토했다. 저장 파일과 기록한 코드를 다시 요구하는 단계는 오기록 방지를 위해 유지했다. 선택 후 코드가 사라지므로 먼저 기록하도록 안내서에 명시했다. |
| 기존 사용자 업데이트 | 일반 사용자용 전환 화면이 없다. 기존 비밀번호로 열고 자동 전환되지 않는다는 안내를 추가했다. 실제 전환 화면의 단계·취소 검증은 보류한다. |
| 비밀번호 분실 | 로그인에서 바로 재설정하고 파일 분실 시에만 상세 선택을 펼친다. 복구 키와 복구 파일이 필요한 경우를 구분했다. |
| PC 교체 | 복원 화면에서 ‘키 슬롯 DB’ 표현을 없앴다. 최초 복원 뒤 새 비밀번호와 자동 백업용 복구 키 등록이 필요함을 표시했다. README의 잘못된 재개방 비밀번호와 용량 안내도 수정했다. |
| 인수인계 | 미리보기의 범위·수량 및 현재 자격 유지 안내를 확인했다. 전체 백업을 잘못 넘기지 않도록 상담 데이터 선택과 개인 정보 범위를 안내서에 추가했다. |
| 유출 의심 | 일반 변경 화면에서 상세 보안 설정으로 안내한다. 고정된 어두운 제목 색과 보존 폴더의 기술 표기를 정리했다. 최종 동의와 재인증은 유지했다. |
| 손상·인증 실패 | 파일 지침과 자격 오류를 구분했다. 당시 키와 날짜를 먼저 확인하고 다른 사본을 점검하도록 안내했다. 오류 원인 전부를 특정할 수는 없다. |

네 개 보안 대화상자, 수동 백업 기본·상세, 복원 미리보기에서 가로 넘침과 포커스 이동을 확인했다. 카드 본문은 라이트 검정/흰색, 다크 흰색/rgb(29,29,29)였다. 모든 상태의 대비 측정, 화면 읽기 도구, 한글 입력기, 확대·고대비 모드는 남아 있다. [교직원 안내](USER_GUIDE.md)와 [릴리스 노트 초안](RELEASE_NOTES_DRAFT.md)을 함께 검토한다.

## 7. 변경 파일과 배포 전 조건

Phase 07에서 수정한 경로를 묶었다. 작업 시작 시 존재한 미커밋 Phase 00~06 파일은 별도 이력으로 유지했다.

- maeumnarae/core의 database.py, live_database.py, key_rotation.py, slot_management.py, distribution_check.py
- services/data_management의 backup_files.py, database_maintenance.py와 views의 settings/password_settings_view.py, settings/recovery_settings_view.py, data_management/backup_restore_view.py
- tests/test_keyslot_integration.py, tests/test_slot_management.py, scripts/measure_keyslots.py, .gitignore
- packaging/maeumnarae.spec, packaging/maeumnarae.iss, resources/licenses의 manifest.json, THIRD_PARTY_NOTICES.md, libraries/openssl-4-1-1.txt
- README.md, docs/security/keyslots의 USER_GUIDE.md, RELEASE_NOTES_DRAFT.md, FINAL_REPORT.md, TEST_MATRIX.md, PROGRESS.md

**다음 검증 순서**

1. 구형 설치본의 자료를 합성한 독립 환경에서 사용자가 직접 전환·취소·중단 재개할 수 있는지 확인한다. 일반 재시작과 이전 버전 호환 검증이 끝나기 전에 전환 기본값을 바꾸지 않는다.
2. Tcl/Tk 포함 기본 Windows 빌드, 깨끗한 계정에서 Inno 신규·덮어쓰기·제거·재설치, macOS 패키지 검증을 수행한다. 설치 동작 전후 앱을 닫은 상태의 DB·키 파일·작업 폴더 해시와 권한을 비교하고 앱을 다시 열어 기록·첨부를 확인한다.
3. 저사양 PC, 용량 경계, 실제 권한 거부·정전·외부 장치 분리, 장시간 사용, 키 분실 및 복원 모의훈련, 현장 사용성 검토와 플랫폼별 고지·서명·배포 자료 확인을 마친다. 수동 배포 승인 전에는 게시하지 않는다.

**이전 버전으로 돌아갈 때** 앱을 모두 닫고 현재 DB와 인접 보안 파일, 작업 폴더, 백업을 함께 별도 보존한다. 교체 중이면 지원 버전에서 작업을 먼저 마친다. 이전 버전 전용 별도 환경에서 업데이트 전 검증해 둔 구형 전체 사본과 당시 비밀번호로 연다. 원본이나 현재 쌍 위에 덮어쓰지 않는다. 새 키 파일이나 .mnbak를 구형 앱에 넣거나 키 파일만 바꾸는 방식은 지원하지 않는다. 변환 전 사본 이후의 입력은 과거 사본에 없고 당시 자격도 다시 유효해진다. 호환 사본이 없으면 현재 버전을 유지한다. 재설치는 데이터 형식을 되돌리지 않는다.
