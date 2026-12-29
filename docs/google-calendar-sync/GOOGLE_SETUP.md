# 마음나래 Google 계정 연결 설정

2026-12-26 · 9단계 개발자용 · [인증 설계](ARCHITECTURE.md#5-인증과-계정-관리) · [검증 기록](TEST_PLAN.md)

캘린더 목록과 홈 위젯에 계정 연결과 일정 편집을 통합했다. 공개 배포는 보류 중이다. [배포 전 확인 목록](RELEASE_CHECKLIST.md)과 [사용 안내](USER_GUIDE.md)를 함께 확인한다. 로컬 일정과 기존 주소 구독, 모의 테스트에는 Google 프로젝트가 필요 없다. 아래 작업은 Google Cloud 프로젝트 관리자가 직접 진행한다.

## 1. 프로젝트와 동의 화면

1. [Google Cloud 프로젝트 생성](https://developers.google.com/workspace/guides/create-project) 안내에 따라 [콘솔](https://console.cloud.google.com/projectcreate)에서 프로젝트 이름과 조직·위치를 확인하고 만든다. 개발용과 배포용 프로젝트를 분리한다. 이후 각 단계에서 상단 프로젝트 선택을 확인한다.
2. **APIs & Services → Library**에서 Google Calendar API를 검색하고 **Enable**을 누른다. [API 활성화 절차](https://developers.google.com/workspace/guides/enable-apis)를 참고한다. 서비스 계정, API 키, 외부 인증 서버나 클라우드 DB는 필요 없다.
3. **Google Auth Platform → Branding**에서 처음이면 **Get started**를 누른다. 앱 이름, 지원 이메일, 대상 사용자, 개발자 연락처를 입력하고 데이터 사용 정책을 확인한다. 일반 공개용은 External을 선택한다. Internal은 해당 Workspace 또는 Cloud Identity 조직 안에서만 쓸 때 선택한다.
4. 개발 프로젝트는 External의 **Testing** 상태에서 **Audience → Test users → Add users**로 전용 시험 계정을 등록하고 저장한다. 실제 교직원 계정·상담 자료를 쓰지 않는다. 이 앱의 권한 조합에서는 [외부 테스트용 갱신 토큰이 7일 후 만료](https://developers.google.com/identity/protocols/oauth2#expiration)된다. 학교에서 외부 앱 사용을 제한하면 관리자 승인이 추가로 필요할 수 있다.
5. **Data Access → Add or remove scopes**에서 아래 세 권한만 선택하고 저장한다. [동의 화면·시험 사용자 설정](https://developers.google.com/workspace/guides/configure-oauth-consent)을 참고한다.

## 2. 요청 권한

| 범위 | 용도와 제한 |
| --- | --- |
| `openid` | [UserInfo](https://developers.google.com/identity/openid-connect/openid-connect#obtainuserinfo)에서 계정을 구분하는 `sub`만 읽는다. 이메일·프로필 대신 사용자가 정한 별칭을 쓴다. |
| `https://www.googleapis.com/auth/calendar.calendarlist.readonly` | [CalendarList.list](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/list)로 선택할 수 있는 기존 캘린더 목록을 조회한다. 구독 목록은 수정하지 않는다. |
| `https://www.googleapis.com/auth/calendar.events` | 기존 캘린더의 [일정 조회](https://developers.google.com/workspace/calendar/api/v3/reference/events/list)와 [등록](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert)·[수정](https://developers.google.com/workspace/calendar/api/v3/reference/events/patch)·[삭제](https://developers.google.com/workspace/calendar/api/v3/reference/events/delete)에 사용한다. |

[Calendar 권한 비교](https://developers.google.com/workspace/calendar/api/auth)에 따르면 `calendar.events.owned`는 본인 소유로 한정되어 편집 가능한 공유 캘린더를 다루기에 부족하다. 전체 캘린더 관리나 공유 권한 변경은 요청하지 않는다. Google이 부여하는 일정 권한은 앱에서 선택한 한 캘린더로 한정되지 않는다. 앱은 사용자가 선택해 표시·동기화를 켠 캘린더의 일정만 조회하며 쓰기 전 역할과 일정별 제약을 다시 확인한다.

## 3. 데스크톱 클라이언트와 실행 환경

**Google Auth Platform → Clients → Create client → Desktop app**에서 환경을 구분할 이름을 짓고 만든다. [Desktop app 생성 절차](https://developers.google.com/workspace/guides/create-credentials#desktop-app)를 따른다. 생성된 **Client ID**를 확인한다. 웹 앱의 고정 URL을 등록하거나 방화벽에 외부 인바운드 포트를 열지 않는다.

[데스크톱 인증 지침](https://developers.google.com/identity/protocols/oauth2/native-app)에 따라 앱은 시스템 기본 브라우저와 매번 달라지는 `http://127.0.0.1:<port>/`를 쓴다. 승인 코드는 같은 주소와 PKCE S256으로 교환한다. 같은 Desktop app의 Client Secret을 지정하면 코드 교환과 토큰 갱신에만 사용한다. 배포본에 포함된 값은 누구나 읽을 수 있다.

개발 시 아래 예시의 대체 문자열 전체를 개발용 Client ID로 바꾼다. 실행 프로세스의 환경 변수로 전달한다. 별도 파일을 읽지 않는다.

**Windows PowerShell**

```powershell
$env:MAEUMNARAE_GOOGLE_CLIENT_ID = '<개발용 Client ID>'
.\.venv\Scripts\python.exe main.py --show-google-connect --db .\build\google-trial\test.db
```

**macOS zsh**

```sh
MAEUMNARAE_GOOGLE_CLIENT_ID='<개발용 Client ID>' .venv/bin/python main.py --show-google-connect --db ./build/google-trial/test.db
```

### 로그인 후 연결이 실패할 때

- macOS에서 브라우저 승인 직후 ‘구글 계정 연결을 확인할 수 없습니다’가 표시되면 수정된 소스로 앱을 완전히 종료 후 다시 실행한다. 이전 버전에서 uvloop의 로그인 응답 서버를 닫을 때 코드 교환 전에 중단되는 문제를 수정했다. 이 오류만으로 Client Secret을 추가할 필요는 없다.
- Google 화면에서 접근이 차단되면 1절의 테스트 사용자 등록과 조직 정책을 확인한다.
- 브라우저에 ‘마음나래에서 연결 결과를 확인해 주세요’가 보이면 앱의 안내를 확인한다. 이 화면은 로그인 응답을 받았다는 뜻이다. 캘린더 권한 안내가 나오면 다시 연결하면서 목록과 일정 권한을 모두 선택한다.
- 앱에서 Client ID 오류를 표시하면 Desktop app 유형과 ID를 확인한다. Client Secret을 요구하면 같은 ID에 발급된 값을 사용한다. 아래 macOS zsh 예시는 입력값을 화면과 명령 기록에 남기지 않는다. 갱신에도 필요하므로 시험 앱을 다시 실행할 때도 입력한다.

프로젝트 루트에서 아래 명령을 실행한다. 기존 환경에 ID가 있으면 Secret만 묻는다. 최초 발급 시 받은 JSON의 `installed.client_id`와 `installed.client_secret`을 사용한다. 전체 비밀값을 잃어버렸다면 [Google 클라이언트 관리 안내](https://support.google.com/cloud/answer/15549257?hl=en)에 따라 같은 클라이언트에서 **Add Secret**으로 새 값을 발급한다.

```zsh
zsh -f scripts/google-trial.zsh
```

### 배포 시 주의 사항

- 빌드 시 플랫폼별 Desktop app의 ID와 필요한 경우 Secret을 [빌드 절차](../../BUILDING.md)에 따라 지정한다. 값이 없으면 구글 계정 연결을 사용할 수 없다.
- 설치본은 번들에 포함된 설정만 사용한다. 개발용 환경 변수는 무시한다. ID를 변경하면 기존 계정을 다시 연결해야 할 수 있다.
- 다운로드한 JSON, 서버용 비밀값, 사용자 토큰을 저장소·리소스·설치본·로그·지원 자료에 넣지 않는다. 접근 토큰은 열린 DB 세션의 메모리에서만 사용하고 갱신 토큰은 키 슬롯이 있는 운영 SQLCipher DB에만 저장한다. 앱 백업에서 제외한다. 운영 DB와 키 파일 자체를 복사하면 암호화된 인증 정보도 함께 복사되므로 시험에 쓰지 않는다.

### 배포용 ID 관리

- [Google OAuth 정책](https://developers.google.com/identity/protocols/oauth2/policies)에 맞춰 개발·시험과 운영 프로젝트를 분리한다. Windows와 macOS에 사용할 Desktop app 등록을 각각 관리하고 환경별로 승인한 ID와 배포 대상을 기록한다. 공개 저장소, Actions 로그나 설치 파일에 내려받은 OAuth JSON을 넣지 않는다.
- Windows 태그 빌드는 GitHub Actions 저장소 변수 `GOOGLE_CLIENT_ID_WINDOWS`와 Secret `GOOGLE_CLIENT_SECRET_WINDOWS`를 사용한다. 설치 폴더에서 두 값을 읽을 수 있다. 웹 앱용 Secret이나 JSON 전체를 등록하지 않는다.
- Windows 시작 메뉴와 macOS Finder에서 시험한다. 개발용 ID나 사용자 인증값을 배포용으로 돌려쓰지 않는다.
- [Desktop 앱 지침](https://developers.google.com/identity/protocols/oauth2/native-app)의 PKCE와 시스템 브라우저 방식으로 승인, 첫 코드 교환, 앱 재시작 후 갱신, 권한 취소와 재승인을 각각 확인한다. 실제 설치본의 설정으로 교환이나 갱신이 실패하면 배포를 중단한다. 모의 성공은 실제 승인을 대신할 수 없다.
- 시험할 때도 앞의 예시처럼 별도 경로를 사용한다. 처음 만든 DB에는 합성 자료만 넣고 실제 업무용 DB와 섞지 않는다.

## 4. 공개 배포 전 확인

[영문 심사 안내](OAUTH_REVIEW_GUIDE.md)의 실행 명령을 운영 프로젝트에 연결된 심사용 설치본으로 확인한다. 일반 실행에서는 새 연결 버튼이 숨겨진다. 심사자에게 인증 설정 파일이나 계정 비밀번호를 전달하지 않는다. [제출 전 확인과 회신 초안](RELEASE_CHECKLIST.md#oauth-심사-제출)을 참고한다.

[OAuth 정책](https://developers.google.com/identity/protocols/oauth2/policies)과 [브랜드 검증](https://developers.google.com/identity/protocols/oauth2/production-readiness/brand-verification)을 확인한다. 공개 홈페이지와 개인정보처리방침을 준비하고 승인 도메인 소유권을 확인한다. Google에서 읽고 쓰는 자료, 저장 위치와 보관 기간, 연결 해제·삭제 방법, 지원 연락처를 실제 동작과 일치시킨다. 안내 페이지에서 인증 응답을 받지 않는다.

일정 접근은 민감한 권한이다. 배포 프로젝트 **Data Access**에서 현재 권한 분류를 확인한다. 외부 공개는 [민감 권한 검증](https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification) 대상이라고 보고 예외 적용 여부를 확인한다. **Audience**에서 프로덕션 게시 절차를 진행하고 **Verification Center**에서 필요한 검증을 신청한다. 게시 상태와 검증 승인 여부를 각각 확인한다.

각 권한의 사용 이유와 더 좁은 범위가 부족한 이유를 적는다. 앱 이름과 클라이언트 ID가 보이는 영어 동의 과정, 권한별 실제 사용을 합성 일정으로 시연한 일부 공개 YouTube 영상 등을 제출한다. 승인 코드·토큰은 촬영하지 않는다. 검증 결과와 학교 관리자 정책을 확인한 후 배포한다. [Google API 사용자 데이터 정책](https://developers.google.com/terms/api-services-user-data-policy)의 용도 제한, 공개 안내와 삭제 절차를 검토하고 실제 제품과 일치시킨다. 권한·브랜드 변경 시 재검증 필요 여부도 확인한다.

## 5. 교체와 철회

- **사용자 인증 만료** 시에는 같은 계정으로 다시 연결한다. 다른 계정을 선택하면 기존 연결은 유지된다. 이 DB에서 해제하면 그 계정의 인증값·선택·캐시가 지워지며 Google 일정은 삭제되지 않는다.
- **사용자 토큰 유출 또는 전체 권한 철회** 시에는 [Google 계정의 연결 관리](https://myaccount.google.com/connections)에서 앱 접근을 취소한다. [Google의 권한 철회 범위](https://developers.google.com/identity/protocols/oauth2/native-app#tokenrevoke)는 같은 계정과 프로젝트의 다른 클라이언트에도 미친다. 영향을 안내하고 별도 동의를 받은 경우에만 서비스에서 철회를 요청한다. 로컬 해제 뒤 네트워크 오류가 나면 Google 계정에서 직접 확인한다.
- **Client ID 교체** 시에는 새 Desktop app을 만들고 시험·검증 후 실행 환경의 ID를 교체한다. 계획된 전환이면 기존 ID에서 먼저 연결을 해제한다. 다른 ID의 저장값은 조회·갱신에 사용되지 않는다. 새 ID로 계정별 재승인 후 캘린더를 다시 선택한다. 사용자 토큰을 복사하지 않는다. 전환을 확인한 뒤 기존 클라이언트를 폐기한다.
- **콘솔에서 발급된 비밀값 노출** 시에는 [Google 클라이언트 관리](https://support.google.com/cloud/answer/15549257?hl=en)의 교체 절차를 따른다. 해당 클라이언트에서 새 비밀값을 만들고 사용처 전환 여부를 확인한 후 이전 값을 비활성화·삭제한다. Desktop app에서 교체한 값이 필요하면 해당 플랫폼의 빌드 설정을 갱신하고 새 설치본으로 재검증한다. 사용자 권한 철회는 별도로 처리한다.
