# 마음나래 Google Calendar 양방향 동기화 설계

2026-12-26 · 1단계 설계 · 2단계 저장 계층 · 3단계 계정 인증 · 4단계 API 통신·변환 · 5단계 동기화 · 6단계 일반 일정 변경 · 7단계 반복 일정과 예외 · 8단계 화면 통합 · 9단계 통합 검증과 배포 준비 · 기준 `777e8bb`, 앱 1.5.4, 운영 DB v12 → v13 → v14

[진행 기록](PROGRESS.md) · [검증 계획](TEST_PLAN.md) · [사용 설명서](USER_GUIDE.md) · [배포 전 확인](RELEASE_CHECKLIST.md)

## 1. 원본과 쓰기 경계

양방향의 범위는 **사용자가 연결하고 선택한 Google 캘린더와 그 캘린더 전용 편집기 사이**다. Google에서 변경한 내용은 조회해 캐시하고, 마음나래에서 명시적으로 저장·삭제한 Google 일정은 API로 보낸다. 앱이 실행 중이고 DB가 열렸을 때만 데스크톱에서 Google에 직접 HTTPS로 접속한다. 중계 서버, 웹훅, 외부 DB, 상주 프로세스가 필요 없다.

| 유형 | 원본과 표시 | 허용하는 변경 |
| --- | --- | --- |
| Local Calendar | 현행 SQLCipher의 사용자 일정과 상담·자문 등 원본 자료 | 기존 저장소와 예약·일지 흐름만 사용 |
| ICS Subscription · `google_ics` | 기존 비공개 주소에서 받은 마지막 정상 ICS | 이름·색·주소·표시·연결 해제만 로컬에서 처리. 일정은 읽기 전용 |
| Google API Calendar · `google_api` | Google Calendar가 원본. 별도 암호화 캐시에서 표시 | 선택한 계정과 캘린더의 일정만 온라인에서 생성·수정·삭제 |

공휴일과 NEIS 학사일정도 종전대로 유지한다. 같은 Google 캘린더를 ICS와 API로 연결하거나 두 계정으로 조회해도 별도 항목이다. 이름·날짜·제목·UID로 병합하거나 중복을 자동 삭제하지 않는다. 유형 간 자동 동기화·복사·이전, 드래그 이동, 일괄 업로드, 오프라인 전송 대기열을 두지 않는다. 사용자가 계정을 연결하고 캘린더를 선택한 기록이 없으면 DB를 열거나 업그레이드해도 Google API를 호출하지 않는다.

## 2. 현재 구조와 변경 지점

경로는 별도 표시가 없으면 `maeumnarae/` 기준이다. 저장·인증·Calendar API와 자동 동기화, 일반·반복 일정 변경 서비스를 구현했다. 아래는 초기 계획이며 실제 화면 통합 방식은 8절에 기록했다.

| 현재 파일 | 현재 동작 | 변경 방향 |
| --- | --- | --- |
| [core/models.py](../../maeumnarae/core/models.py) | `Calendar`와 `CalendarEvent`가 source를 제한한다. 로컬 입력 `CalendarEventInput`은 양수 캘린더 번호와 시간대가 있는 시작 시각을 요구한다. | 표시 모델에만 `google_api` 추가. 로컬 입력 검증 유지 |
| [repositories/calendar/calendar_repo.py](../../maeumnarae/repositories/calendar/calendar_repo.py) | `list`가 DB 캘린더와 구독·공휴일·NEIS를 합친다. `local_period`는 revision별 최대 3개 기간을 보관한다. `events`는 사용자·상담·집단·자문·특별교육·교육/행사 자료를 조회한다. | 목록에 API 표시 설정만 추가. 로컬 쿼리에 넘길 ID를 custom·counseling으로 한정. 로컬 저장·삭제·예약·시간 이동은 그대로 유지 |
| [google_calendar_repo.py](../../maeumnarae/repositories/calendar/google_calendar_repo.py), [google_calendar.py](../../maeumnarae/services/calendar/google_calendar.py), [google_calendar_editor.py](../../maeumnarae/views/calendar/google_calendar_editor.py) | 이름과 달리 모두 ICS 전용이다. 주소 검증, 연결 확인, 암호화 DB의 `google_calendar_subscriptions`, URL·revision 조건부 저장, 마지막 정상본 유지, 반복 전개와 읽기 전용 상세를 담당한다. | 기존 테이블·동작 유지. 필요한 경우 연결 버튼 명칭만 구분. OAuth 처리나 API 캐시를 넣지 않음 |
| [services/calendar/calendar_window.py](../../maeumnarae/services/calendar/calendar_window.py) | 클라이언트별 홈·전체 화면 공유. `load/read`로 캐시 우선 표시, `refresh`로 외부 일정 갱신, `_shared`로 중복 요청 합침, 기준 월 ±3개월 준비 | `linked_summaries`, `event_detail`, 준비 대상에 API 추가. 월별 사전 조회가 각각 동기화를 시작하지 않도록 함 |
| [services/calendar/fullcalendar_events.py](../../maeumnarae/services/calendar/fullcalendar_events.py) | `CalendarEventSummary`, `event_key`, 아이콘, KST 범위와 편집 가능 여부를 제공한다. | 유형·읽기 상태 구분. 기본 드래그 비활성 유지. 원격 식별자와 상세는 브라우저 그리드에서 제외 |
| [views/calendar/calendar_view.py](../../maeumnarae/views/calendar/calendar_view.py), [widgets/calendar.py](../../maeumnarae/widgets/calendar.py) | 전체 화면과 홈이 요약·상세를 공유하지만 추가, 열기, 새로고침 분기가 다르다. 전체 화면은 0.5초마다 DB 변경을 확인하고 별도 구독 타이머를 쓴다. | 두 화면의 초기 표시, 강제·주기 갱신, 클릭 분기에 API 포함. 0.5초 검사는 DB 전용으로 유지 |
| [views/calendar/calendar_event_editor.py](../../maeumnarae/views/calendar/calendar_event_editor.py) | 신규 등록 시 사용자 일정과 상담 예약을 분기하며 예약용 자료를 불러온다. 기존 편집은 custom 전용이다. | 진입 전에 로컬 목록만 전달하고 내부 ID 사전도 필터링. Google 입력은 독립된 빈 양식으로 시작 |
| [core/database.py](../../maeumnarae/core/database.py), [core/live_database.py](../../maeumnarae/core/live_database.py) | SQLCipher, 경로별 잠금, 작업별 연결과 트랜잭션, 키 슬롯, 세션 무효화와 버전 검사 | 운영 전용 표와 이관 검사 추가. 키 관리, 암호 변경 및 복구 방식 유지 |

ICS는 현재 HTTPS 비공개 주소만 허용하고 리디렉션을 거부한다. 다운로드 한도 5,000,000바이트, 동시 4건, 갱신 간격 900초와 구독별 잠금을 유지한다. `icalendar`와 `recurring_ical_events`가 기간 내 반복을 전개한다. API는 ICS를 내려받거나 가짜 구독을 만들지 않는다.

**ID 충돌 방지.** 공휴일은 -1, NEIS는 -2, ICS는 `-(구독 id + 2)`이고 현재 `set_visible`은 -3 이하를 모두 ICS로 해석한다. API 캘린더는 전용 표의 양수 정수 키를 쓴다. UI에서 반드시 `(source, id)`로 전달하고 API 표시 토글은 전용 저장소로 분기한다. 기존 숫자 전용 메서드에는 API 객체를 넘기지 않는다. 특히 `calendar_event_editor.sources`와 `local_period`에서 같은 번호의 숨긴 로컬 일정이 선택·노출되지 않게 한다. 그리드의 기존 문자열 키 `calendar_id:source:id`는 유지한다. 클라이언트가 보낸 키는 현재 화면의 서버 측 목록에서만 해석하며 저장 시 DB에서 소속을 다시 확인한다.

## 3. 모듈별 역할

