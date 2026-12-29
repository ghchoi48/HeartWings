# 마음나래 데스크톱 디자인 · Quiet Green

[Penpot에서 HeartWings 열기](https://design.penpot.app/?screen=workspace&team-id=e7772416-37f3-8062-8009-2aed4778bf4c&file-id=f58314f6-2d68-802a-8009-2b0390f4d271&page-id=f58314f6-2d68-802a-8009-2b0390f4d272) · [프로그램 사용 흐름](../README.md)

상담교사가 예약에서 일지로 이동하고 학생의 이전 회기와 다음 계획을 함께 살펴볼 수 있게 구성했다. 화면 번호는 Penpot 보드 이름과 같다. 이름, 날짜, 대화, 통계는 모두 예시다. 각 보드는 한 작업의 대표 상태다. 실제 앱의 대화상자는 검토하기 쉽도록 별도 화면으로 확대한 경우가 있다. L01–L04는 신규 기능 제안이다.

## Penpot에서 살펴보기

보기 모드에서 해상도에 따라 **마음나래 · 전체 화면**(1440 × 900) 또는 **마음나래 · FHD 1920 × 1080** 흐름을 연다. 목차 상단의 네 탭으로 이동하고 화면 이름을 누른다. 각 화면 왼쪽 위의 금색 로고를 누르면 같은 해상도의 목차로 돌아간다. 이 로고 동작은 디자인 검토용이다.

| 목차 | 화면 범위 |
| --- | --- |
| 001 시작과 개인상담 | A01–D05 |
| 002 사례관리와 집단 상담 | D06–F05 |
| 003 업무와 보고 | F06–J02 |
| 004 설정과 제안 | J03–M03 |

각 해상도마다 업무 화면 120개와 목차 4개가 있다. 별도로 공통 탐색·디자인 기준 보드 1개와 FHD 작업표시줄 숨김 비교 화면 3개를 두었다. 처음 시작, 학생 추가, 일지와 메모 전환, 예약, 축어록, 복원 미리보기 등 주요 경로에 클릭 이동을 연결했다. 아래 표는 업무 순서를 설명한다. 입력과 저장, 파일 처리, OS 창 제어 등 실제 기능은 앱에서 동작한다.

### 1920 × 1080과 Windows 작업표시줄

보기 모드에서 **마음나래 · FHD 1920 × 1080**을 선택한다. 캔버스에서는 기존 디자인 오른쪽의 `FHD 001`부터 시작한다. 기존 판과 같은 화면 번호를 사용한다. 예를 들어 `D03`은 1440 × 900, `FHD D03`은 1920 × 1080의 상담 일지다.

| 비교 조건 | 화면에서 앱이 차지하는 영역 | 고정하는 항목 |
| --- | --- | --- |
| Windows 11, 100% 배율, 하단 작업표시줄 표시 | 1920 × 1032, 아래 48px은 Windows 영역 | 헤더와 창 제어, 목록 시작점, 본문, 저장 버튼 |
| 작업표시줄 자동 숨김 | 1920 × 1080, 마지막 48px은 배경이 이어짐 | 표시 상태와 같은 위치와 크기 |
| 자동 숨김 중 마우스로 작업표시줄 호출 | 하단 48px이 일시적으로 가려짐 | 저장과 페이지 이동을 계속 사용할 수 있음 |

**비교 방법**  FHD 홈(B01), 상담 일지(D03), 월간 캘린더(G01)에서 작업표시줄을 누르면 숨김 예시로 이동한다. 같은 위치를 다시 누르면 표시 상태로 돌아간다. 다른 FHD 보드는 레이어 목록에서 `Windows 11 · 작업표시줄 48px` 그룹의 눈 아이콘으로 두 상태를 비교한다. 작업표시줄과 전환 동작은 검토용이며 앱에서 그리는 요소가 아니다.

- [Windows 11 Full HD 기본 높이 측정 예시](https://www.tomshardware.com/how-to/change-taskbar-icon-size-windows-11)를 따라 48px을 비교 기준으로 사용했다. Windows 버전, 디스플레이 배율, 작업표시줄 설정에 따라 실제 크기는 달라진다.
- 앱은 [desktop.py](../maeumnarae/core/desktop.py)의 `_maximized_work_area`에서 모니터별 [Screen.WorkingArea](https://learn.microsoft.com/en-us/dotnet/api/system.windows.forms.screen.workingarea)로 최대화 영역을 구한다. 자동 숨김에서는 전체 모니터 영역이 반환될 수 있다. 창 이동 시에는 [windows_snap.py](../maeumnarae/core/windows_snap.py)에서 최대화 영역을 갱신한다.
- 구현할 때 작업표시줄이 이미 제외된 창에서 48px을 또 빼지 않는다. 모니터와 작업 영역, 웹뷰 크기를 같은 배율 단위로 환산한 뒤, 하단에 **추가로** 남길 여백은 `max(0, 기준 높이 − OS가 이미 확보한 하단 높이)`로 계산한다. 예시에서 표시 시 0px, 자동 숨김 시 48px이다. 위·옆에 도킹된 경우 해당 방향의 실제 작업 영역을 따른다.
- 화면 배율이 높아 가용 폭이 줄면 보조 패널부터 접는다. 세로 공간이 부족하면 목록과 본문을 독립적으로 스크롤하고 저장 영역은 화면 안에 유지한다. 배율별 실기 동작은 별도 검증 대상이다.
- FHD에서도 사이드바 216px, 일지 목록 290px, 비밀 메모 316px, 헤더 72px을 유지한다. D03 본문 패널은 838px에서 1206px로 넓어지고 D04의 분할 본문은 506px에서 874px로 넓어진다. 저장 버튼은 두 상태 모두 세로 좌표 919–963px에 둔다.

## 업무별로 따라가기

| 하려는 일 | 화면 순서 | 확인할 점 |
| --- | --- | --- |
| 처음 시작 | A01 → A02 → A03 → A04 → A05 → B01 | 복구 키는 DB 생성 전까지 등록되지 않는다. A04에서 엑셀 명부(C05)나 울산형 기록(K08)을 선택할 수 있다. |
| 첫 상담 기록 | C01 → C02 → C03 → D01 → D02 → D10 → D03 | 새 사례는 처음 한 번만 만든다. 같은 사례의 다음 회기는 기존 사례에서 추가한다. |
| 예약에서 기록 | G01 → G02 → D03 ↔ D04 | 예약한 일지를 열고 일시와 상태를 확인한다. 편집 중인 완료 상태는 저장 후 목록과 통계에 반영한다. |
| 사례관리 | E01 → E02 → E03 → E04 → E08 → E09 → E10 → E11 → E12 | 가설에 원본을 연결하고 회기별 변화를 평가한다. 종결보고서, 사례 상태 변경(D05), 추수 계획 등록은 별도 작업이다. |
| 집단과 교직원 업무 | F01 → F02 → F03 → F04, F05 → F06, F07 → F08 → F09, F10 → F11 → F12 | 집단 출석은 학생별로, 교육과 행사는 참여 인원으로 기록한다. 특별교육은 사례와 일지를 구분한다. |
| 축어록 활용 | J04 → H02 → H03 → H04 → H05 → H06 → H07 → D03 | 동의 확인 후 변환한다. 화자 역할 변경은 해당 화자의 모든 발화에 적용된다. 언어 모델은 J05에서 준비하고 초안을 검토한 뒤 본문에 반영해 저장한다. |
| 실적 보고 | I01 → I02 → I03 또는 I05 → I06 | 통계는 한국 시간 기준으로 종료일을 포함한다. 기간·일지 상태·이름 가리기와 제출 형식을 확인한다. |
| 기기 변경 | K02 → K01 → K05 → K06 → K07 | 백업을 내보내고 복구 가능 여부와 교체 범위를 확인한다. 새 DB로 시작할 때는 A09를 쓴다. |
| 상담 중 집중하기 | L01 → L02 → L03, L04 → D03 | 제안 흐름이다. 화면을 떠나기 전 대상과 저장 여부를 확인한다. |

## 공통 동작

### 창 헤더

[네이티브 창 처리](../maeumnarae/application.py)에 맞춰 오른쪽 끝에 최소화, 최대화 또는 이전 크기로 복원, 닫기 순으로 배치한다. 세 버튼의 클릭 영역은 각각 46 × 44 px이다. 가운데 버튼은 기본 크기에서 사각형 하나, 최대화 상태에서 겹친 사각형 둘을 표시한다. B01과 D03에서 두 상태를 비교할 수 있다.

- 제목 빈 공간은 창 이동 영역이다. 두 번 누르면 최대화와 복원이 전환된다. 검색, 잠금, 창 제어 버튼은 이동 영역에서 제외한다.
- 닫기는 M01에서 종료 여부를 묻는다. 기본 포커스는 취소에 둔다. 다른 화면으로 이동하는 중의 변경사항 확인은 M02로 구분한다.
- 좁은 창은 보조 패널과 사이드바를 먼저 접고 검색 폭을 줄인다. 창 제어 버튼의 크기와 순서는 유지한다. 브라우저에서 실행할 때는 OS 창 제어를 중복 표시하지 않는다.

### 상담 기록과 개인정보

- 조회 중에는 날짜와 회기를 먼저 표시한다. 선택한 회기만 민트색으로 강조한다. 본문과 비밀 메모 중 포커스가 있는 편집기에 도구 모음을 제공한다.
- 비밀 메모는 기본적으로 접어 두고 사례 참고자료에서 제외한다. AI 초안은 원문과 함께 보여 주고 본문 교체와 추가를 구분한다.
- 빠른 검색은 Ctrl+F로 열고 Enter로 상세 검색에 진입한다. 결과가 없으면 검색 조건 초기화를, 원본이 사라졌으면 다시 검색을 안내한다.
- 자동 백업은 백업 당시의 복구 키가 필요하다. 수동 백업에는 해당 파일의 비밀번호나 전용 복구 키를 쓴다. DB 전체 초기화는 백업 생성 또는 복구 점검에 실패하면 중단한다.

## 디자인 기준

| 항목 | 기준 |
| --- | --- |
| 화면 | 1440 × 900 px 및 1920 × 1080 px, 기본 헤더 72 px, 사이드바 216 px, 일지 목록 290 px, 보조 패널 316 px |
| 글꼴 | Penpot은 Noto Sans KR, 제목 26/700, 구역 18–20/600–700, 본문 16/400, 보조 문구 13–15 px. 앱에 포함된 글꼴 설정은 유지한다. |
| 색 | 바탕 `#F7F8F7`, 표면 `#FFFFFF`, 본문 `#203B33`, 강조 `#287A59`, 선택 `#E1F2E9`, 위험 `#AC4040` |
| 상태 | 예약·완료·확인 필요를 글자로 병기한다. 저장 중에는 중복 실행을 막고, 실패 시 입력을 보존하며 재시도를 제공한다. |
| 동작 제안 | 버튼 호버 120 ms, 탭 180 ms, 사이드바 200 ms, 메모 패널 220 ms. 동작 줄이기에서는 즉시 전환한다. |

## 화면별 사용 흐름과 구현 위치

### A · 시작과 잠금

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| A01 DB 비밀번호 설정 | 다음 | [onboarding_view.py](../maeumnarae/views/shell/onboarding_view.py) |
| A02 복구 키 보관 | 보관했습니다 | [onboarding_view.py](../maeumnarae/views/shell/onboarding_view.py) |
| A03 학교 정보 | 다음 | [onboarding_view.py](../maeumnarae/views/shell/onboarding_view.py) |
| A04 자료 준비 | 선택한 방법으로 시작 | [onboarding_view.py](../maeumnarae/views/shell/onboarding_view.py) |
| A05 마음나래에 오신 것을 환영합니다 | 홈으로 이동 | [onboarding_view.py](../maeumnarae/views/shell/onboarding_view.py) |
| A06 잠금 해제 | DB 열기 | [application.py](../maeumnarae/application.py) |
| A07 비밀번호 재설정 | 새 비밀번호 설정 | [recovery_settings_view.py](../maeumnarae/views/settings/recovery_settings_view.py) |
| A08 보안 시스템 업데이트 | 보안 시스템 업데이트 | [security_update_view.py](../maeumnarae/views/shell/security_update_view.py) |
| A09 백업에서 시작 | 새 DB 만들기 | [backup_restore_view.py](../maeumnarae/views/data_management/backup_restore_view.py) |
| A10 업데이트 이어서 진행 | DB 열기 | [application.py](../maeumnarae/application.py) |

### B · 홈과 검색

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| B01 오늘의 상담실 | 위젯 편집 | [home_view.py](../maeumnarae/views/home/home_view.py) |
| B02 위젯 편집 | 위젯 추가 | [home_view.py](../maeumnarae/views/home/home_view.py) |
| B03 빠른 검색 | 전체 결과 보기 | [global_search.py](../maeumnarae/views/shell/global_search.py) |
| B04 통합 검색 | 상세 조건 | [global_search.py](../maeumnarae/views/shell/global_search.py) |
| B05 검색 조건 | 검색 | [global_search.py](../maeumnarae/views/shell/global_search.py) |

### C · 학생과 명부

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| C01 학생 관리 | ＋ 학생 추가 | [student_list.py](../maeumnarae/views/students/student_list.py) |
| C02 학생 추가 | 학생 저장 | [student_view.py](../maeumnarae/views/students/student_view.py) |
| C03 학생 상세 · 상담 타임라인 | 상담 일지 열기 | [student_view.py](../maeumnarae/views/students/student_view.py) |
| C04 가족 정보 수정 | 가족 정보 저장 | [student_view.py](../maeumnarae/views/students/student_view.py) |
| C05 명부 가져오기 | 파일 검사 | [roster_import_view.py](../maeumnarae/views/students/roster_import_view.py) |
| C06 명부 검사 결과 | 가져오기 | [roster_workspace.py](../maeumnarae/views/students/roster_workspace.py) |
| C07 신학년 준비 | 명부 확인 | [year_preparation_view.py](../maeumnarae/views/students/year_preparation_view.py) |
| C08 진급 대상 확인 | 최종 확정 | [year_preparation_view.py](../maeumnarae/views/students/year_preparation_view.py) |
| C09 동일인 확인 및 정보 수정 | 수정 적용 | [year_preparation_view.py](../maeumnarae/views/students/year_preparation_view.py) |
| C10 학교 찾기 | 선택한 학교 적용 | [school_picker.py](../maeumnarae/views/shared/school_picker.py) |

### D · 개인상담과 검사

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| D01 김○○ · 상담 사례 | 새 상담 사례 | [counseling_view.py](../maeumnarae/views/journals/counseling_view.py) |
| D02 상담 사례 관리 | 새 상담 일지 | [counseling_view.py](../maeumnarae/views/journals/counseling_view.py) |
| D03 상담 일지 · 본문 | 비밀 메모 열기 | [counseling_content.py](../maeumnarae/views/journals/counseling_content.py) |
| D04 상담 일지 · 비밀 메모 | 메모 접기 | [counseling_content.py](../maeumnarae/views/journals/counseling_content.py) |
| D05 사례 상태 변경 | 상태 변경 | [case_progress.py](../maeumnarae/views/journals/case_progress.py) |
| D06 심리 검사 | 일지 저장 | [psychological_test_view.py](../maeumnarae/views/journals/psychological_test_view.py) |
| D07 일지 첨부파일 | 파일 선택 | [attachment_view.py](../maeumnarae/views/journals/attachment_view.py) |
| D08 첨부파일 미리보기 | 다운로드 | [attachment_preview.py](../maeumnarae/views/journals/attachment_preview.py) |
| D09 일지 삭제 확인 | 삭제 확인 | [delete_action.py](../maeumnarae/views/shared/delete_action.py) |
| D10 상담 일지 상세 설정 | 일지 저장 | [counseling_view.py](../maeumnarae/views/journals/counseling_view.py) |

### E · 사례관리

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| E01 접수 면접 | 보고서 저장 | [report_dialog.py](../maeumnarae/views/journals/case_management/report_dialog.py) |
| E02 사례개념화 | 보고서 저장 | [report_dialog.py](../maeumnarae/views/journals/case_management/report_dialog.py) |
| E03 가설과 근거 | 가설 추가 | [hypotheses.py](../maeumnarae/views/journals/case_management/hypotheses.py) |
| E04 참고자료 | 검사 연결하기 | [references.py](../maeumnarae/views/journals/case_management/references.py) |
| E05 사례개념화 도식 | 도식 닫기 | [formulation_diagram.py](../maeumnarae/views/journals/case_management/formulation_diagram.py) |
| E06 가계도 | 도식 저장 | [relationship_dialog.py](../maeumnarae/views/journals/case_management/relationship_dialog.py) |
| E07 생태도 | 도식 저장 | [relationship_dialog.py](../maeumnarae/views/journals/case_management/relationship_dialog.py) |
| E08 상담 목표 | 목표 저장 | [goal_dialog.py](../maeumnarae/views/journals/case_management/goal_dialog.py) |
| E09 회기별 변화 | 평가 추가 | [journal_goals.py](../maeumnarae/views/journals/case_management/journal_goals.py) |
| E10 종결보고서 | 보고서 저장 | [closing_tools.py](../maeumnarae/views/journals/case_management/closing_tools.py) |
| E11 추수 상담 | 추수 계획 추가 | [followup_dialog.py](../maeumnarae/views/journals/case_management/followup_dialog.py) |
| E12 추수 상담 결과 | 일정 저장 | [followup_dialog.py](../maeumnarae/views/journals/case_management/followup_dialog.py) |
| E13 서식 관리 | 새 서식 만들기 | [template_dialog.py](../maeumnarae/views/journals/case_management/template_dialog.py) |
| E14 서식 편집 | 적용 | [template_editor.py](../maeumnarae/views/journals/case_management/template_editor.py) |
| E15 버전 기록 | 복원 검토 | [report_history.py](../maeumnarae/views/journals/case_management/report_history.py) |
| E16 보고서 AI 초안 | 초안 만들기 | [report_ai.py](../maeumnarae/views/journals/case_management/report_ai.py) |
| E17 교사 자문 연결 관리 | 선택 항목 반영 | [closing_tools.py](../maeumnarae/views/journals/case_management/closing_tools.py) |
| E18 사례 PDF 출력 | 미리보기 | [case_print_view.py](../maeumnarae/views/reports/case_print_view.py) |
| E19 보고서 초안 검토 | 선택 항목 반영 | [report_ai.py](../maeumnarae/views/journals/case_management/report_ai.py) |
| E20 보고서 저장 정보 | 저장 | [report_history.py](../maeumnarae/views/journals/case_management/report_history.py) |

### F · 집단 상담·교육·자문

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| F01 집단 상담 | 집단 추가 | [group_counseling_view.py](../maeumnarae/views/journals/group_counseling_view.py) |
| F02 집단 상담 상세 정보 | 집단 저장 | [group_counseling_view.py](../maeumnarae/views/journals/group_counseling_view.py) |
| F03 마음 모임 · 집단 상담 일지 | 일지 저장 | [group_counseling_view.py](../maeumnarae/views/journals/group_counseling_view.py) |
| F04 출석과 참여 태도 | 기록 적용 | [group_counseling_view.py](../maeumnarae/views/journals/group_counseling_view.py) |
| F05 교육/행사 | 새 교육/행사 | [education_event_view.py](../maeumnarae/views/journals/education_event_view.py) |
| F06 교육/행사 일지 | 일지 저장 | [education_event_view.py](../maeumnarae/views/journals/education_event_view.py) |
| F07 특별교육 | 새 특별 교육 | [special_education_view.py](../maeumnarae/views/journals/special_education_view.py) |
| F08 특별 교육 정보 | 정보 저장 | [special_education_view.py](../maeumnarae/views/journals/special_education_view.py) |
| F09 특별 교육 일지 | 일지 저장 | [special_education_view.py](../maeumnarae/views/journals/special_education_view.py) |
| F10 자문 | 교사 추가 | [consultation_view.py](../maeumnarae/views/journals/consultation_view.py) |
| F11 교사 정보 수정 | 저장 | [consultation_view.py](../maeumnarae/views/journals/consultation_view.py) |
| F12 자문 일지 | 일지 저장 | [consultation_view.py](../maeumnarae/views/journals/consultation_view.py) |

### G · 캘린더

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| G01 월간 캘린더 | ＋ 일정 추가 | [calendar_view.py](../maeumnarae/views/calendar/calendar_view.py) |
| G02 캘린더 일정 | 일정 저장 | [calendar_reservation_fields.py](../maeumnarae/views/calendar/calendar_reservation_fields.py) |
| G03 캘린더 목록 | 구글 계정 연결 | [calendar_view.py](../maeumnarae/views/calendar/calendar_view.py) |
| G04 구독 캘린더 수정 | 연결 확인 후 저장 | [google_calendar_editor.py](../maeumnarae/views/calendar/google_calendar_editor.py) |
| G05 구글 계정 연결 | 브라우저에서 연결 | [google_accounts.py](../maeumnarae/views/calendar/google_accounts.py) |
| G06 구글 캘린더 선택 | 선택한 캘린더 추가 | [google_accounts.py](../maeumnarae/views/calendar/google_accounts.py) |
| G07 구글 일정 확인 | 구글에 저장 | [google_api_editor.py](../maeumnarae/views/calendar/google_api_editor.py) |
| G08 동기화 검토 | 다시 검토 | [google_api_editor.py](../maeumnarae/views/calendar/google_api_editor.py) |

### H · 축어록과 초안

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| H01 녹음 축어록 | 새 축어록 | [transcript_view.py](../maeumnarae/views/journals/transcript_view.py) |
| H02 새 축어록 | 축어록 생성 | [transcript_view.py](../maeumnarae/views/journals/transcript_view.py) |
| H03 축어록 생성 중 | 숨기기 | [transcript_view.py](../maeumnarae/views/journals/transcript_view.py) |
| H04 축어록 검토 | 일지 연결 | [transcript_view.py](../maeumnarae/views/journals/transcript_view.py) |
| H05 화자 역할 편집 | 닫기 | [transcript_view.py](../maeumnarae/views/journals/transcript_view.py) |
| H06 상담 일지 연결 | 저장 | [transcript_link_dialog.py](../maeumnarae/views/journals/transcript_link_dialog.py) |
| H07 상담일지 초안 작성 | 본문에 추가 | [journal_draft.py](../maeumnarae/views/journals/journal_draft.py) |

### I · 통계와 출력

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| I01 상담 통계 | 기간 조회 | [statistics_view.py](../maeumnarae/views/reports/statistics_view.py) |
| I02 일지 PDF 출력 | 미리보기 | [journal_print_view.py](../maeumnarae/views/reports/journal_print_view.py) |
| I03 PDF 미리보기 | PDF 내보내기 | [journal_print_view.py](../maeumnarae/views/reports/journal_print_view.py) |
| I04 일지 PDF 서식 관리 | 서식 등록 | [journal_template_view.py](../maeumnarae/views/reports/journal_template_view.py) |
| I05 상담 대장·학생 정보 만들기 | 내보내기 | [journal_export_view.py](../maeumnarae/views/reports/journal_export_view.py) |
| I06 나이스 업로드 자료 검토 | XLSX 내보내기 | [journal_export_view.py](../maeumnarae/views/reports/journal_export_view.py) |

### J · 설정

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| J01 설정 / 일반 | 학교 정보 저장 | [school_settings_view.py](../maeumnarae/views/settings/school_settings_view.py) |
| J02 설정 / 통합 검색 | 인덱스 재구축 | [settings_view.py](../maeumnarae/views/settings/settings_view.py) |
| J03 설정 / 화면 | 적용 | [display_settings.py](../maeumnarae/views/settings/display_settings.py) |
| J04 설정 / AI | 모델 설치 | [ai_settings_view.py](../maeumnarae/views/settings/ai_settings_view.py) |
| J05 언어 모델 (LLM) | 모델 설치 | [language_model_view.py](../maeumnarae/views/settings/language_model_view.py) |
| J06 일지별 초안 프롬프트 | 프롬프트 저장 | [language_model_view.py](../maeumnarae/views/settings/language_model_view.py) |
| J07 LLM 채팅 | 보내기 | [language_model_view.py](../maeumnarae/views/settings/language_model_view.py) |
| J08 설정 / 시스템 | 설정 저장 | [settings_view.py](../maeumnarae/views/settings/settings_view.py) |
| J09 비밀번호 변경 | 변경 | [password_settings_view.py](../maeumnarae/views/settings/password_settings_view.py) |
| J10 복구 키 설정 | 복구 키 만들기 | [recovery_settings_view.py](../maeumnarae/views/settings/recovery_settings_view.py) |
| J11 암호화 키 교체 | 교체 확인 | [recovery_settings_view.py](../maeumnarae/views/settings/recovery_settings_view.py) |
| J12 프로그램 정보 | 업데이트 내역 | [about_view.py](../maeumnarae/views/settings/about_view.py) |
| J13 업데이트 내역 | 다운로드 실행 | [update_notification.py](../maeumnarae/views/shell/update_notification.py) |

### K · 백업과 자료 이관

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| K01 데이터·백업 | 전체 백업 생성 | [backup_history_view.py](../maeumnarae/views/data_management/backup_history_view.py) |
| K02 전체 백업 생성 | 백업 만들기 | [independent_backup_view.py](../maeumnarae/views/data_management/independent_backup_view.py) |
| K03 부분 백업 | 백업 만들기 | [partial_backup_view.py](../maeumnarae/views/data_management/partial_backup_view.py) |
| K04 자동 백업 설정 | 설정 저장 | [backup_history_view.py](../maeumnarae/views/data_management/backup_history_view.py) |
| K05 백업 복구 점검 | 복구 가능 여부 점검 | [backup_restore_view.py](../maeumnarae/views/data_management/backup_restore_view.py) |
| K06 백업 복원 | 미리보기 | [backup_restore_view.py](../maeumnarae/views/data_management/backup_restore_view.py) |
| K07 복원 미리보기 | 복원 확정 | [backup_restore_view.py](../maeumnarae/views/data_management/backup_restore_view.py) |
| K08 울산형 상담 기록 가져오기 | 파일 검사 | [legacy_import_view.py](../maeumnarae/views/data_management/legacy_import_view.py) |
| K09 가져올 기록 검토 | 기록 가져오기 | [legacy_import_view.py](../maeumnarae/views/data_management/legacy_import_view.py) |
| K10 인수인계 초기화 | 인수인계 초기화 | [database_settings_view.py](../maeumnarae/views/settings/database_settings_view.py) |
| K11 상담데이터 초기화 | 상담데이터 초기화 | [database_settings_view.py](../maeumnarae/views/settings/database_settings_view.py) |
| K12 DB 전체 초기화 | 백업 후 전체 초기화 | [database_settings_view.py](../maeumnarae/views/settings/database_settings_view.py) |

### L · 신규 제안

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| L01 상담 준비 · 제안 | 집중 모드 시작 | 신규 제안 |
| L02 상담 집중 모드 | 상담 마무리 | 신규 제안 |
| L03 상담 마무리 · 제안 | 일지 저장 | 신규 제안 |
| L04 빠른 기록 · 제안 | 일지로 이어 쓰기 | 신규 제안 |

### M · 공통 상태와 위젯

| 화면 | 주요 동작 | 관련 코드 |
| --- | --- | --- |
| M01 종료 확인 | 종료 | [application.py](../maeumnarae/application.py) |
| M02 저장하지 않은 변경 사항 | 변경 사항 버리기 | [app_layout.py](../maeumnarae/views/shell/app_layout.py) |
| M03 위젯 추가 | 선택 위젯 추가 | [home_view.py](../maeumnarae/views/home/home_view.py) |
