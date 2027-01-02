# 가계도·생태도 편집기 X6 전환 설계

1단계 · 기준 커밋 `0d89bde` · 아래 앱 경로는 `maeumnarae/` 기준이다. 아래 분석은 교체 전 기준이며, 실제 적용 결과는 마지막 절에 기록한다.

**결정** — 두 도식은 NiceGUI 컴포넌트 하나를 공유한다. X6는 화면과 입력을, Python `MapEditor`는 편집 상태와 이력을 맡는다. 기존 Pydantic 모델의 도식 형식(`version=1`), SQLite 스키마, 백업, ReportLab 출력은 유지한다. 열기·화면 전환·렌더링은 저장을 일으키지 않는다.

## 현재 동작과 유지할 경계

| 구분 | 진입점과 저장 단위 | 모델과 표시 |
|---|---|---|
| 가계도 | `views/students/student_view.py` → `StudentGenogramRepository` → `student_genograms(student_id)`. 사례 없이 작성하며 같은 학생의 사례들이 공유한다. | `Genogram`의 `Member`와 `FamilyLink`. `client`는 선택한 한 명의 ID 또는 없음. 기호·생존·관계·동거·특성, 친족 관계와 관계의 질을 구별한다. |
| 생태도 | `views/journals/counseling_view.py`와 `views/journals/case_management/report_dialog.py` → `DiagramRepository` → `case_diagrams(case_id, kind='ecomap')`. | `Ecomap`의 `Resource`와 `ResourceLink`. 자원 분류, 관계·강도·방향을 표시한다. `center`는 내담자/가족 선택값이다. 가상 노드 ID `center`는 (0, 0)에 고정하며 자원끼리도 연결할 수 있다. |

- **원본** — `core/relationship_maps.py`, `core/case_models.py`의 `DiagramRecord`가 `data_json`을 검증한다. `version=1`, `kind`, 순서 있는 `nodes/links`, ID, 이름·메모·선택 좌표·출처, 양 끝 ID와 선택 변을 보존한다. 노드 100개, 선 400개, UTF-8 1 MiB, 좌표는 ±30000 정수다. ID 중복·예약어, 동일 출처, 잘못된 내담자, 자기 연결·없는 끝점·역순 포함 중복 쌍·부모 순환을 거부한다. 지지 순환은 허용한다.
- **저장** — `repositories/journals/diagram_repo.py`, `case_data_repo.py`에서 소유자·생성 시각·세션을 확인한다. 명시적 ‘도식 저장’만 재검증 후 신규 0→1, 이후 일치하는 `revision`만 +1 한다. 충돌·실패 시 편집본을 유지한다. 손상·미지원 버전·저장 ID 누락은 덮어쓰기를 막는다. 구형 `generation`은 읽을 때만 무시하며 자동 재저장하지 않는다.
- **가족 정보** — `RelationshipDialog.import_family` → `family_members()`는 `students.family_members`에서 이름·관계·동거만 읽는다. 선택한 행을 새 구성원으로 복사하거나 가족 자원으로 변환한다(이름이 없으면 관계, 관계·동거는 메모). 연락처·연결은 복사하지 않는다. 접수면접도 `services/case_management/intake.py`와 `report_dialog.py`에서 학생 정보를 별도로 복사한다. 현재 도식은 접수표를 직접 읽지 않는다. 과거 `source=(접수판, 1부터 센 행)`은 출처 표시와 중복 검사에만 쓰며 원본 간 자동 동기화는 없다.
- **복원** — `core/case_schema.py:migrate_genograms`가 v14 사례 가계도를 v15 학생 단위로 옮긴다. 소유자 삭제 시 해당 자료만 연쇄 삭제한다. `services/data_management/`의 `independent_backup.py`, `backup_files.py`, `partial_backup.py`에서 전체·상담/학교 복원은 두 표를 복원하고 개인 설정 복원은 대상 도식을 유지한다. 기존 이전·검증 절차를 재사용한다.