| 구현 또는 예정 경로 | 책임과 경계 |
| --- | --- |
| `services/calendar/google_auth.py` | 외부 브라우저 승인, 일회용 콜백, 계정 확인, 갱신·해제. 토큰은 Python 내부에서만 사용 |
| `services/calendar/google_api.py` | 고정된 Calendar v3 엔드포인트, 페이지 조회, 요청 필드 제한, 조건부 변경, 안전한 오류 분류. 로컬 저장소를 참조하지 않음 |
| `repositories/calendar/google_api_repo.py` | 현재 Database에서 계정·선택 캘린더·캐시 조회와 조건부 커밋, 삭제. HTTP 호출 없음 |
| `services/calendar/google_sync.py` | 중복 작업 제어, 전체·증분 반영, 읽기 전용 상태, 사용자 변경 후 재조회 |
| `services/calendar/google_event_editor.py` | 편집 대상과 초안 유지, 저장·삭제 확인, 충돌 검토와 단건 재조회 |
| `services/calendar/google_api_events.py` | 전용 입력 검증, 허용 필드와 시간대 변환 |
| `services/calendar/google_recurrence.py`, `google_series_editor.py` | 표시 기간 전개, 예외 대체, 편집 범위와 분할 복구 |
| `views/calendar/google_api_editor.py` | 전용 상세·등록·수정·삭제와 충돌 확인. 계정 관리는 같은 폴더의 `google_accounts.py` |

별도 ORM, 범용 동기화 프레임워크, 신규 작업 큐는 도입하지 않는다. 기존 `services/system/http.py`는 제한된 GET에 맞춰져 있다. 인증·변경에는 기존 `httpx`와 `services/system/tls.py`의 검증 설정을 사용하고 시간·응답 크기 제한, 리디렉션 금지, 취소 확인을 적용한다. 계정 간 공용 Authorization 헤더를 두지 않는다.

## 4. 운영 DB v14와 저장소

현재 DB와 같은 SQLCipher 파일 안에 v13의 표 3개와 v14의 분할 기록 표를 둔다. `calendars`, `calendar_events`, 상담·사례·구독 표의 열, 값, 외래 키, 작성자 트리거는 바꾸지 않는다. 구체적인 제약은 [운영 DDL](../../maeumnarae/core/google_api_schema.py)과 [저장 모델](../../maeumnarae/core/google_api_models.py)에 정의한다.

| 표 | 열과 제약 |
| --- | --- |
| `google_api_accounts` | `id INTEGER PRIMARY KEY AUTOINCREMENT`, `subject TEXT UNIQUE NOT NULL`(Google sub), `label TEXT`(사용자 별칭), `db_scope TEXT`, `client_id TEXT`, `granted_scopes TEXT`, `refresh_token BLOB`(SQLCipher 보호, 재인증 시 NULL 가능), `auth_revision INTEGER`, `state TEXT` |
| `google_api_calendars` | `id INTEGER PRIMARY KEY AUTOINCREMENT`, `account_id INTEGER FK`, `remote_id TEXT`, `name, color, time_zone, access_role TEXT`, `visible, sync_enabled INTEGER`(각각 0 또는 1), `revision INTEGER`, `sync_token TEXT NULL`, `query_version INTEGER`, `last_success_at, error_code TEXT NULL`. UNIQUE(account_id, remote_id) |
| `google_api_events` | `id INTEGER PRIMARY KEY AUTOINCREMENT`, `api_calendar_id INTEGER FK`, `remote_event_id TEXT`, `etag, status, event_type TEXT`, `all_day INTEGER`, `start_value, end_value, start_zone, end_zone TEXT`, `summary, location, description TEXT`, `recurrence_json, recurring_event_id, original_start TEXT`, `can_edit INTEGER`. UNIQUE(api_calendar_id, remote_event_id) |
| `google_api_splits` | `api_calendar_id` 기본 키와 삭제 연쇄 참조, 기존·신규 원격 ID와 버전, 줄일 규칙, 신규 본문의 비교용 해시, 진행 상태. 캘린더별 미완료 분할 1건. 초안·인증값 없음 |

- 부모 참조는 NOT NULL, 계정 → 캘린더 → 일정 순서로 ON DELETE CASCADE. 원격 ID는 불투명한 문자열이다. 계정별 실제 calendarId를 사용하고 `primary` 별칭, 이메일, iCalUID를 공유 키로 쓰지 않는다. 표시 해제는 연결 해제와 구분한다.
- 시간 일정은 UTC로 정규화한 시작·종료와 원래 IANA 시간대를 보존한다. 종일은 ISO 날짜 두 개다. 일반 행은 시작·종료 필수, 취소 예외는 식별 필드만 허용한다. 반복 규칙 배열 외에 응답 전체 JSON, 참석자 목록, 회의 링크, 첨부, 주최자 정보는 보관하지 않는다.
- 조회 인덱스는 `(api_calendar_id, all_day, start_value, end_value)`와 `(api_calendar_id, recurring_event_id, original_start)`로 시작한다. 반복 원본은 시작일 필터와 별도로 읽는다. 검색 색인·통계·상담 보고서·AI 입력에 포함하지 않는다.
- `db_scope`는 운영 DB의 binding_id와 정규화된 실제 경로를 묶은 식별값이다. 경로만으로 세션을 식별하지 않는다. 바인딩이 없는 이전 형식에는 새 연결을 허용하기 전에 기존 운영 DB 전환 절차를 따른다. 바인딩·경로·클라이언트 불일치 시 캐시 표시·토큰 사용을 중지하고 재연결한다. 다른 DB로 행을 복사하지 않는다.

### 2단계 저장소 사용 규칙

- [GoogleApiRepository](../../maeumnarae/repositories/calendar/google_api_repo.py)는 키 슬롯이 있는 운영 DB만 사용한다. 기존 `database_id`로 바인딩과 실제 경로를 구분한다. 계정 목록에는 갱신 토큰을 넣지 않으며 별도 메서드에서 소속과 인증 세대를 검사하고 `SecretBytes`로 주고받는다. 디스크 보호는 SQLCipher가 담당한다.
- 사용자가 선택한 캘린더의 행에 동기화 상태도 둔다. `visible`을 끄면 조회와 갱신을 모두 막는다. `sync_enabled`만 끄면 저장된 일정은 조회할 수 있다. `sync_status`는 두 설정과 오류 코드, 마지막으로 받은 토큰에서 계산한다. 권한이 바뀌면 이전 캐시를 비운다. 시간대만 바뀌면 토큰을 무효화하고 전체 조회 성공 시 교체한다.
- `commit_sync`는 호출자가 처음 조회한 캘린더 모델과 완성된 변경 묶음을 받는다. 트랜잭션 안에서 현재 계정·캘린더와 비교한 뒤 전체 교체 또는 증분 반영, 새 토큰과 성공 시각 기록을 함께 처리한다. 변경 뒤에는 반환된 새 모델을 사용한다. 실패 기록은 정해 둔 코드만 허용한다.
- `events`의 기간은 한국 날짜 기준으로 종료일을 제외한다. 원본과 함께 실제 기간 또는 원래 기간이 겹치는 예외를 포함한다. 7단계 표시 서비스가 이를 전개한다.

### 이관과 백업의 경계

7단계에서 v13의 표와 색인을 먼저 검사하고 분할 기록 표만 추가해 v14로 올린다. 새 DB와 v12 이하는 최신 구조를 한 번에 만든다. 기존 v9~13 백업 지원을 유지한다. 분할 기록도 `GOOGLE_API_TABLES`에 포함해 백업·복원과 키 교체 보관 사본에서 제외한다. 연결을 해제하면 진행 기록도 사라지므로 미확인 분할은 먼저 구글 캘린더 웹에서 확인한다. 아래는 v13 도입 당시의 결정이다.

1. 운영 DB를 v13으로 올렸고 `BACKUP_SCHEMA_VERSIONS`에 **9~12를 유지했다**. 과거 사례관리 개발 DB도 같은 번호를 쓴 적이 있어 버전만 믿지 않는다. `read_schema_version`의 v12 사례 표 검사 유지, 새 버전은 필수 표와 열도 검증한다. 불완전한 동번호 DB는 쓰기 전에 중단한다.
2. 운영 전용 DDL을 백업용 `SCHEMA`와 분리한다. 신규 생성과 구버전 `initialize`의 기존 이관 마지막에 빈 표·인덱스를 한 번 생성한다. 운영 키 슬롯 경로의 `_bound_database`까지 동일한 검사를 적용한다. 외래 키 검사와 버전 기록을 한 트랜잭션에서 끝내고 실패 시 롤백한다. 기존 일정 변환이나 Google 접속은 없다.
3. API 연결 정보, 별칭, 인증·동기화 토큰, 캐시 **전체를 모든 앱 백업에서 제외**한다. ICS는 기존 정책대로 전체 및 개인 백업에, 사용자 일정은 기존 분류대로 보존한다. API 표가 비어 있어도 백업·복원 동작을 검증한 뒤에만 인증 저장을 허용한다.

