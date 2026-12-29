# Google Calendar 동기화 진행 기록

## OAuth 심사 준비 · 2026-12-29

Google 관련 [모의 검사 164건](TEST_PLAN.md#oauth-심사-준비-검증--2026-12-29)이 macOS에서 통과했다. 개인정보 처리방침의 Google 항목을 개정하고 이전 조항을 보존했다. [영문 심사 안내](OAUTH_REVIEW_GUIDE.md)와 [영상·회신 준비 목록](RELEASE_CHECKLIST.md#oauth-심사-제출)을 추가했다. 새 계정 연결 버튼은 계속 실행 옵션으로만 표시한다.

Windows 재검사, 운영 설정이 포함된 양쪽 설치본의 실제 계정 시험, 방침 게시, 콘솔 대조와 영상 제출, 회신은 남아 있다.

## 9단계 후속 수정 · DB를 연 뒤 빈 화면 · 2026-12-26

`maeumnarae/application.py`에서 구글 설정이 있을 때 삭제된 로그인·최초 설정 화면을 참조하던 문제를 수정했다. 남아 있는 화면에서 동기화와 온라인 복귀 이벤트를 등록한다. `tests/test_google_release.py`에 회귀 검사를 추가했다. [검증 기록](TEST_PLAN.md#db-열기-후-빈-화면)에서 관련 43건과 Chrome 재로그인 결과를 확인할 수 있다. 실제 Google 승인과 수정 후 설치본은 미검증이다. 기존 시험 DMG에는 이 수정이 없으므로 배포 전 다시 빌드한다.

## 9단계 통합 검증·배포 준비 · 2026-12-26

**현 환경의 통합 검증과 수정 완료, 공개 배포 보류.** [검증 결과](TEST_PLAN.md#9단계-통합-검증) · [사용 설명서](USER_GUIDE.md) · [계정 설정](GOOGLE_SETUP.md) · [출시 전 확인](RELEASE_CHECKLIST.md)

| 변경 파일 | 주요 내용 |
| --- | --- |
| `maeumnarae/core/database.py`, `maeumnarae/repositories/calendar/{calendar_repo,google_api_repo}.py`, `maeumnarae/services/calendar/{calendar_window,google_sync,google_display,fullcalendar_events}.py` | 빈 증분·인증 갱신 때 표시 자료 유지, 엄격한 커밋과 최신 시각 표시, 권한 확인 실패 시 숨김, 회차 조회 중 불필요한 갱신 제거, 표시 요약 출력과 대비색 계산 개선 |
| `maeumnarae/views/calendar/{calendar_loading,calendar_view,google_api_editor}.py`, `maeumnarae/widgets/calendar.py` | 홈·전체 화면의 변경 감지와 상세 재확인 |
| `maeumnarae/core/distribution_check.py`, `packaging/{release_sources.py,maeumnarae.spec,maeumnarae-data.spec}`, `.github/workflows/windows-build.yml` | 인증 파일·표식 검사와 리소스 제외 통일, 임시 경로 보정, 시간대·구독·빈 DB 서비스 검사, Windows 업로드 전 실행 검사 |
| `requirements/base.txt`, `resources/licenses/{manifest.json,THIRD_PARTY_NOTICES.md,libraries/tzdata.txt,python/tzdata/}` | 기존 의존성 tzdata 버전 고정, 저작권과 Apache 원문 2개 및 해시 추가 |
| `.gitignore`, `tests/test_google_{release,sync,recurrence}.py`, 이 폴더의 문서 6개 | 통합·회귀 검사 8건 추가, 설계·진행·검증·설정 갱신과 사용자·배포 문서 작성 |

**검증** · 전체 342건 통과(235.383초), 실패·오류·건너뜀 0건. 합성 자료로 1천·1만 건, 반복 6,200회, 두 계정과 세 캘린더의 요청·표시·메모리, 실제 로컬 콜백과 모의 Google 통신을 확인했다. Chrome 두 테마와 macOS pywebview 시험 창, PyInstaller 앱·CLI와 DMG 생성·검증, 마운트한 앱의 임시 DB 로그인 페이지, 대응 소스 해시를 확인했다. 기존 작업 트리와 dist를 보존하고 임시 사본에서 빌드했다.

**남은 문제와 인계** · 새 번들 Python 고지 87개 중 32개에 버전·명칭 차이가 있고 새 자산 감사가 필요하다. 기존 고지 전체를 이 개발 환경에 맞춰 덮어쓰지 않았다. 전용 Google 계정의 승인·갱신·웹 대조, Windows 설치·Actions, macOS 설치·업데이트·공증, 장기·강제 종료 검증을 남겼다. 배포용 클라이언트 ID 전달과 공개 검증을 마친 후 체크리스트에 따라 재검증한다. 배포·업로드·버전 변경은 하지 않았다.

## 8단계 완료 · 2026-12-26

기존 캘린더 목록·일정 편집기·홈 위젯에 구글 계정과 양방향 일정을 통합했다. 오프라인 기본 저장, 상담 예약과 읽기 전용 구독을 유지했다. 유형 간 자동 복사·이전은 없다. DB 스키마, 배포 설정, 프로젝트 의존성 및 라이선스는 변경하지 않았다.

| 변경 파일 · 앱 경로는 `maeumnarae/` 기준 | 주요 내용 |
| --- | --- |
| `application.py`, `views/shell/app_layout.py`, `services/calendar/{calendar_window,google_display,fullcalendar_events,google_sync}.py` | 기존 서비스와 기간 캐시 공유, 회차 표시, 수동 갱신과 통신 오류 상태 |
| `repositories/calendar/google_api_repo.py`, `views/calendar/{calendar_view,google_accounts,google_calendar_editor,calendar_loading}.py` | 계정별 연결·재연결·해제, 표시·동기화·색상, 구독 중복 안내와 상태 표시 |
| `views/calendar/{calendar_event_editor,event_time_fields,google_api_editor}.py`, `widgets/calendar.py` | 날짜·시간 입력 공유, 초안 분리, 읽기 제한, 반복 범위·삭제 확인, 충돌 비교와 재검토, 홈 갱신 |
| `.gitignore`, [test_google_calendar_ui.py](../../tests/test_google_calendar_ui.py), [ARCHITECTURE.md](ARCHITECTURE.md), [TEST_PLAN.md](TEST_PLAN.md), `PROGRESS.md` | 합성 자료 회귀 검사와 검증 기록 |

**검증** · [자동 검사 173건 통과](TEST_PLAN.md#8단계-검증-결과). macOS Chrome의 실제 NiceGUI 화면에서 두 테마, 작은 창, 긴 이름과 다중 계정, 오프라인 저장, 구글 생성·충돌 재저장·위젯 삭제, 반복 범위, 연결 오류와 계정 해제를 모의 자료로 확인했다. 초안 폐기 취소 시 원래 캘린더를 복원하도록 수정한 뒤 재확인했다.

**남은 문제** · 125%·150%는 Chrome 모의 배율이다. 실제 Google 인증·일정 변경, Windows와 macOS 네이티브 화면 및 설치본은 검증하지 않았다. 복잡한 반복 변경이나 동일 회차를 특정할 수 없는 충돌은 구글 웹에서 확인해야 한다.

**다음 단계 참고** · [계정 설정](GOOGLE_SETUP.md)과 [통합 방식](ARCHITECTURE.md#8단계-화면-통합)을 참고한다. 9단계는 시작하지 않았다.

## 7단계 완료 · 2026-12-26

Google 반복 일정의 기간별 표시와 개별 회차 예외, 이 일정만·이 일정 및 이후 일정·모든 일정의 수정과 삭제를 서비스에 구현했다. 로컬·ICS의 처리 코드, 의존성, 라이선스와 배포 설정은 유지했다.

| 변경 파일 | 주요 내용 |
| --- | --- |
| [google_recurrence.py](../../maeumnarae/services/calendar/google_recurrence.py), [google_series_editor.py](../../maeumnarae/services/calendar/google_series_editor.py) | 지역 시각 기반 전개, 이동·취소 대체, 편집 범위, 분할과 복구 |
| [google_sync.py](../../maeumnarae/services/calendar/google_sync.py), [google_event_editor.py](../../maeumnarae/services/calendar/google_event_editor.py), [google_api.py](../../maeumnarae/services/calendar/google_api.py), [google_api_events.py](../../maeumnarae/services/calendar/google_api_events.py), [_google_api_http.py](../../maeumnarae/services/calendar/_google_api_http.py) | 서비스 진입점, 허용 필드·권한·알림 검사, 실제 회차 조회와 조건부 변경, 한국어 안내 |
| [database.py](../../maeumnarae/core/database.py), [google_api_schema.py](../../maeumnarae/core/google_api_schema.py), [google_api_models.py](../../maeumnarae/core/google_api_models.py), [google_api_repo.py](../../maeumnarae/repositories/calendar/google_api_repo.py) | 운영 DB v14 이관, 암호화된 분할 기록과 백업 제외, 기간별 예외 조회, 분할 결과 일괄 반영 |
| [.gitignore](../../.gitignore), [test_google_recurrence.py](../../tests/test_google_recurrence.py), [test_google_api_storage.py](../../tests/test_google_api_storage.py), [test_case_management.py](../../tests/test_case_management.py), [ARCHITECTURE.md](ARCHITECTURE.md), [TEST_PLAN.md](TEST_PLAN.md), `PROGRESS.md` | 합성 일정·이관·백업 검사, 지원 조건과 검증 결과 |

**검증** · macOS Python 3.14.7에서 반복 34건, v13 이관 1건과 기존 129건으로 [중복 제외 164건 통과](TEST_PLAN.md#7단계-검증-결과). DST 종료일에 명시된 두 번째 시각의 중복을 수정해 재검증했다. 무기한 원본 200개의 한 달치 6,200건을 메모리에서 46.8~53.7ms에 전개했다.

**남은 문제** · Google 웹에는 분할 도중 두 원본이 일시적으로 보일 수 있다. 충돌이나 응답 불일치가 지속되면 웹 확인이 필요하다. 실제 Google, 프로세스 강제 종료, Windows·설치본과 화면은 검증하지 않았다.

**다음 단계 참고** · [서비스 사용 규칙](ARCHITECTURE.md#7단계-반복-편집과-분할-복구)을 따라 표시 기간의 회차와 경고를 함께 사용한다. 복잡한 규칙과 예외·참석자·알림이 있는 일정의 제한을 유지한다. 미완료 분할은 먼저 조회하고 사용자가 확인한 경우에만 남은 작업을 수행한다. 홈·전체 캘린더와 편집 화면 연결은 후속 범위다.

## 6단계 완료 · 2026-12-26

Google 일반·종일 일정의 생성·수정·삭제와 충돌 처리 서비스를 구현했다. 기존 계획의 8단계 중 일반 일정 서비스에 해당한다. 오프라인·ICS·DB 구조·의존성·배포 설정은 유지했다.

| 변경 파일 | 주요 내용 |
| --- | --- |
| [google_event_editor.py](../../maeumnarae/services/calendar/google_event_editor.py), [google_sync.py](../../maeumnarae/services/calendar/google_sync.py) | 편집 대상 검증, 중복 제출 방지, 삭제 확인, 충돌 검토, 불확실한 결과 재조회, 자동 갱신과 직렬화 |
| [google_api.py](../../maeumnarae/services/calendar/google_api.py), [google_api_events.py](../../maeumnarae/services/calendar/google_api_events.py), [google_api_repo.py](../../maeumnarae/repositories/calendar/google_api_repo.py) | 권한·일정 유형 재검사, 변경한 필드만 전송, 응답과 변경 번호의 원자적 반영, 목록 토큰 보존 |
| [.gitignore](../../.gitignore), [test_google_event_editor.py](../../tests/test_google_event_editor.py), [test_google_api.py](../../tests/test_google_api.py), [ARCHITECTURE.md](ARCHITECTURE.md), [TEST_PLAN.md](TEST_PLAN.md), `PROGRESS.md` | 모의 API·오프라인 회귀 검사와 사용 규칙·결과 기록 |

**검증** · macOS Python 3.14.7에서 [신규 22건과 기존 107건](TEST_PLAN.md#6단계-검증-결과) 총 129건 통과. 임시 DB와 합성 자료만 사용했다.

**남은 문제** · 모의 검사에 미해결 실패는 없다. 실제 Google 동작, Windows·설치본과 GUI는 미검증이다. 초안과 결과 확인용 ID는 창을 닫으면 사라진다. 저장 여부가 불명확한 채 종료했다면 재등록 전에 목록 갱신이 필요하다.

**다음 단계 참고** · [편집 서비스](ARCHITECTURE.md#6단계-편집-서비스-사용-규칙)를 한 입력 창에 하나씩 유지한다. 충돌을 검토한 뒤 명시적으로 다시 저장한다. 화면 연결과 반복 편집은 이번 범위에서 제외했다. 참석자가 있는 일정과 반복 원본·회차는 읽기 전용이다.

## 5단계 완료 · 2026-12-26

선택한 Google API 캘린더의 전체·증분 조회와 자동 갱신을 구현했다. 이번 요청에 맞춰 기존 계획의 증분·자동 실행 항목을 포함했다. 오프라인 일정·ICS·DB 스키마·의존성·배포 설정은 유지했다. 사용자 편집과 화면 통합은 진행하지 않았다.

| 변경 파일 | 주요 내용 |
| --- | --- |
| [google_sync.py](../../maeumnarae/services/calendar/google_sync.py), [application.py](../../maeumnarae/application.py) | DB를 연 뒤 최초 실행, 3분 주기·수동·연결 복구·절전 복귀, 창 간 중복 방지, 캘린더별 재시도와 취소 |
| [google_api.py](../../maeumnarae/services/calendar/google_api.py), [google_api_repo.py](../../maeumnarae/repositories/calendar/google_api_repo.py) | 페이지별 변환과 임시 SQLCipher 적재, 조회 조건·최종 토큰 검사, 변경·취소·삭제와 토큰의 원자적 반영, 410 재조회와 권한·오프라인 보호 |
| [google_auth.py](../../maeumnarae/services/calendar/google_auth.py), [_google_oauth.py](../../maeumnarae/services/calendar/_google_oauth.py), [database.py](../../maeumnarae/core/database.py), [backup_files.py](../../maeumnarae/services/data_management/backup_files.py) | 인증 중 연결 장애 구분, 계정 해제·DB 잠금 시 작업 중단, 복원 검사부터 계획 종료까지 동기화 쓰기 방지 |
| [.gitignore](../../.gitignore), [test_google_sync.py](../../tests/test_google_sync.py), [ARCHITECTURE.md](ARCHITECTURE.md), [TEST_PLAN.md](TEST_PLAN.md), `PROGRESS.md` | 합성 자료 검사 추적, 실행 정책과 결과 기록 |

**설계 결정** · 410이면 수신 중인 변경을 폐기하고 토큰 없이 그 캘린더만 한 번 다시 읽는다. 새 전체 조회가 성공해야 원래 일정을 교체한다. 재조회 통신 실패 시 만료된 토큰만 무효화하고 마지막 정상 일정과 성공 시각을 보존한다. 권한 거절 시 상세를 숨긴다. 요청 시작 후 저장된 더 최신 변경은 조건부 커밋으로 보호한다.

**검증** · macOS Python 3.14.7에서 [신규 26건과 기존 81건](TEST_PLAN.md#5단계-검증-결과) 총 107건 통과. 별도 합성 12,000건 스트리밍 시험에서 Python 추적 할당 최고치 10.85 MiB를 확인했다. 실제 사용자 자료와 Google 계정은 사용하지 않았다.

**남은 문제** · 모의 검사에서 미해결 실패는 없다. 실제 네트워크 전환·절전 복귀·장기 실행·강제 종료, 전체 프로세스 메모리, Windows와 설치본은 미검증이다. 상한을 넘는 캘린더는 부분 게시하지 않는다.

**다음 단계 참고** · [실행 방식](ARCHITECTURE.md#자동-실행과-수동-호출)에 따라 같은 서비스의 수동 갱신을 사용한다. 월 이동마다 요청하지 않는다. 반복은 원본과 예외 상태로 저장했다. 기간별 전개와 화면 표시, 편집은 후속 범위다. 편집 결과를 캐시에 반영할 때 캘린더 revision을 함께 올린다.

## 4단계 완료 · 2026-12-26

연결한 계정 전용 Calendar v3 클라이언트와 데이터 변환 계층을 구현했다. 이번 요청에 따라 화면 통합은 후속 단계로 옮겼다. 자동 동기화·캐시 반영·오프라인 및 ICS 동작·배포 설정·의존성은 변경하지 않았다.

| 변경 파일 | 주요 내용 |
| --- | --- |
| [google_api.py](../../maeumnarae/services/calendar/google_api.py), [_google_api_http.py](../../maeumnarae/services/calendar/_google_api_http.py) | 계정별 캘린더 목록·상세와 권한, 일정 목록·상세·회차·생성·수정·삭제, 페이지와 증분 조회, 조건부 변경, 오류 분류·제한 재시도 |
| [google_api_events.py](../../maeumnarae/services/calendar/google_api_events.py), [google_api_models.py](../../maeumnarae/core/google_api_models.py) | 구글 전용 쓰기 입력과 필드 제한, UTC·지역 시간대·종일 종료일, 반복 원본·예외·삭제와 읽기 제한 |
| [google_auth.py](../../maeumnarae/services/calendar/google_auth.py), [google_api_repo.py](../../maeumnarae/repositories/calendar/google_api_repo.py) | 통신 전후 현재 세션·계정·선택·표시·동기화 상태 확인 |
| [.gitignore](../../.gitignore), [test_google_api.py](../../tests/test_google_api.py), [ARCHITECTURE.md](ARCHITECTURE.md), [TEST_PLAN.md](TEST_PLAN.md), `PROGRESS.md` | 모의 검사 추적, 사용 규칙·스레드 안전성 검토와 검증 기록 |

**검증** · macOS Python 3.14.7에서 [신규 23건, 인증 15건, 저장·일정·백업 회귀 43건](TEST_PLAN.md#4단계-검증-결과) 총 81건 통과. 인증 검사는 로컬 콜백을 허용한 환경에서 재실행했다. 실제 Google 계정과 사용자 자료는 사용하지 않았다.

**남은 문제** · 모의 검사에서 남은 실패는 없다. 실제 계정의 권한·응답, 대량 페이지와 메모리 한도, Windows 및 설치본 동작은 미검증이다.

**다음 단계 참고** · 전체 조회의 모든 페이지와 최종 토큰을 받은 뒤 같은 선택·세대인지 확인하여 저장소에 한 번에 반영한다. 클라이언트가 캐시를 직접 갱신하지 않는다. 결과가 불분명한 생성은 반환된 일정 ID로 확인하며 새 ID로 자동 재전송하지 않는다.

## 3단계 완료 · 2026-12-26

Google 데스크톱 로그인과 다중 계정 인증 서비스를 구현했다. 일정 및 목록 API 호출, 화면 통합, 오프라인·ICS 동작 변경은 없다. 기존 SQLCipher·httpx를 사용해 의존성, MIT 및 제3자 고지, 배포 설정은 유지했다.

| 변경 파일 | 주요 내용 |
| --- | --- |
| [google_auth.py](../../maeumnarae/services/calendar/google_auth.py), [_google_oauth.py](../../maeumnarae/services/calendar/_google_oauth.py) | 비동기 브라우저 승인, 일회성 콜백, PKCE·state, 최소 권한·계정 확인, 자동 갱신, 재인증, 로컬 해제와 선택적 권한 철회 |
| [database.py](../../maeumnarae/core/database.py), [google_api_repo.py](../../maeumnarae/repositories/calendar/google_api_repo.py) | 세션 종료 시 접근값 폐기, 계정 확인·갱신값 조건부 교체, 재연결 시 이전 일정과 동기화 값 제거 |
| [.gitignore](../../.gitignore), [test_google_auth.py](../../tests/test_google_auth.py) | 인증 JSON 제외, 문서·검사 추적, 합성 인증 및 실제 로컬 콜백 검사 |
| [GOOGLE_SETUP.md](GOOGLE_SETUP.md), [ARCHITECTURE.md](ARCHITECTURE.md), [TEST_PLAN.md](TEST_PLAN.md), `PROGRESS.md` | Google 공식 문서 기반 프로젝트·동의·배포·교체 안내와 서비스 사용 규칙, 검증 기록 |

**검증** · macOS Python 3.14.7에서 [모의 인증 15건과 저장·일정·백업 회귀 43건](TEST_PLAN.md#3단계-검증-결과)이 모두 통과했다. 실제 Google 계정과 일정은 사용하지 않았다.

**남은 문제** · 실제 Desktop app 등록에서 `client_secret`을 생략한 교환·갱신, 학교 계정 정책, 공개 검증, Windows·macOS 설치본의 시스템 브라우저 복귀를 확인해야 한다.

**다음은 4단계** · 공개 ID 설정과 열린 운영 DB를 확인하고 계정 연결·목록 선택 화면에서 서비스를 사용한다. 취소·잠금·창 종료 시 작업을 정리하고 재연결 뒤에는 권한을 다시 확인한다. 계정 해제와 프로젝트 전체 권한 철회는 별도 확인한다.

## 2단계 완료 · 2026-12-26

운영 DB를 v12에서 v13으로 이관했다. Google API 전용 세 표에 계정·선택 캘린더·일정 캐시를 저장하고 동기화 상태는 캘린더 행에 둔다. 기존 로컬·ICS 자료는 전환하지 않는다. 인증, Google 통신, UI, 의존성과 배포 설정은 변경하지 않았다.

| 변경 파일 | 내용 |
| --- | --- |
| `maeumnarae/core/`의 `database.py`, `live_database.py`, `google_api_schema.py`, `google_api_models.py` | 신규·기존 DB 이관과 구조 검사, 복합 유일성·종속 삭제·조회 색인, 전용 저장 모델 |
| [google_api_repo.py](../../maeumnarae/repositories/calendar/google_api_repo.py) | 계정·경로·세션 격리, 표시와 동기화 개별 설정, 캐시와 다음 동기화 값의 원자적 반영, 로컬 연결 해제 |
| `maeumnarae/services/data_management/`의 `partial_backup.py`, `independent_backup.py`, `database_maintenance.py`, `external_backup.py`, `restore_staging.py` | 허용 자료만 백업, 외부 복사 대상 제한, 복원 후보와 초기화 시 연결 제거 |
| [key_rotation.py](../../maeumnarae/core/key_rotation.py) | 연결 이력이 있으면 이전 키로 여는 보관 사본에서도 구글 자료 제외. 실제 운영 파일과 보관 사본의 무결성 별도 검증 |
| `.gitignore`, `tests/test_case_management.py`, [test_google_api_storage.py](../../tests/test_google_api_storage.py) | 새 검사 파일 추적 허용, 구버전 시험 DB와 버전 기대값 조정, 합성 자료 검사 17건 추가 |
| [ARCHITECTURE.md](ARCHITECTURE.md), [TEST_PLAN.md](TEST_PLAN.md), `PROGRESS.md` | 저장소 사용 규칙, 실행 명령과 결과, 후속 과제 |

**검증** · macOS와 Python 3.14.7에서 신규 17건과 기존 26건, 총 43건이 통과했다. 키 교체 중 파일 이동 실패와 사본 변조를 모의한 추가 점검도 통과했다. [세부 결과](TEST_PLAN.md#2단계-검증-결과)를 참고한다.

**남은 문제** · 저장 계층 검사에서 미해결 실패는 없다. 실제 인증·통신, Windows와 설치본, 대량 일정 처리와 실제 프로세스 강제 종료에 대한 검증은 남아 있다.

**다음은 3단계** · 인증은 키 슬롯이 있는 운영 DB에만 연결한다. 계정 목록은 갱신 토큰을 제공하지 않는다. 인증 결과를 반영할 때 같은 계정과 세션인지 확인하고, 재연결·복원 후에는 전체 조회로 시작한다. 데스크톱 클라이언트의 인증 코드 교환과 갱신 조건은 실제 시험 계정으로 확인해야 한다.

## 1단계 완료 · 2026-12-26

기준은 `777e8bb` · 마음나래 1.5.4 · 운영 DB v12다. **구조 분석과 설계만 완료했다.** 앱 코드·DB·의존성·패키징 변경은 없으며 2~9단계는 미착수다.

| 변경 파일 | 내용 |
| --- | --- |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 현재 경로와 변경 후보, 유형·계정별 분리, 인증·캐시·변경·충돌·백업 정책, Google 공식 근거와 후속 계획 |
| [TEST_PLAN.md](TEST_PLAN.md) | 기존 회귀 검사와 후속 단계별 합성 자료 검증 시나리오 |
| [PROGRESS.md](PROGRESS.md) | 단계별 결과, 미검증 사항과 재개 지점 |

**설계 결정** · Google을 원본으로 두고 전용 표와 편집기를 사용한다. 기존 로컬 일정과 ICS는 자동 전송·이전하지 않는다. API 연결 정보와 캐시는 백업에서 제외하며 오프라인에서는 읽기만 허용한다. 계정·캘린더별 증분 동기화와 편집 시점의 버전 비교를 적용한다.

**검증** · Python 3.14.7의 프로젝트 가상환경에서 `tests.test_followups` 10건과 `tests.test_case_management.MigrationTests` 8건이 모두 통과했다. 상대 링크 25개, 후속 시나리오 22건의 번호·단계 범위, 표 구조와 `git diff --check`를 확인했다. [명령과 확인 범위](TEST_PLAN.md)를 참고한다.

**파일 추적** · 기존 `/docs/*` 무시 규칙을 유지하고 이번 세 파일만 Git에 추가 예정으로 등록했다. 본문은 스테이징하거나 커밋하지 않았다.

**미검증 사항** · 실제 Google 인증·갱신과 일정 변경, 대용량·반복 일정 처리, 새 백업 정책, Windows·macOS 화면과 설치본은 검증하지 않았다. 데스크톱 클라이언트의 비밀값 없는 교환·갱신, 학교 계정 정책과 배포 심사 조건을 확인해야 한다.

**다음은 2단계** · 최신 DB 버전과 과거 개발 DB 충돌을 재확인한다. 운영 전용 스키마와 저장소를 추가할 때 부분 백업의 차집합, 전체 스냅샷, sqlite_sequence와 부분 복원 교체 사본까지 함께 검증한다. [2-A~2-D](TEST_PLAN.md#후속-시나리오)가 우선이며 인증·네트워크 구현은 이후 단계다.
