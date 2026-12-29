# 구글 캘린더 공개 배포 전 확인 목록

**2026-12-29 · 공개 배포 보류**. 체크한 항목은 이번 macOS arm64 개발 환경의 결과다. 미확인 항목은 출시할 버전과 각 대상 운영체제에서 다시 검사한다. [시험 결과와 재현 방법](TEST_PLAN.md#9단계-통합-검증) · [계정 설정](GOOGLE_SETUP.md) · [사용 안내](USER_GUIDE.md)

## OAuth 심사 제출

- [x] 2026-12-29 [홈페이지](https://xn--910bu6k7xbp1x.kr/)와 [기존 방침](https://xn--910bu6k7xbp1x.kr/privacy/)이 로그인 없이 HTTPS 200으로 열리고 홈페이지에 방침 링크가 있음을 확인했다.
- [ ] 개정 방침 게시일과 시행일을 맞추고 공개 페이지에서 변경 이력, Google 데이터 처리 항목과 이전 조항을 확인한다.
- [ ] Search Console에서 도메인 소유권을 확인한다. Cloud Console에서 프로젝트, 승인 도메인, 홈페이지·방침 주소, 앱 이름·로고, 지원·개발자 이메일, Desktop app ID와 아래 세 권한을 대조한다.
- [ ] [Windows 수동 검사](../../.github/workflows/google-calendar-tests.yml)를 Actions에서 실행한다. 인증 파일 없이 로컬 콜백과 모의 API를 사용한다. 평문 검사 실패 시 파일명과 잠금 원인을 확인하고 검사에서 제외하지 않는다.
- [ ] [영문 안내](OAUTH_REVIEW_GUIDE.md) 순서로 설치본을 시험한다. 실제 브라우저 승인과 앱 복귀, 웹과의 양방향 대조, 재시작, 철회와 재연결 결과를 [검증 기록](TEST_PLAN.md)에 남긴다.
- [ ] 영상에 앱 이름, 클라이언트 ID, 영어 동의 화면, 목록 선택, 조회·생성·수정·삭제, 타인 소유 공유 캘린더 편집, 연결 해제 후 원본 유지를 담는다. 영어 자막을 넣고 비밀번호·복구 키·토큰·인증 코드·실제 학생 정보가 보이지 않는지 확인한다.
- [ ] 필요한 콘솔 수정 후 로그인하지 않은 창에서 영상과 설치본, 영문 안내 링크를 확인한다. 아래 대괄호를 실제 결과로 바꾸고 심사 요청 원본 메일에 회신한다. 이미 승인되었다면 최신 안내를 따른다.

### 회신 초안

> Hello Google OAuth Verification Team,
>
> We have completed the self-check for 마음나래 (project heartwings-518912). [Describe the changes made to the app, public policy and submission, or confirm why no changes were needed.]
>
> Review build and version — [link and version]
>
> Launch instructions and scope justification — [review guide link]
>
> Demonstration — [video link]
>
> Privacy policy — https://xn--910bu6k7xbp1x.kr/privacy/#google
>
> Please launch the desktop app with `--show-google-connect` to display the connection button. The integration syncs only calendars selected by the user. It does not send Google Calendar data to our servers or to AI providers, or use it for model training.
>
> Please continue the verification review. Thank you.

## Google Cloud와 실제 계정

**2026-12-27 Windows x64 시험** — 공개 ID만 포함한 PyInstaller 번들의 오프라인 DB·캘린더 검증은 통과했다. 번들에서 읽은 동일 ID로 소스의 인증 서비스를 실행해 임시 암호화 DB와 기본 브라우저로 시험했다. 승인 응답 후 최초 코드 교환에서 Google이 Client Secret을 요구했다. 갱신과 실제 일정 동기화는 확인하지 못했다. 공개 ID만으로 이 클라이언트를 배포하지 않는다.

- [ ] 개발·시험·운영 프로젝트를 분리하고 각 대상 환경의 Desktop app 클라이언트, Calendar API, 시험 사용자와 학교 관리자 허용 여부를 확인한다.
- [ ] 동의 화면의 브랜드·지원 주소·도메인·개인정보처리방침·삭제 방법을 확인한다. 요청 범위는 `openid`, `calendar.calendarlist.readonly`, `calendar.events` 세 가지다. 범위별 사용 이유와 합성 자료 시연을 준비하고 필요한 검증 승인과 프로덕션 게시 상태를 각각 확인한다.
- [ ] 데스크톱 번들에 해당 플랫폼의 운영용 Desktop app ID와 필요한 경우 같은 ID의 Desktop app Secret을 포함하고 개발용 환경 변수가 무시되는지 확인한다. Windows 시작 메뉴와 macOS Finder 실행을 따로 검증한다. 설정 누락 시 오프라인·주소 구독만 정상 제공되는지 확인한다.
- [ ] **전용 계정만** 사용한다. 기본 브라우저 승인·거절·취소·포트 회수, 설치본 설정을 사용한 코드 교환과 갱신, 재시작·만료·철회·재연결과 다른 계정 선택 거부를 양쪽 설치본에서 확인한다.
- [ ] 두 시험 계정에서 동일한 공유 캘린더와 이름이 같은 다른 캘린더를 선택한다. 미선택·숨김·읽기 전용·권한 강등, 연결 해제 후 원본 유지와 캐시 격리를 확인한다.
- [ ] 일반·종일 일정의 양쪽 생성·수정·삭제를 대조한다. 반복 원본·개별 이동과 취소·이후 분할·전체, 지역 시간 변경과 여름 시간 경계, 초대·알림·동시 수정·결과 유실을 웹과 대조한다. 테스트 도중 원본을 바꾸는 작업은 합성 캘린더 안에서만 한다.

## 회귀와 개인정보

2026-12-27 Windows에서 `test_google*.py` 162건 중 161건이 통과했다. 설치본의 공개 ID 사용 및 Secret 없는 모의 교환·갱신 검사는 통과했다. `test_browser_pkce_permissions_and_secret_boundaries`는 임시 파일을 읽는 단계에서 `PermissionError`가 재현되어 평문 잔존 검사를 완료하지 못했다.

- [x] 임시 DB로 기존 이관, 오프라인·상담·구독·홈, 잠금·다른 DB, 전체·부분 백업과 복원, 계정 격리 및 모의 요청 본문 검사
- [x] 모의 증분·만료·오프라인 복구·동시 요청·종료, 1천·1만 건과 대량 반복, Chrome 두 테마와 월 이동
- [ ] 실제 네트워크 전환·절전·장시간 메모리와 여러 날의 백업 주기를 측정한다. 강제 종료 뒤 재시작, 미완료 분할, 암호화된 임시 파일과 이전 DB 자료의 재노출 여부를 확인한다.
- [ ] 실제 로그인 직후 로그·오류·임시 폴더와 백업을 시험용 표식으로 점검한다. 승인 URL, 토큰, 일정 내용, 비공개 구독 주소를 시험 보고서에 복사하지 않는다.

## 빌드와 고지

- [x] [빌드 절차](../../BUILDING.md)의 소스·번들 키 슬롯 검증, pip 의존성 검사, certifi와 기존 자산 증빙 검사, macOS PyInstaller 데스크톱·자료 도구 빌드
- [x] macOS 시험 DMG 무결성과 소스 ZIP·릴리스 해시, 로컬 번들 서명 무결성, 읽기 전용 마운트 후 임시 DB 로그인 페이지 응답
- [ ] 새 가상환경에서 최종 의존성을 확정한다. 기존 Python 고지와 실제 번들의 차이를 해소한다. 특히 SQLCipher·바인딩 버전, 묶음으로 표기한 라이브러리와 개별 배포 이름, 새로 들어간 구성요소의 원문과 해시를 확인한다. 과거 ZIP의 해시를 새 값으로만 치환하지 않는다.
- [ ] 대상별 Python·네이티브·웹·폰트 목록을 새로 감사한다. MIT 원문, THIRD_PARTY_NOTICES, manifest, 라이선스 파일, LGPL·MPL 대응 소스, 프로그램 정보에서 보이는 원문을 대조한다. 로컬 감사 도구는 Git 추적 대상이 아니므로 검증 환경에 별도 준비한다.
- [ ] Windows x64에서 Python 3.14, PyInstaller, Inno Setup, WebView2로 새 설치·업데이트·삭제, 기존 DB 보존, 100/125/150% 배율과 키보드·두 테마를 확인한다. GitHub Actions 빌드와 업로드 전 번들 검증을 확인한다. 태그는 버전 확정 뒤에만 만든다.
- [ ] macOS 배포 대상 CPU별로 깨끗한 환경에서 설치·업데이트·정상 종료, 기본 브라우저 복귀와 다크 모드를 확인한다. 배포용 서명·공증·Gatekeeper 검사를 마친다.
- [ ] 깨끗한 빌드 폴더와 소스 ZIP·앱·설치본을 각각 확인한다. 미추적 파일, 중첩 압축파일, 개발용 ID·인증 JSON·사용자 토큰·DB·로그가 없는지 검사한다. 시험용 산출물과 실제 배포용 파일을 섞지 않는다.
- [ ] 같은 빌드의 설치 파일·대응 소스 ZIP·릴리스 JSON을 대조하고 버전별 검증 기록을 보관한 뒤 공개 여부를 결정한다. 현재 작업에서는 태그·업로드·공개를 수행하지 않았다.

### macOS 시험 빌드에서 다시 대조할 항목

아래는 감사 도구의 정규화된 이름과 버전 문자열을 기준으로 뽑은 32개 항목이다. 개별 이름이 없는 항목 중 pypdfium2는 PDFium, sherpa-onnx-core는 sherpa-onnx의 묶음 고지를 먼저 대조한다. onnxruntime은 복수 버전 표기에서 해당 플랫폼을 확인한다. 나머지는 출시 환경을 확정한 뒤 해당 버전의 원문과 실제 배포 파일을 대조한다.

<details>
<summary>버전과 이름 대조 결과 보기</summary>

| Python 배포 이름 | 시험 번들 | 현재 manifest |
| --- | --- | --- |
| aiohttp | 3.14.5 | 3.14.3 |
| cffi | 2.1.1 | 개별 이름 없음 |
| fastapi | 0.162.0 | 0.141.1 |
| httptools | 0.9.0 | 0.8.0 |
| idna | 3.20 | 3.19 |
| markupsafe | 3.0.4 | 3.0.3 |
| multidict | 7.2.1 | 6.9.1 |
| onnxruntime | 1.28.0 | 1.28.0 / 1.28.2 |
| opentelemetry-api | 1.45.2 | 개별 이름 없음 |
| orjson | 3.13.0 | 3.12.0 |
| propcache | 0.5.4 | 0.5.2 |
| pydantic | 2.14.2 | 2.13.5 |
| pydantic-core | 2.50.2 | 2.46.5 |
| pyobjc-core | 13.0 | 12.2.2 |
| pyobjc-framework-cocoa | 13.0 | 12.2.2 |
| pyobjc-framework-quartz | 13.0 | 12.2.2 |
| pyobjc-framework-security | 13.0 | 12.2.2 |
| pyobjc-framework-uniformtypeidentifiers | 13.0 | 12.2.2 |
| pyobjc-framework-webkit | 13.0 | 12.2.2 |
| pypdfium2 | 5.15.1 | 개별 이름 없음 |
| python-dotenv | 1.2.4 | 1.2.3 |
| python-engineio | 4.15.1 | 4.14.0 |
| python-socketio | 5.17.1 | 5.17.0 |
| setuptools | 84.2.1 | 84.0.0 |
| sherpa-onnx-core | 2.0.3 | 개별 이름 없음 |
| sqlcipher3 | 0.6.4 | 0.6.5 |
| starlette | 1.10.0 | 1.6.0 |
| uvicorn | 0.54.0 | 0.53.0 |
| uvloop | 0.23.0 | 0.22.1 |
| watchfiles | 1.3.0 | 1.2.0 |
| websockets | 17.4 | 17.1 |
| yarl | 1.25.1 | 1.24.5 |

</details>