| 경로 · `services/data_management/` | 필요한 처리 |
| --- | --- |
| `partial_backup.py`, `partial_backup_files.py` | `_schema`가 DDL에서 COLUMNS·ORDER를 만들고 상담·학교 범위는 차집합으로 결정한다. API 표는 COLUMNS 밖에 두고 `_check_schema`에서 운영 전용 표의 이름과 열을 별도로 검증한 뒤 내보낼 집합에서 뺀다. 임의 표 허용 금지 |
| `independent_backup.py`, `database_maintenance.py`, `backup_files.py` | 명시적 행 복사와 `sqlite_sequence` 복사에서 운영 표 제외. `_snapshot`은 페이지 복사로 삭제된 내용까지 따라갈 수 있으므로 새 버전의 수동 전체 백업도 허용 표만 새 암호화 파일에 복사한다. 기존 암호·형식 및 검증 경로 유지. 실패 시 원본 파일 복사로 대체 금지 |
| `automatic_backup.py`, `external_backup.py`, `core/backup_keys.py` | 자동·복원 전·초기화 전·외부 복사도 제외된 산출물만 사용한다. 기존 인증된 메타데이터와 구버전 호환 검사 유지 |
| `restore_source.py`, `restore_staging.py`, `backup_files.py` | 백업 입력에 API 표나 해당 sequence가 있으면 거부한다. 전체 복원 후보에는 앱 DDL로 빈 운영 표 생성. 부분 복원은 현재 DB를 복제한 뒤 병합하므로 **교체 사본에서만** 기존 API 계정과 종속 행을 비운다. 성공 시 세션 무효화·재연결, 실패 시 기존 연결 유지 |
| `database_maintenance.py` | 인수인계·초기화 시 연결과 캐시 제거. 복원·초기화 전에 재연결 필요성을 안내한다. Google 원본과 다른 DB의 권한은 건드리지 않는다. |

**키 교체 사본** · [key_rotation.py](../../maeumnarae/core/key_rotation.py)는 구글 계정 또는 전용 번호 발급 이력이 있으면 이전 키로 여는 보관 사본에 검증한 일반 자료와 빈 운영 표만 생성한다. 원본과 보관 사본을 각자의 해시로 검증한다. 기존 교체 기록에 별도 사본 해시가 없으면 종전의 원본 해시로 검사한다. 새 키를 적용한 실제 운영 파일은 같은 DB이므로 연결을 보존하고 이전 세션을 무효화한다.

복원 검사 시작 시 같은 DB의 경로 잠금 안에서 진행 중인 쓰기가 끝난 후 작업 폴더를 등록한다. 검사 실패·계획 닫기·적용까지 동기화 서비스는 새 조회와 저장을 중단한다. 대기 중이던 응답도 저장소에서 검사한다. `apply_restore`의 파일 서명·revision 검사를 그대로 유지한다. DB 키 교체와 비밀번호 변경은 기존 SQLCipher 경로를 따르고 열린 세션의 인증 상태를 다시 확인한다.

## 5. 인증과 계정 관리