## 편집 흐름과 기하 규칙

이 절의 뷰는 `views/journals/case_management/`, 편집·배치 함수는 `services/case_management/relationship_maps.py`에 있다.

1. `relationship_dialog.py`가 `run.io_bound`로 읽고 폼·목록·저장·닫기를 관리한다. 추가 버튼 또는 빈 곳 더블클릭 → 새 이름/별칭 필수 → 적용 `put`. 그림·글 목록에서 편집하며 취소하면 그대로 둔다. 삭제 시 연결 수를 알리고 확인 후 `remove`로 연결과 해당 내담자 지정까지 한 번에 해제한다.
2. 관계 버튼 또는 포트 드래그 → 시작·끝과 속성 폼 → 적용. 기존 쌍은 드래그 시 편집으로 연다. 양 끝을 뒤집으면 변도 교환하고 다른 쌍으로 바꾸면 변을 비운다. 중심 변경은 기존 연결을 유지한다.
3. 현재 `relationship_canvas.py`는 `ui.html`에 SVG를 그린다. `view.on`의 JS가 포인터를 캡처해 이동·연결을 미리 보고 `emit`으로 클릭, 좌표, 이동량 또는 양 끝과 변을 보낸다. `interact`가 검증하고 `refresh`가 SVG를 교체한다. 취소·거절·2초 무응답 시 복귀한다. `formulation_diagram.py:mount_viewport`가 스크롤·CSS 확대와 크기 변경을 처리한다.
4. `positions`는 수동 좌표 우선, 가계도는 입력순 행당 4명, 생태도는 타원 배치다. 20단위 격자에 맞추고 겹치면 오른쪽으로 옮긴다. `arrange`는 좌표만 비운다. 지정 위치 추가는 기존 위치를 고정한다. 이동은 절대 중심을 반올림하고 두 축 거리가 각각 164, 104 미만이면 거절한다. 기존 격자 밖 좌표는 이동 전까지 유지한다.
5. `scene → wire`는 양쪽 변이 있으면 `port_path`에서 바깥으로 24만큼 나온 직교 후보를 카드 교차 수, 길이 순으로 고른다. 그 외에는 직선과 같은 행·열의 장애물 우회를 쓴다. 최장 구간 주변에서 설명 겹침을 줄인다. `Wire`가 경로·설명 위치·문구·선색·굵기·파선·화살표를 제공한다. 현재 JS `DRAG_PREVIEW`가 이 계산을 일부 반복한다.

## X6 전환 계약

**구성** — `views/calendar/fullcalendar.py`와 `fullcalendar.js`의 NiceGUI `Element` 패턴을 따른다. `relationship_dialog.py` 옆에 `relationship_x6.py`(표시 데이터 구성·이벤트 연결)와 `relationship_x6.js`(그래프 생명주기·입력·렌더링)를 둔다. 대화상자마다 Graph 하나를 보이는 시점에 생성한다. 공통 코드가 카드·포트·선·초점·배율을 처리하고 `kind`로 두 렌더러를 선택한다.

| 렌더러 | 구분해야 할 의미 |
|---|---|
| 가계도 | 미지정 ◇, 남성 □, 여성 ○, 사망 ×, 내담자 이중선과 글자. 부모→자녀 화살표, 혼인·이혼·별거·형제자매 등 문구와 친밀·소원·갈등·지지 선형을 함께 표시한다. |
| 생태도 | 고정 중심 이중선, 자원명과 분류. 지지·갈등·복합·미상 문구, 강도별 굵기, 정방향·역방향·양방향·미상 화살표를 구분한다. |

