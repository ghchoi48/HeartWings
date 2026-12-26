# 상담 사례관리 진행 기록

## 현재 재개 지점

**2026-12-26 · 사례관리 DB를 v12로 통합했다.** 기준 커밋은 `869955d`, 앱은 1.5.4다. 마지막 릴리스의 DB v11에서 한 번에 이관한다. 아래 단계별 개발 기록에 나오는 v12~19는 통합 전 번호다. 현재 지원 범위는 [마이그레이션과 백업 호환성](ARCHITECTURE.md#마이그레이션과-백업-호환성)을 따른다.

- [사례 스키마](../../maeumnarae/core/case_schema.py)에서 표 11개를 최종 구조로 직접 만든다. [DB 초기화](../../maeumnarae/core/database.py)와 전체·부분 복원에서 개발 단계별 표 재생성 및 열 보완을 제거했다. 앱 버전과 백업 형식은 유지했다.
- [이관 검사](../../tests/test_case_management.py)에서 신규 설치와 v11 이관 후의 전체 구조를 비교하고, 비밀번호·키 슬롯 DB의 롤백과 재시도를 확인했다. v1.5.4 소스로 만든 임시 DB 두 개와 백업 8개를 별도로 검증했다. 초기 개발용 v12와 v19는 두 방식 모두 원본 변경 없이 열기를 거부했다.
- 통합 후 [전체 테스트](FINAL_REPORT.md#자동화-테스트-결과) 187건이 통과했다. 중간 버전별 검사를 v11에서 통합 v12로 이관한 뒤의 저장·재개방·백업 복원 검사로 변경했다.
- [릴리스 전 수동 검증](FINAL_REPORT.md#릴리스-전-수동-검증)은 미완료다. Windows 배율·네이티브 웹뷰·설치본·장시간 부하와 [Python 패키지 고지 대조](FINAL_REPORT.md#패키징과-고지)가 남아 있다.

## 단계별 현황

각 행은 해당 단계 종료 당시의 기록이다. 이후 단계에서 해결한 항목과 현재 남은 검증은 [최종 보고서](FINAL_REPORT.md)에서 구분한다.

| 단계 | 작업 | 상태 | 변경 파일 | 테스트 결과 | 남은 사항과 다음 단계 주의점 |
|---|---|---|---|---|---|
| 0 | 기존 코드 분석 및 설계 | 완료 | [PLAN.md](PLAN.md), [ARCHITECTURE.md](ARCHITECTURE.md), [PROGRESS.md](PROGRESS.md) | 선별 회귀 58건·추가 검사 7건·문서 검사 6건 통과 | 0단계 당시 테스트 소스 없음. 이후 1단계에서 새 검사 추가 |
| 1 | DB 확장 및 마이그레이션 | 완료 | [파일 목록과 변경 근거](#1단계-구현과-검증) | 신규 22건·선별 회귀 89건 통과, v11 백업 8개 복원 | v12 데이터 계약 유지. 상태 전이·화면은 후속 요청 범위 |
| 2 | 사례 상태 관리 | 완료 | [변경 파일과 검증](#2단계-구현과-검증) | 전체 28건·선별 회귀 4건 통과 | 웹뷰 실기와 두 테마의 배지 배치 확인 필요 |
| 3 | 공통 보고서 작성 엔진 | 완료 | [변경 파일과 검증](#3단계-구현과-검증) | 전체 43건·선별 회귀 23건 통과 | 화면 연결 및 웹뷰 실기, 문서별 기본 서식은 후속 단계 |
| 4 | 보고서 작성 화면 및 참고자료 패널 | 완료 | [변경 파일과 검증](#4단계-구현과-검증) | 전체 53건·선별 회귀 27건 통과, Chrome 화면 확인 | 실제 문서별 서식, 네이티브 웹뷰 실기, 임시본 복구는 후속 단계 |
| 5 | 접수 면접 | 완료 | [변경 파일과 검증](#5단계-구현과-검증) | 전체 55건 통과 후 화면 13건 통과 | 후속 보고서에서 출처와 확인일 구분 |
| 6 | 사례개념화 | 완료 | [변경 파일과 검증](#6단계-구현과-검증) | 전체 60건 통과(신규 4건 포함), Chrome 화면 확인 | 기존 서식 보존, 근거와 복사한 문장 구분 |
| 7 | 상담 목표 및 성과 관리 | 완료 | [변경 파일과 검증](#7단계-구현과-검증) | 전체 67건 통과(신규 7건 포함), Chrome 화면 확인 | DB v14, 평가 당시 기준과 주체별 비교 유지 |
| 8 | 종결보고서 | 완료 | [변경 파일과 검증](#8단계-구현과-검증) | 전체 75건 통과(신규 8건 포함), Chrome 화면 확인 | DB v15, 저장한 집계·평가 사본과 사례 상태 분리 |
| 9 | 추수 상담 | 완료 | [변경 파일과 검증](#9단계-구현과-검증) | 전체 87건 통과(신규 12건 포함), Chrome 화면 확인 | DB v16, 보고서 이력과 실제 예약·결과의 독립성 유지 |
| 10 | 임시저장 및 버전 관리 | 완료 | [변경 파일과 검증](#10단계-구현과-검증) | 전체 102건 통과(신규 15건 포함), Chrome 화면 확인 | DB v17, 작성 당시 정의와 임시본·버전의 소유 범위 유지 |
| 11 | 사용자 정의 서식 | 완료 | [변경 파일과 검증](#11단계-구현과-검증) | 전체 115건 통과(신규 13건 포함), Chrome 화면 확인 | DB v18, PDF에도 작성 당시 출력 제외와 조건을 적용 |
| 12 | PDF 출력 | 완료 | [변경 파일과 검증](#12단계-구현과-검증) | 전체 127건 통과(신규 12건 포함), Chrome·PDFium·Poppler 확인 | 직접 입력한 식별정보 검토, 실물 인쇄와 네이티브 웹뷰 미검증 |
| 13 | 사례개념화 시각화 및 가계도 | 13-A·B 완료 | [개념화 도식](#13-a단계-구현과-검증), [가계도·생태도](#13-b단계-구현과-검증) | 전체 148건 통과(13-B 신규 12건), Chrome·PDFium 확인 | DB v19, 학생 기본정보·접수·도식 원본 분리 |
| 14 | 로컬 AI 작성 지원 | 14-A·B 완료 | [공통 서비스](#14-a단계-구현과-검증), [작성·검토](#14-b단계-구현과-검증) | 전체 182건·AI 34건 통과(14-B 신규 14건), Chrome·Gemma 4 E2B CPU 확인 | 출처와 의미 일치는 상담자 검토 필요. GPU와 실제 음성 인식 미검증 |
| 15 | 통합 검증 및 최적화 | 현 환경 검증 완료 | [수정과 검증](#15단계-구현과-검증), [최종 보고서](FINAL_REPORT.md) | 전체 187건·과거 회귀 35건 통과, 합성 일지 3만 건 복원·검색, Chrome·macOS 검증용 빌드 확인 | [수동 검증과 배포 전 확인](FINAL_REPORT.md#릴리스-전-수동-검증) 미완료 |

## 15단계 구현과 검증

2026-12-22 구현·실측 후 2026-12-26에 이어서 검증했다. 재개 시 진행표에는 14-B까지만 반영돼 있었고 [구조 문서](ARCHITECTURE.md), 복원·조회 코드와 신규 검사, 23개 시나리오까지 작성한 보고서가 작업 트리에 남아 있었다. `git status`, `git diff`와 추적 전 소스를 대조해 기존 구현을 유지하고 [최종 보고서](FINAL_REPORT.md)를 마무리했다. 15단계에서 DB 버전, 백업 형식, 의존성과 spec은 변경하지 않았다.

- **회귀 수정** · 일지 3만 건의 상담·학교 부분 복원에서 무결성 검사 실패를 재현했다. [교체 사본](../../maeumnarae/services/data_management/restore_staging.py)에 적용하고 커밋 후 별도 연결로 검사하도록 바꿨다. 기존 색인은 상담·학교 교체 시 한 번만 재구축한다. [개념화 이후 자료 조회](../../maeumnarae/repositories/journals/case_ai_repo.py)에서 미작성 기본 행을 제외하고 같은 밀리초의 신규 기록도 구분했다.
- **성능** · [문서 열기](../../maeumnarae/repositories/journals/case_report_repo.py)는 조회 7→5회, 읽기 트랜잭션 3→1회, 중앙값 6.77→2.75 ms였다. [PDF 목표·그래프 조회](../../maeumnarae/repositories/journals/case_data_repo.py)는 목표 6개에서 15→4회였다. [합성 측정](../../scripts/measure_cases.py)에서 학생 1,000명, 사례 3,000건, 일지 30,000건, 버전 6,000건, 목표 9,000개와 평가 36,000건으로 전체·상담·학교 복원, 재인증, 외래 키와 검색을 확인했다. [측정 조건과 상세 수치](FINAL_REPORT.md#합성-부하-실측)를 함께 본다. [12월 26일 재실행](FINAL_REPORT.md#12월-26일-재실행)에서도 전체·부분 복원이 통과했다. 문서 열기 2.90 ms, 저장 7.86 ms, 반복 검색 4.41 ms가 중앙값이고 최대 상주 메모리는 290.7 MiB였다.
- **자동 검사** · [통합 검사 5건](../../tests/test_case_integration.py)은 AI 없는 전 과정, 시각 경계, 부분 복원 실패 시 원본 보호, 서식 내보내기와 문서 열기, 목표 수에 따른 조회 횟수를 다룬다. 12월 26일 전체 187건(150.403초), `9675faa`의 검색·일지 서식·복원 선별 35건(40.772초)이 각각 통과했다. 실패·오류·건너뜀은 0건이다. 변경·신규 Python 파일 47개의 구문과 문서 4개의 상대 링크·표 구조, `git diff --check`도 확인했다.
- **화면과 배포** · Chrome 두 해상도·두 테마에서 긴 한글, 키보드 포커스, 저장 실패 후 재시도와 그래프를 확인했다. macOS GUI·CLI 검증용 빌드와 앱의 키 슬롯 검사가 통과했다. 번들의 리소스 1,426개는 원본과 일치했다. Python 패키지 86개 중 고지와 버전 표기가 다른 28개, 같은 이름의 항목이 없는 4개는 실제 배포 환경에서 확인해야 한다. Windows 배율은 축소 화면만 시험했으며 실기 결과로 집계하지 않았다.

## 14-B단계 구현과 검증

2026-12-22, 로컬 `main`의 `1351fc4`와 커밋 전 13-A·B 및 14-A 변경을 기준으로 이어서 작업했다. 진행 기록과 Git 변경 목록, 추적 전 파일을 대조해 기존 작성 작업·출처 검증·검토 화면을 유지했다. 앱 1.5.4, DB v19, 백업 형식과 의존성은 그대로다. 클라우드 AI, 외부 API, 모델 다운로드나 실제 상담 자료를 사용하지 않았다. 15단계는 시작하지 않았다.

### 14-B단계 사용 방법과 변경 파일

저장한 사례의 보고서 편집기에서 **로컬 AI 초안 → 작성 지원**을 연다. [작업 정의](../../maeumnarae/services/case_management/writing_tasks.py)에서 문서별 작업 13개와 공통 작업 5개의 입력 종류와 결과 항목을 정한다. 14-A의 한 항목 초안도 계속 사용할 수 있다.

| 문서 | 작업과 자료 범위 |
|---|---|
| 접수 면접 | 선택한 면접 기록에서 주호소·내담자의 기대·상담자 관찰·초기 계획을 정리한다. 기존 STT 전사에서는 동의·화자를 확인해 고른 발화로 주호소와 기대 초안을 만든다. 발화에서 관찰이나 합의를 추정하지 않는다. 정보 제공자별 진술과 미확인 항목·추가 질문은 별도 작업이다. 발화만 선택한 제공자 정리는 화자별로 분리한다. |
| 사례개념화 | 5P 분류, 주제별 관련 일지, 직접 입력하거나 현재 가설에서 불러온 문장을 뒷받침하는 근거와 일치하지 않는 기록을 검토한다. 가설은 탐색 기준으로만 쓴다. [자료 조회](../../maeumnarae/repositories/journals/case_ai_repo.py)는 두 서식 중 마지막으로 정식 저장한 개념화 시각 이후 **새로 등록**한 완료 일지·연결 검사·목표·추수 계획을 제공한다. 기존 행의 수정은 제외한다. 기준일이 없는 구형 자유서식은 사례 수정일로 대체하지 않는다. |
| 종결보고서 | 선택한 완료 일지를 회기 시작 시각 순으로 요약하고 가장 이른 회기와 최근 회기를 비교한다. 비교에는 두 출처가 모두 필요하다. 목표별 평가 이력은 각각 분리하며 서술형 초안은 초기 주호소·진행 과정·남은 어려움으로 나눈다. |
| 공통 | 문장 다듬기·간결하게 정리·보고서 문체·중복 정리·선택 영역 요약을 지원한다. 작업 창의 편집 원문에서 드래그하거나 항목 전체를 선택한다. 모델에는 직접 선택한 문장과 항목명·문서 종류를 제공한다. |

- [생성 및 검증](../../maeumnarae/services/case_management/report_ai.py)은 한 번 연 로컬 모델로 결과마다 허용한 출처 ID와 응답 형식을 검사한다. 5P·관련 기록·가설 근거와 반례·초기 관찰은 원문에 있는 구절을 요구한다. 전사 초안은 저장된 화자와 발화를 사용한다. 부족한 근거, 서로 다른 항목에 반복된 문장 등은 **확인 필요**로 표시한다. 관찰·진술·상담자 해석 등의 분류도 제안이며 출처가 문장의 의미를 뒷받침하는지는 상담자가 대조한다.
- [검토 영역](../../maeumnarae/views/journals/case_management/report_ai.py)에서 항목별로 출처를 펼치고 문장과 대상을 검토한다. **이 항목 적용**, 체크 후 **선택 적용**, **전체 폐기**를 지원한다. 일부 적용 뒤에는 남은 제안만 폐기한다. 원문·연결·작성란의 변경을 재검사하고 검토문이 적용 중 바뀌면 다시 승인을 받는다. 적용 전에는 정식 보고서와 임시본에 결과를 쓰지 않는다.
- [보고서 편집기](../../maeumnarae/views/journals/case_management/report_dialog.py)는 승인한 문장을 현재 보이는 텍스트 칸에 덧붙인다. 일반 텍스트에서 선택한 구절이 유일할 때만 사용자가 교체를 선택할 수 있다. **AI 적용 취소**는 같은 편집 화면의 최근 10회까지 지원한다. 적용한 칸이 이후 바뀌면 되돌려 덮어쓰지 않는다. 승인한 문장부터 기존 임시저장을 따르며 정식 저장은 상담자가 한다. 진단·위험도 판정·종결 결정·상담 효과 확정이나 목표·사례 상태 변경은 수행하지 않는다.

### 14-B단계 검증 결과

- **모의 모델** · [검사 코드](../../tests/test_report_ai.py)에 14-B 검사 14건을 추가했다. 임시 SQLCipher DB에서 문서별 작업, 화자·회기·목표 분리, 가설과 출처의 구분, 기준일 변경, 잘못된 분류·ID·수치, 선택 영역, 원본과 검토문 변경, 일괄 검증·선택 적용·폐기·실행 취소와 직접 편집 보호를 확인했다. 중단 당시 공통 설정 상속 오류와 자유서식 저장 검사의 원문 불일치를 고쳤다.
- **화면** · 합성 자료와 모의 모델로 로컬 Chrome 1250×850 라이트, 650×825 다크에서 간편 접수의 복수 제안 검토, 선택 적용, 나머지 폐기, 편집 문장 선택·교체, 두 차례 적용 취소를 확인했다. 외부 페이지 요청과 페이지 오류는 각각 0건이었다.
- **실제 추론** · Mac의 Python 3.14.7과 llama-cpp-python 0.3.35에서 설치·선택된 Gemma 4 E2B를 사용했다. 자동 가속 설정에서 GPU 초기화 실패 후 CPU로 전환했다. STEP 14-A 한 항목 합성 예시는 17.55초에 출처와 문장을 반환했다. 임시 DB에서 STEP 14-B 전사 초안 23.53초, 5P 35.62초, 회기 요약 13.50초, 문장 축약 14.52초로 네 요청 모두 형식과 출처 검사를 통과했다. 모델 준비가 포함된 단일 실행이며 Python 소켓 연결 시도는 0건이었다.
- **실제 출력과 한계** · 초기 실험에서 학생의 진술을 직접 관찰한 것처럼 바꾼 결과가 나왔다. 전사 초안에 원래 화자와 발화를 사용하고, 관찰·합의로 자동 분류하지 않도록 범위를 좁혔다. 본문에 출처 번호까지 적은 응답은 폐기했고 번호를 별도 배열에만 쓰도록 지시를 보완했다. 짧은 합성 기록에서는 전사 두 항목과 5P 다섯 항목 모두 중복 또는 근거 부족으로 확인 필요가 표시됐다. 회기 요약과 축약에서는 원문의 핵심 진술을 유지했다. 추가로 발화를 두 개로 나눈 예시에서는 주호소를 발췌했지만 기대를 놓쳤다. 배경·경과·도움을 포함한 기록에서는 현재 문제·촉발 요인·보호 요인을 발췌했고 소인·유지 요인에는 같은 문장을 반복해 확인 필요로 남겼다. 실제 음성 인식, 모든 작업의 실제 모델 품질, 다른 모델과 GPU 추론, Windows·패키지 실행은 검증하지 않았다.
- **자동 검사** · `TMPDIR=/private/tmp .venv/bin/python -B -m unittest tests.test_report_ai -q`로 34건 통과(32.420초). `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v`로 전체 **182건 통과**(185.043초). 두 실행 모두 실패·오류·건너뜀 0건이다. 추적 전 파일을 포함해 변경된 Python 파일 40개의 구문, 이 절의 상대 경로와 `git diff --check`도 확인했다.

## 14-A단계 구현과 검증

2026-12-22, 로컬 `main`의 `1351fc4`와 커밋 전 13-A·B 변경을 기준으로 작업했다. 앱 1.5.4와 SQLCipher DB v19, 백업 형식, 패키징 및 기존 의존성을 유지했다. 클라우드 AI나 외부 AI API를 사용하지 않았고 모델을 다운로드하지 않았다.

### 사용 방법

1. 저장한 사례의 접수 면접, 사례 개념화 보고서, 종결 보고서 작성 화면에서 **로컬 AI 초안**을 연다. 설치 모델이 없으면 **설정 > AI > 언어 모델(LLM)**을 안내한다. 모델을 설치하지 않아도 직접 작성·미리보기·저장할 수 있다.
2. 작성할 항목을 고르고 원문을 확인한 뒤 **이 기록 선택**으로 필요한 자료만 담는다. 기본 선택은 0건이다. 완료 일지와 연결한 심리검사는 제목·본문 검색을 지원한다. 기존 검색 색인이 없어도 동작한다. 목표는 평가 이력을 함께 보여 준다. 축어록은 완료 회기에 연결된 발화별로 동의와 화자를 검토한다. 비공개 메모, 임시본, 과거 버전, 녹음, 도식과 첨부는 제외한다.
3. **초안 만들기**를 누르면 이 PC의 선택 모델로 실행한다. 자료는 한 번에 최대 32건이며 긴 내용은 모델의 입력 한도에 맞춰 나눠 요약한다. **생성 중지** 또는 **닫기**로 취소할 수 있다. 원본이 바뀌거나 삭제되면 다시 선택한다.
4. 인용된 원문을 펼쳐 확인하고 초안을 수정한다. **본문에 추가**를 눌러야 현재 칸 끝에 일반 문장으로 들어간다. 그때부터 기존 임시저장 대상이 되며 최종 저장은 교사가 한다. 입력 자료와 결과를 연결하는 번호는 검토하는 동안만 유지한다. AI가 언급한 사실·화자·수치와 출처의 일치 여부는 직접 확인한다.

### 14-A단계 변경 파일

- [자료 조회](../../maeumnarae/repositories/journals/case_ai_repo.py), [참고자료](../../maeumnarae/repositories/journals/case_reference_repo.py), [로컬 검색](../../maeumnarae/repositories/search_repo.py)에서 소유 관계, 현재본, 개별 발화, 원문 변경과 연결을 확인한다. 전역 검색 결과를 모델 입력으로 쓰지 않는다.
- [모델 실행](../../maeumnarae/services/llm.py), [보고서 서비스](../../maeumnarae/services/case_management/report_ai.py)에 모델 공통 인터페이스, 토큰 예산, 단계별 요약, JSON 문법과 단계별 출처 검증을 추가했다. 기존 일지의 긴 자료 분할도 요약 지시문과 대화 서식의 토큰 수를 포함해 계산한다. [언어 모델 설정](../../maeumnarae/views/settings/language_model_view.py)에 보고서의 적용 범위와 일지용 지침과의 차이를 안내했다.
- [공통 편집기](../../maeumnarae/views/journals/case_management/report_dialog.py), [자료 선택과 원문 대조](../../maeumnarae/views/journals/case_management/report_ai.py), [문장 추가](../../maeumnarae/views/journals/case_management/references.py)에 선택·취소·진행·검토·오류 안내와 반영 전 검사를 연결했다.
- [합성 검사](../../tests/test_report_ai.py)를 추가하고 [테스트 허용 목록](../../.gitignore), [구조 문서](ARCHITECTURE.md)와 이 진행 기록을 갱신했다.

### 14-A단계 검증 결과

- macOS, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2에서 임시 SQLCipher DB와 합성 자료만 사용했다. 변경 전 전체 148건 통과(115.691초). `TMPDIR=/private/tmp .venv/bin/python -B -m unittest tests.test_report_ai -q`로 신규 20건이 통과했다(9.155초). `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v`로 전체 **168건 통과**(124.987초, 실패·오류·건너뜀 0건)를 확인했다. 설정 화면 문구는 임시 모델 경로와 네트워크 차단 상태로 별도 렌더링해 확인했다.
- 다른 학생·동명 사례, 연결 해제·삭제·동일 ID의 생성 시각 변경, 숨은 항목, 임시본과 원문 변경, 색인 유무, 발화 수정, 지시문 형태의 기록, 잘못된 JSON과 허위 출처, 긴 입력과 요약 정체를 검사했다. 모의 모델을 사용해 CPU 설정, 두 대화 서식, 취소·잠금·선택 전환, 네트워크 호출·로그·DB 쓰기 방지, 직접 저장과 세 보고서의 검토 후 추가를 확인했다. 기존 채팅·일지 회귀 검사에서 모의 엔진에 빠진 입력 배치 처리 메서드를 보완했다.
- 로컬 Chrome의 1250×850 라이트와 650×825 다크에서 앱 글꼴·테마를 적용하고 자유서식과 사례개념화 항목별 서식의 선택·중지·재생성·원문 대조·수정·추가를 확인했다. 선택한 문장은 HTML 태그를 문자로 표시했다. 검사 중 외부 페이지 요청과 페이지 오류는 0건이었다.
- 설치된 llama-cpp-python 0.3.35에서 합성 출처 번호를 제한하는 JSON 문법 변환을 확인했다. 실제 GGUF 추론, 실제 음성 인식, Windows·패키지 네이티브 환경, 장시간 실행과 CPU·GPU 성능은 미검증이다.

## 13-B단계 구현과 검증

2026-12-22, 로컬 `main`의 `1351fc4`와 커밋 전 13-A 변경을 기준으로 작업했다. 앱 1.5.4와 의존성·배포 설정을 유지했다. 두 도식은 상담자가 직접 작성하고 보고서 버전과 별개로 재사용하므로 SQLCipher DB를 v18에서 v19로 올려 `case_diagrams`를 추가했다. 기존 자료에서 도식이나 관계를 생성하지 않는다.

### 사용 방법과 원본

1. 저장한 사례에서 **가계도·생태도**를 연다. 접수 면접이나 사례개념화의 작성 화면·미리보기에서도 같은 사례의 도식을 열 수 있다. **도식 저장**은 해당 도식에만 적용한다. 보고서 임시저장이나 이전 판 복원에 도식은 포함되지 않는다.
2. **접수 가족정보 불러오기**에서 기본 접수 면접의 항목별 정식 저장본 중 필요한 행을 선택한다. 접수 표와 학생 기본정보는 별개다. 학생 가족 목록과 연락처는 가져오지 않는다. 가계도는 네 칸의 문구를 복사하고, 생태도는 가족 자원으로 추가할 때 구성원 외 문구를 메모로 복사한다. 복사한 판과 행을 기록하며 같은 판의 같은 행을 중복 추가하지 않는다. 다음 판에서는 같은 사람인지 직접 확인한다. 기존 항목을 자동으로 합치거나 덮어쓰거나 삭제하지 않는다.
3. **가계도**에서 내담자·세대·기호·생존 여부·동거 여부·관계·관계 특성·메모를 직접 입력한다. **관계 연결**에서 부모를 시작, 자녀를 끝으로 지정하거나 혼인·이혼·별거·형제자매 등과 친밀·갈등·소원·지지를 선택한다. 이름이나 문구에서 관계·특성을 추론하지 않는다.
4. **생태도**의 중심은 내담자 또는 가족이다. 학교·친구·가족·지역사회·의료기관·상담기관·기타 자원을 추가하고 지지·갈등·강도·방향을 별도로 연결한다.
5. 항목이나 선을 누르면 편집할 수 있다. 기호 드래그·방향키로 위치를 조정하고 빈 곳을 끌어 이동한다. 확대·축소·전체보기·자동 배치·실행 취소·다시 실행과 **글 목록**을 제공한다. 삭제 확인 시 함께 사라질 연결 수를 안내한다. 화면의 **개인정보 가림**은 읽기 전용이며 원본을 바꾸지 않는다.
6. **사례 PDF 출력**에서 각각 단독 출력하거나 사례개념화·종합보고서에 선택해서 넣는다. 두 옵션은 기본 해제다. 도식 정식 저장본의 그림과 번호별 상세 목록을 출력한다. 메모와 출처는 항상 제외한다. 개인정보 가림은 이름과 자유 입력 문구, 접수의 가족 구성원 표를 숨긴다. 기호·세대·관계 구조와 다른 보고서 본문에 따로 옮긴 정보는 남을 수 있어 미리보기에서 확인한다.

### 13-B단계 변경 파일

| 파일 | 변경 내용 |
|---|---|
| [도식 모델](../../maeumnarae/core/relationship_maps.py), [case_models.py](../../maeumnarae/core/case_models.py), [case_schema.py](../../maeumnarae/core/case_schema.py), [database.py](../../maeumnarae/core/database.py) | 버전·종류·고유 ID·출처·연결 검증, v19 생성과 업그레이드, 구버전 허용 목록 |
| [도식 저장소](../../maeumnarae/repositories/journals/diagram_repo.py), [편집·배치](../../maeumnarae/services/case_management/relationship_maps.py), [삭제 안내](../../maeumnarae/repositories/shared/deletion_repo.py) | 사례 범위, 수정 충돌과 읽을 수 없는 원본 보호, 선택 복사, 편집 이력, 공통 그림 좌표·범례와 가림 |
| [partial_backup.py](../../maeumnarae/services/data_management/partial_backup.py), [backup_files.py](../../maeumnarae/services/data_management/backup_files.py) | 전체·상담 영역 복원, 개인 복원 시 보존, 구버전 교체 건수 안내 |
| [상담 사례](../../maeumnarae/views/journals/counseling_view.py), [보고서](../../maeumnarae/views/journals/case_management/report_dialog.py), [기존 도식 창](../../maeumnarae/views/journals/case_management/formulation_diagram.py), [편집 창](../../maeumnarae/views/journals/case_management/relationship_dialog.py), [SVG 화면](../../maeumnarae/views/journals/case_management/relationship_canvas.py) | 세 진입점, 공통 배율·테마, 기호와 선 편집, 목록·가림·이탈 확인 |
| [출력 창](../../maeumnarae/views/reports/case_print_view.py), [출력 저장소](../../maeumnarae/repositories/reports/case_print_repo.py), [출력 모델](../../maeumnarae/services/reports/case_print_models.py), [case_pdf.py](../../maeumnarae/services/reports/case_pdf.py), [벡터 조판](../../maeumnarae/services/reports/relationship_maps.py) | 도식별 선택 조회와 가린 출력 사본, 13-A 조판 도구와 번들 글꼴 재사용 |
| [신규 검사](../../tests/test_relationship_maps.py), [사례](../../tests/test_case_management.py), [추수](../../tests/test_followups.py), [이력](../../tests/test_report_history.py), [서식](../../tests/test_case_templates.py), [.gitignore](../../.gitignore), [ARCHITECTURE.md](ARCHITECTURE.md), [PROGRESS.md](PROGRESS.md) | 신규 12건, 과거 DB 모사에서 v19 전용 DDL 제외, 검증과 재개 지점 |

### 13-B단계 검증 결과

- macOS, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2, ReportLab 4.5.1, pypdfium2 5.15.1에서 합성 자료와 임시 SQLCipher DB만 사용했다. `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v`로 변경 전 136건(107.080초), 최종 **148건 통과**(120.160초, 실패·오류·건너뜀 0건)를 확인했다.
- 동명·미상, 중복·잘못된 끝점·부모 순환, 내담자 재지정, 삭제와 되돌리기, 좌표·화살표, 선택 복사 후 양방향 독립성, 잠금·다른 학생·충돌·손상된 도식, 검색 제외를 검사했다. 신규 검사에서 새로 만든 무작위 ID를 비교하던 부분과 개인 백업의 적용 전 후보를 비교하던 부분을 수정했다. 대상 임시 DB에 복구 키를 설정해 전체·상담·개인 백업을 실제로 적용하고 재개방했다.
- v18 키 슬롯 DB에서 강제 DDL 실패 후 롤백과 재시도, 일반 DB 전환, v18 전체와 형식 2·3 상담 백업 복원 후보를 확인했다. 기존 HTML과 연결 자료는 유지됐다. v19의 전체·상담 복원은 원본 도식을 가져오고 개인 복원은 대상 도식을 보존했다. 임시 자료 경로에 메모 표식의 평문이 없었다.
- 로컬 Chrome의 1250×850 라이트와 650×825 다크에서 도식 전환, 편집·삭제·복원, 키보드·끌기·확대·축소·전체보기, 접수 행 선택과 중복 방지, 글 목록·가림, 저장 후 재열기와 종합 PDF 미리보기를 확인했다. 초기 생태도에서 글자가 가려져 배치 간격을 넓혔다. 검사 중 외부 HTTP 요청과 페이지 오류는 0건이었다. PDFium으로 단독·종합 출력의 한글과 화살표, 가림, 긴 이름의 상세 목록을 확인했다.
- 도식별 항목 100개·연결 400개·JSON 1 MiB, 현재 창의 실행 취소 50회 한도를 둔다. 연결이 밀집한 도식은 선이나 설명이 겹칠 수 있어 수동 배치와 글 목록을 함께 사용한다. Windows, 패키지 네이티브 웹뷰, 실물 인쇄와 장시간 대량 사용은 미검증이다. 다음은 14단계 로컬 AI 작성 지원이다.

## 13-A단계 구현과 검증

2026-12-21, 로컬 `main`의 `1351fc4`에서 시작했다. 앱 1.5.4와 DB v18, 의존성, 배포 설정을 유지했다. 도식은 원본 필드로부터 필요할 때만 그리며 별도 데이터나 이미지 파일을 저장하지 않는다.

### 도식 보기와 출력

1. **사례 개념화 보고서 → 사례개념화 서식**에서 5P 모델, 인지행동치료, 통합적 사례개념화 중 하나를 고른다. 작성 중이나 미리보기에서 **도식 보기**를 누르면 현재 입력을 읽는다. 확대·축소, 스크롤, 전체보기와 Esc로 닫기를 지원한다.
2. **확인된 정보**는 상담자가 해당 칸에 직접 입력한 경우에만 청록색 실선으로 표시한다. **상담 가설·핵심 신념 가설**의 내용은 황토색 점선으로 표시한다. 관찰·진술과 해석은 별도 일반 항목이다. 연결선은 같은 도식 안의 항목을 묶으며 인과 방향을 지정하지 않는다. 빈 항목과 숨은 접근의 값은 표시하지 않는다.
3. **사례 PDF 출력**에서 사례개념화보고서 또는 사례개념화를 포함한 종합보고서의 항목별 서식을 선택하고 **사례개념화 도식 포함**을 켠다. 기본은 꺼짐이다. PDF는 정식 저장본을 사용한다. 학생 이름·개인정보 가림을 도식에도 적용하며 자유서술의 식별정보는 미리보기에서 확인한다.

| 도식 | 입력 항목 |
|---|---|
| 5P 모델 | 현재 문제, 소인, 촉발 요인, 유지 요인, 보호 요인 |
| 인지행동치료 | 상황, 자동적 사고, 감정, 신체 반응, 행동, 결과, 유지 과정, 핵심 신념 가설 |
| 통합적 사례개념화 | 배경 요인(개인·가족 및 환경), 현재 어려움(주호소), 유지 요인, 강점 및 보호 자원, 개입 방향(상담 목표·개입 전략 및 계획) |

기본 제공 서식 v2에서 공통 확인 정보, 인지행동치료 결과, 통합적 유지 요인을 새로 받는다. v1 정의가 변경 전 코드와 일치함을 대조했다. 기존 v1 저장본은 그대로 열고 당시 없던 항목은 생략한다. 유지 과정에서 결과를 추출하거나 종합적 이해를 유지 요인으로 간주하지 않는다. 다른 접근, 사용자 정의 서식과 기존 HTML에서는 도식을 만들지 않는다.

### 13-A단계 변경 파일

| 파일 | 변경 내용 |
|---|---|
| [formulation.py](../../maeumnarae/services/case_management/formulation.py), [도식 모델](../../maeumnarae/services/case_management/formulation_diagram.py) | v1·2와 상담 목표 후보 호환, 선택한 접근의 표시·출력 가능한 값만 묶음 |
| [report_dialog.py](../../maeumnarae/views/journals/case_management/report_dialog.py), [도식 창](../../maeumnarae/views/journals/case_management/formulation_diagram.py) | 입력을 바꾸지 않는 사본, NiceGUI 텍스트와 CSS 자동 배치, 창 크기·배율·테마 처리 |
| [case_print_view.py](../../maeumnarae/views/reports/case_print_view.py), [case_print_models.py](../../maeumnarae/services/reports/case_print_models.py), [case_pdf.py](../../maeumnarae/services/reports/case_pdf.py), [도식 조판](../../maeumnarae/services/reports/formulation_diagram.py) | 선택한 저장본과 출력 옵션, ReportLab 벡터 도형, 가림 뒤 글꼴 폭에 맞춰 줄바꿈과 쪽 분할 |
| [test_formulation_diagram.py](../../tests/test_formulation_diagram.py), [test_report_screen.py](../../tests/test_report_screen.py), [test_case_pdf.py](../../tests/test_case_pdf.py), [.gitignore](../../.gitignore), [ARCHITECTURE.md](ARCHITECTURE.md), [PROGRESS.md](PROGRESS.md) | 자동 검사 9건 추가, v2 공통 항목 검증, 테스트 추적과 구현 기록 |

### 13-A단계 검증 결과

- macOS, Python 3.14.7, NiceGUI 3.18.0, ReportLab 4.5.1, pypdfium2 5.15.1에서 임시 SQLCipher DB와 합성 자료를 사용했다. `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v`에서 **136건 통과**(110.663초, 실패·오류·건너뜀 0건).
- 3개 모델의 필드 대응, 공통 가설과 근거 분리, 미작성·숨김·다른 서식 제외, v1 호환, 저장 전 입력과 미리보기, 단독·종합 PDF의 선택·해제·가림·임시본 제외를 검사했다. 처음에는 마지막 표식이 줄바꿈 위치에 걸려 문자열 검사가 실패했다. PDFium에서 한글 5,200자가 도식과 본문에 각각 보존된 것을 확인하고 표식 검사에서 줄바꿈만 제거했다.
- Poppler로 세 도식과 장문 PDF를 렌더링해 한글, 테두리와 연결선, 결재란, 페이지 전환을 확인했다. 한쪽만 긴 행은 전폭으로 배치해 여백을 줄이고 이어지는 항목에 제목을 반복한다.
- 로컬 Chrome에서 1250×850 라이트, 720×820 다크, 세 모델 전환, 확대·축소·전체보기와 Esc, 종합 PDF 미리보기를 확인했다. 긴 문장과 이미지 태그 입력에서 노드 경계와 겹침을 검사했다. 연결선을 노드 바깥으로 그릴 때 스크롤 폭에 포함되던 문제를 행 배경으로 옮겨 해결했다. 브라우저 검사에서 외부 HTTP 요청과 페이지 오류는 0건이었다.
- Windows, 패키지 네이티브 웹뷰와 실물 인쇄는 미검증이다. 가계도·생태도 및 관계 직접 편집은 이번 범위에 포함하지 않았다.

## 12단계 구현과 검증

2026-12-21, 로컬 `main`의 `3e2f449` 위에서 10·11단계의 미커밋 변경을 유지했다. 재개 시 이 문서의 12단계가 미착수로 남아 있어 `git status`, `git diff`, 신규 소스·테스트와 실제 PDF를 대조했다. 이미 완성된 출력 경로를 유지하고 검증을 마쳤다. DB v18, 앱 1.5.4, 의존성과 배포 설정은 그대로다.

### 사례 PDF 사용 방법

1. 상담 일지에서 학생과 사례를 고르고 **사례 PDF 출력**을 연다. 접수 면접지, 사례개념화보고서, 종결보고서, 상담 목표 및 평가 기록, 사례 종합보고서 중 하나를 선택한다. 세 보고서는 항목별 저장본이 있으면 그 형식을 우선하며 기존 자유서식(HTML)도 직접 고를 수 있다.
2. 종합보고서에는 학생 기본정보, 접수 면접, 사례개념화, 상담 목표와 평가, 완료 회기별 상담 일지, 이 사례에 연결한 심리검사, 상담 성과 그래프, 종결보고서, 추수 상담 계획을 선택한다. 문서별 새 페이지를 켜면 포함한 항목마다 새 쪽에서 시작한다.
3. 기본으로 미작성 항목을 제외하고 페이지 번호와 한국 시각 기준 출력일을 표시한다. 학교명과 상담자, 결재란은 기본으로 끈다. 작성 중이라도 명시적으로 저장한 현재본이 대상이다. 비공개 메모, 임시본, 이전 버전, 첨부파일, 축어록은 포함하지 않는다.
4. 학생 이름 가림은 현재 이름과 저장된 학생 정보 칸을 가린다. 개인정보 가림은 학적·사례명·학교명·상담자도 숨긴다. **자유서술, 서식 문구, 다른 문서로 복사한 내용에는 식별정보가 남을 수 있다.** 미리보기에서 각 쪽을 검토한 뒤 같은 PDF를 인쇄하거나 다운로드한다. 출력한 사본은 암호화 DB 밖에 남을 수 있다.

### 12단계 변경 파일

| 파일 | 변경 내용 |
|---|---|
| [case_print_repo.py](../../maeumnarae/repositories/reports/case_print_repo.py), [case_print_models.py](../../maeumnarae/services/reports/case_print_models.py) | 학생·사례·생성 시각·세션 대조, 선택한 현재본 조회, 표시 조건·출력 제외·가림 적용 |
| [report_render.py](../../maeumnarae/services/case_management/report_render.py), [closing.py](../../maeumnarae/services/case_management/closing.py), [closing_render.py](../../maeumnarae/services/case_management/closing_render.py) | HTML과 PDF가 출력 가능한 항목, 평가 기준과 그래프 값 해석을 공유 |
| [journal_pdf.py](../../maeumnarae/services/reports/journal_pdf.py), [case_pdf.py](../../maeumnarae/services/reports/case_pdf.py) | 중첩 목록, 표와 본문 분할, 제목과 본문 묶음, 벡터 막대그래프, A4 결재란과 머리말·꼬리말 |
| [counseling_view.py](../../maeumnarae/views/journals/counseling_view.py), [case_print_view.py](../../maeumnarae/views/reports/case_print_view.py) | 상담 일지 진입점, 비동기 조회·생성, 미리보기·인쇄·다운로드, 취소와 무효화 |
| [test_case_pdf.py](../../tests/test_case_pdf.py), [.gitignore](../../.gitignore), [ARCHITECTURE.md](ARCHITECTURE.md), [PROGRESS.md](PROGRESS.md) | 신규 검사 12건, 테스트 추적과 구현 기록 |

### 12단계 검증 결과

- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, ReportLab 4.5.1, pypdfium2 5.15.1에서 임시 SQLCipher DB와 합성 자료만 사용했다. 변경 전 전체 115건, 최종 `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v` **127건 통과**(110.021초, 실패·오류·건너뜀 0건). 재개 후 `TMPDIR=/private/tmp .venv/bin/python -B -m unittest tests.test_case_pdf -v` **12건 재통과**(6.324초).
- 5종 실제 PDF와 종합 9항목, 저장 형식·가시성·출력 제외, 0과 미측정, 기존 학생별 출력 분리, 동명 사례·학생 불일치와 생성 시각 변경, 생성 중 잠금·수정·옵션 변경·취소, 미리보기와 인쇄·다운로드 바이트 일치 및 캐시 폐기를 검사했다. 기존 6종 일지의 종류 목록과 별도 조회 경로를 유지했다.
- PDFium으로 A4 페이지·문자·렌더링을 검사하고 Poppler로 합성 종합보고서 4쪽과 긴 표·본문 6쪽을 렌더링해 한글, 반복 표 머리글, 제목 위치, 그래프, 결재란을 확인했다. 12열 표와 90개 관측값의 분할도 자동화했다. 합성 완료 일지 640건에서 43쪽을 생성했다. 샘플은 저장소 추적 대상 밖의 `output/pdf/case-report-sample.pdf`에 두었다.
- Chrome 로컬 합성 화면에서 상담 일지 → 사례 PDF 출력 → 개인정보 가림 → 미리보기 → 다운로드를 확인했다. 1210×840과 520×730에서 옵션 배치를 확인했다. 인쇄는 기존 인쇄 프레임 호출까지 자동 검사했다. 실물 프린터, Windows 및 패키지 네이티브 웹뷰, 저사양 기기의 장시간 부하는 확인하지 않았다.

## 11단계 구현과 검증

2026-12-21, 로컬 `main`의 `3e2f449` 위에 있던 미커밋 10단계 구현을 유지했다. 시작 시 `PROGRESS.md`와 코드의 DB 버전은 17이었고 `ARCHITECTURE.md` 상단에는 9단계·v16이 남아 있었다. 개인 서식 설명과 종류별 기본 지정을 위해 **DB를 v18로 올렸다.** 이전 버전의 앱은 v18 DB를 열 수 없다. 앱 1.5.4와 의존성·배포 설정을 유지했다. 합성 자료와 임시 경로만 사용했다.

### 서식 사용 방법

1. 상담 일지의 ‘서식 관리’에서 접수 면접, 사례 개념화 보고서, 종결 보고서를 선택한다. ‘새 서식 만들기’ 또는 ‘복제’로 시작한다. 기본 제공 서식을 편집할 때는 복제해서 사용한다. ‘내 서식’에서 이름·설명을 바꾸고 기본 지정, 미리보기, 삭제를 할 수 있다. 기본 지정한 서식을 삭제하면 다음 새 항목별 문서에 기본 제공 서식을 사용한다.
2. ‘서식 구성’에서 섹션과 항목을 선택한다. 손잡이를 끌거나 화살표를 눌러 순서를 바꾸고 ‘소속 섹션’으로 항목을 옮긴다. 입력 형식과 필수 여부, 작성 안내, 선택지·표 열, 숫자 범위, 출력과 검색 포함 여부를 편집한다. 앞선 선택형·예/아니요 항목의 응답에 따라 표시할 수 있다. ‘미리보기’에서 직접 입력해 본 내용은 저장되지 않는다.
3. 보고서의 ‘서식 관리’에서 새 항목별 문서에 한해 ‘이 서식으로 작성’을 선택할 수 있다. 작성 중인 항목별 내용이나 정식 원본은 교체하지 않는다. 개인 서식 수정·삭제 후에도 정식 저장본과 복구한 임시본은 작성 당시 정의를 사용한다. 기본 제공 접수의 간편·상세 전환과 종결의 자동 집계는 사용자 서식에 복제되지 않는다.
4. ‘JSON 내보내기’는 빈 정의만 저장한다. 서식 이름·설명·항목·선택지·안내 문구에 직접 쓴 개인정보는 자동 탐지할 수 없어 다운로드 전에 확인하도록 안내한다. ‘JSON 가져오기’에서 256 KiB 이하 v1 파일을 검사하고 종류·조건·출력 설정을 확인한 뒤 ‘내 서식으로 가져오기’를 누른다. 이름이 겹치면 사본 이름을 제안한다. HWPX 가져오기와 사례 PDF 출력은 구현하지 않았다.

### 11단계 변경 파일

코드 경로는 `maeumnarae/` 기준이다.

| 변경 경로 | 구현 내용 |
|---|---|
| `core/case_models.py`, `case_schema.py`, `database.py`, `report_forms.py` | 설명, 기본 지정, v18 DDL과 이행, 이전 정의의 크기를 유지하는 출력 여부 |
| `repositories/journals/case_report_repo.py`, `services/data_management/partial_backup.py`, `partial_backup_files.py`, `restore_source.py` | 세션·버전 확인, 중복 이름 검사, 기본 지정 교체, 이전 전체·개인 부분 백업 복원 |
| [services/case_management/templates.py](../../maeumnarae/services/case_management/templates.py), `report_render.py` | 빈 서식과 JSON 교환, 편집 순서와 조건 검증, 출력 제외 |
| `views/journals/counseling_view.py`, [case_management/template_dialog.py](../../maeumnarae/views/journals/case_management/template_dialog.py), [template_editor.py](../../maeumnarae/views/journals/case_management/template_editor.py), `report_dialog.py`, `report_fields.py`, `report_history.py` | 관리 화면, 편집·공유, 기존 작성기와 임시본 복구 연결 |
| `tests/test_case_templates.py`, `test_report_screen.py`, `test_case_management.py`, `test_followups.py`, `test_report_history.py`, `.gitignore`, `ARCHITECTURE.md`, `PROGRESS.md` | 신규 검사와 과거 DDL 재현, 테스트 추적 허용과 구현 기록 |

### 11단계 검사 결과

- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2, 임시 SQLCipher DB에서 실행했다. 변경 전 엔진·작성 화면 47건 통과, 최종 상단 명령으로 **115건 발견, 115건 통과**(101.772초, 실패·오류·건너뜀 0건). 새 서식 검사 11건과 작성 화면 검사 2건을 추가했다. 작업 트리의 변경·신규 Python 파일 27개의 구문, 문서 내부 링크 213개와 `git diff --check`도 확인했다.
- 3종 기본 제공 서식과 공통 입력 유형 왕복, 필수·조건·검색과 출력 분리, 중복 ID·JSON 키, 잘못된 종류·자료형·기본 입력값·HTML·조건식·버전·과도한 크기와 200/201개 경계를 검사했다. 복제, 이름·설명 변경, 오래된 창의 충돌, 기본 지정, 삭제 후 재편집·임시본 복구, 인수인계를 확인했다.
- v17 직접 열기, 키 슬롯 업그레이드 실패 시 롤백과 재시도, 구형 전체 및 개인 부분 형식 2·3, v18 전체·개인·상담 독립 백업의 실제 적용과 재개방을 검증했다. 부분 복원 검사는 선택한 영역만 담는 복원 후보와 최종 DB를 구분해 적용 후 두 영역을 비교했다.
- Playwright·Chrome의 로컬 합성 화면에서 1210×820과 620×760, 라이트·다크 모드를 확인했다. 드래그 순서, 기본 지정과 새 문서, 중복 JSON 검토·사본 저장·다운로드, 조건부 입력, 출력 제외, 작성 완료를 확인했다. 검사 중 기존 접수 자유서식의 열기 순서와 저장 후 알림의 화면 참조를 수정했다. 최종 브라우저 실행에서 서버 오류가 없었다.
- Windows, 네이티브 웹뷰·패키지, 장시간 대량 사용과 외부 통신 전수 감시는 미검증이다. 운영 DB와 실제 학생 자료는 사용하지 않았다.

## 10단계 구현과 검증

2026-12-21, 로컬 `main`의 `3e2f449`에서 작업했다. 재개 시 문서에는 9단계 작업 기준 `e401aeb`가 남아 있었다. 실제 HEAD는 9단계 완료 커밋이었고 작업 트리·스테이징 변경과 미추적 STEP 10 소스는 없었다. 기존 임시본·이력 표와 저장소를 확장했다. **DB를 v16에서 v17로 올렸다.** 앱 1.5.4와 의존성·배포 설정을 유지했다. 운영 DB와 실제 학생·상담 자료는 사용하지 않았다. 11단계는 시작하지 않았다.

### 사용과 복구

1. 접수 면접·사례개념화보고서·종결보고서에서 본문·작성 상태·사례명을 바꾸면 임시저장을 대기한다. 0.5초 간격으로 확인하여 입력 후 1.5초가 지나거나 연속 입력이 15초에 이르면 저장을 시도한다. 저장 중·완료·실패와 마지막 성공 시각을 표시한다. ‘미저장’은 아직 정식 저장하지 않았다는 뜻이다.
2. ‘임시저장 후 닫기’로 작업을 보관하거나 ‘닫기’에서 변경 내용 폐기를 확인한다. 앱이 예기치 않게 종료되면 같은 학생·사례·문서를 다시 연다. 등록 전에는 같은 학생의 ‘새 상담 사례’를 연다. ‘임시본 N건 · 복구 또는 폐기’에서 원본과 차이를 확인한다. 오래된 사본은 기준 변경을 알린다. 복구한 내용은 편집기에서 검토한 뒤 정식 저장한다. 기존 서식 또는 연동 정보와 호환되지 않으면 원본을 보호하고 비교와 폐기만 허용한다.
3. ‘저장 정보’에서 다음 정식 저장의 변경 사유와 같은 사례의 완료 회기를 선택할 수 있다. ‘저장’ 또는 ‘작성 완료’ 시 본문이나 작성 상태가 바뀌면 새 버전을 만든다. 사례명·저장 정보만 바꿔도 버전 수는 늘지 않는다. 저장 정보는 임시본에 포함되지 않는다. 자유서식과 항목별 문서는 따로 관리한다. 간편·상세 접수는 한 문서다.
4. ‘버전 기록’에서 번호·한국 시각·사유·회기를 확인하고 이전 버전을 열람한다. ‘기준 선택’으로 과거본끼리도 비교할 수 있다. 항목식은 표시된 필드별로, HTML은 정제한 텍스트로 비교한다. ‘복원’에서 차이를 확인하고 ‘새 버전으로 복원’을 누르면 현재본이 이력에 남는다. 동일한 내용과 상태는 중복 저장하지 않는다. 종결보고서를 복원해도 사례 상태·일지·추수 예약과 결과는 바뀌지 않는다.
5. 마지막으로 DB에 저장된 사본까지만 복구할 수 있다. 저장 대기 중인 입력이나 검증·저장에 실패한 입력은 강제 종료 시 사라질 수 있다. 이력은 임의로 삭제하지 않는다. 학생과 사례를 삭제하면 소유한 이력과 임시본을 함께 삭제한다. 상담 일지 삭제 시 관련 회기 연결만 해제한다. 등록 전 임시본은 학생에게 속한다. 전체·상담 백업에 포함하고 개인 백업에서는 제외한다. 구버전 앱은 v17 DB를 열 수 없다.

### 10단계 변경 파일

코드 경로는 `maeumnarae/` 기준이다. [DB 업그레이드와 백업](ARCHITECTURE.md#마이그레이션과-백업-호환성)에 이전 버전 호환 규칙을 기록했다.

| 변경 경로 | 구현 내용 |
|---|---|
| `core/case_models.py`, `core/case_schema.py`, `core/database.py` | 변경 사유·회기 ID, 등록 전 임시본과 사례명, 소유·삭제 제약, v17 마이그레이션 |
| `services/data_management/partial_backup.py`, `partial_backup_files.py`, `restore_source.py`, `repositories/shared/deletion_repo.py` | 구형 백업 열 보완, 삭제 영향 안내 |
| `repositories/journals/case_repo.py`, `case_report_repo.py`, [report_draft_repo.py](../../maeumnarae/repositories/journals/report_draft_repo.py) | 학생·사례·세션·수정 번호 확인, 임시본 인계, 등록·저장·정리의 원자성, 목록과 이전본 조회·복원 |
| `services/case_management/report_editor.py`, [report_diff.py](../../maeumnarae/services/case_management/report_diff.py) | 형식별 기준 번호, 필드와 안전한 본문 비교 |
| `views/journals/case_management/report_dialog.py`, `report_fields.py`, [report_autosave.py](../../maeumnarae/views/journals/case_management/report_autosave.py), [report_history.py](../../maeumnarae/views/journals/case_management/report_history.py) | 입력 사본, 지연·주기 저장과 상태, 복구·폐기, 회기 선택과 버전 비교·복원 |
| `tests/test_case_management.py`, `test_followups.py`, `test_report_screen.py`, `test_report_history.py`, `.gitignore`, `ARCHITECTURE.md`, `PROGRESS.md` | 과거 스키마 재현, 신규 검사 15건, 테스트 추적 허용과 구현 기록 |

### 10단계 검사 결과

- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2, SQLCipher 4.19.0 community에서 임시 DB와 합성 자료를 사용했다. 변경 전 전체 검사(`-q`)에서 87건 통과(76.654초), 최종 상단 명령(`-v`)으로 **102건 통과**(90.284초, 실패·오류·건너뜀 0건). 변경·신규 Python 파일 20개의 구문, 사례관리 문서의 내부 링크 200개와 `git diff --check`도 확인했다.
- 세 보고서의 두 형식에서 이전본·현재본과 복원본, 동일 값 재저장, 미입력·0·거짓 구분, 스크립트·링크 주소 제외, 회기 소유·삭제와 검색 제외를 확인했다. 동시에 두 쓰기 중 하나만 성공했고, 복구한 임시본의 이전 세션 쓰기와 중복 인계를 거부했다. 별도 프로세스에서 임시본 저장 직후 `os._exit`로 종료하고 다시 열어 정식 버전 생성 없이 임시본이 남는지 확인했다.
- 작성 화면에서 지연·연속 입력과 실행 취소, 저장 중 추가 입력과 정식 저장 대기, 실패 후 재시도, 잠금 뒤 콜백, 두 형식의 등록 전 복구, 등록 실패 롤백, 이전 창의 덮어쓰기 거절을 검사했다. 검사 중 개인 서식의 JSON 가져오기 누락과 제목만 남는 중복 임시본을 수정했다. 키 슬롯 DB 백업 검사는 독립 암호화 백업 경로로 교정했다.
- v16 직접 업그레이드와 전체·부분 두 형식의 복원, v17 전체·상담·개인 백업을 검사했다. 임시 DB에서 같은 내용의 임시저장 10회가 공유 쓰기 번호를 한 번만 증가시켰다. 한글 1만 자 본문의 합성 자료에서 전체 `.mnbak` 크기는 초기 403,008바이트, 현재본 1건과 이력 20건에서 1,087,041바이트, 임시본 1건 추가 후 1,115,713바이트였다.
- Playwright·Chrome 159에서 1366×768 및 390×750으로 한글 조합 입력, 임시저장 후 닫기·복구·폐기, 변경 사유와 관련 회기 선택, 구버전 열람·비교·복원, 다크 모드 항목별 비교를 확인했다. 임시저장한 합성 표식은 브라우저 `localStorage`에서 발견되지 않았다. 저장 경로는 기존 암호화 DB만 사용한다. 네이티브 웹뷰, Windows 패키지, 장시간 실사용과 외부 통신 전수 감시는 미검증이다.

## 9단계 구현과 검증

2026-12-21, 로컬 `main`의 `e401aeb` 위에 미커밋 상태로 있던 8단계 구현을 유지하고 이어서 작업했다. 앱 1.5.4와 의존성·배포 설정을 유지했다. **DB를 v15에서 v16으로 올렸다.** 운영 DB와 실제 학생·상담 자료를 사용하지 않았다.

### 추수 상담 사용 방법

1. 신규 종결보고서의 ‘향후 지원 및 추수 상담 계획’에서 작성 당시 실시 여부와 계획 문구를 남긴다. 보고서 저장·작성 완료로 일정이나 사례 상태가 바뀌지 않는다. 기존 서식과 자유서식에서도 상단 ‘추수 상담 관리’를 열 수 있다. 상담 일지의 ‘추수 상담’ 버튼으로도 같은 목록을 연다.
2. ‘추수 계획 추가’에서 확인할 내용·예정일·시각·분·상담 방법·알림·비고를 입력하고 ‘일정 저장’을 누른다. 여러 번 추가할 수 있다. 한국 날짜 기준 오늘부터 1주·2주·1개월·3개월 후 또는 직접 선택을 지원한다. 해당 월에 같은 날짜가 없으면 말일을 쓴다. 시작 시각은 오전 9시, 시간은 학교급별 기본값을 제안한다.
3. ‘수정·결과’에서 예정·완료·연기·취소와 결과를 관리한다. 연기 시 새 날짜를 직접 지정한다. 같은 사례의 기존 예약 또는 완료 일지를 연결할 수 있다. 진행 전 예약을 다른 일지로 교체하면 이전 예약은 취소로 남는다. 일지를 삭제하면 계획과 결과는 미연결 상태로 남고, 직접 다시 예약하거나 연결할 수 있다.
4. 홈의 ‘위젯 편집 → 위젯 추가 → 추수 상담’에서 위젯을 배치한다. 오늘보다 앞선 미완료와 오늘부터의 예정을 구분하며 누르면 일지를 연다. 완료·취소는 두 목록에서 제외한다. 기존 홈 배치는 유지한다.
5. 알림은 기본 꺼짐이다. 선택 시 예정일에 잠금 해제된 앱 창에서 학생·상담 정보 없이 안내한다. 위젯 설치 여부와 무관하다. 운영체제나 잠금화면 알림, 앱 종료 중 알림은 보내지 않는다. Google Calendar 연동은 기존 읽기 전용 구독만 지원한다. 구독을 켜도 로컬 일정은 전송하지 않는다.

### 9단계 변경 파일

아래 코드 경로는 `maeumnarae/` 기준이다. [일정·집계 규칙](ARCHITECTURE.md#추수-상담과-일정)과 [복원 범위](ARCHITECTURE.md#복원-범위)에 저장과 복원 동작을 기록했다.

| 변경 경로 | 구현 내용 |
|---|---|
| `core/case_schema.py`, `case_models.py`, `database.py` | 추수 계획 열, 요청 키 고유 인덱스, 날짜·방법 동기화 트리거와 v16 업그레이드 |
| `services/data_management/partial_backup.py`, `partial_backup_files.py`, `restore_source.py` | 이전 전체·부분 백업의 열과 기본값 처리 |
| `repositories/journals/followup_repo.py`, `counseling_repo.py`, `repositories/calendar/calendar_repo.py` | 한 트랜잭션에서 일지 연결·예약·수정, 중복 요청·동시 편집 방지, 일지·캘린더 표시 |
| `services/case_management/followups.py`, `closing.py`, `report_render.py` | 빠른 날짜 계산과 입력 검증, 종결 서식 v2의 추수 여부와 v1 호환 |
| `views/journals/counseling_view.py`, `case_management/followup_dialog.py`, `report_dialog.py`, `report_fields.py`, `closing_tools.py` | 사례·보고서 양쪽 진입, 계획 목록·수정·결과·일지 선택 |
| `repositories/home/home_repo.py`, `widgets/__init__.py`, `widgets/followups.py`, `views/shell/app_layout.py`, `followup_reminders.py` | 위젯 등록, 미완료 조회와 일지 이동, 앱 내 당일 알림 |
| [test_followups.py](../../tests/test_followups.py), [test_case_management.py](../../tests/test_case_management.py), [test_report_screen.py](../../tests/test_report_screen.py), [저장소 제외 규칙](../../.gitignore), [ARCHITECTURE.md](ARCHITECTURE.md), [PROGRESS.md](PROGRESS.md) | 신규 검사 12건, 과거 DB 재현 보완, 새 테스트 파일 추적 및 문서 갱신 |

### 9단계 검사 결과

- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2, 임시 SQLCipher DB에서 상단 전체 검사 명령을 실행했다. 스키마 변경 직후 기존 75건 통과(67.860초), 최종 **87건 통과**(79.147초, 실패·오류·건너뜀 0건).
- 기존 일반 상담 예약과 사용자 일정의 생성·조회·이동, 중복 이동 거절, 표시 설정과 사용자 캘린더 삭제를 확인했다. 추수 상담의 동시 요청, 저장 실패 시 롤백, 복수 계획, 월말·윤년·학년도 경계, 연기·완료·취소·일지 삭제, 다른 사례·학생 및 오래된 편집 거절, 완료 실적과 사례 상태를 검사했다.
- Google 구독 사본 보존과 저장 중 외부 호출 여부, 캘린더 이름 숨김, 알림 선택·중복·잠금, 홈 위젯의 구분과 일지 이동을 확인했다. v15 직접 업그레이드와 전체·부분 두 형식의 복원, v16 전체·상담 백업 적용 후 재진입과 중복 요청도 검사했다. 복원 테스트 작성 중 읽기 전용 후보에 쓰려던 부분과 안전 사본용 복구 정보가 없던 임시 대상을 수정했다. 구버전 앱은 v16 DB를 열 수 없다.
- Playwright·Chrome 159에서 1366×768 및 390×750으로 복수 계획 등록, 직접 날짜 선택기, 연기, 결과 기록과 완료 후 재열기를 확인했다. 다크 모드에서 홈 위젯 추가, 기한 지난 1건과 예정 2건, 익명 알림, 위젯에서 일지 열기와 기존 일지 연결을 확인했다. 네이티브 웹뷰와 Windows 패키지는 미검증이다.

## 8단계 구현과 검증

2026-12-21, 로컬 `main`의 `e401aeb`에서 변경 파일 없이 시작했다. 앱 1.5.4와 의존성·배포 설정을 유지했다. **DB는 v14에서 v15로 변경했다.** 운영 DB와 실제 학생·상담 자료를 사용하지 않았다.

### 종결보고서 사용과 보존

1. 상담 일지의 ‘종결 보고서’에서 작성한다. 기존 종결 HTML이 있으면 ‘종결보고서 서식’을 선택한다. 이미 저장한 `common.closing` 등 이전 항목별 정의는 그대로 연다. 상단 사례명은 실제 사례명이고 기본 정보의 사례명은 보고서에만 표시한다.
2. 신규 서식은 학생 정보와 현재 상담자, 사례명 및 집계값을 제안한다. 기간은 한국 시각 기준 첫 완료일부터 마지막 완료일까지다. 같은 학생·사례의 `completed` 일지만 회기와 시간에 더한다. 예약과 취소는 제외한다. 이전 명칭과 미입력 방법도 구분한다.
3. 교사 자문에는 학생·사례 키가 없다. ‘교사 자문 연결 관리’에서 관련 일지를 직접 연결하고 ‘진행 현황 다시 집계’에서 선택한 값을 반영한다. 연결과 해제는 즉시 저장된다. 연결된 완료 자문만 횟수로 센다. 검사는 사례와 연결된 검사만 한 번씩 표시한다. 두 종류 모두 개인상담 시간·회기와 분리한다.
4. 접수·사례개념화는 필요한 문구만 골라 끝에 추가한다. 등록 목표를 선택하면 개입·진행 과정과 주체·기준별 평가 행을 추가한다. 초기·최종 평가, 변화, 달성 여부, 근거와 그래프의 측정값을 수정할 수 있다. 전후 비교에는 기본 7개 항목과 추가 행이 있다. 종결 사유는 11개 중 복수 선택할 수 있다.
5. 다시 집계하면 변경 후보를 표시하고 직접 작성하거나 저장한 값은 보호한다. 기존 값을 교체하려면 해당 칸을 먼저 비운다. 저장·작성 완료는 보고서에만 적용한다. 사례 종결은 ‘상태 변경’에서 별도로 처리한다. 종결 후에도 수정할 수 있으며, 다시 열거나 미리볼 때 원자료를 자동으로 재조회해 본문이나 그래프를 바꾸지 않는다.

### 변경 파일

아래 코드 경로는 `maeumnarae/` 기준이다. [집계와 저장 계약](ARCHITECTURE.md#종결보고서와-집계)과 [복원 범위](ARCHITECTURE.md#복원-범위)에 판단 근거를 남겼다.

| 변경 경로 | 구현 내용 |
|---|---|
| `core/case_schema.py`, `core/case_models.py`, `core/database.py` | `case_consultations` 연결 표, 외래 키·중복 방지, 복원 검증과 업그레이드 |
| `services/data_management/backup_files.py`, `partial_backup.py`, `restore_source.py`, `repositories/shared/deletion_repo.py` | 구버전의 빈 연결 복원, 교체 건수 및 삭제 영향 안내 |
| `core/counseling_targets.py`, `views/journals/counseling_view.py`, `repositories/journals/closing_repo.py`, `case_reference_repo.py` | 일지와 대상 분류 공유, 사례 집계·자문 연결·표시 항목 발췌 |
| `services/case_management/closing.py`, `closing_render.py`, `report_render.py` | `school.closing` v1의 13개 절, `GoalHistory`를 이용한 평가 사본, 좌우 비교표와 변화 그래프 |
| `views/journals/case_management/closing_tools.py`, `report_dialog.py`, `report_fields.py`, `report_layout.py` | 선택 불러오기, 기존 값 보호, 날짜·횟수 검사, 입력과 미리보기 |
| [test_case_management.py](../../tests/test_case_management.py), [test_report_screen.py](../../tests/test_report_screen.py), [ARCHITECTURE.md](ARCHITECTURE.md), [PROGRESS.md](PROGRESS.md) | 신규 검사 8건, 이전 버전·백업 검사 보완 및 구현 기록 |

### 8단계 검사 결과

- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2와 임시 SQLCipher DB에서 `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v`를 실행했다. 변경 전 67건 통과(60.666초), 최종 **75건 통과**(68.107초, 실패·오류·건너뜀 0건). 중간 마이그레이션·백업 검사 13건 중 미래 버전을 15로 고정한 1건이 실패해 현재 버전보다 1 큰 값으로 수정하고 재검증했다.
- 같은 학생의 동명 사례, 다른 학생, 완료 0건, 미래 예약과 취소, 한국 날짜 경계, 방법·대상 명칭, 검사 중복 연결, 자문 연결 충돌·원본 삭제를 검사했다. 주체·척도 변경, 평가 없음·0점·미평가, 선택한 문구와 숨김 값, 다시 집계하는 동안 입력·원본 변경, 종결 실패·재개·재종결, 완료 후 원본 변경과 수정 이력을 확인했다.
- v14 직접 업그레이드 및 전체·상담 부분 복원, v15 전체·상담·개인 백업 왕복과 안전 사본에서 연결과 보고서 보존 범위를 확인했다. 구버전 앱은 v15 DB를 열 수 없다.
- Playwright·Chrome 159에서 합성 사례로 자문 연결, 재집계, 접수 문구 추가, 목표·평가 불러오기, 전후 비교, 미리보기와 작성 완료 후 재열기를 확인했다. 1366×768 및 390×750에서 비교 입력을 확인했고 좁은 화면의 본문 가로 넘침은 없었다. 다크 모드에서 미리보기와 완료 화면도 확인했다.
- 네이티브 웹뷰, Windows 패키지, 대량 이력의 장시간 편집은 미검증이다. 9단계 추수 예약 생성은 구현하지 않았다. 종결보고서에 적은 추수 계획은 보고서 본문으로만 보존한다.

## 7단계 구현과 검증

2026-12-21, 로컬 `main`의 `48d6670`에서 변경 파일 없이 시작했다. 앱 1.5.4, 의존성과 배포 설정은 유지했다. DB는 v13에서 v14로 올렸다. 운영 DB와 실제 상담 자료는 사용하지 않았다.

- [case_models.py](../../maeumnarae/core/case_models.py), [case_schema.py](../../maeumnarae/core/case_schema.py), [database.py](../../maeumnarae/core/database.py)에 목표 상태 6개와 평가 방식 5개, 개선 방향과 범위, 평가 주체·변화·개입·계획을 추가했다. 기준 사본과 기존 점수를 보존한다. 평가 이력이 있는 목표는 개별 삭제를 차단하고 종료할 수 있다.
- [restore_source.py](../../maeumnarae/services/data_management/restore_source.py), [partial_backup.py](../../maeumnarae/services/data_management/partial_backup.py), [partial_backup_files.py](../../maeumnarae/services/data_management/partial_backup_files.py)에 구버전 열과 기본값을 반영했다. v12·13 목표의 방식과 평가 주체는 추정하지 않는다. [마이그레이션과 복구](ARCHITECTURE.md#마이그레이션과-백업-호환성)를 참고한다.
- [case_data_repo.py](../../maeumnarae/repositories/journals/case_data_repo.py), [counseling_repo.py](../../maeumnarae/repositories/journals/counseling_repo.py)에서 일지와 변경된 평가를 한 트랜잭션으로 저장한다. [goals.py](../../maeumnarae/services/case_management/goals.py)와 [case_reference_repo.py](../../maeumnarae/repositories/journals/case_reference_repo.py)는 사례개념화·종결보고서에서 동일한 목표와 기록을 참조하도록 연결했다. 목표나 평가에서 보고서 본문과 사례 상태를 자동 변경하지 않는다.
- [counseling_view.py](../../maeumnarae/views/journals/counseling_view.py), [goal_dialog.py](../../maeumnarae/views/journals/case_management/goal_dialog.py), [goal_fields.py](../../maeumnarae/views/journals/case_management/goal_fields.py), [journal_goals.py](../../maeumnarae/views/journals/case_management/journal_goals.py)에 사례별 목표 관리와 일지의 선택 입력 영역을 추가했다. 사례개념화의 저장된 목표·계획 후보는 수동 검토용이다. 목표 영역을 펼치지 않거나 평가 없이도 일지를 저장할 수 있다. 평가 주체와 기준별로 초기·최근 값을 비교하며 수치는 내장 ECharts로 그린다. 점을 누르거나 기록 목록을 펼쳐 상세를 확인한다.
- [test_case_management.py](../../tests/test_case_management.py)에 신규 5건과 기존 마이그레이션·백업 검사 보완, [test_report_screen.py](../../tests/test_report_screen.py)에 신규 2건을 반영했다. v13 검색 인덱스가 있는 DB 업그레이드, v12 전체·부분 복원, v14 세 백업 영역, 점수 범위·0·미평가, 척도 변경과 삭제, 동시각 회기 번호, 일지 연결 해제, 저장 충돌 롤백, 복수 목표·평가 주체 재편집과 두 보고서 참조를 검사했다.
- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2, 임시 SQLCipher DB에서 상단 명령으로 변경 전 60건, 최종 **67건 모두 통과**했다(62.722초, 실패·오류·건너뜀 0건). 변경한 Python 파일의 구문, 두 문서의 내부 링크와 `git diff --check`를 확인했다.
- Playwright와 Chrome 159에서 합성 사례로 목표 생성, 회기 외 0점과 일지 4점 저장, 목표선과 초기·최근 비교, 척도 변경 뒤 달성 여부와 기존 평가의 분리, 미평가 구간과 그래프 점 상세를 확인했다. 1366×768과 390×750, 라이트·다크 모드에서 목표 창을 확인했다. 다크 모드 축 글자 대비를 개선했다. 네이티브 웹뷰, Windows 패키지, 대량 이력의 장시간 사용은 미검증이다.

## 6단계 구현과 검증

2026-12-21, 로컬 `main`의 `a138094` 기준. 중단 후 재개 시 진행 문서는 5단계까지였고 기존 파일 7개와 신규 파일 2개에 6단계 구현과 테스트가 있었다. 작업 트리와 대조해 이어서 검증했다. 앱 1.5.4, DB v13, 의존성과 배포 설정을 유지했다.

- [formulation.py](../../maeumnarae/services/case_management/formulation.py)에 `school.formulation` v1을 정의했다. 통합적 사례개념화·5P 모델·인지행동치료·인간중심 상담·해결중심 상담·정신역동적 접근·현실치료·자유 작성의 안내와 표시 조건을 선언했다. `goal_candidate`는 선택한 서식의 목표·계획 후보와 항목 ID만 반환한다.
- [report_dialog.py](../../maeumnarae/views/journals/case_management/report_dialog.py)와 [report_fields.py](../../maeumnarae/views/journals/case_management/report_fields.py)에서 접근별 입력과 공통 관찰·해석·상담 가설을 한 문서에 저장한다. 서식을 바꾸면 선택한 접근과 공통 항목만 미리보기와 삽입 대상에 표시한다. 자유 작성은 이 문서 안의 서식이다. 기존 HTML은 별도로 보관하고, 이미 저장된 `common.formulation`의 정의도 유지한다.
- [report_forms.py](../../maeumnarae/core/report_forms.py), [hypotheses.py](../../maeumnarae/views/journals/case_management/hypotheses.py), [report_render.py](../../maeumnarae/services/case_management/report_render.py)에 반복 가설 입력·검증·출력을 추가했다. 가설별 지지·불일치 기록, 추가 확인 사항, 검토일·수정일과 관련 자료를 보존한다. 인지행동치료의 핵심 신념과 정신역동적 접근의 방어기제 가설에도 같은 입력기를 쓴다. 가설과 근거는 전역 검색에서 제외한다.
- [case_reference_repo.py](../../maeumnarae/repositories/journals/case_reference_repo.py)와 [references.py](../../maeumnarae/views/journals/case_management/references.py)는 접수 면접의 표시 항목, 같은 사례의 일지, 연결한 학생·보호자 검사 결과를 제공한다. 접수 표는 제공자·출처·확인일을 행별로 표시한다. 검사 연결은 선택 즉시 사례에 저장하고 가설 연결과 본문 삽입은 보고서 저장 시 반영한다. 가설에서 연결을 해제해도 원본은 유지한다.
- 근거를 누르면 원본을 다시 조회한다. 수정, 삭제 또는 연결 해제, 조회 오류를 구분하며 이미 복사한 문장과 가설은 그대로 둔다. 접수는 문서 수정 번호를 비교하므로 다른 항목만 바뀌어도 변경으로 표시한다. [ARCHITECTURE.md](ARCHITECTURE.md#사례개념화와-근거-원본)에 저장·조회 계약과 구버전 제약을 기록했다.
- [test_report_screen.py](../../tests/test_report_screen.py)에 4건을 추가했다. 여덟 서식 전환·재개와 HTML 독립성, 가설별 연결·날짜·이력, 같은 학생의 다른 사례와 보호자 검사·번호 재사용·변경 후 연결 거절, 상담 부분 백업 복원 후보의 숨긴 근거를 검사했다. 운영 자료를 사용하지 않았다.
- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2, 임시 SQLCipher DB로 변경 전 56건이 통과했다. 첫 60건 실행에서는 복원 검사에 쓴 합성 문구가 서식 안내에도 있어 1건이 실패했다. 고유 표식으로 수정하고 상단 명령으로 재실행해 **60건 모두 통과**했다(57.995초, 실패·오류·건너뜀 0건). 변경된 Python 파일 9개의 구문·줄 끝 공백, 두 문서의 내부 링크와 `git diff --check`도 확인했다.
- Chrome 159와 Playwright로 합성 사례에서 5P 선택, 한글 가설 작성, 회기 연결, 저장·미리보기와 원본 열기를 확인했다. 1366×768과 390×750에서 상단·본문의 가로 넘침이 없었고 좁은 창에서 원본 패널이 열렸다. 라이트·다크 화면을 확인했다. 이후 서식 전환 시 근거 상태 재확인 등을 보완했다. 네이티브 웹뷰, 실제 한글 조합 중 전환과 Windows 패키지는 미검증이다.
- 도식, 자동 진단·가설 확정 기능은 구현하지 않았다. 7단계 이후 작업은 시작하지 않았다.

## 5단계 구현과 검증

2026-12-21, 로컬 `main`의 `a8c669a`에서 변경 파일 없이 시작했다. 앱 1.5.4와 DB v13을 유지했다.

- [intake.py](../../maeumnarae/services/case_management/intake.py)에 `school.intake` v1의 17개 섹션을 정의했다. 모두 선택 입력이며 치료 경험과 위기 정보는 미입력에서 시작한다. 없음·있음·미확인·응답하지 않음을 구분하고 자동 판정하지 않는다. 전역 검색은 주호소 내용만 허용했다.
- [counseling_view.py](../../maeumnarae/views/journals/counseling_view.py)에서 선택 학생을 전달한다. [report_dialog.py](../../maeumnarae/views/journals/case_management/report_dialog.py)는 신규 항목별 접수에만 이름과 학년도·학년·반·번호를 읽기 전용 `student_snapshot`으로 복사한다. 상단의 현재 학생과 구분하며 이전 HTML과 저장된 서식은 교체하지 않는다.
- [report_fields.py](../../maeumnarae/views/journals/case_management/report_fields.py)에서 간편 6개와 상세 17개 섹션의 표시 범위를 목차·참고자료 삽입 위치와 함께 바꾼다. 상세 값이 저장된 문서는 항목별 재개 시 상세로 표시한다. [ARCHITECTURE.md](ARCHITECTURE.md#기존-html과-새-보고서의-공존)에 보존 원칙을 반영했다.
- 후속 문서에서 `presenting_problem`, `client_expectations`, `initial_plan`, `strengths`, `protective_resources`, `support_network`, `initial_impression`, `future_plan` 등을 ID로 참조한다. `statements` 행은 제공자·주제·진술·출처·확인일을 함께 보존한다. 반복 표의 확인일과 동거 여부는 자유 입력이다.
- 합성 자료로 `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v` 55건 통과(54.375초). 안내 문구와 삽입 기본 위치를 보완하고 이전 공통 서식 수정 검사를 추가한 후 `TMPDIR=/private/tmp .venv/bin/python -B -m unittest tests.test_report_screen` [화면 검사](../../tests/test_report_screen.py) 13건 통과(6.111초). 두 실행 모두 실패·오류·건너뜀 0건. 전환·재개, 조건부 값 복원, 반복 행, 학생 이름 변경 후 최초 정보 유지, 기존 HTML 독립 저장과 사례명 수정을 확인했다. `git diff --check` 통과.
- 실제 웹뷰·두 테마, 캘린더에서 만든 동명 사례의 화면 진입, Windows 패키지는 이번 단계에서 직접 확인하지 않았다.

## 4단계 구현과 검증

2026-12-21, 로컬 `main`의 `191db47`에서 시작했다. 시작 시 변경 파일은 없었다. 앱 1.5.4, DB v13, 프로젝트 의존성과 배포 설정은 그대로다. 운영 DB와 실제 상담 자료는 사용하지 않았다. 제외 규칙이 있는 신규 테스트 경로만 `git add --intent-to-add --force tests/test_report_screen.py`로 표시했다.

| 변경 파일 | 구현 내용 |
|---|---|
| `maeumnarae/core/case_models.py`, `views/journals/case_progress.py` | 자유서식 상태를 유지하고 저장한 항목별 상태를 별도 배지로 표시 |
| `repositories/journals/case_repo.py`, `case_report_repo.py` | 사례명·신규 등록과 현재 문서의 원자적 저장, 학생·세션·사례와 수정 번호 검사, 저장한 번호 반환 |
| [case_reference_repo.py](../../maeumnarae/repositories/journals/case_reference_repo.py) | 사례별 목록과 상세 분리, 명시적 검사 연결 확인, 일지의 비공개 열 제외 |
| `services/case_management/report_editor.py`, `views/journals/case_management/report_fields.py` | 미등록 사례의 두 원본, 연속 저장, 반복 행을 포함한 미반영 입력 확인과 기존 HTML 도구 모음 |
| [report_dialog.py](../../maeumnarae/views/journals/case_management/report_dialog.py), [report_layout.py](../../maeumnarae/views/journals/case_management/report_layout.py), [references.py](../../maeumnarae/views/journals/case_management/references.py) | 상단 조작, 목차·초점 이동, 본문·미리보기, 접는 패널, 발췌문과 대상 확인 후 삽입 |
| `views/journals/counseling_view.py`, `views/shell/app_layout.py` | 세 진입점과 신규 상담 사례 연결, 중복 열기 방지, 선택과 미저장 일지·첨부 유지, 잠금 시 요청 무효화와 창 정리 |
| `tests/test_report_screen.py`, `docs/case-management/ARCHITECTURE.md`, `PROGRESS.md` | 합성 자료 회귀 검사, 구현 계약과 다음 작업 기록 |

- **작성** · 먼저 자유서식을 연다. 저장된 항목별 정의가 없을 때만 공통 본문 한 칸을 제공한다. 개별 보고서 항목은 만들지 않았다. ‘저장’은 사례명과 현재 형식만 저장하고 창을 유지한다. 본문 수정 시 기본값은 ‘작성 중’이며 상태 메뉴에서 바꿀 수 있다. ‘작성 완료’에서만 표시된 필수 항목을 검사한다. 두 형식은 독립적이고 종결 보고서와 사례 종결도 별개다.
- **참고자료** · 접수 면접·사례 개념화 보고서·일지·검사·목표·후속 조치를 선택하면 8건씩 조회한다. 후속 조치는 일지의 `follow_up`과 사례의 추수 계획을 포함한다. 학생별 검사 전체를 보여 주던 설계안을 변경해 현재 사례의 `case_evidence` 연결을 요구한다. 비공개 메모는 읽지 않는다. 삽입 시 연결과 본문을 다시 확인하고 지정한 일반 텍스트 또는 서식 입력칸 끝에 문구만 추가한다.
- **보존** · 두 형식과 제목의 미저장 내용을 표시하고 닫을 때 폐기를 확인한다. 브라우저 이탈에는 `beforeunload`를 사용한다. 입력 오류나 저장 충돌 시 작성 중인 내용을 유지한다. 충돌 후 닫으면 목록을 다시 읽는다. 같은 앱 프로세스의 다른 창에서 같은 문서를 동시에 열지 않도록 문서 키만 공유한다.

### 4단계 검사 결과

- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2와 임시 SQLCipher DB를 사용했다. 상단 전체 테스트 명령에서 변경 전 43건, 최종 **53건 통과**(신규 10건 포함, 53.505초), 실패·오류·건너뜀 0건이다.
- 신규 검사는 두 형식의 독립 저장, HTML 원문과 숨긴 값 보존, 0·거짓의 작성 표시, 필수 검사, 읽기 전용 서식, 취소, 오류와 재시도, 중복 열기·저장, 저장 중 추가 입력, 제목·신규 등록 롤백을 포함한다. 같은 학생의 다른 사례, 연결 없는 검사와 삭제된 검사, 비공개 열 제외, 지연 조회·페이지·삽입, 늦은 응답과 잠금 시 화면 정리도 확인했다.
- `git show 9675faa:tests/<파일명>`으로 과거 소스를 읽어 메모리에서 실행했다. `test_global_search.py` 8건과 `test_journal_templates.py` 15건은 원본 그대로, `test_case_loading.py` 4건은 2단계의 요약 조회와 상태 필드에 모의 객체만 맞췄다. **27건 통과**(14.704초), 실패·오류·건너뜀 0건이다.
- 임시 경로의 Playwright와 Chrome 159에서 합성 자료를 넣은 로컬 NiceGUI 화면을 확인했다. 1366×768 기본 글꼴에서 본문 영역은 792×656px이고 22px 글꼴에서도 상단 조작과 세 영역이 보였다. 960×700, 390×750에서 양쪽 패널이 접히고 상단과 본문에 가로 넘침이 없었다. 넓은 창에서 다시 펼친 패널이 창을 줄인 후 남던 문제를 수정하고 재검증했다. 라이트·다크 모드, 한글 문자열 입력, 미리보기, 닫기 취소, 키보드 Enter로 목차 이동과 초점, 연결 검사 문구 삽입, 저장과 작성 완료를 확인했다.
- **미검증과 다음 단계** · 실제 Windows·macOS 네이티브 웹뷰, 한글 입력기 조합 중 전환, 배포 패키지와 대량 자료 장시간 사용은 미검증이다. 자동 잠금이나 강제 종료 후의 미저장 내용 복구는 10단계 범위다. 이 단계에서 잠금은 화면을 정리하며 임시본을 쓰지 않는다.

## 3단계 구현과 검증

2026-12-21, 로컬 `main`의 `a13c64d`와 커밋 전 2단계 변경을 기준으로 작업했다. 기존 변경을 유지했고 앱 1.5.4, DB v13, 의존성 및 배포 설정을 바꾸지 않았다. `tests/` 제외 규칙 때문에 신규 검사 경로만 `git add --intent-to-add --force`로 표시했다. 내용은 스테이징하지 않았다.

| 변경 파일 | 구현 내용 |
|---|---|
| `maeumnarae/core/report_forms.py`, `case_models.py` | 섹션·항목·선택지·표 열과 12종 값 검증, 기본값과 연동 값, 표시 조건, 필수 검사, 평면·섹션 서식과 개인 서식의 직렬화 및 복원 |
| `maeumnarae/core/rich_text.py`, `views/journals/counseling_content.py`, `core/search_index.py` | 기존 nh3 정제·본문 추출 함수를 공통 모듈로 옮기고 기존 import 경로 유지. 보이는 검색 허용 항목의 값만 현재본 색인에 반영 |
| `maeumnarae/repositories/journals/case_report_repo.py` | 현재본의 정의 교체와 연동 값 수정 차단, 읽을 수 없는 원본의 덮어쓰기·삭제 방지와 오류 안내 |
| `maeumnarae/services/case_management/`의 `__init__.py`, `report_editor.py`, `report_render.py` | 자유서식과 항목식의 독립 편집, 전환 안내, 미리보기와 HTML 출력, 저장 입력·수정 번호 제공 |
| `maeumnarae/views/journals/case_management/`의 `__init__.py`, `report_fields.py` | NiceGUI 본문 컴포넌트, 조건 표시, 반복 행 추가·삭제와 입력 오류 시 전환 중단 |
| `tests/test_report_engine.py`, `docs/case-management/`의 세 문서 | 예제 서식과 합성 자료 검사, 구현 계약과 재개 지점 |

### 3단계 검사 결과

- macOS arm64, Python 3.14.7, NiceGUI 3.18.0, Pydantic 2.14.2, SQLCipher 4.19.0 community. 임시 DB와 합성 자료만 사용했다. 상단 전체 명령에서 변경 전 28건, 최종 43건 통과(신규 15건 포함, 50.848초). 실패·오류·건너뜀 0건.
- 신규 검사는 12종 입력과 순서·한글·개행·목록·표·링크, HTML 정제, 거짓·0·미입력, 길이와 바이트 경계, 잘못된 조건과 버전을 다룬다. 숨긴 항목은 DB와 이력에 남고 필수 검사·미리보기·검색에서 빠졌다. 선택을 되돌리면 값이 복원됐다.
- 세 종류를 독립 저장한 전후 기존 HTML·사례·연결 자료가 같았다. 제목만 수정, 취소, 동시 생성·수정, 개인 서식 변경·삭제 후 기존 문서 편집, 개인 서식 없는 상담 부분 복원 후보와 미지원 구조의 전체 복원 거부를 확인했다. NiceGUI 테스트 클라이언트로 입력 오류 시 편집기 유지, 모드 전환과 반복 행을 검사했다.
- `git show 9675faa:tests/<파일명>`으로 읽은 `test_global_search.py` 8건과 `test_journal_templates.py` 15건을 수정 없이 메모리에서 실행했다. 최종 23건 통과(14.175초), 실패·오류·건너뜀 0건.
- 변경된 Python 파일의 구문과 줄 끝 공백, 문서 3개의 표와 내부 링크 101개(제목 참조 19개 포함), `git diff --check`를 확인했다.
- 전체 작성 화면과 참고자료 패널, 세 보고서의 실제 기본 서식은 구현하지 않았다. 웹뷰 실기에서 한글 조합·붙여넣기·키보드·테마, Windows와 패키지, 대량 자료 성능은 미검증이다. 4단계에서는 [편집기 연결 순서](ARCHITECTURE.md#기존-html과-새-보고서의-공존)에 따라 저장·취소, 잠금·이탈과 늦은 응답을 처리한다.

## 2단계 구현과 검증

2026-12-21, 로컬 `main`의 `a13c64d` 기준. 재개할 때 기록은 1단계까지였고 작업 트리에는 상태 모델·저장소·화면과 신규 `case_progress.py`가 있었다. 실제 변경을 대조하고 검증을 이어갔다.

| 변경 파일 | 구현 내용 |
|---|---|
| `maeumnarae/core/case_models.py`, `case_schema.py`, `database.py` | v12의 상태 제약에 일시 중단이 없어 v13에서 상태 표만 다시 만들고 소유 관계 트리거를 복원한다. 백업 버전 목록에 v12를 유지한다. |
| `maeumnarae/repositories/journals/case_repo.py`, `case_data_repo.py`, `case_report_repo.py` | 학생별 요약 조회, 신규 등록과 문서별 본문·상태·이력의 원자적 저장, 수정 번호와 사례 식별 정보 확인 |
| `maeumnarae/views/journals/counseling_view.py`, `case_progress.py` | 기존 선택 목록에 배지와 회기 요약, 전체·진행 중·종결 필터, 상태 변경 대화상자와 문서별 작성 상태 선택 추가 |
| `tests/test_case_management.py`, `docs/case-management/PROGRESS.md` | 버전 기대값 조정, 신규 검사 6건과 진행 기록 |

- 상담 화면에서 새로 등록하면 접수로 시작한다. 기존·기본·이관 사례의 비어 있는 상태는 미지정으로 남긴다. 진행 중으로 처음 변경할 때 시작일이 없으면 한국 날짜로 기록한다. 종결 시 종결일을 기록하고 추수 관리로 바꾸면 유지한다. 진행 중으로 재개하면 종결일을 비운다. 남은 예약 수를 표시하고 예약과 일지는 변경하지 않는다.
- 접수 면접·사례 개념화·종결 보고서의 미작성·작성 중·작성 완료를 교사가 개별 선택한다. 기존 상태 없는 문서는 미지정으로 보여 주며 본문에서 의미를 추정하지 않는다. 종결 보고서를 저장해도 사례 상태는 유지한다.
- 목록은 `CaseRepository.summaries` 한 문장으로 조회한다. 완료 회기의 수와 가장 최근 시작 시각만 상담 실적에 사용하며 날짜는 한국 시간으로 표시한다. 선택한 보고서 본문은 편집기를 열 때 읽는다. 일지 저장·삭제와 상태 변경 뒤 선택과 편집 내용을 유지하며 요약을 다시 읽는다.

### 2단계 검사 결과

- 위 전체 테스트 명령으로 변경 전 22건, 최종 28건 통과. 실패·오류·건너뜀 0건. 임시 SQLCipher DB에서 v12 업그레이드와 전체·상담 부분 백업 복원 후보, 동시 변경과 재개, 문서별 상태와 종결 분리, 예약·취소 제외 및 한국 날짜 경계, NiceGUI 필터와 미저장 일지 보호를 확인했다. 사례 10개에서 SQL 추적으로 목록 조회 1회와 본문 열 제외를 확인했다.
- `9675faa`의 `tests/test_case_loading.py`를 임시 경로에서 현재 요약 조회 메서드와 상태 필드에 맞게 모의 객체만 조정해 실행했다. 상담·특별교육 선택 유지, 재시도, 늦은 응답, 편집 이탈 4건 통과. `git diff --check` 통과.
- 운영 DB를 사용하지 않았다. Windows와 macOS 실기 웹뷰, 라이트·다크 테마의 시각 배치, 배포 패키지와 대량 자료 성능은 검증하지 않았다. 3단계 공통 보고서 엔진은 시작하지 않았다.

## 1단계 구현과 검증

### 구현 범위와 변경 파일

2026-12-20, 로컬 `main`의 `dc6e27a`에서 시작했다. 세 문서는 이미 Git 변경 목록에 있었고 테스트 소스는 없었다. `PLAN.md`는 변경하지 않았다. 새 테스트는 기존 제외 규칙 때문에 해당 경로만 `git add --intent-to-add --force`로 표시했다. 파일 내용은 스테이징하지 않았고 의존성·배포 설정·앱 버전은 유지했다.

| 경로 | 변경 내용 |
|---|---|
| `maeumnarae/core/database.py`, `case_schema.py`, `case_models.py` | v12 DDL과 모델. 신규·업그레이드 경로 공유, 외래 키·소유 관계, 버전 및 JSON 검증 |
| `maeumnarae/core/search_index.py`, `backup_keys.py` | 사례 현재본 검색과 트리거, 독립 백업의 v9~12 허용 목록 |
| `maeumnarae/repositories/journals/case_repo.py`, `case_data_repo.py`, `case_report_repo.py` | 기존 자유서식 변경 이력, 사례별 저장소, 문서·임시본·개인 서식 저장 |
| `maeumnarae/repositories/shared/deletion_repo.py` | 상담 사례·학생 삭제 범위 설명. 새 자식은 외래 키로 정리 |
| `maeumnarae/services/data_management/partial_backup.py`, `partial_backup_files.py`, `restore_source.py` | 개인 서식과 상담 영역 분리, 버전별 허용 표, 구형 빈 영역 보완, 복원 행 검증 |
| `maeumnarae/services/data_management/backup_files.py`, `database_maintenance.py`, `recovery_check.py` | 교체 자료·건수, 인수인계 시 빈 서식 정리, 외부 점검 기록에서 요약 제외 |
| `tests/test_case_management.py`, `docs/case-management/ARCHITECTURE.md`, `docs/case-management/PROGRESS.md` | 합성 자료로 자동 검증하고 실제 저장·호환 규칙과 결과 기록 |

기존 `counseling_cases`와 세 HTML 열은 그대로 두었다. 새 표 아홉 개는 요청한 자료의 소유 관계와 보존 기간에 맞춰 나눴다. 항목식 보고서의 원본은 작성 당시 서식 정의와 값을 담은 JSON 하나다. 자유서식은 기존 열을 계속 읽는다. 검색은 현재 문서의 검색 허용 항목과 목표·평가에 한정해 확장했다. 이력·임시본은 검색에서 제외한다. 사례 상태, 작성 상태, 시작·종결일은 마이그레이션으로 채우지 않는다.

### 실행 결과

macOS arm64, 저장소 `.venv`의 Python 3.14.7, NiceGUI 3.18.0, SQLCipher 4.19.0 community에서 지정한 임시 경로와 합성 자료만 사용했다.

| 검사 | 실행 방법 및 결과 |
|---|---|
| 변경 전 보존 기준 | v11에서 보존 테스트 1건 통과. 학생 2명·사례 3건·회기 3건·검사 2건·첨부·축어록·녹음을 사용했다. 인덱스가 있는 키 슬롯 DB와 인덱스가 없는 비밀번호 DB, 전체·상담·개인 백업 8개를 변경 전에 생성했다. |
| 신규 자동 검사 | `TMPDIR=/private/tmp .venv/bin/python -B -m unittest discover -s tests -v`에서 22건 발견, 22건 통과, 실패·오류·건너뜀 0건, 40.489초. 마이그레이션 5건, 저장소 11건, 백업·복원 6건이다. |
| 변경 전 DB와 백업 | DB 두 개에서 기존 8개 표의 모든 행이 업그레이드 전후 일치했다. v11의 전체·상담·개인 `.mnbak` 3개, 전체 `.db` 1개와 형식 2·3의 영역별 `.db` 4개를 각각 새 대상에 적용했다. 8개 모두 교체·보존 범위, 재개방, 검색, 삭제와 외래 키 검사를 통과했다. v12의 일반 전체·부분 `.db` 5개도 복원 후보의 새 자료를 대조했다. |
| 선별 회귀 | `git show 9675faa:tests/<파일명>`으로 읽은 소스를 메모리에서 `unittest`로 실행했다. 기존 58건에 `test_live_database.LiveDatabaseTests` 13건, `test_database_reset.ResetTests` 8건, `test_independent_backup.IndependentBackupTests` 10건을 추가했다. 최종 89건 발견, 89건 통과, 실패·오류·건너뜀 0건, 81.288초. 아래의 구버전 합성 조건을 적용했다. |
| 키 슬롯 | `TMPDIR=/private/tmp .venv/bin/python -B main.py --verify-distribution keyslots --verification-report <임시 경로>/keyslots.json`에서 `passed`, `frozen=false`. 임시 DB 키 교체·복구·재접속 성공 |
| 정적 검사 | 문서 상대 링크와 제목 참조, 변경된 Python 파일의 구문, `git diff --check`를 확인했다. |

**검사 중 교정한 점** · 최초 58건 중 과거 백업 모사 3건에서 하위 검사 오류 17개가 발생했다. 당시 테스트는 실행 중인 앱 스키마에서 과거 열만 제외하므로 v12 전용 표까지 옛 백업에 들어갔다. 과거 전체 백업의 표 목록과 부분 백업의 JSON·목록에서 `CASE_TABLES`를 제외하고, 키 슬롯 v9 모사도 기존 65개 DDL로 시작했다. 앱의 버전 검증은 유지했다. 새 테스트는 구버전 표·행 주입, 최신 필수 표 누락, 잘못된 JSON·버전·소유 연결을 거절하는지 확인한다. 합성 초기 DB의 심리검사 기본 키와 복원 대상의 복구 키 설정도 보완했다.

**보존 및 복구** · v1~10은 과거 열 구성을 합성했고 v11은 변경 전 DDL과 실험용 백업을 사용했다. DDL 실패로 버전·자료·기존 인덱스가 돌아온 뒤 재시도했다. 부분 복원 도중 강제 실패 시 검색과 기존 자료가 유지됐다. 새 자료를 포함한 안전 백업, 전체 초기화 후 최초 복원, 인수인계·상담 초기화의 경계도 확인했다.

**남은 범위** · 실제 과거 설치본 전수, Windows 및 패키징 실행, 화면 수동 검증, 대규모 장시간 성능은 확인하지 않았다. 기존 HTML 편집기의 동시 수정 안내, 상태 전이, 임시본 자동 저장·복구 화면, 평가 척도별 범위와 이력 정리 정책은 구현하지 않았다. 앱의 기존 백업 한도와 잠금 절차를 유지한다.

## 0단계 분석 기록

- **기준** · `ghchoi48/HeartWings`의 로컬 `main`에서 시작했다. 분석 중 HEAD가 `43a8e47`에서 `dc6e27a`로 바뀌었다. 두 커밋의 차이는 `maeumnarae/core/program_info.py`의 버전 변경뿐이다. 최종 분석 기준은 `dc6e27a`, 앱 1.5.4, 스키마 11이다.
- **문서 관리** · 현재 `docs/`에는 추적 중인 문서가 없었다. 과거 `1cc472b^:docs/security/keyslots/`의 계획·설계·진행 기록처럼 한국어 Markdown, 상대 링크, 단계별 검증과 현재 재개 지점을 사용했다. `.gitignore`의 `/docs/*` 규칙이 이 새 폴더를 제외한다. `git add --intent-to-add --force`로 세 경로만 변경 목록에 표시했다. 문서 내용은 스테이징하지 않았고 제외 규칙은 유지했다.
- **테스트 관리** · `43a8e47`에서 `tests/*.py` 28개가 삭제됐다. 편집기에 열려 있었던 `test_year_preparation_review.py`도 현재 소스 트리에 없다. 남은 캐시는 테스트 소스로 보지 않는다. 삭제한 파일을 복구하거나 새 테스트 파일을 추가하지 않았다.
- **핵심 판단** · 사례·일지·검사·축어록의 소유 범위가 다르다. 세 기존 HTML은 편집 가능한 원본으로 남긴다. 상태는 별도 행, 신규 보고서는 종류별 별도 현재본, 추수 예약은 기존 회기와 표시 정보로 나누는 안을 제시했다. [데이터 구조](ARCHITECTURE.md#사례-데이터-구조)에서 단계별로 검토한다.

### 실제 검증 결과

macOS arm64, 저장소 `.venv`의 Python 3.14.7, NiceGUI 3.18.0, SQLCipher 4.19.0 환경에서 확인했다. 운영 DB와 실제 상담 자료는 사용하지 않았다.

| 검사 | 방법과 결과 |
|---|---|
| 현재 테스트 탐색 | `.venv/bin/python -B -m unittest discover -s tests -q` → 0건, 종료 코드 5. 현재 트리의 전체 회귀 결과는 없다. |
| 삭제 전 테스트 선별 | `9675faa`의 아래 여섯 파일에서 테스트를 읽어 현재 앱 코드로 실행했다. 첫 실행에서 18개 오류가 발생했다. macOS 기본 임시 경로의 `/var` 심볼릭 링크가 경로 안전 검사에서 거부되는 것을 확인했다. `TMPDIR=/private/tmp`로 같은 58건을 재실행해 58건 통과, 57.343초, 종료 코드 0. |
| 추가 사례 검사 | 별도 파일을 만들지 않고 표준 입력으로 작성한 `unittest` 7건을 임시 키 슬롯 SQLCipher DB에서 실행했다. 7건 통과, 8.502초, 종료 코드 0. 아래 일곱 항목을 확인했다. |
| 문서 검사 | 메모리에서 `unittest` 6건 통과. 단계 0~15의 제목·순서·상태, 상대 링크 82개(제목 참조 12개 포함), 표 14개와 Markdown 형식, 코드 버전·검색 매핑, 과거 테스트 수, 세 문서 외 변경과 스테이징 여부를 검사했다. `git diff --check` 통과. |

**선별 회귀 구성** · `git show 9675faa:tests/<파일명>`으로 읽은 소스를 메모리 모듈로 로드했다. 파일 전체는 `unittest.defaultTestLoader.loadTestsFromModule`, 지정한 클래스는 `loadTestsFromNames`로 묶었다. 삭제 직전 테스트 구조를 참조할 때도 현재 코드와 다른 부분을 먼저 확인한다.

| 파일명 | 실행 범위 | 통과 |
|---|---|---:|
| `test_case_loading.py` | 전체. 선택 유지·재시도·늦은 조회·편집 이탈 | 4 |
| `test_journal_list.py` | `PaginationTest`, `JournalListTest`. 사례별 요약·소유 관계·페이지·검사 편집 | 11 |
| `test_global_search.py` | 전체. 한글 검색·비밀 메모 제외·잠금·인덱스 복구 | 8 |
| `test_fullcalendar.py` | 전체. 표시 정보·캐시·예약 행 이동 | 4 |
| `test_journal_templates.py` | 전체. HWPX·PDF·미리보기·취소·초기화 | 15 |
| `test_backup_restore.py` | `RestoreTests`. 구형 구조·전체·부분·최초 복원과 실패 처리 | 16 |

**추가 검사 7건의 재현 조건** · 공통으로 임시 폴더에 키 슬롯 DB를 만들고 합성 학생 두 명, 세 HTML이 있는 사례, 비밀 메모·첨부·축어록·녹음이 있는 완료 회기 한 건을 넣었다. 각 검사는 새 자료에서 시작했다.

1. **HTML** · 세 열을 하나씩 수정하고 다른 두 원문, 최초 작성자와 생성 시각을 비교했다. 공백 보존, 허용하지 않은 열과 다른 학생의 수정 거부도 확인했다.
2. **소유 관계** · NULL 사례, 다른 학생의 사례와 일지 연결, 사례 학생 변경을 DB가 거절했다.
3. **예약** · 사례가 있을 때 선택 누락 거절, 없을 때 기본 생성, 명시적 선택과 저장소 직접 호출의 첫 사례 선택을 확인했다. `calendar_events`에는 중복 행이 생기지 않았다.
4. **검색** · 세 본문의 짧고 긴 검색어, 수정 후 이전 결과 제거, 재구축, 비밀 메모 제외와 잠금 후 접근 거부를 확인했다.
5. **삭제** · 사례 삭제 시 일지·첨부와 사례 검색 결과가 사라졌다. 학생별 심리검사와 연결 해제된 축어록·녹음은 유지됐으며 외래 키 오류가 없었다.
6. **출력** · 학생별 PDF 조회 스냅샷의 한국 시각과 회기 번호를 확인했다. 사례 세 본문, 비밀 메모, 발화, 첨부파일명이 포함되지 않았다.
7. **백업 왕복** · `.mnbak` 전체·상담/학교·개인 백업을 서로 다른 대상에 적용했다. 대상 사례 유지 또는 원본 사례 교체, 연결 자료 수, 안전 사본 생성, 세션 무효화, 파생 인덱스 제외와 재검색, 외래 키를 확인했다.

### 0단계 종료 당시 미해결 사항과 1단계 첫 작업

- **테스트 기반** · [빌드 가이드](../../BUILDING.md#테스트)의 `unittest` 방식으로 1단계에 필요한 테스트부터 새로 작성한다. `tests/`도 허용 목록 방식이므로 새 테스트 경로가 Git에 나타나는지 확인한다. 과거 전체 테스트를 일괄 복구하지 않는다. 기존 예시는 `git show 9675faa:tests/test_backup_restore.py`와 `git show 9675faa:tests/test_global_search.py`로 확인할 수 있다.
- **버전 결정** · 12는 후보 값이다. 첫 구현 직전 `core/database.py`, `core/backup_keys.py`, `services/data_management/restore_source.py`, `partial_backup_files.py`에서 11이 빠지지 않는지 확인한다. 형식 1·2와 3의 구형 입력을 다루는 코드가 다르다. `partial_backup.py`와 `restore_staging.py`까지 같은 변경에서 검증한다.
- **먼저 실패시킬 조건** · v11에 없는 새 필수 표 때문에 과거 백업이 거절되는 경우, 최신 백업에서 필수 표가 누락돼도 복원이 진행되는 경우, 이전 상담 백업의 ID에 대상의 새 자료가 잘못 붙는 경우를 서로 다른 테스트로 둔다.
- **후속 결정** · 상태 전이와 종결 사례에 대한 새 예약, 평가 척도, 이력 보존량, 개인 서식의 허용 범위, 도식·AI·PDF에 노출할 항목은 해당 단계에서 검토한다. 자동 보존 기간이나 성능 목표값을 임의로 확정하지 않았다.
- **미검증** · 신규 스키마나 기능, 실제 과거 설치본 전수, Windows 실기, 배포 패키지, 두 테마의 웹뷰 화면, 실제 모델 추론과 녹음 인식, 장시간 성능 및 외부 통신 감시는 이번 검사 범위에 포함하지 않았다.

## 후속 세션 기록 방식

상단 재개 지점과 단계별 현황표를 먼저 갱신한다. 각 단계 아래에 날짜·기준 커밋·앱/DB 버전, 구현 범위와 설계 변경 이유, 실제 변경 파일, 실행 명령과 통과·실패·건너뜀 수, 데이터 보존 결과, 미검증 사항 및 다음 작업을 남긴다. 실패를 재현할 때 필요한 조건은 합성 값으로만 설명한다.
