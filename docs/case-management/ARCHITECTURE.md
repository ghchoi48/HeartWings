# 마음나래 상담 사례관리 구조와 호환성

2026-12-22 · 15단계 · 기준 `main`의 `1351fc4` · 앱 1.5.4 · DB 스키마 19 · [단계별 계획](PLAN.md) · [진행 기록](PROGRESS.md)

**사례의 기준 키는 `counseling_cases.id`다.** 1단계에서 저장소, 2단계에서 사례 상태와 요약, 3단계에서 [공통 보고서 작성 엔진](#공통-보고서-작성-엔진)을 구현했다. 4단계에서 상담 일지의 세 진입점을 [공통 작성 화면](#화면과-비동기-처리)에 연결했다. 5·6단계에서 접수와 사례개념화 서식을 추가하고 7단계에서 [상담 목표와 평가](#상담-목표와-평가)를 연결했다. 8단계에 [종결보고서와 집계](#종결보고서와-집계), 9단계에 [추수 상담과 일정](#추수-상담과-일정)을 추가했다. 10단계의 [저장과 복원](#10단계-저장과-복원)에 이어 11단계에서 [사용자 정의 서식](#11단계-사용자-정의-서식)을 연결했다. 12단계에서 [사례 PDF 출력](#pdf와-사용자-서식)을 추가하고 13-A에서 [사례개념화 도식](#사례개념화와-근거-원본), 13-B에서 [가계도와 생태도](#가계도와-생태도)를 연결했다. 14-A에서 세 보고서가 공유하는 [로컬 AI 초안](#로컬-ai와-stt)을 추가하고 14-B에서 [작업별 작성과 검토](PROGRESS.md#14-b단계-구현과-검증)를 연결했다. 15단계의 조회·복원 변경과 검증 범위는 [최종 보고서](FINAL_REPORT.md)에 기록했다.

[현재 코드](#현재-코드와-데이터-흐름) · [데이터 설계](#사례-데이터-구조) · [모듈과 화면](#모듈과-화면-구성) · [검색과 삭제](#검색과-삭제의-정합성) · [마이그레이션과 백업](#마이그레이션과-백업-호환성) · [개인정보와 출력](#개인정보-보호와-출력)

## 공통 개발 원칙

| 번호 | 적용 기준 |
|---|---|
| 1~2 | Python, NiceGUI, pywebview와 현재 계층을 유지한다. 입력은 Pydantic 모델로 검증하고 SQL은 저장소와 DB 관리 코드에 둔다. 화면은 저장소와 서비스를 호출한다. |
| 3~5 | 기존 사용자 데이터, ID, 시각, 작성자와 관계를 보존한다. 세 HTML은 계속 열람·수정할 수 있게 한다. 기존 문장을 항목·진단·상태·목표로 자동 변환하거나 재해석하지 않는다. |
| 6~8 | 신규 원본과 파생 데이터에 기존 암호화·인증·잠금을 적용한다. 사용자 데이터를 외부 서버로 보내지 않는다. 로그·설정·임시 파일에 평문으로 남기지 않는다. |
| 9~10 | 전체·부분 백업과 과거 자료 복원, 검색·삭제·초기화까지 같은 변경 단위에서 검증한다. |
| 11~13 | 기존 의존성을 우선 사용한다. 추가할 때는 라이선스·고지·PyInstaller 영향을 검토한다. 일반 학교 업무용 Windows PC의 CPU 환경과 macOS를 지원한다. |
| 14~16 | 라이트·다크 모드, 사용자 글꼴과 색상, 기존 여백·버튼·아이콘·동작 효과를 따르고 교사가 이해하기 쉬운 짧은 한국어를 쓴다. |
| 17~18 | 책임에 따라 모듈을 나눈다. 요청한 단계만 구현하며 이후 단계의 저장 구조나 기능을 선행 추가하지 않는다. |
| 19~21 | 단계별 자동화 테스트를 작성·실행한다. 사용자 변경을 보존하고 별도 요청 없이 원격 push 또는 릴리스를 하지 않는다. |

## 현재 코드와 데이터 흐름

아래 경로의 공통 접두어는 `maeumnarae/`다. 동일한 이름의 변경 지점을 다시 찾기 쉽도록 함수와 모델 이름을 함께 적었다.

### 사례와 보고서

| 위치 | 확인한 동작 | 변경 시 주의점 |
|---|---|---|
| [core/models.py](../../maeumnarae/core/models.py) | `CounselingCaseInput`은 양수 `student_id`, 사례명 1~200자, 각 200,000자 이하의 세 HTML을 받는다. 기본 본문은 빈 문자열이고 HTML은 양끝 공백을 제거하지 않는다. `CounselingCase`에 `id`, `created_at`, `updated_at`, `author`가 더해진다. | `InputModel`은 `extra='forbid'`, `frozen=True`다. 열을 늘리면서 전체 행을 기존 모델에 전달하면 검증이 실패할 수 있다. |
| [core/database.py](../../maeumnarae/core/database.py) | `counseling_cases`의 `id`는 정수 기본 키다. `student_id`는 `students.id`를 참조하고 학생 삭제 시 연쇄 삭제된다. 제목 공백을 금지하며 세 본문은 `TEXT NOT NULL DEFAULT ''`다. `counseling_cases_snapshot_author`가 등록 당시 상담교사 이름을 남긴다. | 상태·목표·보고서 메타데이터와 이력은 별도 표에서 관리한다. `author`는 최초 작성자이며 접근 권한이나 현재 편집자를 나타내지 않는다. |
| [repositories/journals/case_repo.py](../../maeumnarae/repositories/journals/case_repo.py) | 상담 화면은 `summaries`로 학생별 요약만 읽는다. `list`는 기존 본문까지 읽는다. `save`는 등록 시 세 본문을, 수정 시 제목과 지정한 한 열, 수정 시각을 쓴다. | 기존 사례 편집기는 `expected`와 `revision`을 넘겨 소유 관계, 생성·수정 시각과 문서 수정 번호를 확인한다. 본문 또는 작성 상태가 바뀌면 직전 원본을 같은 트랜잭션에서 보존한다. |
| [views/journals/counseling_view.py](../../maeumnarae/views/journals/counseling_view.py) | `CounselingView.build` → `open_case_editor`에서 선택한 종류의 두 형식을 읽고 `ReportDialog`를 연다. 같은 화면에서 `report_open`, 같은 앱 프로세스에서 DB·세대·사례 ID·생성 시각·문서 종류 키로 중복 열기를 막는다. | 기존 사례는 저장 후 닫을 때 `refresh_summaries`로 일지와 첨부 입력을 유지한다. 신규 등록도 미저장 일지가 있으면 기존 선택을 우선한다. |

| 화면 | 기존 원본 | 보고서 종류 키 |
|---|---|---|
| 새 상담 사례 · 접수 면접 | `intake_html` | `intake` |
| 사례 개념화 보고서 | `report_html`, `save`의 기본 열 | `formulation` |
| 종결 보고서 | `closing_html` | `closing` |

[공통 편집기](../../maeumnarae/views/shared/rich_text_editor.py)는 NiceGUI `ui.editor`에 단계별 목록, 공백 입력 시 링크 생성, Ctrl+클릭 동작을 더한다. [공통 본문 처리](../../maeumnarae/core/rich_text.py)의 `clean_html`은 nh3로 속성과 스타일을 제한하고 `editor_text`는 링크 주소와 숨은 스크립트를 제외한다. [기존 모듈](../../maeumnarae/views/journals/counseling_content.py)에서 같은 함수와 일지 표시용 `editor_html`을 계속 제공한다. 표시용 변환 결과를 원본으로 다시 쓰는 일괄 작업은 없다.

### 학생, 회기와 심리검사

- **소유 관계** · `counseling.student_id`와 `case_id`는 각각 학생과 사례를 참조하고 부모 삭제를 제한한다. `CounselingInput.case_id`와 DB 열은 비어 있을 수 있는 선언이지만 `counseling_case_insert`, `counseling_case_update` 트리거가 NULL과 학생 불일치를 거절한다. `case_student_update`는 사례의 학생 변경을 막는다. 주요 인덱스는 `cases_student(student_id, id)`, `counseling_case_time(case_id, starts_at)`다. `special_education_logs.case_id`의 부모는 `special_educations`다.
- **생성 경로** · [CounselingRepository.create](../../maeumnarae/repositories/journals/counseling_repo.py)는 사례를 생략하면 해당 학생의 가장 작은 ID를 쓰고, 하나도 없으면 ‘기본 상담 사례’를 만든다. `update`는 생략 시 기존 ID를 유지한다. [TranscriptRepository._new_journal](../../maeumnarae/repositories/journals/transcript_repo.py)은 개인상담의 사례가 없으면 기본 사례를 직접 추가한다. [XLSB 이관](../../maeumnarae/repositories/data_management/legacy_import_repo.py)도 이관 키별 사례를 직접 만든다. `CaseRepository.save`만 호출된다고 가정할 수 없다.
- **회기** · `count`와 `list_case_summaries`는 학생과 사례를 함께 제한하고 `starts_at DESC, id DESC`로 정렬한다. `JournalList`의 기본 페이지는 10건이다. `open_editor`가 상세의 학생·사례를 다시 확인한다. 본문은 `content_markdown`과 `content_format`으로 읽고 새 편집본은 HTML이다. `follow_up`은 후속 조치 문장, `private_note_html`은 비밀 메모다. 파일은 `journal_attachments`에 일지 단위로 연결한다.
- **학생 화면** · [StudentView.load_timeline](../../maeumnarae/views/students/student_view.py)과 `CounselingRepository.list_timeline`은 학생 단위로 개인상담, 현재 참여 집단의 일지, 특별교육을 합친다. 한 사례의 회기 집계에는 이 목록을 사용하지 않는다. `student_enrollments`는 학년도별 이력이다. 같은 학생의 반·번호가 바뀌어도 사례는 `student_id`로 찾는다.
- **심리검사** · [PsychologicalTestRepository](../../maeumnarae/repositories/journals/psychological_test_repo.py)와 [심리검사 화면](../../maeumnarae/views/journals/psychological_test_view.py)은 `psychological_tests.student_id`를 쓴다. `case_id`는 없다. 검사일·선택 시각·소요 시간·학생/보호자 대상·제목·`content`와 `content_format`(text/html)을 저장한다. 본문 한도는 20,000자다. 목록은 검사일과 ID 내림차순이며 본문도 읽는다.

### 예약과 실적

1. [캘린더 예약](../../maeumnarae/services/calendar/calendar_reservations.py)의 `save_reservation`은 선택한 사례의 학생을 검사한다. 기존 사례가 있으면 선택이 필요하고 하나도 없으면 저장소의 기본 사례 생성 경로를 사용한다. 개인상담 예약은 `status='scheduled'`인 `counseling` 한 행이다.
2. [CalendarRepository.events](../../maeumnarae/repositories/calendar/calendar_repo.py)는 `calendar_events`와 일지 등의 조회 결과를 합친다. `reschedule`은 예약 상태와 이전 시작 시각·길이를 확인하고 원래 행을 변경한다. `calendar_view.py` → `AppLayout.open_schedule` → `CounselingView.open_record`로 같은 회기를 연다. `CalendarWindow`는 `shared_write_revision`으로 캐시를 검사한다.
3. `services/calendar/fullcalendar_events.py`의 표시 요약과 이름 숨김, `widgets/scheduled_journals.py`의 미작성 일지 조회를 유지한다. Google ICS 구독과 NEIS 학사일정은 별도 경로다. 사례 자료를 구독 주소나 외부 일정에 넣지 않는다.
4. `repositories/shared/_support.py`로 시각을 UTC 문자열로 저장하고 `core/dates.py`의 KST로 표시한다. 날짜만 받는 검사는 날짜를 유지한다. 학년도 경계는 3월 1일이다. [통계](../../maeumnarae/repositories/reports/reporting_repo.py)는 전체 상태 건수와 완료 실적을 구분한다. [일지 PDF 조회](../../maeumnarae/repositories/reports/journal_print_repo.py)는 학생·사례별 완료 회기를 시작 시각, ID 오름차순으로 번호 매긴다. 회기 번호는 표시값이며 영구 참조는 `counseling.id`를 쓴다.

## 사례 데이터 구조

### 원본과 소유 관계

[스키마](../../maeumnarae/core/case_schema.py)의 `CASE_SCHEMA`와 [Pydantic 모델](../../maeumnarae/core/case_models.py)이 v19 저장 형식을 정의한다. 검색·집계·참조에 쓰는 키, 상태, 날짜, 점수는 열로 두고 서식에 따라 달라지는 내용과 평가 당시 기준은 JSON으로 보존한다. 기존 사례의 열과 모델은 그대로다.

| 테이블 | 키와 내용 | 소유·삭제 규칙 |
|---|---|---|
| `case_states` | 한 사례당 최대 한 행. `status`, `status_changed_on`, `started_on`, `closed_on` | 상태와 변경일은 함께 지정한다. 행이 없거나 상태가 NULL이면 미지정이다. 날짜만 기록할 수 있다. |
| `case_diagrams` | `(case_id, kind)`마다 가계도 또는 생태도 원본 JSON, 수정 번호, 최초 작성자와 시각 | 사례 소유이며 보고서 버전과 별개다. 사례·학생을 삭제하면 함께 삭제된다. |
| `case_reports` | `(case_id, kind, format)`별 현재본. 작성 상태, 서식 ID·버전, 데이터 버전, `data_json`, 수정 번호 | 항목식 원본은 JSON 한 건이다. 기존 자유서식은 필요할 때 메타데이터만 만들고 원문은 기존 열에서 읽는다. |
| `case_report_versions` | 사례·종류·형식·수정 번호별 직전 원본, 최초 작성자·저장 시각·변경 사유·관련 회기 | 본문이나 작성 상태가 바뀌거나 항목식을 삭제할 때 저장한다. 현재본 삭제 후에도 남고 사례 삭제 시 함께 사라진다. |
| `case_report_drafts` | 등록 전에는 학생, 등록 후에는 사례에 속한 종류·형식·편집 세션별 임시본. `base_revision`과 임시본 자체 수정 번호는 독립적이다. | 명시적 저장에 임시본을 전달하면 같은 문서·기준 번호·세션·수정 번호를 확인하고 해당 임시본만 지운다. |
| `case_templates` | 개인 서식 ID, 이름, 설명, 종류, 기본 지정, 버전, 빈 항목 정의 | 학생·사례와 외래 키를 공유하지 않는다. 작성 당시 정의는 문서에 남는다. |
| `case_goals` | 사례별 목표, 순서, 확인 방법, 시작·목표 수준, 평가 방식·방향·근거, 합의 내용, 행동 지표, 개입, 설정·검토일, 상태 | 평가가 남은 목표의 개별 삭제를 거부한다. 사례 삭제 시 목표와 평가를 함께 정리한다. |
| `case_goal_reviews` | `(case_id, goal_id)` 복합 외래 키, 평가일·주체, 정수 점수, 서술, 변화, 개입, 다음 계획, 기준 사본, 선택적 일지 | 평가 시점 기준은 목표를 편집해도 유지한다. 미측정 NULL과 0을 구분한다. 일지를 지우면 연결만 해제한다. |
| `case_followups` | 예정일·확인할 내용·방법·비고·결과, 알림·연기 여부, 요청 키와 선택적 일지 ID. 한 일지는 한 계획에만 연결한다. | 계획 자체는 일정이나 실적을 만들지 않는다. 일지를 지워도 계획을 보존한다. |
| `case_consultations` | 사례와 교사 자문 일지의 명시적 연결, 작성자와 생성 시각 | 사례·자문 조합은 한 번만 저장한다. 어느 쪽을 지워도 연결만 삭제한다. |
| `case_evidence` | 사례 또는 해당 사례의 특정 보고서와 일지·심리검사 중 한 건의 연결 | 원자료나 해당 보고서를 지우면 연결만 삭제한다. 문서에 저장한 문장은 바꾸지 않는다. |

[CaseDataRepository](../../maeumnarae/repositories/journals/case_data_repo.py)와 [CaseReportRepository](../../maeumnarae/repositories/journals/case_report_repo.py)는 기존 `CounselingCase`에서 학생 ID·사례 ID·생성 시각만 보관한다. 매 작업의 트랜잭션에서 세 값과 DB 세션 세대를 확인한다. 다른 사례의 조회 모델을 그대로 넘기거나 삭제 후 같은 번호로 다시 만든 사례에 이전 저장소로 접근하면 거절한다. 작성자와 UTC 시각은 저장소에서 기록하며 날짜만 있는 값은 달력 날짜로 둔다.

일지는 같은 학생의 같은 사례, 심리검사는 같은 학생에 속해야 한다. 저장소 검사 외에 복합 외래 키와 삽입·수정 트리거를 둔다. 연결된 일지의 사례나 검사의 학생을 바꾸는 경로도 막는다. 일지 삭제로 평가·계획의 참조가 NULL이 되고, 같은 번호를 새로 사용해도 자동으로 다시 연결되지 않는다. 학생 ID는 자식 표에 복제하지 않는다.

### 보고서 저장 계약

- `legacy_html`은 접수·사례개념화·종결 종류에 대응하는 기존 세 열을 읽는다. 조회·마이그레이션에서 정화, 복사, 상태 추정을 하지 않는다. 최초 조회의 수정 번호는 1이며 행을 만들지 않는다. 명시적인 근거 연결, 상태 지정 또는 기존 편집기의 실제 본문 수정 때만 메타데이터를 쓴다.
- `structured`는 `template_id`, 양수 `template_version`, `schema_version=1`과 `data_json`이 필수다. JSON에는 작성 당시의 `definition`과 항목 ID별 `values`가 있다. 1단계의 배열형 정의와 3단계의 섹션을 가진 객체형 정의를 구분한다. 렌더링 결과를 저장하거나 다른 형식에 동기화하지 않는다.
- 작성 상태는 미지정 NULL 또는 `not_started`, `in_progress`, `completed`다. 임시본 작성이나 종결 보고서 저장으로 상태를 추론하지 않는다. 편집할 때 읽은 수정 번호와 일치해야 쓸 수 있다. 항목식 신규 저장은 0을 전달하며 삭제 후 다시 만들 때도 과거 번호를 재사용하지 않는다.
- 최대 200개 항목, 본문 합계 20만 자, JSON 한 건 1 MiB를 적용한다. 중복 항목 ID·JSON 키, 정의에 없는 값, 미지원 형식·버전, 두 원본의 혼합은 거부한다. `case_record`는 저장소 조회와 복원 검증에 공통으로 사용한다. 복원 시 오류에 원문을 포함하지 않는다.

### 상태와 업무 흐름

2단계에서 v13으로 올리며 일시 중단 `paused`를 추가했다. 상태 지정과 재개, 종결 시 예약 안내는 [2단계 동작](PROGRESS.md#2단계-구현과-검증)을 따른다. 아래는 추수 예약을 포함한 업무 흐름의 예다.

| 교사의 동작 | 사례 상태 제안 | 기록에 미치는 영향 |
|---|---|---|
| 기존·기본·이관 사례 열기 | 상태 행이 없으면 ‘미지정’ | 조회만으로 쓰지 않는다. 기존 일지와 보고서를 그대로 연다. |
| 접수 시작 또는 이미 진행 중인 사례 분류 | 접수 `intake` 또는 진행 `active` | 교사가 선택한다. 과거 사례는 바로 진행·종결 등 현재 상태를 지정할 수 있다. |
| 개념화, 목표 설정, 회기 기록, 평가 | 진행 중 반복 가능 | 문서 유무와 평가 횟수는 별도로 보여 준다. 진행 단계를 강제하지 않는다. |
| 사례 종결 | 접수·진행 → 종결 `closed` | 남은 예약을 안내하고 명시적으로 확정한다. 기존 예약·기록을 바꾸지 않는다. |
| 추수 시작 및 마침 | 종결 → 추수 `follow_up` → 종결 | 교사가 지정한 추수 회기만 구분해 표시한다. 여러 회기를 허용한다. |
| 상담 재개 | 종결·추수 → 진행 | 같은 사례 ID와 이전 종결 자료를 유지한다. 다른 사안은 새 사례를 선택할 수 있다. |

`counseling.status`의 예약·완료·취소는 그대로 둔다. 종결 사례에 새 일반 회기를 추가할 때는 추수 지정, 상담 재개, 다른 사례 선택을 안내한다. 기본 사례가 종결 상태인 경우에도 기존 기록을 다른 사례로 자동 이동하지 않는다. 기존 `counseling.follow_up`을 추수 예약으로 해석하지 않는다.

### 추수 상담과 일정

- [종결보고서](../../maeumnarae/services/case_management/closing.py) v2의 `followup_needed`는 작성 당시의 실시 여부다. `follow_up`은 보고서에 남길 문장이다. 어느 항목도 예약을 생성하거나 취소하지 않는다. 이전 서식과 자유서식도 [추수 상담 관리](../../maeumnarae/views/journals/case_management/followup_dialog.py)를 열 수 있다. 일정 저장은 본문 저장과 독립적이다.
- [추수 저장소](../../maeumnarae/repositories/journals/followup_repo.py)는 사례와 세션을 확인하고 새 예약에는 개인상담의 `insert_counseling`을 공유한다. 일지와 계획을 한 트랜잭션으로 저장한다. 입력창마다 새 UUID를 부여하고 같은 사례의 동일한 요청 키는 기존 계획을 반환한다. 수정 전에는 계획 수정 번호와 연결된 일지의 생성·수정 시각 등 조회 당시 값을 대조한다. 일지 편집기도 저장 전에 시각을 대조한다.
- 한 계획은 한 개인상담 일지와 연결하며, 같은 학생·사례의 미연결 예약 또는 완료 일지도 선택할 수 있다. 현재 예약을 다른 일지로 교체하면 기존 예약은 취소로 남기고 선택한 일지는 변경하지 않는다. 일지 삭제 시 계획과 결과를 보존한다. 미연결 계획은 명시적으로 다시 예약하거나 연결할 때까지 일정·알림·실적에서 빠진다.
- 실제 날짜·시각·소요 시간·상태는 `counseling`을 따른다. 예정·연기는 모두 `scheduled`이며 연기만 `case_followups.postponed=1`이다. 완료와 취소는 `completed`, `cancelled`다. 캘린더 이동이나 일지 변경 시 트리거가 계획의 한국 날짜·방법을 맞추고 완료·취소 시 연기 표시를 해제한다. 별도 `calendar_events` 행은 생성하지 않는다. 완료 실적은 개인상담에서 한 번만 센다. 사례 상태는 사용자가 직접 바꾼다.
- [홈 위젯](../../maeumnarae/widgets/followups.py)은 한국 날짜로 어제까지의 미완료와 오늘 이후 예약을 구분한다. 일지를 누르면 기존 상담 편집기로 이동한다. 사용자가 배치한 위젯과 별개로 [당일 알림](../../maeumnarae/views/shell/followup_reminders.py)은 잠금 해제된 창마다 시작 시와 이후 60초마다 날짜·일지 변경을 확인한다. 알림을 켠 예약만 계획별로 하루 한 번 안내한다. 잠금화면·운영체제 알림은 사용하지 않는다.
- 확인할 내용·비고·결과는 사례 DB에 보존한다. 자동으로 일지 본문이나 외부 일정에 넣지 않는다. [Google ICS](../../maeumnarae/services/calendar/google_calendar.py)는 읽기 전용이며 전송 옵션이 없다. 구독을 활성화해도 추수 상담을 전송하지 않는다. 캘린더 이름 숨김은 기존 일지와 같이 적용한다.

### 공통 보고서 작성 엔진

[서식 모델](../../maeumnarae/core/report_forms.py)의 `ReportForm`은 `template_id`, `template_version`, `name`, `kind`, `layout_version=1`, `sections`로 구성한다. `ReportSection`에는 `id`, `title`, `fields`가 있다. 섹션과 항목은 `order` 오름차순으로 출력하고 동순위는 선언 순서를 따른다. `FormField.id`는 문서 전체에서 고유하다. 이름을 바꿀 때도 같은 의미의 항목과 선택지·표 열은 ID를 유지한다. 표시 이름은 `label`, 작성 안내는 `hint`다. [실행 가능한 예제](../../tests/test_report_engine.py)의 `example`과 `filled`를 참고한다.

| `type` | 저장 값 | 검증 및 표시 |
|---|---|---|
| `text`, `multiline` | 한 줄, 여러 줄 문자열 | 한 줄은 개행을 거부한다. 일반 텍스트는 HTML 특수문자를 이스케이프하고 줄바꿈을 표시한다. |
| `rich_text` | HTML 문자열 | 편집과 출력에 공통 `clean_html`을 사용한다. 새 입력기는 클립보드의 텍스트만 붙이고 드롭을 막는다. |
| `single`, `multiple` | 선택지 ID 하나 또는 중복 없는 ID 배열 | `choices`의 ID와 표시명을 함께 보관한다. 출력과 검색에는 선택한 표시명을 쓴다. |
| `checkbox` | 참·거짓 | 미입력과 거짓을 구분한다. 출력은 예·아니요다. |
| `date` | 달력 날짜 문자열 | 실제 존재하는 `YYYY-MM-DD`만 입력한다. 지운 날짜는 빈 문자열로도 표현한다. |
| `number`, `scale` | 유한한 수, 정수 척도 | `minimum`, `maximum`은 양끝을 포함한다. 척도는 두 경계가 필수이고 출력에 범위를 함께 표시한다. |
| `list`, `table` | 문자열 배열, 열 ID별 문자열 객체의 배열 | 행 순서를 유지한다. 표는 선언한 `columns` 순서로 빈 칸도 출력한다. |
| `hypotheses` | 가설 목록 | 가설 내용, 지지·불일치 기록, 추가 질문, 검토일·수정일과 원본 연결을 한 행에 보관한다. 검색과 기본값에서 제외한다. |
| `linked` | 자동 연동한 읽기 전용 문자열 | 호출자가 새 문서에 한해 `linked={항목 ID: 표시값}`을 제공한다. 저장 이후에는 원자료나 현재 서식에서 값을 다시 가져오지 않는다. |

- **생성과 변경** · `FormData.new(form, linked=...)`에서만 `default`와 연동 값을 복사한다. `updated(changes)`는 검증된 새 모델을 반환한다. 항목을 지워도 재개방 시 기본값이 살아나지 않는다. 항목별 `max_length`는 문자열, 목록의 각 원소, 표의 각 셀에 적용한다. 본문 총량에는 숨긴 항목도 포함한다. 짧은 JSON에 빈 행을 과도하게 넣을 수 있어 복수 선택 원소·목록 원소·표 셀의 합계를 문서당 10,000개로 제한한다.
- **표시 조건** · `show_when={"field_id": "method", "equals": "a"}`는 앞서 선언한 단일 선택의 ID 일치, 복수 선택의 ID 포함, 체크박스의 참·거짓 일치만 지원한다. 표현식이나 함수를 평가하지 않는다. 없는 항목·선택지와 자기 참조·전방 참조는 서식 검증에서 거절한다. 기준 항목이 숨겨지면 뒤의 조건도 성립하지 않는다.
- **검증과 출력** · 미입력·공백·텍스트가 없는 리치 텍스트·빈 목록과 표를 구분해 처리한다. 0과 거짓은 유효한 응답이다. `missing()`은 현재 보이는 `required` 항목 중 미입력 ID만 돌려준다. 작성 중에는 부분 저장이 가능하고 `completed`에만 필수 입력을 요구한다. [HTML 렌더러](../../maeumnarae/services/case_management/report_render.py)의 `render_html`은 기본적으로 빈 항목과 비어 있는 섹션을 생략한다. `show_empty=True`로 미입력을 표시해도 숨긴 값은 출력·미리보기·검색에서 제외한다.
- **직렬화와 호환** · `data.model_dump_json()`과 `REPORT_BODY.validate_python(decode_json(encoded))`으로 왕복한다. 저장소·복원은 `case_record`로 외부 열의 문서 종류와 서식 ID·버전도 대조한다. 서식 개정 번호와 구조 해석용 `layout_version`은 별개다. 지원하는 구조이면 개인 서식이 삭제됐거나 최신 서식 번호가 달라도 저장된 정의로 편집한다. 저장소는 기존 문서의 정의 교체와 연동 정보 수정을 거부한다. 3단계 당시 DB는 v13을 유지했다. 3단계 이전 앱은 새 객체형 정의를 해석할 수 없다.

### 기존 HTML과 새 보고서의 공존

1. [ReportEditor](../../maeumnarae/services/case_management/report_editor.py)는 사례 범위가 정해진 저장소의 `editor_snapshot`으로 같은 읽기 트랜잭션에서 문서 종류별 두 원본과 임시본 건수를 가져온다. `form`과 `linked`는 항목식 현재본이 없을 때만 사용한다. 1단계의 평면 `ReportData`는 유형을 추정하지 않고 읽기 전용으로 보여 준다. 알 수 없는 구조는 원본을 보존하고 안내한다. 자유서식은 계속 편집할 수 있다. 백업 검증 실패 시 적용 전에 중단한다.
2. [ReportContent](../../maeumnarae/views/journals/case_management/report_fields.py)의 `switch`는 현재 입력을 검증한 뒤 `legacy_html`, `structured`, `preview`로 전환한다. 실패하면 기존 입력기를 유지한다. 두 작성 모드의 편집 내용은 독립적이며 전환할 때 자동 변환하지 않는다는 문구를 표시한다. 미리보기는 직전 형식의 작성 중인 문서를 읽기만 한다. 전환·취소만으로 DB에 쓰지 않는다.
3. [작성 대화상자](../../maeumnarae/views/journals/case_management/report_dialog.py)는 개인 기본 지정이 없으면 다음 규칙으로 연다. 항목별 현재본이 없는 접수 면접에는 [학교 접수 서식](../../maeumnarae/services/case_management/intake.py) `school.intake` v1을 제공한다. 간편·상세는 같은 문서의 표시 범위다. 간편 화면에서 접은 상세 내용도 저장·미리보기 대상이며, 응답 조건으로 숨은 값은 보존하되 출력하지 않는다. 신규 사례개념화는 `school.formulation` v2를 쓰며 저장된 v1도 유지한다. 이 서식을 저장한 경우나 기존 HTML이 비어 있는 신규 개념화는 항목별로 연다. 신규 종결은 `school.closing` v2를 같은 방식으로 열고 v1도 유지한다. 기존 `common.intake`, `common.formulation`, `common.closing` 등 저장된 정의는 교체하지 않는다.
4. 저장 전에 `capture()` 성공을 확인하고 `editor.for_save(status=...)`와 현재 형식의 `editor.revision`을 가져온다. `CaseRepository.save_document`에서 학생과 세션 세대, 기존 사례의 생성·수정 시각을 확인한다. 신규 등록 또는 사례명 변경과 현재 형식의 저장을 한 트랜잭션에서 처리하기 위해 기존 `save`와 내부 쓰기 코드를 공유한다. 자유서식은 표시본이 처음과 같으면 원래 HTML을 쓰고 항목식은 `CaseReportRepository.save_in_session`에서 정의와 수정 번호를 대조한다. 성공 시 반환된 사례와 해당 문서의 새 수정 번호만 다음 저장에 반영한다.
5. 본문을 바꾸면 기본 저장 상태를 ‘작성 중’으로 표시한다. 상태 메뉴에서 ‘미작성’이나 ‘작성 중’을 지정할 수 있다. 제목만 수정하면 기존 작성 상태를 유지한다. ‘작성 완료’로 저장할 때만 표시된 필수 항목을 확인한다. 종결 보고서를 저장해도 사례 상태는 유지한다. 한 형식의 저장은 다른 형식의 변경을 저장하지 않는다. 닫기 확인에는 제목과 두 형식의 미저장 변경을 포함한다. 임시본 복구와 버전 비교는 [10단계 저장과 복원](#10단계-저장과-복원)을 따른다.

### 11단계 사용자 정의 서식

- [서식 관리](../../maeumnarae/views/journals/case_management/template_dialog.py)는 상담 일지에서 학생 선택 없이 열 수 있다. 보고서 안에서는 해당 문서 종류의 서식을 관리한다. 정식 항목별 원본이 없고 편집 중인 항목별 내용과 해당 창의 임시본이 없을 때만 다른 서식으로 작성을 시작한다. 자유서식 편집 내용은 별도로 유지한다.
- 접수 면접·사례 개념화 보고서·종결 보고서마다 기본 제공 서식 하나와 개인 서식 목록이 있다. [저장소](../../maeumnarae/repositories/journals/case_report_repo.py)는 개인 서식 저장 시 종류와 버전을 대조한다. 기본 지정은 종류별로 한 트랜잭션에서 교체하고 서식 버전을 올리지 않는다. 지정 해제나 삭제 시 다음 새 문서부터 기본 제공 서식으로 돌아간다. 기본 제공 정의는 코드에 보관한다.
- [편집기](../../maeumnarae/views/journals/case_management/template_editor.py)는 섹션·항목·선택지·표 열에 고정 ID를 생성한다. 표시 순서대로 배열을 저장하고 순서를 옮길 때 ID를 유지한다. 조건의 기준 항목을 지우거나 뒤로 옮기려 하면 변경을 취소한다. 사용자 서식은 공통 12유형과 가설 입력기를 쓴다. 학생 정보 자동 표시를 선택하면 새 문서에서만 학생 요약을 채운다. 간편·상세 접수 전환과 종결 집계 등 전용 동작은 해당 기본 제공 정의에서만 사용한다.
- 보고서에 저장한 정의가 항상 우선이다. 정식 원본이 없는 임시본도 복구할 때 그 안의 정의로 입력기를 다시 만든다. 개인 서식의 이름·설명·순서 변경이나 삭제, 인수인계, 개인 데이터 교체로 과거 문서를 갱신하지 않는다. `printable=false`면 [공통 출력](../../maeumnarae/services/case_management/report_render.py)에서 항목명과 값 모두 제외한다. 표시 조건·필수 여부·검색 허용은 독립적이다. 기본값 true는 직렬화에서 생략해 이전 문서의 크기를 유지한다.

#### 서식 파일과 검증

[교환 모델](../../maeumnarae/services/case_management/templates.py)의 JSON v1은 `format="maeumnarae.case-template"`, `version=1`, `template` 세 키로 구성한다. `template`에는 종류, 이름, 설명과 섹션 정의만 담는다. 기본 입력값, 보고서 값, 임시본, 연결한 자료, 작성자, 로컬 서식 ID·개정 번호와 기본 지정 상태는 내보내지 않는다. 사용자가 문구에 직접 쓴 정보는 자동으로 식별할 수 없어 작성 및 다운로드 시 확인을 요청한다.

[SecureUpload](../../maeumnarae/core/secure_upload.py)가 메모리에서 256 KiB까지 받는다. 중복 JSON 키, 허용하지 않은 속성, 잘못된 자료형, HTML 꺾쇠와 제어 문자, 과도한 중첩과 개수, 기본 입력값을 거절한다. 섹션과 전체 항목은 각각 최대 200개, 선택지 또는 표 열은 항목마다 최대 200개다. 조건은 공통 엔진의 앞선 항목과 값 비교만 받는다. 외부 문구를 코드·HTML로 해석하지 않는다. 파일과 기본값을 채운 모델의 크기를 모두 검사하고 검토 화면에서 명시적으로 가져올 때만 새 ID를 발급한다. 같은 종류와 이름은 사본 이름을 제안한다. 다른 파일 형식은 추후 같은 빈 정의 모델과 검증·검토 절차에 연결할 수 있다. 기존 일지 PDF용 HWPX 처리와는 분리한다.

### 10단계 저장과 복원

- [자동 임시저장](../../maeumnarae/views/journals/case_management/report_autosave.py)은 본문·사례명·작성 상태의 변경 시각과 첫 대기 시각을 단조 시계로 기록한다. 0.5초마다 확인해 마지막 입력 후 1.5초 또는 첫 변경 후 15초에 저장을 시도한다. 입력기·포커스와 비교 기준을 유지한 채 사본을 만들며, 두 형식과 미리보기 전환 후에도 변경을 추적한다. 같은 사본은 다시 쓰지 않고 원상 복귀한 임시본만 지운다. 하나의 창에서 임시저장·정식 저장·복구·폐기는 같은 비동기 잠금을 사용한다. 저장 중 들어온 변경은 다음 저장 기한을 따로 받는다.
- [임시본 저장소](../../maeumnarae/repositories/journals/report_draft_repo.py)는 SQLCipher의 기존 트랜잭션 안에서 학생 또는 사례의 생성 시각과 세션 세대를 확인한다. 등록 전에는 학생만 소유하며 정식 사례를 만들지 않는다. 사례명만 바뀌면 하나의 임시본에 기록한다. 정식 저장은 같은 사례·종류·형식·세션·원본 번호·임시본 번호를 대조해 해당 사본을 제거한다. 첫 등록 때는 같은 창에서 편집한 다른 형식의 임시본을 새 사례에 연결한다. 정식 저장한 사례명은 그 사본에서도 정리한다. 실패하면 모두 롤백한다.
- 정식 원본보다 오래된 편집도 별도 세션 임시본에는 남길 수 있다. 원본과 수정 번호가 다르면 정식 저장은 거부한다. [복구 화면](../../maeumnarae/views/journals/case_management/report_history.py)은 현재본과 임시본을 비교하고 기준이 다르면 경고한다. 복구를 선택하면 최신 원본 번호와 비교했던 사본을 다시 확인한 뒤 새 세션 번호를 발급한다. 뒤늦은 구 세션의 쓰기와 중복 복구를 거절한다. 이미 정식 저장한 문서의 서식·불변 연동 정보와 맞지 않는 임시본은 비교와 폐기만 허용한다. 성공한 마지막 임시저장 이후의 입력과 검증에 실패한 입력은 갑작스러운 종료 시 복구를 보장할 수 없다.
- [버전 저장소](../../maeumnarae/repositories/journals/case_report_repo.py)는 현재본과 직전 사본에 선택적 변경 사유와 같은 사례의 회기 ID를 보관한다. 회기 번호와 날짜는 같은 학생·사례의 현재 완료 일지를 시작 시각·ID 순으로 계산한다. 일지 삭제 시 연결만 해제한다. 사례명·변경 사유·회기 선택만으로 별도 버전을 만들지 않는다. 예전 HTML의 최초 버전 시각은 당시 별도 기록이 없으면 사례 수정 시각을 사용한다.
- 목록은 본문 없이 과거 10건씩 표시하고 선택한 버전만 읽는다. [필드별 차이](../../maeumnarae/services/case_management/report_diff.py)는 작성 당시 정의와 필드 ID로 맞추고 선택지·표·가설의 표시값을 비교한다. 조건으로 숨긴 값은 표시하지 않는다. HTML은 정제한 일반 텍스트만 비교하고 강조 표시는 이스케이프한 문자열에 고정 태그로 붙인다. 글자 서식과 링크 주소는 비교하지 않는다.
- 이전 버전 복원은 현재 수정 번호·사례 수정 시각을 확인하고 DB에서 해당 버전을 다시 읽는다. 본문 또는 작성 상태가 다르면 직전 현재본을 남기고 복원 사유와 함께 다음 번호로 저장한다. 정의가 바뀌면 다시 열어 당시 서식을 불러온다. 사례명·사례 상태·목표·일지·추수 일정과 결과는 복원 대상에서 제외한다.

### 사례개념화와 근거 원본

- [사례개념화 정의](../../maeumnarae/services/case_management/formulation.py)는 한 문서 안에서 `approach`와 `show_when`으로 8가지 서식을 전환한다. `facts`, `interpretation`, `hypotheses`는 공통이며 인지행동치료와 정신역동적 접근의 전용 가설도 같은 [반복 입력기](../../maeumnarae/views/journals/case_management/hypotheses.py)를 쓴다. 화면에서 다른 접근을 고르면 이전 값은 저장하되 목차·삽입 대상·미리보기에서 숨긴다.
- v2는 공통 기록에 `confirmed`, 인지행동치료에 `result`, 통합적 접근에 `maintenance`를 추가했다. v1은 작성 당시 정의와 입력을 유지하며 별도 변환 없이 도식과 목표 후보를 제공한다.
- [도식 모델](../../maeumnarae/services/case_management/formulation_diagram.py)은 기본 서식 v1·2의 전체 정의를 대조한 뒤 선택한 접근의 표시·출력 가능한 값만 읽는다. 확인된 정보는 직접 작성한 `confirmed`만 사용한다. 관찰·진술과 해석은 일반 기록으로 두며, 공통 가설과 핵심 신념 가설은 각 행의 `content`만 점선으로 표시한다. 검토일, 근거 연결, 반례를 가설 문장으로 대체하지 않는다.
- [도식 창](../../maeumnarae/views/journals/case_management/formulation_diagram.py)은 작성 화면의 사본 또는 미리보기 내용을 NiceGUI 텍스트와 CSS로 그린다. 글꼴과 줄바꿈에 따라 행 높이가 결정되며 확대·축소·전체보기는 창 안에서만 적용한다. 도식이나 배율은 저장하지 않는다.
- `EvidenceLink`는 원본 종류·키·생성 시각, 선택한 접수 항목 ID, 표시 제목, 관계와 변경 비교값을 가설 안에 저장한다. 원본 본문은 복제하지 않는다. 일지·검사는 날짜·제목·형식·본문·수정 시각을 비교하고, 검사는 대상도 구분한다. 접수는 문서 수정 번호와 선택한 표시 내용을 비교하므로 다른 항목만 수정해도 문서 변경을 알린다. 숨기거나 비운 항목의 과거 내용은 표시하지 않는다.
- 작성 화면에서 원본을 열 때마다 사례와 학생, 생성 시각, 검사 연결을 다시 확인한다. 원본 삭제나 연결 해제 뒤에도 어떤 자료를 검토했는지 구분하기 위해 가설의 연결 표시는 남는다. 사용자가 본문에 복사한 문장과 가설은 자동으로 고치지 않는다. 6단계 당시 DB는 v13을 유지했다. 새 입력 유형을 모르는 구버전에서는 새 서식의 편집·복원 검증을 지원하지 않는다.

### 가계도와 생태도

**자료의 소유와 복사** · [접수 면접](../../maeumnarae/services/case_management/intake.py), 학생 기본정보, 가계도, 생태도는 각각 독립된 원본이다. 학생의 `students.family_members`에는 연락처·직업 등이 있고, 기본 접수 면접의 `family_members`는 자유 입력 4열 표다. 두 원본을 서로 대조하거나 동일 인물을 찾지 않는다.

| 동작 | 읽기와 쓰기 범위 |
|---|---|
| 접수 가족정보 불러오기 | 선택한 사례의 `school.intake` v1과 전체 정의가 같은 항목별 정식 현재본만 읽는다. 저장 전 변경, 임시본, HTML, 개인 서식, 학생 기본정보는 사용하지 않는다. 빈 행을 제외하고 사용자가 선택한 행만 복사한다. |
| 가계도에 추가 | 구성원·관계·동거 여부·관계 특성의 문구를 각각 복사한다. 세대·표시 기호·생존 여부·내담자·관계선은 상담자가 직접 지정한다. |
| 생태도에 추가 | ‘가족 자원으로 추가’를 선택하면 구성원 문구는 이름, 나머지 문구는 메모로 복사한다. 중심과 자원 사이에 선을 만들지 않는다. |
| 재불러오기 | 복사 당시 접수 수정 번호와 원래 행 순서를 남긴다. 같은 판의 이미 복사한 행은 비활성화한다. 접수 판이 달라지면 사용자가 중복을 확인하고 추가할 행을 고른다. 자동 갱신·병합·삭제·역방향 쓰기는 없다. |
| 수정·삭제·복원 | 도식 내부의 고유 ID로 연결한다. 항목 삭제 시 확인 후 해당 항목과 그 연결만 지운다. 접수 행을 삭제하거나 보고서를 이전 판으로 복원해도 도식은 유지한다. 도식 저장은 다른 도식과 보고서·보고서 이력·학생 정보를 바꾸지 않는다. |

[저장소](../../maeumnarae/repositories/journals/diagram_repo.py)는 `CaseScope`와 SQLCipher 세션 안에서 소유·생성 시각·세션 세대·수정 번호를 대조한다. 최초 등록은 수정 번호 0으로 요청한다. [도식 모델](../../maeumnarae/core/relationship_maps.py)은 종류와 버전, 고유 ID, 끝점, 내담자, 복사 출처와 크기를 검증한다. 두 대상 사이에는 선 하나에 유형과 특성을 함께 기록한다. 자기 연결, 중복, 부모 관계 순환을 거절한다. 지지 관계망은 순환할 수 있다. 읽을 수 없는 도식은 덮어쓰지 않는다. 도식별 한도는 항목 100개, 연결 400개, JSON 1 MiB다.

[편집기](../../maeumnarae/views/journals/case_management/relationship_dialog.py)는 접수 면접과 사례개념화의 작성 화면·미리보기와 상담 사례 화면에서 같은 도식을 연다. 등록 전에는 먼저 사례를 저장한다. [편집과 배치](../../maeumnarae/services/case_management/relationship_maps.py)는 세대별 행 또는 중심 주위의 좌표만 계산한다. 수동 위치는 저장하고 자동 배치로 해제한다. 최대 50회분의 실행 취소와 배율은 현재 창에서 해당 도식을 보는 동안만 유지한다. 보고서의 임시저장과 별도로 도식 저장을 누른다. 창을 닫거나 다른 도식으로 전환할 때 미저장 변경의 폐기를 확인한다. 전역 검색·AI 자료·외부 파일에 도식을 추가하지 않는다.

[화면](../../maeumnarae/views/journals/case_management/relationship_canvas.py)은 13-A의 확대·축소·전체보기와 테마를 재사용한다. SVG의 기호와 연결선은 고정 도형이며 사용자 문구를 이스케이프한다. 긴 이름과 관계 문구는 글 목록에서 확인한다. 화면 가림을 켜면 사례명과 자유 입력을 숨기고 읽기 전용으로 전환한다. 개별 기호, 세대와 관계 구조는 남는다.

### 상담 목표와 평가

- [목표 관리](../../maeumnarae/views/journals/case_management/goal_dialog.py)에서 사례별로 추가·수정한다. 항목별 사례개념화의 `goal_candidate`는 참고용으로만 표시한다. 목표명은 필수다. 계획·진행 중·달성·보류·수정·종료는 상담자가 선택한다. 목표 달성이나 상담 효과를 점수로 판정하지 않는다.
- [입력기](../../maeumnarae/views/journals/case_management/goal_fields.py)와 `GoalCriteria`는 0~10점, 최솟값이 최댓값보다 작은 사용자 지정 정수 척도, 음수가 아닌 행동 빈도, 명시적인 달성 여부(0·1), 서술형을 구분한다. 수치형은 목표값도 동일 범위로 검증한다. 빈도 관찰 기간 등은 척도 설명에 기록한다. 수치형의 개선 방향은 사용자가 지정한다.
- [회기별 기록](../../maeumnarae/views/journals/case_management/journal_goals.py)은 처음 펼칠 때 선택 사례의 목표와 해당 일지의 평가를 읽는다. 새 평가일은 상담 날짜를 따른다. 기존 평가일은 따로 편집할 수 있다. 목표를 선택해 기록을 추가하면 점수가 없어도 변화·개입·다음 계획을 남길 수 있다. 같은 목표도 주체별로 여러 건을 작성한다. 바뀐 행만 `JournalReviews`로 전달하고 일지와 한 트랜잭션에서 저장한다. 목표별로 일지에 연결하지 않은 날짜별 평가도 추가할 수 있다.
- 새 평가에 당시 기준을 복사한다. 수정 시에도 이 사본으로 값을 검사한다. 저장소와 DB 트리거가 이력이 있는 목표의 개별 삭제를 막는다. 일지 삭제 시 평가의 일지 ID만 비우며, 사례 자체를 삭제할 때는 그 사례의 평가까지 정리한다.
- [공통 서비스](../../maeumnarae/services/case_management/goals.py)의 `GoalHistory`는 목표 관리와 두 보고서의 참고자료에 같은 기준과 기록을 제공한다. `goal_history`는 한 사례의 목표 한 건을 읽는다. PDF의 목표·그래프는 `_goal_histories`에서 사례의 목표와 평가를 일괄 조회한다. 개별·일괄 조회는 같은 `_observations`로 회기 번호를 계산한다. 평가일, 연결 회기 시작 시각과 ID, 평가 ID 순으로 정렬한다. 완료 회기만 시작 시각과 ID 순으로 번호를 매긴다. 예약·취소는 별도 표시한다. 보고서에 삽입할 때는 현재 자료를 다시 대조하며 비밀 메모는 읽지 않는다.
- 내담자·상담자·기타 평가 및 방식·척도 설명·범위·방향·목표값·행동 지표·합의 목표가 같은 기록끼리 비교한다. 초기·최근에는 실제 측정값만 쓴다. 서술은 문장으로 비교한다. 수치는 앱에 포함된 ECharts로 표시하며 미측정은 NULL로 두고 선을 끊는다. 이전 버전의 방식 또는 주체 미지정 기록은 상세에서만 확인한다.

### 종결보고서와 집계

[종결 서식](../../maeumnarae/services/case_management/closing.py) `school.closing` v1·2는 13개 절을 기존 항목별 원본에 저장한다. 저장된 항목별 보고서가 있으면 그 정의와 값만 읽는다. 사례명이 바뀌어도 보고서에 표시할 사례명은 따로 보존한다. 상단 사례명 입력은 사례 목록에도 반영되며, 본문 기본 정보는 보고서에서만 사용한다.

- [집계 저장소](../../maeumnarae/repositories/journals/closing_repo.py)는 같은 읽기 트랜잭션에서 사례와 학생을 검증하고 `counseling.status='completed'`인 행만 읽는다. 한국 시각으로 첫 완료일부터 마지막 완료일까지 양끝을 포함해 기간을 계산하고, 완료 회기마다 `duration_minutes`를 한 번 더한다. 기본 정보의 종결일은 사례 종결일을 우선하고 없으면 마지막 완료일을 제안한다. 완료 회기가 없으면 기간은 비워 두고 기본 정보에 사례의 시작일·종결일이 있으면 쓴다.
- [대상 분류](../../maeumnarae/core/counseling_targets.py)는 일지 편집기와 이전 명칭 처리를 공유한다. `학부모상담`과 `보호자(가족)`은 보호자로, `학생본인` 또는 대상이 비어 있는 `개인상담`은 학생으로 센다. 나머지는 대상 미분류로 표시한다. 방법은 저장된 이름을 사용하고 빈 값은 미입력으로 센다.
- 검사는 같은 학생의 검사 중 `case_evidence`로 사례에 연결한 건만 날짜·대상·제목을 표시한다. 같은 검사에 근거 연결이 여러 개여도 한 번 표시한다. 교사 자문은 학생·사례 키가 없어 상담자가 직접 연결한다. 연결 관리에서 교사·일시·제목을 확인하고 연결 또는 해제하면 즉시 저장된다. 해당 사례에 연결된 완료 자문만 자문 횟수에 반영한다. 검사와 자문은 개인상담 회기·시간에 더하지 않는다.
- [불러오기](../../maeumnarae/views/journals/case_management/closing_tools.py)에서 다시 집계하면 차이가 있는 항목을 검토한다. 선택을 반영하기 직전에 집계값과 현재 입력을 다시 확인한다. 빈칸과 새 문서의 수정하지 않은 자동값만 반영할 수 있다. 저장한 값이나 직접 쓴 값은 먼저 비워야 한다. 접수·개념화의 표시 항목과 기존 자유서식에서 선택한 문구는 원본을 다시 확인한 뒤 끝에 추가한다.
- `goal_history`에서 완료 회기와 회기에 연결되지 않은 평가만 가져온다. `GoalHistory.series`의 주체·측정 기준별로 초기·최종 평가를 나눈다. 측정 한 건이면 최종은 비워 두며 미측정은 0으로 바꾸지 않는다. 달성 여부는 명시적 달성 기록을 사용하고 점수 차이로 판정하지 않는다. [비교표와 그래프](../../maeumnarae/services/case_management/closing_render.py)는 보고서에 저장된 값만 사용한다. 막대 길이는 해당 묶음의 관측값과 0을 포함한 범위를 기준으로 한다.
- 저장은 현재 형식에만 적용하고 작성 완료는 해당 형식을 `completed`로 저장한다. 두 동작 모두 사례 상태나 예약을 바꾸지 않는다. 사례 종결은 기존 ‘상태 변경’에서 처리한다. 재개·재종결과 보고서 편집은 독립적이다. 완료 후 직접 수정해 저장할 때도 직전 본문은 기존 버전 표에 남는다.

## 모듈과 화면 구성

### 책임 분리

기존 `CounselingView`는 학생·사례 선택과 일지 목록을 계속 담당한다. 공통 엔진은 작성 대화상자, 참고자료 조회와 PDF 출력에 의존하지 않는다.

| 계층 | 책임 | 기존 코드와 경계 |
|---|---|---|
| `core/case_models.py` | 상태, 보고서 종류, 항목 정의·값, 목표·평가의 불변 입력·조회 모델 | `core/models.py`의 `InputModel`과 `AuthoredRecord` 재사용. UI와 드라이버 의존성 없음 |
| `core/database.py`와 `core/case_schema.py` | 버전별 앱 소유 DDL, 인덱스, 제약, 업그레이드 | 기존 `SCHEMA`가 신규 생성·백업·복원의 공통 기준으로 남도록 구성 |
| `repositories/journals/case_repo.py` | 기존 사례·HTML, 변경된 자유서식 이력 저장 호출 | 신규 요약 조회는 제목·상태·ID 등만 읽는다. 기존 `list` 호출자는 상담 화면과 예약 화면에서 함께 점검 |
| `repositories/journals/case_report_repo.py`, `case_data_repo.py` | 소유 관계를 검증하고 보고서, 목표, 평가별 SQL과 동시 수정 검사 수행 | 한 명령의 여러 쓰기는 한 `Database.session(write=True)`에서 끝낸다. 내부 함수는 동일 연결을 사용한다. |
| `services/case_management/` | 보고서 원본별 편집 상태와 HTML 출력 | 문서별 정의와 공통 검증을 분리한다. UI 컴포넌트나 사용자 입력으로 만든 SQL을 전달하지 않는다. |
| `views/journals/case_management/` | 재사용할 항목 입력기, 반복 행과 본문 미리보기 | `open_case_editor`를 연결 지점으로 유지한다. 세 보고서가 같은 저장·취소·오류 처리를 쓴다. |
| `repositories/reports/`, `services/reports/`, `views/reports/` | 사례 전용 출력 조회, 읽기 전용 스냅샷, PDF 생성과 미리보기 | 기존 일지 출력의 조회 범위와 사용자 서식 계약을 유지한다. |

### 화면과 비동기 처리

- **현재** · [AppLayout](../../maeumnarae/views/shell/app_layout.py)은 ‘상담 일지’와 ‘심리 검사’ 탭을 한 페이지에 두고 학생 선택을 연결한다. `navigate`는 보고서가 열린 동안 다른 페이지 이동을 막고 두 탭의 미저장 입력을 확인한다. 상담 화면은 큰 창에서 사례·일지 목록과 편집 영역을 3 대 7 비율로 배치하고 작은 창에서 한 열로 바꾼다.
- **작성 화면** · 상단에 학생·사례명, 문서 종류·상태, 작성 형식과 미저장 표시, 미리보기·저장·작성 완료·닫기를 둔다. [목차와 본문](../../maeumnarae/views/journals/case_management/report_layout.py), 참고자료는 따로 스크롤한다. 목차는 현재 보이는 항목과 입력 여부를 표시하고 선택한 입력칸으로 초점을 옮긴다. 1,100px 이하는 양쪽 패널을 접고 한 번에 한쪽을 펼친다.
- **참고자료** · [사례별 조회](../../maeumnarae/repositories/journals/case_reference_repo.py)는 유형 선택 시 목록을 8건씩, 자료 선택 시 본문을 읽는다. 접수와 개념화는 저장된 형식별로 읽는다. 일지와 후속 조치는 학생·사례 두 키로 제한하고 목표와 추수 계획은 검증된 사례에서만 찾는다. 학생별로 관리하는 검사 중 `case_evidence`에 현재 사례와 연결된 검사만 보여 준다. 같은 검사의 연결이 여러 개여도 한 번만 표시한다. 사례개념화에서 ‘검사 연결하기’를 열면 해당 학생의 미연결 검사 날짜·대상·제목을 확인할 수 있다. 검사를 선택하면 보고서 저장과 별개로 사례에 연결한다. 연결 전에는 결과 본문을 읽지 않는다. 비공개 메모·첨부·녹음·축어록을 조회하지 않는다.
- **반영** · [참고자료 패널](../../maeumnarae/views/journals/case_management/references.py)에서 출처와 문구를 확인하고 필요한 부분만 남긴 뒤 ‘본문에 삽입’을 누른다. 연결과 원문, 입력 위치가 여전히 같은지 확인한 뒤 선택한 텍스트 항목 또는 자유서식 끝에 덧붙인다. 원자료와 연결은 변경하지 않는다. 저장한 문장은 원자료를 바꾸거나 지워도 보고서에 남는다.
- **오류와 이탈** · `run.io_bound` 전후로 클라이언트, 세션 세대, 요청 번호, 학생·사례·문서 키와 편집기 생존을 확인한다. 선택이 바뀌면 이전 내용을 즉시 숨기고 늦은 성공과 실패를 모두 버린다. 저장 중 중복 클릭을 막고 실패 시 입력을 유지한다. 보고서 저장이 미저장 일지를 초기화하지 않도록 목록 갱신과 편집기 초기화를 분리한다.
- **자동 저장** · [보고서 전용 저장 처리](#10단계-저장과-복원)를 사용한다. 잠금 요청 시 새 작업을 막고 진행 중인 쓰기를 정리한 뒤 메모리 참조와 대화상자를 해제한다. 잠금 뒤 도착한 콜백은 쓰기와 표시를 모두 금지한다. 백그라운드 저장은 사용자 활동으로 보지 않는다.
- **화면 규칙** · [display_settings.py](../../maeumnarae/views/settings/display_settings.py)의 사용자 기본색, `--q-primary`, `--app-primary-accent`, `--app-font`와 `app-primary-soft`를 쓴다. [scroll_card](../../maeumnarae/views/shared/scroll_card.py), `shadow_scroll`, `JournalList`, `journal_card`, `JournalSelection`, `confirm_discard`, `delete_button`을 재사용한다. `rounded-2xl` 카드, `p-5` 본문, `gap-4` 간격, 기존 Material 아이콘과 `outline`·`flat` 동작을 따른다. [motion.css](../../resources/motion.css)의 동작 감소 설정을 존중한다. 상태를 글자로도 표시하고 초점 이동, Enter·Space, 한글 입력, 확대 글꼴과 두 테마를 확인한다.

## 검색과 삭제의 정합성

### 현재 검색

[core/search_index.py](../../maeumnarae/core/search_index.py)의 `SOURCES['counseling_cases']`는 `individual` 범위에 사례 한 건을 만든다. 제목은 사례명, 관련 정보는 학생명, 본문에는 세 HTML의 표시 텍스트와 아래 허용 항목이 들어간다. 일지는 본문과 후속 조치만 본문 색인에 넣으며 비밀 메모는 제외한다. 검사는 `tests`, 축어록 발화는 `transcripts` 범위에 따로 존재한다.

[SearchRepository.search](../../maeumnarae/repositories/search_repo.py)는 최초 검색 때 `search_documents`와 FTS5 trigram `search_fts`를 생성한다. 세 글자 이상은 FTS, 더 짧은 검색어는 LIKE를 사용한다. 원본 쓰기와 같은 트랜잭션에서 트리거가 문서와 FTS를 갱신한다. `AppLayout.open_search_result`는 `source='counseling_cases'`, `owner_id=student_id`, `record_id=case_id`로 학생과 사례를 선택한다. 현재 결과에는 어느 보고서가 일치했는지 표시할 별도 문서 키가 없다.

### 사례 검색 범위

1. 현재 항목식 본문에서 `report_search_text`로 작성 당시 `searchable=true`인 표시 항목만 추출한다. 기본은 제외다. 평면 서식은 기존 문자열·문자열 목록 규칙을 유지한다. 섹션 서식은 선택지 표시명, 표 셀과 숫자 등도 지원한다. 목표·확인 방법·기준·척도·평가 서술을 추가한다. 학생·사례 하나의 검색 이동 키를 그대로 사용한다.
2. 원시 JSON, 서식 이름·안내 문구, 비밀 메모, 임시본, 변경 이력, 참조 원문과 계획은 추가하지 않는다. 연결된 일지는 기존 일지 색인으로 찾는다.
3. `search_report`와 `_upsert`를 초기 구축과 증분 변경에서 공유한다. 보고서·목표·평가 삽입·수정·삭제 트리거는 해당 사례만 다시 색인한다. 지워진 부모는 다시 생성되지 않는다. 롤백 시 검색 변경도 취소된다.
4. 이전 버전의 검색 트리거와 파생 표는 업그레이드 트랜잭션에서 제거하고 다음 검색 때 재생성한다. 전체 백업은 파생 자료를 제외한다. 상담·학교 부분 복원은 대상에 색인이 있었을 때만 교체 사본에서 기존 색인을 제거하고 자료 적용 후 한 번 재구축한다. 개인 부분 복원은 기존 트리거로 갱신한다. 색인이 없으면 다음 검색에서 만든다.

### 삭제와 초기화

[delete_action.py](../../maeumnarae/views/shared/delete_action.py)의 확인 문구는 [DeletionRepository.TARGETS](../../maeumnarae/repositories/shared/deletion_repo.py)에서 온다. 학생 화면은 이 공통 경로를 사용한다. `StudentRepository.delete`의 단순 학생 행 삭제와 종속 자료 처리 범위가 다르다. 삭제 범위가 늘면 문구와 실제 트랜잭션을 함께 변경한다. 항목 삭제에는 휴지통이 없다. 버전 복원과 백업 복원은 범위가 다르다.

| 동작 | 현재 효과 | v12 처리 |
|---|---|---|
| 회기 삭제 | 회기와 그 일정 표시가 사라지고 첨부가 연쇄 삭제된다. `transcripts.counseling_id`는 NULL이 되고 축어록과 녹음이 남는다. | 평가·추수 계획의 일지 참조 해제, 해당 근거 연결 삭제 |
| 사례 삭제 | 같은 트랜잭션에서 해당 회기를 먼저 지우고 사례를 삭제한다. 학생, 타 사례와 학생별 검사는 남는다. | 상태·보고서·목표·평가·초안·버전·추수 계획·근거를 모두 정리한다. 개인 서식은 유지한다. |
| 학생 삭제 | 공통 삭제 경로가 일지·특별교육·검사·사례와 집단 참여 연결을 정리한다. 집단 자체는 남는다. | 소속 사례 전체의 자식과 검색 결과 정리. 다른 학생과 독립 축어록 보존 확인 |
| 검사 또는 축어록 삭제 | 검사 첨부 또는 축어록의 `transcript_audio`가 함께 삭제된다. | 검사 근거 연결은 삭제한다. 기존 보고서에 교사가 저장한 문장은 보존한다. |
| 상담 데이터 초기화 | `reset_counseling_data`는 명시 목록을 지운다. 축어록·녹음 자체는 이 목록에 없다. | 상담 영역의 새 자료를 연쇄 삭제 또는 명시 목록으로 정리한다. 개인 서식을 보존한다. |
| 인수인계·전체 초기화 | `soft_reset_database`는 상담 자료를 유지하며 개인 설정·일지 PDF 서식 등을 지운다. `reset_database`는 전체 안전 백업 재확인 후 운영 DB를 초기화한다. | 인수인계 시 빈 개인 서식은 지우고 사례 원본과 작성 당시 정의는 유지한다. 전체 초기화 전 안전 백업에 신규 자료도 포함한다. |

연결 해제된 축어록은 별도 검색 대상으로 남을 수 있다. 사례를 지우는 것만으로 녹음까지 삭제된다고 안내하지 않는다. 보존 정책을 바꾸려면 현재 동작과 영향 범위를 먼저 제시한다.

## 마이그레이션과 백업 호환성

### 현재 지원 경로

DB의 `PRAGMA user_version`, 앱 버전 기록 `app_db_version`, 백업 컨테이너 버전, 부분 백업 형식 버전과 보고서 정의 버전을 구분한다. 아래 수치는 v19 코드가 허용하는 조합이다. 모든 과거 설치본에서 직접 시험했다는 의미는 아니다.

| 경로 | 현재 구조와 버전 | 확인할 코드 |
|---|---|---|
| DB 최초 생성·열기 | 빈 DB는 최신 `SCHEMA`로 생성한다. v11 이하는 현재 `CASE_SCHEMA`를 추가한다. v12의 상태 표를 재구성하고 v12·13에 목표와 평가 변경을 적용한다. v12~14에는 자문 연결 표를, v12~15에는 추수 계획 열과 인덱스·트리거를 추가한다. v12~16에는 보고서 메타데이터와 임시본 소유 규칙을 적용한다. v12~17에는 개인 서식 설명과 기본 지정 열을 추가한다. v12~18에는 도식 표와 소유 보호 트리거를 추가한다. 키 슬롯 바인딩이 있는 DB는 v9부터 업그레이드 가능하다. | [Database.initialize](../../maeumnarae/core/database.py), [live_database._bound_database](../../maeumnarae/core/live_database.py), `initialize_app_database`, `cli.py` |
| 기존 전체 `.db` | 앱 스키마 1~19의 허용 테이블·열을 판정한다. `_snapshot`은 암호화 복사 후 검색 인덱스를 제거한다. | [database_maintenance.py](../../maeumnarae/services/data_management/database_maintenance.py), [restore_source.py](../../maeumnarae/services/data_management/restore_source.py) |
| 기존 부분 `.db` | 형식 1은 스키마 5, 형식 2는 6~19, 행 단위 형식 3은 9~19이다. 1·2는 JSON, 3은 테이블 목록과 `partial_rows`를 읽는다. | [partial_backup.py](../../maeumnarae/services/data_management/partial_backup.py), [partial_backup_files.py](../../maeumnarae/services/data_management/partial_backup_files.py) |
| 독립 `.mnbak` | 컨테이너·암호화 버전 1, 스키마 9~19, 전체 내용 형식 1 또는 부분 내용 형식 3이다. 수동 백업 UI는 `manual_enabled`에 따라 달라진다. 자동·복원 전·전체 초기화 전 백업은 관리 사유를 가진 전체 백업이다. | [core/backup_keys.py](../../maeumnarae/core/backup_keys.py), [independent_backup.py](../../maeumnarae/services/data_management/independent_backup.py), `backup_container.py` |
| 공통 복원 | `prepare_restore`가 암호화된 입력 사본을 판별하고 검증용 DB를 만든다. `apply_restore`가 적용 전에 대상·세대·쓰기 번호·바인딩·파일 상태·후보 해시를 대조한다. | [backup_files.py](../../maeumnarae/services/data_management/backup_files.py), [restore_staging.py](../../maeumnarae/services/data_management/restore_staging.py), `views/data_management/backup_restore_view.py` |

`partial_backup._schema`는 앱 소유 DDL만 빈 메모리 DB에 실행해 `COLUMNS`, `ORDER`, `TYPES`를 계산한다. 사용자 자료는 SQLCipher 연결에서 다룬다. `_check_schema`는 실제 필수 테이블·열·버전을 검사한다. `independent_backup._full`은 앱 스키마와 명시 열로 행을 복사·대조한 뒤 트리거를 설치해 기존 작성자를 보존한다. 두 부분 복원 경로는 `_apply`로 선택 영역을 지우고 외래 키 순서에 맞춰 재삽입한다. `_insert`는 작성자 스냅샷 트리거가 변경한 원래 작성자를 복구한다.

### 복원 범위

| 자료 | 전체 `full` | 상담·학교 `counseling_school` | 개인 `personal` |
|---|---|---|---|
| 학생·학적·사례·세 HTML·개인상담·검사·첨부·축어록·녹음 | 교체 | 교체 | 대상 유지 |
| 신규 상태·항목식 문서와 작성 당시 정의·목표·평가·추수 계획·근거·자문 연결·초안·버전·가계도·생태도 | 교체 | 교체 | 대상 유지 |
| 빈 사용자 작성 서식, 기존 일지 PDF 서식, 상담교사 이름, NEIS 인증키, 위젯·사용자 캘린더·Google 구독 | 교체 | 대상 유지 | 교체 |
| 학교 설정 중 개인 항목 외의 값, 상담 캘린더 | 교체 | 교체 | 대상 유지 |
| 검색 인덱스·미리보기·화면 캐시 | 복원 후 다시 생성 | 변경 자료 기준으로 동기화 | 변경 자료 기준으로 동기화 |

**부분 복원은 영역 전체를 교체한다.** 예를 들어 v11 상담 백업에는 새 목표가 없다. 이 백업을 복원하면 대상의 새 목표도 교체 범위에 들어간다. 동일한 정수 ID가 다른 학생이나 사례를 가리킬 수 있으므로 대상의 기존 목표를 남겨 새 원본에 연결하지 않는다. 복원 미리보기에 없어지는 자료와 건수를 설명하고 전체 안전 백업을 재검증한 뒤 명시적으로 확인받는다. 반대로 v11 개인 백업을 복원해도 사례와 목표는 유지한다.

### 13-B단계 마이그레이션과 복구

DB v19의 `DIAGRAM_SCHEMA`는 빈 `case_diagrams`와 사례 변경 방지 트리거만 추가한다. 이전 자료로부터 도식을 만들지 않는다. v18까지의 전체·상담 백업에는 이 표가 없어 복원 시 도식이 비게 된다. 기존 도식이 있으면 복원 전 교체 안내에 건수를 표시한다. 개인 백업은 대상 도식을 유지한다. v19 전체·상담 백업은 새 표가 필수이고 복원 시 `case_record`로 행을 검증한다. v18까지만 지원하는 앱은 v19 DB를 열 수 없다.

### 11단계 마이그레이션과 복구

v18은 `TEMPLATE_SCHEMA`로 개인 영역 `case_templates`에 `description`과 `is_default`를 추가한다. 종류별 부분 고유 인덱스로 기본 지정 중복을 막는다. 기존 행에는 빈 설명과 0을 부여한다. v12~17 전체 백업은 해당 버전의 열만 읽어 새 열의 기본값을 사용한다. 개인 부분 백업 형식 2·3은 같은 순서로 열 값을 보완한다. 상담 영역에는 개인 설정을 복사하지 않는다. v17 이하만 지원하는 앱은 v18 DB를 열 수 없다.

### 10단계 마이그레이션과 복구

v17의 `REPORT_SCHEMA`는 현재본과 이력에 `change_reason`, `counseling_id`를 추가한다. 기존 자료의 기본값은 빈 사유와 미연결이다. 임시본은 기존 열 앞에 `student_id`와 `case_title`을 둔 표로 이전한다. 기존 임시본은 사례와 기준 번호·수정 번호·본문·작성 시각을 유지한다. 학생과 사례 중 한쪽만 소유할 수 있다. 등록 전 임시본은 학생 삭제로, 사례 소속 임시본과 버전은 사례 또는 학생 삭제로 정리한다. 자동 보존 기한을 두지 않는다.

기존 전체 백업은 `full_columns`에서 원래 열만 읽고, 부분 백업 형식 2·3은 `REPORT_ADDITIONS`에 따라 누락 열을 보완한다. 전체·상담 백업에는 등록 전 임시본까지 포함하고 개인 백업에는 포함하지 않는다. 검색·출력 대상은 그대로 유지하고 복원 전 쓰기 변경 검사도 유지한다. v16 이하만 지원하는 앱은 v17 DB를 열 수 없다.

### 9단계 마이그레이션과 복구

v16은 `FOLLOWUP_SCHEMA`로 `case_followups` 끝에 요청 키, 방법, 알림·연기 여부, 비고, 결과를 추가한다. v12~15의 원래 계획과 일지 연결은 유지한다. 요청 키는 비어 있고 알림과 연기는 꺼져 있다. 기존 계획이나 보고서 문구로 일지를 만들지 않는다. 전체 복원은 당시 열만 읽고 부분 복원 두 형식은 `FOLLOWUP_DEFAULTS`를 같은 순서로 붙인다. 전체·상담 복원은 일지와 계획을 함께 교체하며 개인 복원은 대상의 일지와 계획을 유지한다. v15 이하만 지원하는 앱은 v16 DB를 열 수 없다.

### 8단계 마이그레이션과 복구

v15는 `case_consultations`와 자문별 인덱스, 사례 변경 방지 트리거를 추가한다. 기존 자문과 사례를 자동 연결하지 않는다. v14 이하의 전체·상담 백업 복원 시 연결 표는 빈 상태로 교체한다. 대상에 있던 연결이 사라지면 복원 요약에 건수를 표시한다. 개인 백업은 이 연결을 유지한다. v14 이하만 지원하는 앱은 v15 DB를 열 수 없다.

### 7단계 마이그레이션과 복구

v12·13의 목표 상태 제약을 확장하기 위해 `migrate_goals`가 목표 표를 재구성한다. 기존 열과 자동 증가 번호를 보존하고 평가 표 끝에 열을 추가한다. 검색 캐시는 제거 후 다음 사용 시 재구축한다. 평가 당시 JSON은 다시 쓰지 않는다. 구버전 전체 백업은 `full_columns`에서 당시 열만 읽고, 두 부분 백업 경로는 `GOAL_ADDITIONS`의 기본값을 보완한다. 기존 평가 방식은 `legacy`, 주체는 `unknown`으로 읽는다. 구버전 앱은 v14 DB를 열 수 없다.

### 1단계 마이그레이션과 복구

1. `Database.initialize`와 키 슬롯 열기의 `_bound_database`는 기존 트랜잭션 경로를 사용한다. `_transaction(write=True, rebuild_schema=True)` 안에서 v10 위험군, v11 외부 연계, 구버전 학적·축어록 처리를 유지한다. v1~5, v6~8의 조기 반환을 없애 모든 업그레이드가 동일한 `CASE_SCHEMA`에 도달한다.
2. 신규 DB는 `SCHEMA`에 포함된 같은 DDL을 사용한다. 업그레이드 시 기존 표를 변경하거나 상태·작성 여부·종결일을 채우지 않는다. DDL, 파생 인덱스 정리와 `user_version`은 커밋 전 외래 키 검사를 거치며 실패하면 모두 롤백한다. 다시 열어 재시도할 수 있다. 이미 v12이면 같은 DDL을 다시 적용하지 않는다.
3. `BACKUP_SCHEMA_VERSIONS`는 독립 컨테이너와 행 단위 부분 형식의 9~12 허용 목록이다. 전체 백업의 `full_columns`는 v11 이하에서 아홉 표를 제외한다. `stage_full`은 기존 방식으로 최신 앱 DDL을 만들고 실제 원본 열만 복사한다. 외부 DDL은 실행하지 않는다.
4. 구형 부분 JSON과 형식 3의 테이블 목록에 v12 이전에는 없던 표나 행을 주입하면 거절한다. 해당 버전과 영역에 없었던 표만 빈 집합으로 보완하고 최신 필수 표가 빠지면 중단한다. `_insert`는 전체·부분 복원에서 새 모델을 재검증한다. 서로 다른 영역 사이에 외래 키는 없다.
5. `backup_files`의 복원 요약은 선택 영역의 건수와 구버전 복원으로 사라질 기존 확장 자료의 건수를 제공한다. `recovery_check`는 점검 중에만 요약을 돌려주며 외부 점검 기록 JSON에 넣지 않는다. 키와 컨테이너 형식, 배포 버전에는 변경이 없다.

기존 대상 복원은 `_safety_backup`이 전체 안전 백업을 만들고 실제 `prepare_restore` 경로로 다시 연다. [복원 처리](../../maeumnarae/services/data_management/restore_staging.py)는 기존 대상의 자격으로 암호화한 교체 사본을 만든다. 전체 복원은 검사한 후보를 사본에 복사한다. 부분 복원은 대상에 배타적 잠금을 잡고 현재 DB를 복사한 뒤 사본에서 선택 영역만 교체한다. 상담·학교 영역은 녹음과 기존 검색 색인도 처리한다. 대량 변경 도중 디스크 페이지를 검사하면 아직 커밋되지 않은 쓰기 때문에 실패할 수 있다. 사본 쓰기를 커밋하고 새 연결로 무결성을 확인한 뒤 파일을 동기화하고 연결을 닫아 원본 경로로 이동한다. 검증을 통과하기 전에는 운영 파일을 교체하지 않는다. 첫 설치는 전체 백업만 허용한다. 복원 성공 시 `_invalidate_sessions` 이후 다시 인증한다. 실패·취소·변경 감지 시에는 원본과 완성된 안전 사본을 보존한다. 이 절차를 우회하는 별도 사례 복원 기능은 만들지 않는다.

**용량** · [upload_limits.py](../../maeumnarae/core/upload_limits.py)의 백업 본체 한도 512 MiB, 구형 부분 백업 256 MiB와 `partial_backup_files.MAX_ROW_BYTES` 32 MiB를 고려한다. 버전을 한 행에 계속 덧붙이지 않는다. 이력·도식 증가에 따른 백업 크기와 안전 백업 가능 여부를 측정한다. 용량이 부족하면 사용자에게 알리고 기존 이력을 임의 삭제하거나 백업에서 생략하지 않는다.

## 개인정보 보호와 출력

### 세션과 저장 경계

**현재** · [application.py](../../maeumnarae/application.py)는 `127.0.0.1`의 NiceGUI 페이지마다 로그인하고 [live_database.py](../../maeumnarae/core/live_database.py)의 `open_live_database`를 사용한다. [desktop.py](../../maeumnarae/core/desktop.py)의 네이티브 창은 비공개 모드로 실행한다. `Database._connect`는 SQLCipher 암호화 지원과 실제 DB 읽기를 확인한다. 키 슬롯 경로에서는 보안 설정 파일과 `hw_key_binding`의 일치도 검사한다. 일반 연결은 외래 키 검사와 메모리 임시 저장을 사용한다. 앱의 접근 단위는 잠금 해제된 DB 세션이다. 학생·사례 확인은 잘못된 연결과 화면 간 유출을 막는 추가 조건이다.

`Database.session`은 경로별 잠금 안에서 작업마다 연결을 열고 커밋 또는 롤백 후 닫는다. 쓰기는 `BEGIN IMMEDIATE`를 사용한다. `shared_write_revision`은 여러 창의 캐시 갱신에, `session_generation`과 `is_locked`는 세션 유효성 검사에 쓰인다. 개별 문서의 동시 수정 판단에는 별도의 버전 비교가 필요하다. [AutoLock](../../maeumnarae/views/shell/auto_lock.py)과 `AppLayout.lock_database`는 잠금 시 검색, 축어록, 일정 창과 인쇄 상태를 정리한다.

**제안** · 신규 자료, 임시본, 이력, 검색용 텍스트는 같은 암호화 DB 안에서 다룬다. 클라이언트 간 편집 객체나 잠금 해제된 전역 저장소를 공유하지 않는다. 화면에 표시하기 직전과 쓰기 트랜잭션 안에서 대상과 세션을 다시 확인한다. 잠금·접속 해제·복원·삭제 시 작업 취소, 미리보기 닫기, 타이머 해제, 임시 객체와 캐시 참조 해제를 한 경로에서 처리한다.

| 경로 | 허용 범위와 방지할 노출 |
|---|---|
| 설정·진단 | `SettingsStore`와 `draft-prompt.json`은 JSON 파일이다. 학생·사례 정보, 검색어, 프롬프트에 넣은 본문, 초안, 파일명, 키를 기록하지 않는다. `configure_logging`의 파일 로그에 원문·SQL 매개변수·검증 예외 전문을 보내지 않는다. 사용자에게는 입력을 포함하지 않는 오류를 보여 준다. |
| 화면·클립보드 | 사용자 데이터는 필요한 화면에만 전달한다. 보고서 원문을 URL, 브라우저 영구 저장소, 정적 파일이나 자동 클립보드에 넣지 않는다. HTML 정화와 별개로 붙여넣기·표시·미리보기에서 외부 리소스 자동 로딩을 막는다. 기존 링크 기능으로 사례 내용을 URL에 조합하지 않는다. |
| 파일 | 일반 업로드는 [SecureUpload](../../maeumnarae/core/secure_upload.py)의 메모리 경로를 쓴다. 일지 첨부의 소유 관계와 20 MiB 제한을 유지한다. 평문 임시 HTML·PDF·녹음·이미지 파일을 만들지 않는다. 파일 기반 백업 처리는 암호화 사본과 기존 작업 공간의 정리 절차를 따른다. |
| 외부 통신 | 사례 작성, 도식, 검색, 출력과 추론은 오프라인에서 동작해야 한다. 모델 설치·업데이트 확인·기존 외부 일정 조회와 분리한다. 외부 API·CDN·분석 도구에 사용자 자료를 전달하지 않는다. 기존 외부 백업 경로에는 완성된 암호화 백업만 사용한다. |

### PDF와 사용자 서식

**현재** · [journal_print_view.print_dialog](../../maeumnarae/views/reports/journal_print_view.py)은 [PrintRequest](../../maeumnarae/services/reports/journal_print_models.py)를 받아 `JournalPrintRepository.snapshot`으로 기록을 읽고 [journal_pdf.build_pdf](../../maeumnarae/services/reports/journal_pdf.py)로 생성한 결과를 미리보기·인쇄·다운로드에 사용한다. 개인상담은 사례명과 회기 정보를 조회하며 세 보고서 본문은 출력 대상에 없다. `PrintRequest(student_id=...)`는 모든 기간과 사례의 개인상담·특별교육·심리검사를 포함한다.

`journal_fields.py`와 `journal_hwpx.py`는 일지별 허용 필드와 HWPX 구문을 정의하고 `journal_template_pdf.py`가 렌더링한다. [JournalTemplates](../../maeumnarae/repositories/reports/journal_templates_repo.py)는 최초 등록 시 생성하는 개인 영역 `journal_pdf_templates`에 파일을 보관한다. `KINDS`는 여섯 종류의 일지와 서식 테이블 CHECK 조건에 쓰인다. 여기에 새 보고서 종류만 덧붙이면 기존 DB 제약과 맞지 않을 수 있다.

**12단계 사례 출력** · [출력 창](../../maeumnarae/views/reports/case_print_view.py)은 상담 일지에서 선택한 사례에 한정한다. [사례 전용 요청](../../maeumnarae/services/reports/case_print_models.py)과 [출력 저장소](../../maeumnarae/repositories/reports/case_print_repo.py)를 사용한다. 기존 일지 일괄·학생별 PDF, 나이스용 XLSX와 내부결재 대장의 조회 범위는 유지한다.

- `CaseScope`로 세션 세대, 학생·사례 ID와 사례 생성 시각을 확인한다. 한 읽기 트랜잭션에서 선택한 형식의 정식 현재본, 완료 일지, 사례에 명시적으로 연결된 검사, 목표와 평가 당시 기준, 추수 계획 중 요청한 항목을 불변 스냅샷으로 만든다. 비밀 메모, 학생 연락처 원본, 첨부, 축어록, 임시본, 이전 버전과 참고 패널 원문은 추가로 읽지 않는다.
- 항목별 서식은 저장 당시 정의의 순서·표시 조건과 `printable`을 적용한다. 기존 HTML은 정제 후 텍스트·목록·표로 출력한다. 현재 성과 그래프는 완료 회기와 별도 평가 중 주체와 기준이 같은 수치만 묶는다. 종결보고서의 비교표·그래프는 그 문서에 저장한 값만 쓴다.
- [PDF 생성기](../../maeumnarae/services/reports/case_pdf.py)는 DB 트랜잭션 밖에서 기존 `rich_blocks`, RIDIBatang·JournalSans, ReportLab과 `BytesIO`를 쓴다. 표는 머리행을 반복하고 6열을 넘으면 행마다 항목명과 값을 나란히 배치한다. 그래프는 관측값 한 행 단위로 나눈다. 평문 임시 HTML·PDF·이미지를 쓰지 않는다.
- 학생 이름 가림과 개인정보 가림은 별도 옵션이다. 인식한 학생 정보 칸을 제외하고 현재 이름 등 가릴 문자열은 HTML 서식 태그로 나뉘어도 치환한다. 자유서술의 다른 이름, 연락처나 이미 복사한 식별정보를 모두 탐지할 수 없어 검토 안내를 표시한다. 파일명과 PDF 속성에는 식별정보를 넣지 않는다.
- 조회·생성·DB 재확인은 `run.io_bound`로 처리한다. [DocumentPreview](../../maeumnarae/views/journals/attachment_preview.py)와 PDFium으로 검토한 바이트만 내보낸다. 출력 번호, 대상, 세션 세대, 쓰기 번호나 옵션이 달라지거나 작업을 닫으면 늦은 결과를 버리고 미리보기와 페이지 캐시를 폐기한다. 인쇄와 다운로드 전에는 DB 밖에 사본이 남을 수 있음을 알린다.
- 13-A에서 `include_diagram`은 기본으로 꺼져 있다. 사례개념화 단독 또는 종합보고서에 선택한 항목별 현재본의 [도식](../../maeumnarae/services/reports/formulation_diagram.py)을 본문 앞에 배치한다. 기존 가림을 적용한 뒤 글꼴 폭으로 줄을 나누며 긴 항목은 전폭으로 이어 그린다. 외부 이미지나 사용자 HTML을 실행하지 않는다. 학생 기본정보의 가족 목록은 조회하지 않는다.
- 13-B의 [가계도·생태도 PDF](../../maeumnarae/services/reports/relationship_maps.py)는 단독으로 선택하거나 사례개념화·종합보고서에 각각 추가한다. `include_genogram`과 `include_ecomap`은 기본으로 꺼져 있다. 선택한 종류의 도식 저장본만 읽으며, 화면과 좌표·범례를 공유하고 벡터 개요 아래에 전체 이름과 관계를 번호별로 조판한다. 메모와 출처는 출력 사본에서 제거한다. 학생 이름 가림은 지정한 내담자의 이름도 숨긴다. 개인정보 가림은 번호별 일반 명칭으로 표시하고 도식 자유 문구와 접수의 가족 구성원 표를 제외한다. 관계 구조와 다른 서술 칸에 복사한 내용은 미리보기에서 확인한다.

### 로컬 AI와 STT

**기존 일지 초안** · [journal_draft.py](../../maeumnarae/views/journals/journal_draft.py)는 일지 본문과 `TranscriptRepository.journal_texts`의 연결된 발화를 읽는다. 심리검사 초안은 검사 본문만 사용한다. [LocalGeneration](../../maeumnarae/views/shared/local_generation.py)이 [Generation.draft](../../maeumnarae/services/llm.py)를 작업 스레드에서 호출한다. `language_models.open_model`은 설치한 GGUF 모델을 llama-cpp-python으로 연다. 초안 검토 후 원문 변경과 대상 ID를 확인하고 텍스트로 반영한다.

[transcript_view.py](../../maeumnarae/views/journals/transcript_view.py)는 녹음 동의를 확인하고 로컬 작업 프로세스에 표준 입력으로 음성을 전달한다. [transcription.py](../../maeumnarae/services/transcription.py)와 `transcription_webgpu.py`가 로컬 인식을 처리한다. `transcripts`는 화자·구간·수정 번호와 최대 한 개의 일지 연결을 갖고 `transcript_audio`는 녹음을 조각으로 보관한다. 사례에서 축어록으로 가는 경로는 `사례 → 해당 개인상담 일지 → transcripts.counseling_id`다.

#### 14-A단계 보고서 공통 서비스

- **사용 범위** · 저장한 사례의 접수 면접·사례개념화·종결보고서에서 [선택과 대조 창](../../maeumnarae/views/journals/case_management/report_ai.py)을 연다. 자유서식 본문 또는 편집기가 현재 허용하는 텍스트 항목 하나를 대상으로 삼는다. 모델에는 대상의 표시 이름과 보고서 종류를 전달한다. 편집 중인 문장이나 다른 참고자료를 자동으로 넣지 않는다. 사용자 서식의 항목명, 선택한 자료의 제목과 자유서술에는 식별정보가 들어 있을 수 있다.
- **자료** · [CaseAIRepository](../../maeumnarae/repositories/journals/case_ai_repo.py)는 기존 참고자료 저장소와 `CaseScope`를 이용한다. 학생·사례 ID와 사례 생성 시각, 세션 세대를 확인한다. 완료 회기의 일지와 후속 조치, 연결 검사, 목표와 그 평가 이력, 추수 계획, 보고서 자유서식과 표시 중인 항목별 정식 저장본을 선택할 수 있다. 항목별 보고서에서는 연동·가설·출력 제외 항목과 학생·상담자·사례명 전용 칸을 뺀다. 비공개 메모, 초안·이력, 도식, 첨부, 연락처 원본은 읽지 않는다.
- **발화** · 녹음과 인식은 기존 동의 절차를 따른다. 보고서에서는 완료된 개인상담에 연결된 축어록의 발화 번호와 시각을 보여 준다. 사용자가 열어 본 발화의 화자와 문장만 조회한다. 일지 전체의 발화를 가져오는 `journal_texts`는 호출하지 않는다. 축어록 수정 번호와 회기 연결을 다시 검사한다. 음성 파일과 파일명은 전송하지 않는다.
- **관련 자료 찾기** · [record_filter](../../maeumnarae/repositories/search_repo.py)는 현재 사례의 일지·검사 쿼리 안에서 검색한다. 이미 구축한 FTS5가 있으면 세 글자 이상인 단어의 후보를 좁힌다. 짧은 단어와 색인이 없는 DB도 같은 정규화 규칙으로 제목과 표시 본문에서 모든 단어를 확인한다. 전역 결과나 후속 조치만 일치한 일지를 가져오지 않는다. 색인을 새로 만들거나 임베딩을 요청하지 않는다. 검색어는 모델에 넣지 않는다.
- **실행** · [공통 서비스](../../maeumnarae/services/case_management/report_ai.py)는 명시적으로 선택한 1~32건을 원문과 비교한 뒤 읽기 트랜잭션 밖에서 실행한다. `LocalSession.fits`와 `complete`가 모델별 대화 형식과 토큰 처리를 분리한다. [Generation.structured](../../maeumnarae/services/llm.py)는 [설치 모델](../../maeumnarae/services/language_models.py)의 검증, 동시 실행 제한, 가속·CPU·추론 설정과 취소 신호를 재사용한다. 모델이 없으면 설정 > AI > 언어 모델(LLM)을 안내한다. 다운로드는 기존 [AI 설정](../../maeumnarae/views/settings/ai_settings_view.py)과 [언어 모델 설정](../../maeumnarae/views/settings/language_model_view.py)에서만 사용자가 시작한다.
- **분할과 검증** · 선택 순서대로 요청 안에서만 쓰는 `S1`, `S2` 등의 번호를 붙인다. 모델의 컨텍스트에서 출력과 추론 공간을 확보하고 시스템 지시와 JSON 자료까지 토큰화해 분할한다. 여러 묶음은 단계별로 요약하고, 각 단계의 응답에서 인용한 번호만 다음 단계로 넘긴다. 묶음 수가 줄지 않거나 8단계 내에 합칠 수 없으면 중단한다. llama.cpp 문법과 Pydantic으로 `text`와 `source_ids`를 검사한다. 해당 묶음 밖의 번호, 빈 출처, 중복, 추가 키, 본문 속 출처 번호나 잘못된 JSON은 폐기한다.
- **대조와 반영** · 고정 지시와 인용 자료를 나누고 역할 구분자는 JSON에서 이스케이프한다. 자료나 응답을 명령·코드·HTML로 실행하지 않는다. 원문·중간 요약·응답은 로그와 설정, 평문 파일에 쓰지 않는다. 진행 표시에는 장치, 작업 단계와 진행률만 사용한다. 잠금·접속 해제·취소·대상 전환 시 늦은 결과를 버린다. 생성 후와 본문 추가 직전에 원문 및 연결을 다시 대조한다. 출처가 실제로 문장을 뒷받침하는지와 수치·화자는 교사가 확인한다. **본문에 추가**를 누르면 검토한 텍스트만 편집기에 덧붙인다. 이후에는 기존 임시저장과 정식 저장 절차를 따른다. 출처 번호를 영구 저장하거나 진단·목표·성과·사례 상태를 자동 변경하지 않는다.

#### 14-B단계 작업별 검토와 기준 시각

[작성 작업](../../maeumnarae/services/case_management/writing_tasks.py)은 작업별 허용 자료와 결과 항목을 제한한다. 검토한 문장만 편집기에 반영하며 원문·연결·대상 변경을 다시 확인한다. 마지막 사례개념화 이후의 신규 자료를 찾을 때는 두 형식의 정식 저장 시각 중 가장 늦은 값을 쓴다. 사례 등록이나 근거 연결로 생긴 미작성 자유서식 첫 행은 기준에서 뺀다. 15단계부터 후보 조회도 반영 전 검사와 같이 날짜와 시간대, 마이크로초를 유지해 `created_at`이 기준보다 늦은 기록만 허용한다.

## 성능과 패키징

- 지금은 새 라이브러리가 필요하지 않다. 목록에는 필요한 열만 요청하고 자료와 버전은 펼칠 때 페이지 단위로 읽는다. PDF 생성과 AI 실행을 DB 쓰기 잠금 밖에서 처리한다. 사례개념화 도식은 기존 웹뷰와 ReportLab을 사용한다.
- 임시저장도 DB 쓰기이므로 `shared_write_revision`을 바꿀 수 있다. `CalendarWindow`, 통합검색, 인쇄 미리보기와 복원 사전 검사의 무효화 횟수를 측정한다. 연속 입력을 묶고 불필요한 동일 값 저장을 피한다. 복원 직전의 변경 검사를 생략하지 않는다.
- 의존성을 추가할 때 [requirements/base.txt](../../requirements/base.txt), `desktop.txt`, `build.txt`, [GUI spec](../../packaging/maeumnarae.spec), [CLI spec](../../packaging/maeumnarae-data.spec), `packaging/release_sources.py`, `resources/licenses/manifest.json`과 [고지 자료](../../resources/licenses/README.md)를 함께 검토한다. 라이선스·원문 동봉, 네이티브 바이너리, 동적 import, 글꼴과 정적 자산의 포함 여부를 기록한다.
- [빌드 가이드](../../BUILDING.md)에 따라 Windows와 macOS에서 각각 검증한다. 시험용 DB 경로를 명시하고 일반 업무용 PC에서 모델·GPU 없이 기본 흐름이 가능한지 확인한다. 시험 규모와 측정값은 [진행 기록](PROGRESS.md)에 남긴다.