**Python → X6** — `scene(data, interactive=True)` 결과에서 모든 점·선·설명 좌표에 대해 폭과 높이의 절반을 빼 원점 기준으로 돌린다. 모델 ID를 셀 ID로 유지하고 중심에서 (78, 48)을 빼 156×96 카드 좌상단을 얻는다. 상하좌우 포트는 `PORTS`를 따른다. 확정 선은 `Wire.path` 첫점·끝점을 X6 좌표 끝점으로, 중간점을 `vertices`로 지정한다. 기본 화살표와 자동 우회를 끄고 설명·화살표를 지정 좌표에 그린다. 양 끝 ID·변은 별도 매핑해 드래그 중 인접 선만 임시로 갱신한다. 확정 시 전체 경로를 다시 계산한다.

**X6 → Python** — 로컬 NiceGUI 이벤트로 아래 값만 보낸다. 서버가 소유자와 도식 종류를 결정한다. 셀 JSON 역직렬화나 `graph.toJSON()` 저장은 하지 않는다.

| 사용자 동작 | 전달과 처리 |
|---|---|
| 빈 곳 더블클릭, 노드·선 클릭 | `blank:dblclick`의 그래프 좌표를 반올림해 `{x,y}`, 클릭은 `{key}`로 기존 폼을 연다. 화면 좌표를 받을 때만 `clientToLocal`로 변환한다. |
| 이동 | `node:move` 때 원래 중심을 기록하고 `node:moved` 때 카드 중심 차이 `{key,dx,dy}`를 한 번 전송한다. 포인터 좌표를 이동량으로 쓰지 않는다. 좌상단 자동 스냅은 끄고 Python `move/snap`을 기준으로 한다. 방향키도 같은 경로를 쓴다. |
| 연결 | `validateConnection`으로 빈 곳·자기 연결을 막는다. `edge:connected`에서 새 임시 선을 제거하고 `{start,end,start_side,end_side}`로 폼을 연다. 기존 선의 직접 재연결·삭제는 막고 적용 시에만 모델을 바꾼다. |

- **상태 동기화** — 컴포넌트 인스턴스 ID, 화면 판번호, 요청 번호를 함께 보낸다. 편집 요청은 한 번에 하나씩 처리한다. `live/ready`, 번호, 허용 필드·타입·ID·변·범위를 확인한다. Python 변경마다 화면 판번호를 올리고 props로 최신 표시본과 처리한 요청 번호를 보낸다. DB `revision`과 구분한다. 반영 중 재전송과 중복·지연 응답은 무시한다. 거절·취소 시 마지막 확정 화면을 복구하고 응답 유실 시 Python 편집본을 다시 요청한다. 저장·닫기는 미결 요청 처리 후 허용한다.
- **이력** — `MapEditor`만 과거·미래 각 50건을 관리한다. `change`는 실제 변경 한 번에 한 건을 기록하고 새 분기에서 미래를 비운다. X6 History는 사용하지 않는다. 저장 성공 시에만 `saved`를 갱신하며 `data != saved`로 미저장을 판정한다.
- **화면** — X6 모드에서는 `mount_viewport`를 연결하지 않는다. 기존 확대·축소·전체보기 버튼은 Graph의 배율과 맞춤 기능에 연결한다. 크기 변경·목록 복귀 시 캔버스 크기를 다시 측정하고 편집 전후 배율·시점·초점을 유지한다. 잠금·세션 변경·종료 시 대기 요청을 무효화하고 리스너·관찰자·Graph를 해제한다.
- **개인정보** — 그래프에는 축약 표시문과 기호·좌표 등 필요한 값만 전달한다. 메모·출처·원본 보고서는 제외한다. 고정 마크업에 텍스트로만 삽입한다. 입력을 HTML·URL·실행 코드에 넣지 않는다. 도식 통신은 기존 루프백으로 제한하고 외부 리소스, 브라우저 영구 저장, 콘솔·예외 로그에 상담 내용을 남기지 않는다.

## 출력과 디자인