[Desktop App 인증](https://developers.google.com/identity/protocols/oauth2/native-app)과 [OAuth 정책](https://developers.google.com/identity/protocols/oauth2/policies)을 따른다. 앱 운영 서버는 필요 없다. 배포자는 Google Cloud 프로젝트에서 Calendar API를 활성화하고 데스크톱 클라이언트, 동의 화면, 개인정보 처리 안내와 필요한 검증을 준비한다.

1. 사용자가 **구글 계정 연결**을 누른 경우에만 인증을 시작한다. 시스템 기본 브라우저를 열고 pywebview 내부 로그인, 코드 붙여넣기, 외부 콜백 서비스는 쓰지 않는다. Python에서 `127.0.0.1`의 임시 포트를 먼저 열어 일회용 응답만 받는다. NiceGUI 서버와 분리하고 요청 로그를 끈다.
2. 요청마다 독립된 state와 PKCE S256 verifier를 메모리에 생성한다. 예상 Host·경로·state·시도 세대·DB 세션을 확인하고 성공 코드 하나만 같은 redirect URI와 verifier로 교환한다. 거절·중복·시간 초과·잠금·창 닫기 시 리스너와 임시 값을 정리한다. 응답은 일반 텍스트로 보내고 본문에는 외부 리소스와 인증값을 넣지 않는다.
3. [권한 목록](https://developers.google.com/identity/protocols/oauth2/scopes) 기준으로 `openid`, `https://www.googleapis.com/auth/calendar.calendarlist.readonly`, `https://www.googleapis.com/auth/calendar.events`를 함께 요청한다. 공유 캘린더의 쓰기를 위해 owned 전용 범위보다 넓다. 전체 calendar 관리·ACL·주소록 권한은 요청하지 않는다. 설치형 앱의 단계적 권한 추가에 의존하지 않는다. 실제 부여 범위를 검사하고 필수 권한이 빠지면 연결을 완료하지 않는다.
4. [OpenID Connect UserInfo](https://developers.google.com/identity/openid-connect/openid-connect)에서 발급받은 접근 토큰으로 Google의 `sub`를 확인한다. 검증되지 않은 ID 토큰의 내용을 신뢰하지 않는다. 이메일·프로필 권한 없이 계정 별칭을 사용한다. 재인증 시 다른 sub가 돌아오면 기존 연결·캐시를 덮어쓰지 않는다. 새 계정 연결은 따로 시작한다.
5. 4단계부터 [CalendarList.list](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/list)의 모든 페이지를 읽어 선택지를 보여 준다. 동의 범위가 전체 캘린더 일정에 미치며 앱은 사용자가 선택한 항목만 읽고 쓴다는 점을 알린다. 미선택 목록은 저장하지 않는다. [accessRole](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList)에 따라 owner·writer만 쓰기 후보, reader와 writerWithoutPrivateAccess는 보수적으로 읽기 전용, freeBusyReader와 알 수 없는 역할은 제외한다. 공유 권한 외에 개별 일정 제한도 적용한다.
6. 갱신 토큰은 잠금 해제된 운영 SQLCipher DB에만 저장한다. BLOB 형식 자체는 보호 수단이 아니다. 접근 토큰과 만료 시각은 해당 세션 메모리에만 둔다. 계정별 갱신을 직렬화하고 새 갱신 토큰이 있으면 조건부 교체한다. 재발급 응답에 없으면 같은 연결의 유효한 기존 값만 유지한다. 신규 연결에 필요한 갱신 토큰이 없으면 다시 동의하도록 안내한다.
7. 데스크톱은 공개 클라이언트다. 공개 client ID만 배포 설정으로 주입하고 비밀값, 다운로드한 인증 JSON, token.json을 소스·번들·평문 설정에 두지 않는다. 기본적으로 `client_secret`을 생략한다. 개발 시험에서 같은 ID에 대해 `MAEUMNARAE_GOOGLE_CLIENT_SECRET`을 제공하면 코드 교환과 갱신 요청 본문에만 포함한다. 실제 등록에서 코드 교환과 갱신이 모두 되는지 배포 전에 시험한다. 실패하면 평문 내장 없이 배포 방식을 재검토한다. 미설정 시 기존 로컬·ICS 기능은 정상 제공한다.

**해제와 만료.** 표시 끄기는 갱신을 멈추고 캐시를 숨긴다. 캘린더 연결 해제는 해당 캐시와 선택만, 이 DB의 계정 해제는 소속 캘린더·토큰까지 지운다. [Google 권한 철회](https://developers.google.com/identity/protocols/oauth2/native-app#tokenrevoke)는 같은 계정·프로젝트의 다른 클라이언트 토큰에도 영향을 줄 수 있어 별도 확인 후에만 요청한다. 실패해도 로컬 삭제를 막지 않고 Google 계정에서 해제하는 방법을 안내한다. 재인증 불가·철회 확인 시 해당 토큰과 표시 캐시를 폐기한다. 일시적 통신 실패와 구분한다.

**로그.** 전송 오류는 HTTP 상태와 허용한 사유 코드만 읽고 고정된 한국어 안내로 바꾼다. URL·쿼리·헤더·요청 및 응답 본문·이메일·계정과 일정 ID·토큰·예외 원문·검증 입력값을 로그, 알림, 저장된 오류, 시작 로그에 남기지 않는다. httpx/httpcore 추적, 콜백 접근 로그, 예외 체인과 백그라운드 작업의 미처리 예외도 점검한다. 인증 정보는 NiceGUI 저장소·브라우저·클립보드·명령행에 넘기지 않는다.

### 3단계 서비스 사용 규칙

[GoogleAuthService](../../maeumnarae/services/calendar/google_auth.py)는 열린 DB와 [데스크톱 번들 또는 개발 환경의 ID와 선택적 Secret](GOOGLE_SETUP.md)를 받는다. 앱 시작 시에는 생성하지 않고, DB가 열리면 설정을 확인해 동기화 서비스가 생성한다. 같은 NiceGUI 이벤트 루프에서 호출하고 DB 작업·브라우저 실행·인증서 준비는 작업 스레드로 분리한다. [인증 통신 모듈](../../maeumnarae/services/calendar/_google_oauth.py)은 비동기 루프백과 고정된 Google 인증 주소만 사용한다. 승인 대기는 기본 180초, 개별 HTTPS 요청은 전체 20초와 응답 64 KiB로 제한한다.

- `await service.accounts()`는 현재 연결과 재연결할 계정만 반환한다. `await service.connect(별칭)`은 새 연결, `previous=계정`은 동일 계정 재인증이다. 각 로그인에는 새 갱신 토큰이 필요하다. 재인증은 같은 범위의 선택만 남기고 이전 일정과 증분 조회 값을 비운다.
- `await service.access_token(계정)`은 호출 시 남은 시간이 60초 이하면 갱신한다. 호출자는 401을 받으면 `rejected=거절된_값`으로 한 번만 다시 요청한다. 갱신과 해제는 DB 상태·클라이언트·세대·계정별로 직렬화한다. 접근 값은 해당 Database 객체에만 두고 잠금·세대 변경 시 비운다. 갱신 값 교체는 현재 연결과 직전 값이 모두 같을 때만 허용한다. 갱신 응답에 새 값이 없으면 기존 값을 유지한다.
- `await service.disconnect(계정)`은 이 DB에서 삭제한다. 별도 동의를 받은 `revoke=True`만 Google에 철회 요청을 보낸다. 철회 실패 메시지는 로컬 삭제 완료와 수동 해제를 안내한다. 임시 장애 시에는 자동으로 연결을 삭제하지 않는다.
- 사용자 취소는 로그인 작업의 `cancel()`, 창 종료는 `service.close()`와 진행 중인 작업 취소를 함께 사용한다. 후속 화면은 `GoogleAuthError`의 고정 안내만 표시한다. 브라우저에 계정 모델 전체나 반환된 `SecretStr`을 전달하지 않는다.
- 기존 httpx와 TLS 설정으로 요청 대상·본문·크기·시간을 한정하고 표준 라이브러리로 임시 포트와 PKCE를 처리한다. 이번 범위에 별도 `google-auth`, `google-auth-oauthlib`, `google-api-python-client`가 필요하지 않다. 인증값 수명을 운영 DB 잠금과 일치시키고 백업 제외 정책을 재사용하므로 `keyring`과 평문 대체 저장도 도입하지 않는다. 의존성·라이선스 고지와 패키징 입력은 그대로다.

## 6. 조회와 증분 동기화

### 4단계 클라이언트 사용 규칙

[GoogleApiClient](../../maeumnarae/services/calendar/google_api.py)는 열린 세션의 인증 서비스와 연결된 계정 하나를 받는다. 메서드는 모두 비동기다. 호출만으로 캘린더를 선택하거나 일정 캐시·동기화 값을 변경하지 않는다.

- `list_calendars()`와 `get_calendar(remote_id)`는 [CalendarList.get](https://developers.google.com/workspace/calendar/api/v3/reference/calendarList/get)과 목록 API의 동일한 필드를 `GoogleCalendarInput`으로 변환한다. 기존 권한으로 해당 계정의 별칭·색·시간대·접근 역할을 확인한다. 삭제·숨김·제한 역할은 선택 대상에서 뺀다.
- 일정 메서드는 저장소에서 선택한 `GoogleApiCalendar`만 받는다. 인증 서비스가 요청 전후에 DB·계정·세대·선택·표시·동기화 상태를 재검사한다. `list_events(calendar)`는 전체, `incremental=True`는 그 모델의 시작 토큰을 쓴다. 페이지의 역할·시간대가 다르면 중단하고 캘린더 상세를 다시 확인한다. 마지막 토큰까지 확인한 `GoogleEventList`만 반환한다. `list_instances`는 무한 반복을 피하기 위해 시간대가 있는 시작·종료와 원본 ID를 요구한다.
- [변환 모듈](../../maeumnarae/services/calendar/google_api_events.py)은 `GoogleEventInput`에 날짜와 UTC 시각을 구분해 넣는다. 오프셋이 없으면 명시된 지역 시간대로 해석한다. 일광 절약 시간 전환으로 한 시각을 확정할 수 없으면 중단한다. 취소 회차는 원본과 원래 시작을 보존한다. 참석자 유무를 확인할 때는 응답 상태만 요청하고 저장하지 않는다. 특수 유형·잠금·반복 원본 등은 읽기 전용이다.
- `create_event`와 `update_event`는 `GoogleEventWrite`만 받는다. 수정 시 생략은 유지, 빈 문자열은 해당 글 삭제다. 쓰기 전 역할을 조회하고 수정·삭제는 [Events.get](https://developers.google.com/workspace/calendar/api/v3/reference/events/get)으로 대상과 버전을 검사한다. 생성 결과가 불분명하면 `GoogleApiError.uncertain`과 `event_id`로 후속 조회가 가능하다. 화면에는 고정 안내만 표시한다.
- [전송 모듈](../../maeumnarae/services/calendar/_google_api_http.py)은 기존 httpx를 사용한다. [Google Python SDK의 스레드 안전성 안내](https://googleapis.github.io/google-api-python-client/docs/thread_safety.html)에 따라 스레드 간 공유가 어려운 httplib2 객체를 도입하지 않았다. 인증과 같은 이벤트 루프에서 요청마다 별도 [AsyncClient](https://www.python-httpx.org/async/)를 닫고 인증 헤더와 쿠키를 공유하지 않는다. DB·TLS 준비·JSON 해석과 일정 묶음 변환은 작업 스레드에서 처리한다.
- HTTPS 시도당 20초, 응답당 5,000,000바이트다. 한꺼번에 반환하는 목록의 상한은 500페이지·합계 32,000,000바이트다. 동기화 전용 페이지 처리는 아래 한도를 적용한다. 리디렉션과 압축 응답을 거부하며 취소는 호출 작업의 `cancel()`로 전달한다.

### 5단계 동기화 단위

[Google의 증분 동기화 지침](https://developers.google.com/workspace/calendar/api/guides/sync)과 [Events.list](https://developers.google.com/workspace/calendar/api/v3/reference/events/list)를 따른다. 화면의 조회 기간은 요청에 넣지 않는다.

1. [GoogleSyncService](../../maeumnarae/services/calendar/google_sync.py)는 현재 DB 바인딩·경로·클라이언트·세대에 맞는 연결 계정 중 표시와 동기화를 모두 켠 캘린더만 읽는다. 캘린더별 마지막 성공 시각, 오류, 토큰과 조회 버전을 따로 보관한다.
2. `GoogleApiClient.download_events`와 `list_events`가 같은 요청을 쓴다. `singleEvents=false`, `showDeleted=true`, `maxResults=250`과 같은 최소 필드 집합을 유지한다. 최초·조회 버전 불일치에는 전체 조회, 이후에는 시작 시점의 `syncToken`을 추가한다. `iCalUID`, `orderBy`, `privateExtendedProperty`, `q`, `sharedExtendedProperty`, `timeMin`, `timeMax`, `updatedMin`은 사용하지 않는다. 조건을 바꿀 때 `QUERY_VERSION`을 올린다.
3. 빈 페이지도 `nextPageToken`이 있으면 같은 조건에서 `pageToken`만 교체해 계속한다. 마지막 `nextSyncToken` 누락, 중복 페이지, 형식·권한·시간대 불일치, **4,096페이지 또는 512,000,000바이트 초과** 시 부분 결과를 게시하지 않는다. 이 한도는 앱이 정한 보호 장치다.
4. [GoogleSyncBatch](../../maeumnarae/repositories/calendar/google_api_repo.py)는 비어 있지 않은 첫 페이지의 허용 필드만 메모리에 둔다. 두 번째부터 임시 폴더의 별도 SQLCipher DB에 원격 ID별 최종 값을 적재한다. 작업마다 32바이트 난수 키를 새로 만들고 파일에 기록하지 않는다. 완료·실패·취소 시 작업 스레드를 정리한 뒤 키 참조와 임시 폴더를 해제한다. 강제 종료로 남은 파일도 암호화된 상태다.
5. 모든 페이지 검증 후 운영 DB의 한 쓰기 트랜잭션에서 세션·계정·선택·revision·시작 토큰을 재검사한다. 전체 조회는 그 캘린더만 교체한다. 증분은 목록 순서에 관계없이 추가·수정 뒤 삭제와 원본의 예외 정리를 수행한다. 변경이 없어도 마지막 성공 시각과 토큰을 갱신한다. 중단 시 진행 중 SQL 작업과 토큰 변경을 함께 롤백한다. 이후 편집기에서도 새 캐시를 반영할 때 같은 캘린더의 revision을 올려 이전 조회를 무효화해야 한다.
6. **증분 요청의 HTTP 410**은 받은 변경분을 폐기하고 빈 임시 저장소에서 토큰 없이 전체 조회를 한 번 수행한다. 이번 요구에 따라 기존 정상본은 새 전체 조회가 성공한 트랜잭션에서 교체한다. 재조회 중 통신·응답 오류가 나면 만료된 토큰을 무효화하고 기존 일정과 마지막 성공 시각을 유지한다. 다음 요청도 전체 조회다. 계정 철회·권한 상실은 별도 처리한다.
7. 권한·시간대 불일치나 접근 거절은 해당 캘린더 상세만 재확인한다. 확인한 변경은 조회를 시작한 모델이 여전히 유효할 때만 적용한다. 권한 거절 상태에서는 전체 조회 성공 전까지 목록·상세를 숨긴다. 일반 연결 실패 시 기존 캐시를 읽을 수 있으며 네트워크 오류 상태에서는 생성·수정·삭제를 차단한다. 기존 쓰기 전 온라인 권한 검사도 유지한다.

### 자동 실행과 수동 호출

- [application.py](../../maeumnarae/application.py)의 잠금 해제 후 공통 시작 경로에서 설정된 설치본만 동기화를 시작한다. 환경 설정이 없거나 연결·선택 기록이 없으면 인증과 API 요청을 하지 않는다. 앱이 닫혔거나 DB가 잠긴 동안 실행하는 외부 서비스는 없다.
- 기본 **180초** 간격이다. 시스템의 온라인 전환 알림을 웹뷰에서 전달받고 10초마다 확인하는 시계가 15초 넘게 건너뛰면 절전 복귀로 간주한다. 알림을 놓쳤을 때는 다음 예약 조회로 복구한다. 별도 서버에 연결 시험을 하지 않는다. 일반 HTTP 재시도 이후에도 연결·서버·요청 빈도 오류가 계속되면 15초부터 두 배씩 늘리고 0~5초를 무작위로 더해 최대 180초까지 기다린다. 서버가 더 긴 대기를 요구하면 수동·복귀 요청에도 적용한다.
- `await service.refresh()`는 현재 선택 전체, `await service.sync(calendar)`는 최신 저장 모델 한 건을 대상으로 한다. 같은 이벤트 루프·운영 DB 상태·클라이언트·세대에서 작업과 다음 실행 시각을 공유한다. 한 캘린더당 한 작업, 한 그룹당 최대 4개를 실행한다. 화면 하나가 대기를 취소해도 다른 호출자가 기다리는 작업은 유지한다. API 호출 중 운영 DB 잠금을 잡지 않는다.
- 계정 해제는 해당 계정 작업만 취소한다. `Database.lock()`, 창 삭제, 종료는 해당 세션의 새 요청을 막고 진행 중 작업을 취소한다. DB를 바꿀 때 기존 세션을 잠그며 응답은 처음 연 DB와 세대에만 반영할 수 있다. 암호 변경으로 현재 창만 열려 있으면 이전 작업을 정리하고 새 세대에서 시작한다.
- 8단계 화면은 캐시를 먼저 읽고 성공·실패 후 최신 캘린더 모델을 다시 받는다. 월 이동이나 DB 변경 알림으로 Google API를 호출하지 않는다.

### 7단계 반복과 시간대

[Events 리소스](https://developers.google.com/workspace/calendar/api/v3/reference/events)와 [반복 일정 안내](https://developers.google.com/workspace/calendar/api/guides/recurringevents)를 기준으로 한다.

- 기본 목록은 단일 일정, 반복 원본, 변경·취소 예외를 준다. 원본의 시작·종료와 RRULE·RDATE·EXDATE 등 규칙을 기존 반복 라이브러리로 요청 기간에만 전개한다. 무한 반복을 전체 인스턴스 목록으로 저장하지 않는다. 계산량·발생 수에 상한을 두며 해석하지 못한 규칙은 불완전 표시를 알리고 편집을 차단한다.
- 회차의 기준 키는 `(api_calendar_id, recurringEventId, originalStartTime)`이다. 원래 시작일로 기본 회차를 제거한 뒤 변경된 실제 기간과 겹치는 예외를 추가한다. 기간 밖에서 안으로 이동하거나 반대로 이동한 회차도 처리한다. 생성된 회차에는 서버 측 표시용 정수와 기준 키의 매핑을 두고 화면 교체 시 폐기한다. 원격 ID를 추정하거나 정수로 변환하지 않는다.
- `status=cancelled`인 일반 일정은 id만 와도 삭제한다. 반복 취소 예외는 id·recurringEventId·originalStartTime만 있어도 원본이 살아 있는 동안 보관해 재출현을 막는다. 페이지 순서와 관계없이 원본 삭제 시 예외까지 정리한다.
- 시간 일정은 RFC 3339와 IANA 시간대를 적용한다. 원본 지역 시각에서 반복을 전개한 뒤 KST로 표시해 DST를 반영한다. 종일은 `date`의 종료일 미포함 규칙을 유지하고 UTC 변환하지 않는다. 화면의 마지막 날짜는 다음 날 자정으로 바꿔 `시작 < 범위 끝 AND 종료 > 범위 시작`으로 비교한다. 분 단위 표시는 저장 원본과 분리한다. 손실 없이 편집할 수 없는 시간·길이·형식은 읽기 전용이다.

[기간 전개](../../maeumnarae/services/calendar/google_recurrence.py)는 [Google의 반복 집합·시간대 설명](https://developers.google.com/workspace/calendar/api/concepts/events-calendars), [RFC 5545 §3.3.10](https://www.rfc-editor.org/rfc/rfc5545.html#section-3.3.10)과 [§3.8.5](https://www.rfc-editor.org/rfc/rfc5545.html#section-3.8.5)를 따른다.

- `await service.occurrences(calendar, start=첫날, end=끝다음날)`은 작업 스레드에서 캐시만 읽는다. `GooglePeriod.items`의 인덱스를 해당 화면에서만 사용한다. `master`는 일반 일정이면 비어 있고 `event`는 원본 또는 실제 예외 행이다. `is_exception`과 `original_start`로 구분한다. `display_start`, `display_end`는 한국 시각 또는 종일 날짜다. 표시가 불완전하면 `warning`을 함께 보여 준다.
- 기존 배포물에 포함된 python-dateutil의 달력 계산을 사용한다. 시작과 RRULE·RDATE의 합집합에서 EXDATE를 뺀다. 종일은 날짜, 시간 일정은 UTC 또는 지정 지역의 날짜·시각을 사용한다. UNTIL은 지정한 날짜나 시각까지 포함한다. 31일이 없는 달, 평년의 2월 29일, DST로 사라진 시각은 횟수에서 제외한다. 첫 회차의 명시적인 오프셋을 보존한다. 이후 중복 지역 시각은 첫 시각을 사용하고 시작·종료의 실제 경과 시간을 유지한다.
- 매일·매주·지정 요일·매월·매년, 간격과 COUNT 또는 UNTIL, 끝이 없는 규칙을 지원한다. COUNT가 없으면 표시 기간 직전의 같은 주기로 건너뛴다. 제한은 조회 366일, 결과 10,000건, 원본별 규칙 문자열 64개·16,384자, RRULE 8개, 간격·횟수 10,000, 규칙별 후보 20,000건이다. 일·주 계산의 기준 구간은 최대 500년이다. 한도를 넘거나 해석할 수 없는 규칙은 경고한다. 초·분·시간 단위, EXRULE, RDATE의 PERIOD는 지원하지 않는다.

## 7. 변경과 충돌 처리

**쓰기 전 공통 검사.** Google 전용 버튼으로 대상 계정·캘린더를 먼저 선택하고, 편집 중에는 대상을 고정한다. 서버에서 현재 세션과 `google_api` 소속, 연결·표시 상태, 온라인 응답, 부여된 범위, 최신 접근 권한을 확인한다. 기존 일정은 `events.get`으로 삭제·잠금·종류·변경 여부도 확인한다. 기본 유형의 편집 가능한 일반 일정만 지원하고 참석자가 있는 초대, 특수 유형, 마스킹된 일정은 읽기 전용으로 시작한다. API 거부가 최종 판단이다.

| 동작 | 요청과 결과 |
| --- | --- |
| 생성 | [Events.insert](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert)에 전용 입력으로 만든 본문을 보낸다. 한 저장 시도에 한 번 만든 UUID4 소문자 hex를 id로 사용한다. 이 값은 허용 문자 0–9, a–v와 길이 5–1024를 만족한다. 중복 클릭은 막는다. |
| 수정 | [Events.patch](https://developers.google.com/workspace/calendar/api/v3/reference/events/patch)로 사용자가 바꾼 허용 필드만 전송한다. 3개 할당량 단위를 쓰지만 원본의 비편집 필드를 그대로 유지할 수 있다. 시간 표현 전환은 date·dateTime 잔존 여부를 검증하기 전까지 차단한다. |
| 삭제 | 계정 별칭·캘린더·대상 일정을 보여 주고 “구글 캘린더에서도 삭제됩니다” 확인 후 [Events.delete](https://developers.google.com/workspace/calendar/api/v3/reference/events/delete)를 호출한다. 성공 시 해당 캐시를 제거한다. 연결 해제는 이 경로를 호출하지 않는다. |
| 반복 회차 | [Events.instances](https://developers.google.com/workspace/calendar/api/v3/reference/events/instances)로 실제 회차를 확정하고 개별 변경에만 해당 ID를 사용한다. 전체·이후 변경은 원본을 대상으로 한다. 아래 7단계 규칙을 따른다. |

**전송 허용 목록.** `summary`, `location`, `description`, `start`, `end`를 필드별로 구성한다. 시간 객체는 종일이면 date, 그 외에는 dateTime과 필요한 timeZone만 쓴다. 생성 시 기술 필드 id, 반복 원본 생성·규칙 변경 시 검증된 recurrence를 추가한다. 기존 모델 전체 직렬화, 원격 응답 재전송, 로컬 제목·예약 자료 자동 채움, 사례·학생·일지·작성자·내부 키·첨부·참석자·확장 속성 전송은 금지한다. 자유 입력란은 Google로 전송됨을 알리고 민감정보 입력을 피하도록 안내한다.

**동시 수정.** [버전 조건부 요청](https://developers.google.com/workspace/calendar/api/guides/version-resources)에 따라 편집을 시작하거나 삭제 확인을 연 시점의 ETag를 그대로 `If-Match`에 넣는다. 없으면 쓰지 않는다. 중간에 더 최신 ETag를 얻더라도 자동 교체하지 않는다. 사전 비교 불일치나 412면 새 원본을 읽어 캐시를 갱신하고 “다른 곳에서 일정이 바뀌었습니다. 최신 일정을 확인해 주세요.”라고 안내한다. 초안은 열린 창 안에서만 유지하고 사용자가 최신본을 기준으로 다시 검토해야 한다. 자동 덮어쓰기·병합은 없다.

**성공과 불확실한 결과.** 서버 성공 후 응답으로 캐시를 갱신하고 증분 조회로 확인한다. 변경 응답으로 목록 토큰을 전진시키지 않는다. 캐시 기록 실패는 서버 저장 실패와 구분한다. 전송 후 연결이 끊기거나 생성 시 409가 오면 같은 id를 조회해 결과를 확인한다. 삭제·수정도 재조회한다. 알 수 없으면 “저장 결과를 확인하지 못했습니다. 새로고침해 주세요.”를 표시한다. 새 ID 재생성, 무조건 재전송, 로컬 대체 저장은 하지 않는다.

### 6단계 편집 서비스 사용 규칙

[GoogleSyncService](../../maeumnarae/services/calendar/google_sync.py)의 `await service.edit(calendar)`는 선택한 캘린더에 새로 등록할 때, `await service.edit(calendar, event)`는 캐시에서 읽은 일정의 수정·삭제를 시작할 때 쓴다. [편집기](../../maeumnarae/services/calendar/google_event_editor.py)는 Python 안에만 둔다. 계정·DB·인증 세대·캘린더·일정 소속과 편집 가능 여부를 검사한다. 편집 도중 목록 갱신이 끝나도 처음 확인한 버전은 유지한다. 같은 DB 세대와 캘린더에서 목록 조회와 단건 변경을 직렬화한다.

- 하나의 입력 창은 편집기 한 개를 유지한다. `await editor.save(GoogleEventWrite(...))` 또는 `await editor.delete(confirmed=True)`로 한 번만 제출한다. 삭제 확인을 생략하거나 거절하면 통신하지 않는다. 참석자·초대·반복 원본·회차·특수 유형은 변경할 수 없다. 일반 일정과 종일 일정에 각각 같은 형식의 시작·종료를 받는다. 수정 시 시각과 시간대를 비교해 바뀐 쪽만 보낸다. 시간대를 생략하면 원래 지역을 보존한다.
- `saved`와 `deleted`는 캐시까지 반영한 결과다. 단건 트랜잭션은 목록 동기화 값과 성공 시각을 유지하고 revision만 올린다. 실행 중인 자동 갱신은 해당 캘린더를 다시 확인한다. [404·410 처리](https://developers.google.com/workspace/calendar/api/guides/errors) 시 캘린더의 쓰기 권한을 다시 확인한 뒤에만 `already_deleted`로 처리한다. 권한 거절 시 기존 상세를 숨기고 전체 동기화로 복구한다.
- `conflict`는 최신 캐시 일정과 입력 초안을 함께 돌려준다. `await editor.resolve('latest')`는 최신 일정을 반환하고, `'review'`는 검토 후 다시 저장하거나 삭제를 재확인할 새 편집기를 연다. `'cancel'`은 작업을 닫는다. 세 선택 모두 원격 변경을 수행하지 않는다.
- 생성 요청의 ID는 앱 내부 번호와 무관하다. 응답이 불명확하면 같은 ID로 조회한다. 조회한 내용이 입력과 다르면 성공으로 단정하지 않는다. `unknown`은 변경 결과 미확인, `cache_pending`은 서버 결과를 확인했지만 재조회 후에도 캐시 기록이 끝나지 않은 상태다. 두 경우 `await editor.check_result()`로 다시 조회할 수 있다. 새 저장 요청은 보내지 않는다. 창을 닫거나 앱을 종료하면 초안과 재조회용 상태는 사라지므로 새 등록 전에 목록을 갱신해 확인한다.

### 7단계 반복 편집과 분할 복구

새 반복 일정은 기존 생성 편집기의 `GoogleEventWrite.recurrence`에 검증할 문자열 튜플을 넣는다. 시간 일정은 같은 IANA 지역을 시작·종료에 지정한다. 단일 RRULE의 주기·간격·주간 요일·주 시작일·종료 조건과 날짜 추가·제외를 허용한다. 여러 규칙이나 BYMONTHDAY, 순번 있는 BYDAY 등은 표시할 수 있어도 단순 규칙으로 바꾸지 않는다.

[반복 편집기](../../maeumnarae/services/calendar/google_series_editor.py)는 `await service.edit_occurrence(calendar, item, scope=범위)`로 열고 기존 `save`와 `delete(confirmed=True)`를 사용한다. 원격 정보는 서버에만 두고 사용자에게는 `EDIT_SCOPES`의 한국어 이름을 표시한다.

| 범위 | 처리와 제한 |
| --- | --- |
| 이 일정만 · `one` | 현재 회차가 있는 날짜를 해당 캘린더 시간대로 한정해 조회한다. 원본·원래 시작·실제 기간·내용이 일치하는 한 건의 버전을 고정한다. 저장 전 다시 검증하고 회차에만 조건부 변경·삭제한다. 삭제 직후 취소 식별자를 캐시에 남긴다. |
| 모든 일정 · `all` | 원본의 시작·종료를 기준으로 입력한다. 바뀐 필드만 원본에 보낸다. 추가·제외 날짜가 있으면 글 변경과 전체 삭제만 허용한다. 전체 삭제는 종속 예외도 정리한다. |
| 이 일정 및 이후 일정 · `following` | 예외 없는 단일 단순 RRULE에 한한다. 첫 회차는 전체로 처리한다. 그 뒤의 삭제는 기존 규칙만 줄인다. 수정은 선택한 현지 날짜에 새 원본을 만들고 기존 규칙을 줄인다. 다른 시작 날짜나 시간대로 분할하지 않는다. |

전체·이후 편집 전 캐시와 서버 증분 조회에서 변경·취소 예외를 검사한다. 이 점검으로 동기화 토큰을 바꾸지 않는다. 참석자·잠금·다른 주최자·특수 유형·개별 알림·캘린더의 외부 알림이 있으면 제한한다. 신규 원본에 그대로 보존할 수 없는 공개 범위·색·회의·첨부·확장 속성 등도 분할을 막는다. 부가 설정은 검사 후 폐기한다. 제한 시 “이 범위는 마음나래에서 변경하기 어렵습니다. 구글 캘린더 웹에서 편집해 주세요.”와 [웹 주소](https://calendar.google.com/calendar/)를 사용한다.

**분할 순서와 복구** · 여러 회차를 하나씩 바꾸지 않는다. 두 원본의 변경은 하나의 원격 트랜잭션이 될 수 없어 다음 순서를 택했다.

1. 횟수 제한이면 유효한 이전 회차 수와 남은 수로 나눈다. 나머지는 기존 원본만 선택일 전날 또는 선택 시각 1초 전 UTC까지로 줄인다. 새 원본은 원래 종료 조건 또는 명시적으로 변경한 규칙을 쓴다.
2. 생성 전에 복구 기록을 남긴다. 새 ID로 한 번만 생성하고 허용 필드·버전을 대조한다. 예외와 두 원본을 재조회한 뒤 이전 원본에 최초 버전 조건으로 PATCH한다. 두 결과와 복구 기록 해제는 한 로컬 트랜잭션으로 처리한다.
3. 줄이기가 명시적으로 거절되고 기존 원본이 그대로인 경우에만 새 원본이 변경되지 않았는지 확인해 해당 버전으로 삭제한다. 이때 결과는 `rolled_back`이다. 응답 유실 시 양쪽을 다시 읽고 성공을 확인할 수 없으면 `unknown`을 유지한다. 생성 요청을 반복하거나 불확실한 상태에서 새 원본을 삭제하지 않는다.
4. 재시작 후에도 `await service.check_split(calendar)`은 두 ID를 다시 조회한다. 미확인 상태에서는 해당 캘린더의 반복 편집을 막고, 기존 원본이 그대로이고 신규 내용이 일치하면 중복 표시를 억제한다. 사용자가 확인한 `finish=True`에서만 남은 조건부 변경 또는 거절된 분할의 정리를 시도한다. 충돌·응답 불일치가 지속되면 웹에서 직접 확인하고 `accept_web_changes(calendar, confirmed=True)`로 전체 조회에 성공한 뒤 기록을 해제한다. 자동 동기화가 복구 쓰기를 실행하지 않는다.

Google 웹에는 두 요청 사이에 일시적으로 두 원본이 보일 수 있다. 최종 확인 뒤 발생하는 다른 기기의 변경까지 잠글 수는 없다. 실제 계정에서 요청 간 경합과 서버의 규칙 표기 정규화를 추가 검증한다.

## 8. 실행 수명과 사용자 화면

### 8단계 화면 통합

- DB를 열 때 시작한 동기화 서비스 하나를 `AppLayout`을 거쳐 [CalendarWindow](../../maeumnarae/services/calendar/calendar_window.py)에 전달한다. 같은 DB 객체만 허용한다. 설정이 없는 설치본에서도 기존 일정과 구독은 동작한다. 기존 새로고침 버튼은 공유 작업 등록까지만 기다린다. 자동 실행은 6절의 주기를 따르며 성공 알림을 띄우지 않는다.
- [GoogleDisplay](../../maeumnarae/services/calendar/google_display.py)는 기존 기간 스냅샷에 계정·선택·경고를 별도로 넣는다. 로컬 캘린더 목록과 숫자 ID 쿼리에는 API 항목을 넣지 않는다. 기존 작업 스레드에서 7단계의 `read_period`로 회차를 전개해 홈과 전체 화면의 요약에 합친다. 그리드는 원격 키와 상세 대신 재사용하지 않는 표시 번호, 제목, 시각, 색상과 상태 아이콘만 받는다. 클릭 시 Python의 해당 요약과 DB 소속을 재확인한다.
- [계정 관리](../../maeumnarae/views/calendar/google_accounts.py)는 기존 캘린더 목록에서 별명으로 계정을 구분한다. 계정 연결만으로 일정을 받지 않는다. 사용자가 추가한 캘린더만 저장하며 표시·동기화·색상 설정은 현재 DB에만 반영한다. 숨기면 조회도 중지하고 동기화만 끄면 저장된 일정을 읽을 수 있다. 계정 해제도 이 DB에만 적용한다.
- 구독 주소는 기존 검증을 통과한 경우에만 경로의 캘린더 ID 부분을 한 번 디코딩해 원격 ID와 정확히 비교한다. 같은 이름은 근거로 쓰지 않는다. 중복 가능성을 안내하고 구독과 원본을 모두 유지한다.
- [기존 편집기](../../maeumnarae/views/calendar/calendar_event_editor.py)의 신규 일정은 기존 오프라인 대상이 기본이다. 사용자가 쓸 수 있는 구글 캘린더를 선택하면 변경된 초안의 폐기를 먼저 확인한다. 계속 작성 시 원래 로컬 번호를 복원한다. 구글 양식에는 처음 달력에서 선택한 날짜·시간만 넘기고 예약·상담 자료와 로컬 입력은 넘기지 않는다. 두 편집기는 날짜·시간 컴포넌트를 공유한다.
- [구글 편집기](../../maeumnarae/views/calendar/google_api_editor.py)는 원래 계정·소속을 고정하고 저장 대상을 표시한다. 조회 오류·권한 제한·동기화 중지 시 읽기만 허용한다. 등록 시 반복 없음·매일·매주·매월·매년을 지원한다. 기존 반복은 수정 범위를 먼저 선택하며 복잡한 변경은 7단계 제한을 따른다. 삭제는 범위를 표시하고 재확인한다.
- 충돌 시 최신 내용과 초안을 비교한 뒤 명시적으로 다시 검토·저장한다. 반복 사전 검사 충돌은 새로 받은 동일 원본·원래 시작 회차를 확인할 수 있을 때만 다시 편집한다. 전송 결과가 불명확하면 재조회만 허용한다. 미완료 분할은 목록에서 확인하며 추가 쓰기는 사용자가 선택한 경우에만 수행한다.

### 오류와 재시도

[Google 오류 지침](https://developers.google.com/workspace/calendar/api/guides/errors)과 [할당량](https://developers.google.com/workspace/calendar/api/guides/quotas)을 적용한다. 분당 프로젝트 및 사용자별 한도는 배포 프로젝트에서 확인한다.

| 상황 | 처리 |
| --- | --- |
| 401, 만료 | 계정별 갱신 1회. 재실패 또는 invalid_grant는 해당 계정 재연결 안내. 네트워크 실패만으로 토큰 삭제 금지 |
| 403 권한 거부, 404 | 목록·개별 대상 재확인. 쓰기만 거부되면 읽기 유지. 열람 거절 시 이전 상세 숨김·토큰 무효화. 역할 변경 확인 시 이전 캐시 제거 후 재조회 |
| 403 rateLimitExceeded·userRateLimitExceeded, 429, 500·502·503·504, 일시적 연결 오류·시간 초과 | 조회만 1·2·4초에 무작위 지연을 더해 최대 3회 재시도한다. Retry-After가 더 길면 해당 시간을 따르고 60초를 넘으면 재시도하지 않는다. 취소 시 즉시 중단 |
| 403 사용 한도 소진, TLS·형식 오류, 400 | 검증 완화와 반복 요청 금지. 결과가 불명확한 쓰기는 7절 적용. 명시적인 401 거절에만 같은 본문·ID로 한 번 갱신 후 재요청 |

## 9. 위험과 배포 조건

| 위험 | 대응·후속 검증 |
| --- | --- |
| 학교 계정의 외부 앱 차단, 사용자 동의 및 배포 심사 | [민감 범위 검증](https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification)과 관리자 정책 확인. 외부 Testing 상태에서 이 권한 조합의 [갱신 토큰은 7일 만료](https://developers.google.com/identity/protocols/oauth2#expiration) 조건에 해당한다. 개발·배포 프로젝트 구분 |
| 전체 동기화 크기, 반복 해석 차이 | 합성 대형 응답에서 메모리·시간·잠금 상한을 정하고 Google 회차 결과와 비교한다. 초과 시 일부만 성공 처리하지 않는다. 암호화 임시 적재 용량·강제 종료 후 잔여 파일 확인 |
| 캐시 쓰기로 자동 백업 증가·새로고침 반복 | 자동 백업은 DB·WAL 파일 서명을 본다. 불필요한 쓰기와 갱신 루프를 측정하고 백업 누락 방지를 우선한다. 운영 파일 자체의 수동 복제는 앱 백업 제외 정책 밖이므로 별도 주의 안내 |
| 설치 환경별 브라우저·보안 프로그램·시간대 차이 | Windows WebView2와 macOS pywebview에서 기본 브라우저 복귀, 임시 포트 차단, 인증서 검증과 tzdata를 확인한다. 실패 시 기존 기능 유지 |
| 배포 크기·라이선스·비밀값 노출 | 기존 `requirements/base.txt`의 httpx·SQLCipher·icalendar·recurring-ical-events와 `requirements/desktop.txt`의 pywebview 우선. 새 SDK 추가 없이 시작한다. [BUILDING.md](../../BUILDING.md), `packaging/maeumnarae.spec`, `maeumnarae-data.spec`, `maeumnarae.iss`의 PyInstaller·Inno Setup·macOS DMG 경로를 유지한다. MIT LICENSE와 `resources/licenses/manifest.json`, `THIRD_PARTY_NOTICES.md`, 동봉 소스·고지 감사 도구를 대조한다. 설치본에 인증 파일·테스트 자료가 섞이지 않게 한다. |

### 9단계 통합 검증에서 확정한 동작

- **표시 자료 재사용**. 캘린더와 홈은 같은 DB의 `calendar_revision`을 사용한다. 갱신 인증값 교체와 정상 상태에서 변경이 비어 있는 증분은 `google_sync_metadata`로 기록한다. 전체 쓰기 번호와 파일 변경 감지는 유지하므로 복원 검사와 자동 백업 판단에서 쓰기를 누락하지 않는다. 계정·권한·표시·오류가 달라지거나 오류에서 복구할 때, 전체 조회나 실제 변경이 있을 때는 표시 자료를 무효화한다.
- 빈 증분도 다음 조회 값과 마지막 성공 시각을 한 트랜잭션에서 바꾼다. 이때 캘린더 행의 `revision`은 유지한다. 상세·설정에서 시각과 조회 값만 다른 기존 화면 선택은 현재 행을 다시 확인해 사용할 수 있다. 통신과 커밋의 `_check`는 시작 토큰을 포함한 전체 모델을 계속 비교하므로 늦은 응답은 거부된다. 동기화 시각은 같은 세션의 예약 정보에서 읽는다.
- 원격 권한 거절 뒤 상세 권한 재조회에 실패해도 이전 캐시는 숨긴다. 전체 조회로 복구한다. 반복 회차를 열어 확인만 할 때 목록을 다시 요청하지 않는다. 화면 전달용 요약의 문자열 표현에 제목을 넣지 않는다. 대비색 계산은 색상 값만 최대 128개 재사용한다.
- **배포 경계**. [Desktop app ID와 선택적 Secret](GOOGLE_SETUP.md)는 소스 실행 시 환경 변수에서, 설치본에서는 PyInstaller가 생성한 google-desktop-client.txt에서 읽는다. 설치본은 개발용 Secret을 읽지 않는다. 기존 icalendar가 요구하는 tzdata를 고지 버전에 맞추고 시간대 원문을 동봉한다. 자료 도구와 데스크톱 spec은 [소스 수집기](../../packaging/release_sources.py)의 같은 리소스 검사를 사용한다. 대표 인증 파일명, 인증 필드와 Google 자격 증명 패턴을 발견하면 내용을 출력하지 않고 중단한다. 임의로 변형된 비밀값과 중첩 압축 파일까지 식별하는 검사는 아니므로 깨끗한 입력과 최종 산출물 확인이 필요하다.
- [배포 검사](../../maeumnarae/core/distribution_check.py)는 자체 임시 폴더의 실제 경로를 사용한다. 운영 DB의 링크 거부 규칙은 유지한다. 시스템 시간대 자료 없이 서울·뉴욕을 읽고 빈 DB의 계정·동기화 서비스, 구독 파서와 키 교체·복구를 검사한다. Windows 작업은 업로드 전에 번들 결과를 확인하도록 구성했다. [9단계 검증](TEST_PLAN.md#9단계-통합-검증)에서 실제 계정, 설치 환경과 라이선스 감사의 남은 조건을 구분한다.

## 10. 2~9단계 구현 계획

각 단계에서 합성 자료로 [해당 검증](TEST_PLAN.md)을 추가하고 실행 결과와 남은 문제를 [진행 기록](PROGRESS.md)에 남긴다. 앞 단계에서 구현한 기능의 회귀 검사를 이어간다.

| 단계 | 결과물과 완료 기준 |
| --- | --- |
| 2 | 운영 전용 스키마·저장소, 이관·초기화·백업 제외·복원. 기존 자료 보존, 격리와 실패 롤백 검증. 네트워크 없음 |
| 3 | Desktop 인증·갱신·계정 해제와 안전한 오류 처리. 콜백 취소·재인증·기밀 보관 검증 |
| 4 | 독립 Calendar API 클라이언트, 페이지·권한·오류 처리, 전용 입출력 변환. 미선택 대상 접근 차단 |
| 5 | 전체·증분 동기화, 삭제·취소 예외·410 복구, 암호화 임시 적재, 자동 갱신과 취소. 모든 페이지 성공 시에만 게시 |
| 6 | 일반·종일 일정 생성·수정·삭제 서비스, 권한 검증, 충돌과 불명확한 결과 처리, 단건 캐시 반영 |
| 7 | 반복 전개, 예외와 증분 동기화, 세 범위 편집, 분할 복구 서비스 |
| 8 | 기존 목록·편집기·홈 위젯 통합, 계정별 설정, 충돌 검토와 두 테마의 모의 화면 검증 |
| 9 | 전체 회귀·개인정보·성능·배포 검증. 합성 일정만 있는 전용 시험 계정, Windows·macOS 설치본, 라이선스와 배포 전제 확인 |