- `repositories/reports/case_print_repo.py:snapshot`은 선택한 저장본만 조회한다. `services/reports/case_print_models.py:map_document` → `display_copy`에서 배치 전에 메모·출처를 항상 제거한다. 이름 가림은 내담자명을 대체하고 개인정보 가림은 모든 이름을 역할로 바꾸고 구성원 관계·동거·특성도 지운다. `services/reports/case_pdf.py`의 추가 문자열 가림도 유지한다.
- `services/reports/relationship_maps.py:map_flowables`는 `scene` 기반 벡터 개요·범례와 페이지를 넘는 번호별 상세를 그린다. X6 캡처를 사용하지 않는다. 여백·축척·Y축·글자 생략 차이를 제외하고 같은 데이터의 상대 좌표, 기호, 선과 설명, 번호 순서를 비교한다.
- Penpot **HeartWings → 마음나래 · 디자인 시스템 → 크기와 간격 / 버튼과 동작 / 키보드 초점과 조작 상태** 기준으로 HD·FHD 공용 대화상자에 제목 24, 본문 15, 버튼 높이 42·반경 10, 입력 높이 46, 패널 반경 20, 간격 4/8/12/16/24/32px를 적용한다. 도식 좌표 단위와 구분한다. 기존 테마 변수와 다크 모드를 따르고 주 동작은 ‘도식 저장’으로 둔다. 빈 화면 안내, 동작 힌트, 아이콘 툴팁과 접근성 이름, 초점 표시, 입력 옆 오류, 글 목록 대안을 유지한다.

## 도입 버전과 오프라인 배포

- [npm 배포본](https://www.npmjs.com/package/@antv/x6/v/3.1.8)과 [해당 커밋](https://github.com/antvis/X6/blob/b14ca27540693c610257e7687c663f122deb0006/package.json)을 대조해 **`@antv/x6@3.1.8`**로 고정한다. 공식 3.x [이벤트](https://x6.antv.antgroup.com/en/tutorial/basic/events/), [연결 검증](https://x6.antv.antgroup.com/en/api/model/interaction), [선](https://x6.antv.antgroup.com/en/api/model/edge), [좌표](https://x6.antv.antgroup.com/en/api/graph/coordinate), [확대·이동](https://x6.antv.antgroup.com/en/api/graph/transform)을 기준으로 한다.
- 레지스트리 SHA-512 검증 완료. 배포본 `dist/`에는 스타일을 포함한 UMD `x6.min.js`만 있다. JS SHA-256은 `0cda942c20b32e3e2b3b8ff11560aefda39008a8c00d43c75295e4a5543593b0`이다. 후속 단계에서 `resources/x6-3.1.8/`에 두고 `application.py`의 `RESOURCE_ROOT`, `app.add_static_files`, `ui.add_head_html`로 로드한다. 추가 CSS·폰트도 로컬만 사용한다. URL을 읽는 번들 내 데이터 URI 변환 기능은 사용하지 않는다.
- 저장소 루트 `packaging/maeumnarae.spec`는 `packaging/release_sources.py:resource_data`로 리소스를 수집한다. 컴포넌트 JS는 FullCalendar처럼 `datas`에 원래 경로로 명시한다. DB 초기화용 `maeumnarae-data.spec`에는 편집기를 추가하지 않는다. 기존 Python·NiceGUI·pywebview 빌드를 유지한다.
- [X6 MIT](https://github.com/antvis/X6/blob/b14ca27540693c610257e7687c663f122deb0006/LICENSE) 저작권은 2021–2025 Alipay.inc다. 선언된 의존성의 하한 배포본은 dom-align 1.12.4, lodash-es 4.17.15, utility-types 3.10.0이 MIT, mousetrap 1.6.5가 `Apache-2.0 WITH LLVM-exception`이다. 하한만으로 실제 번들 버전을 단정하지 않는다. 동봉 전 빌드 의존성과 포함 코드를 대조하고 저작권·허가문·해당 NOTICE를 `resources/licenses/libraries/`, `manifest.json`, `THIRD_PARTY_NOTICES.md`에 반영한다.

## 교체 순서와 회귀 체크리스트

**1단계 기준선**은 저장소 루트에서 `python -B -m unittest tests.test_relationship_maps` 17개 통과다. 교체 계획은 다음과 같다.

1. **병행 표시** — 기존 SVG를 기본으로 유지하고 로컬 번들·고지·읽기 전용 X6를 추가한다. 두 도식의 표시 데이터와 PDF 기하 비교 테스트를 추가한다.
2. **입력 전환** — 기존 폼과 목록에 공통 이벤트를 연결한다. 거절·지연·취소·세션 종료 테스트와 실제 웹뷰 검증 후 기본 전환한다. 초기화 실패 시 동일한 `MapEditor`로 기존 화면에 복귀한다.
3. **정리** — 아래 검증 후 `relationship_canvas.py`의 SVG·포인터·중복 경로 코드와 관계도 전용 뷰포트 분기만 제거한다. 공용 CSS와 사례개념화 도식은 유지한다. `tests/test_relationship_maps.py`의 `svg()`·`tree.content` 단언은 동등한 표시 데이터·실제 화면 검증으로 교체한다.

## 8단계 통합 검증

실제 편집기는 `relationship_x6.py`와 `relationship_x6.js`다. 초기화 실패 시 같은 편집본의 글 목록으로 전환한다. `relationship_canvas.py`에는 대화상자 CSS와 생태도 범례만 남겼다. `services/case_management/`의 `relationship_layout.py`, `relationship_routing.py`, `genogram.py`, `ecomap.py`가 배치·경로·기호를 계산한다. `services/reports/relationship_maps.py`는 이 결과를 ReportLab 벡터로 출력한다.

- [x] 학생·사례·보고서 진입 경로, 빈 도식, 추가·편집·취소·삭제, 내담자·중심 전환, 가족 선택 복사와 원본 독립성
- [x] 4×4 연결점 조합과 자동 경로, 대상 강조, 끝점 반전·변경, 중복·순환 검증, 선·화살표·설명·범례
- [x] 격자 밖 좌표·음수 반올림·겹침 거절, 자동 정렬, 이동·연결 취소, 화면 이동, 확대·축소·전체 보기·크기 변경
- [x] 글 목록·속성 패널, 키보드 초점·Enter·Space·방향키 20/Shift 40, 드래그 직후 저장, 미저장 경고, 이력 분기·취소·복구
- [x] 제한값·손상본·동시 저장·삭제·잠금·소유자 전환 중 늦은 응답, 암호화 재열기, 구버전 이전, 로컬·독립 백업과 범위별 복원
- [x] PDF 선택·미작성·긴 한글·극단 좌표·두 가림 옵션, 메모 출력·검색 제외, 문자열의 텍스트 처리, 흑백 렌더링과 벡터 경로
- [x] Windows 소스 WebView2 합성 자료 검사, 100개 항목·400개 관계, 다크 모드·사용자 테마·반복 개폐, 브라우저 리소스의 외부 요청 여부, 사례개념화 도식 회귀
- [ ] 설치 후 실제 Windows 배율과 macOS WKWebView에서 오프라인 조작·창 종료·장시간 메모리·로그와 캐시·실물 인쇄 확인, 서명 및 업데이트 설치 검증

재현 명령은 저장소 루트에서 실행한다. 마지막 명령은 빌드된 실행 파일로도 같은 인자를 사용한다. 사용자 DB를 열지 않고 포함된 JS·고지와 합성 도식 두 종류의 변환·한글 PDF를 검사한다.

```text
python -B -m unittest discover -s tests -p "test_*.py"
python -B -m tests.test_relationship_x6 --webview
python -B main.py --verify-distribution relationship-maps --verification-report build/relationship-maps.json
```
