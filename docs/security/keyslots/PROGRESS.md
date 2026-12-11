# 진행 기록

## 현재 재개 지점

**Phase 07 검토 및 Windows 검증 완료 범위 기록 · 배포와 기본 전환 보류** (2026-12-12). [최종 보고서](FINAL_REPORT.md), [시험표](TEST_MATRIX.md), [교직원 안내](USER_GUIDE.md), [릴리스 초안](RELEASE_NOTES_DRAFT.md)을 함께 확인한다.

- 07-1~2. 현재 작업 트리에서 세션 키 해제, 구형 변경 검증, 과거 폴더만 남은 경우의 신규 생성 차단, 설치 제거 시 쌍 보존을 수정했다. 합성 신규·기존 사용자·인수인계·손상 통합 시험을 추가했다. Windows 전체 회귀 95개 통과(136.239초, 종료 0).
- 07-3~4. scripts/measure_keyslots.py로 녹음 64MiB와 첨부 8MiB를 측정했다. 기본 GUI 빌드는 init.tcl 부재로 실패했다. 시작 이미지 제외 검증 빌드와 CLI, Inno Setup 컴파일은 성공했다. 동결 GUI의 임시 생성·교체·개방과 CLI 대화형 생성·개방을 확인했다.
- 07-5~7. 라이선스 고지·README·사용자 문서·릴리스 초안·최종 보고서를 작성하고 복원·비밀번호 안내와 다크 모드 제목을 수정했다. Chrome 화면 자동화와 개발자 검토를 진행했다. 실제 교직원 시험과 독립 보안 감사는 미실행이다.
- **다음 재개 지점은 07-2 기존 사용자 전환과 07-4 실설치 검증이다.** 구형 변환은 비공개 내부 경로에서만 확인했다. 실제 구형 설치본, 기본 Windows 빌드, 업데이트·재설치 전후 DB와 키 파일 보존, macOS·저사양 기기·정전·현장 검증이 남아 있다. 운영 자료를 사용하지 않는다. 원격 push와 Release는 수행하지 않았다.

## Phase 06-B 종료 시점

**Phase 06-B 구현 완료 · 다음은 Phase 07-1.** 2026-12-12. Windows 전체 회귀 91개 통과(104.747초, 종료 코드 0). 기존 미커밋 변경을 보존했다. [시험표](TEST_MATRIX.md)의 06-B와 [설계](DESIGN.md)의 중단 복구 절차를 먼저 읽는다.

- 06-B-1. core/key_rotation.py, core/live_database.py에서 임대 공유 클라이언트를 확인하고 이전 쌍을 검증한 뒤 신규 세대와 SQLCipher 파일을 게시한다. tests/test_key_rotation.py와 .gitignore 추가. 임시 합성 DB에서 구 DEK 직접 사용 실패, 새 자격 개방, 자료·백업 유지와 강제 종료 후 재개를 확인했다.
- 06-B-2. views/settings/recovery_settings_view.py, application.py, scripts/check_keyslot_ui.py에서 일반 변경과 상세 설정의 교체를 구분했다. 재인증, 복구 파일 재선택, 코드 입력, 동의 후 교체하고 다시 로그인한다. 375×667 라이트·다크, 키보드와 NiceGUI 교체 흐름을 확인했다.
- 06-B-3. DESIGN, DECISIONS, COMPATIBILITY, THREAT_MODEL, IMPLEMENTATION_PLAN과 화면에 보존·정리 범위와 호환 정책을 반영했다. 이전 쌍은 당시 자격으로 열린다. 과거 자료나 강제 종료 후 남은 임시 폴더를 임의 삭제하지 않는다.
- 07-1에서 PyInstaller GUI/CLI에 동적 가져오기 모듈과 SQLCipher·cryptography 네이티브 의존성이 포함되는지, 라이선스와 동결 앱에서 합성 DB 생성·교체·중단 재개를 확인한다. 실사용 DB를 사용하지 않는다. 구형 DB 전환, 정전, macOS, 배포본은 미검증이다. 기본 전환과 배포는 보류한다.

## Phase 06-A 종료 시점

**Phase 06-A 구현 완료 · 다음은 Phase 06-B(미착수).** 2026-12-12. Windows 전체 회귀 86개 통과(116.484초, 종료 코드 0). 운영 DB 키 순환·변환은 구현하지 않았다. 기존 미커밋 변경을 보존했다.

- [결정 기록](DECISIONS.md)의 복원 자격과 유출 범위, [시험표](TEST_MATRIX.md)의 회귀 결과와 미검증 범위를 먼저 확인한다. 자동·복원 전 백업은 .mnbak로 만들고 백업마다 DEK를 새로 발급한다. 키 슬롯 DB는 당시 운영 복구 키, 구형 DB는 당시 비밀번호로 연다. 수동 백업 정책은 유지한다.
- core/key_manager.py·backup_keys.py에서 루트와 슬롯을 처리한다. services/data_management의 database_maintenance → independent_backup이 공통 생성 경로다. automatic_backup·external_backup·backup_catalog가 예약과 복제·정리를 담당한다. backup_files._safety_backup은 변경 전 실제 복원 준비까지 재검증한다. tests/test_automatic_protection.py와 tests/test_backup_restore.py를 함께 실행한다.
- Phase 06-B에서 다음 사용자 지정 범위를 먼저 확인한다. 키 순환을 다룬다면 기존 db_id·세대·슬롯 바인딩, 이전 복구 키로 열리는 사본의 보존, 새 보호 정보 검증 및 중단 후 복귀 조건부터 검토한다. 자동 백업을 운영 쌍의 원자적 롤백 수단으로 간주하지 않는다.

## Phase 05 종료 시점

**Phase 05 완료 · 다음은 Phase 06(미착수).** 2026-12-12, main 1510217과 Phase 04 미커밋 변경을 유지했다. 작업 시작 시 AGENTS.md는 발견되지 않았다. 최종 전체 회귀 79개와 Chrome 6조합 통과. 실제 상담 자료와 사용자 DB를 사용하지 않았다. 커밋·push·배포는 하지 않았다.

- 신규 수동 백업은 `manual_enabled`에 따라 키 슬롯 DB에서만 활성화했다. 구형 DB 기본 생성과 자동·외장 보관은 기존 형식 유지. 전역 `RELEASED=False`. 두 형식 모두 복원·점검 가능하며 첫 설치 복원은 신규 쌍을 사용한다. 자격 정책은 [결정 기록](DECISIONS.md), 한계와 실패 이력은 [시험표](TEST_MATRIX.md)를 따른다.
- 변경 경로는 core의 database·live_database·secure_upload·upload_limits, data_management의 restore_source·restore_staging·backup_files·backup_container·partial_backup(_files)·database_maintenance·recovery_check·independent_backup·backup_catalog·automatic_backup·external_backup이다. 화면은 backup_restore_view·independent_backup_view·backup_history_view·onboarding_view다. .gitignore와 scripts/check_keyslot_ui.py, tests의 test_backup_restore·test_backup_container·test_independent_backup·test_live_database를 함께 확인한다.
- **Phase 06 시작 제안**은 최초 계획 중 남은 06-3의 전체·상담·인수인계 초기화 범위 조사다. 합성 DB로 세 경로의 변경·보존 영역과 transcripts/audio 연결을 먼저 고정하고 안전 사본을 실제 복원해 본다. 다음 사용자 지정 범위를 우선한다. 기존 운영 DB 변환, 실제 DEK 교체, 자동·외장 보관 정책, 물리적 다른 PC·구형 설치본 및 정전 검증은 별도 미완료 항목이다.

## Phase 05 · 신규 복원 및 기존 백업 호환성

- 05-6 종료. 전체 회귀 79개 통과(90.681초). scripts/check_keyslot_ui.py의 백업 4개·복원 2개 조합 통과. 설정·최초 설정 화면과 서비스·테스트 파일 변경은 상단 요약 및 TEST_MATRIX 참조. Phase 06은 미착수.

- 05-6 검수. 첫 전체 회귀에서 최초 설정 업로드 선택과 후속 화면 초기화 오류 발생. test_live_database.py에서 복구 파일 입력을 지정하고 수신 완료를 기다리도록 수정했다. backup_restore_view.py의 포커스도 작업 종료 시점으로 옮겼다. 관련 3개와 Chrome 복원 2조합 통과. 전체 회귀 재실행 중.

- 05-6 중간. 화면·목록·점검 및 첫 설치 연결, 부분 행 형식·순서 검사. NiceGUI 종단 간과 Chrome 복원 검수, 구형 열 구성 및 오류 시험 통과. 자동 백업은 기존 정책 유지. 다음 전체 회귀 및 활성화 판단.

- 05-5. restore_staging.py·live_database.py의 신뢰 DDL 재구성과 현재 자격으로 데이터 교체 또는 신규 쌍 게시, backup_files.py와 기존 두 bytes API 통합. 안전 백업도 재검사한다. 목록·다운로드·복구 점검 서비스와 test_backup_restore.py 보완. 다음 05-6 UI·통합 시험.

- 05-4. backup_files.py·restore_staging.py·test_backup_restore.py에서 임시 난수 키 검증 DB, 안전 백업, 부분 교체 트랜잭션·무결성 검사 및 세션 만료 연결. 2개 통과. 다음 05-5 전체 복원·첫 설치.

- 05-3. restore_source.open_source와 test_backup_restore.py에서 백업 전용 자격 분리 시험 통과. 다음 05-4 부분 복원.

- 05-2. restore_source.py에 허용 테이블·열 및 앱 소유 트리거·인덱스 검사 추가. test_backup_container.py 10개 및 test_backup_restore.py 2개 통과. 다음 05-3 자격 분리.

- 05-1. 1510217 및 미커밋 Phase 04 변경 10개 보존. restore_source.py, database.py, backup_container.py, upload_limits.py, secure_upload.py, .gitignore, test_backup_restore.py에 읽기 전용 형식 판정과 업로드 상한 분리. 6형식 판정 통과. 다음 05-2 구조 검증.

2026-12-12 Windows 개발 가상환경. 합성 임시 파일만 사용. 시험 약식 명령은 `python -m unittest discover -s tests -p test_backup_restore.py -v` 뒤의 필터다.

## Phase 04 종료 당시 기록

**Phase 04 완료 · 다음은 Phase 05 신규 복원(미착수).** 2026-12-12 Windows 개발 환경에서 독립 전체·부분 수동 백업 회귀 포함 64개 통과(49.805초), Chrome 백업 화면 4개 조합 통과. `RELEASED=False` 유지. 기존 DB 변환과 실제 운영 키 교체, 자동·안전 백업 변경은 이번 범위 밖이다. push·배포 없음.

다음 세션은 [호환성 정책](COMPATIBILITY.md)의 Phase 05 시작점을 따른다. `backup_container.inspect`의 제한 파서·인증 경계를 검토하고 외부 전체·부분 payload의 신뢰 스키마 판정과 거부 시험부터 시작한다. 신규 형식 실패 시 레거시로 재시도하지 않는다. 자체 생성물 확인만으로 운영 DB에 적용하지 않는다. 부분 복원 시 운영 비밀번호와 복구 키를 유지한다.

## Phase 04 작업 이력

2026-12-12 재개 시 main 1510217, status와 diff HEAD는 깨끗했고 AGENTS.md는 발견되지 않았다. 04-1~5 구현과 시험, 화면 검사 스크립트가 이미 커밋되어 있었다.

- 04-6 종료. backup_container.py의 고정 중앙 디렉터리 길이·ZIP64 사전 거부를 DESIGN.md와 맞췄다. test_backup_container.py 추가 1개와 전체 회귀, compileall, git diff --check 통과. 실제 512MiB 정상 파일 전체 처리·정전·타 플랫폼은 미검증이다. 명령·환경과 실패 이력은 [시험표](TEST_MATRIX.md) 참조.

- 04-6 최초 확인. 기존 미기록 시험 4개와 Chrome 백업 화면 4개 조합 통과. NiceGUI 작업 중단 시 반환값 처리와 화면 재개방, 저장 경계 추가 검증 및 최종 회귀가 남았다. 임시 합성 자료만 사용했다.
- 04-6 저장·화면 검수. independent_backup_view.py에서 작업 중단 시 저장 성공 오표시와 미완성 다운로드 전달을 차단했다. 추가 설정 접기와 복구 키 보관 안내, independent_backup.py의 최종 저장 문구를 보완했다. test_independent_backup.py 추가 2개 및 강화한 scripts/check_keyslot_ui.py 백업 4조합 통과. 다음은 컨테이너 한도 확인과 전체 회귀다.

- 04-1~02 완료. backup_keys.py와 backup_container.py에 별도 백업 문맥/AAD·슬롯/manifest MAC, ZIP_STORED 제한 파서, 암호화 내부 메타데이터 대조 구현. test_backup_container.py 5개 통과(1.758초). 독립 비밀번호/복구 키로 재개방하고 운영 슬롯 입력·과다 KDF·메타데이터/암호문 변조를 거부했다. 다음 04-3 전체 논리 복사 및 04-4 v3 스트림 연결.

- 04-3~04 완료. independent_backup.py의 전체 논리 복사와 partial_backup_files.py의 선택적 독립 DEK 출력을 연결했다. 기존 부분 추출 함수·분류·행/녹음 한도는 유지했다. 시험 6개 통과(6.794초). 전체 복사 초기 시험에서 작성자 스냅샷 트리거가 이력 값을 바꿔 대조 실패했고, 앱 소유 트리거를 행 복사 후 생성하여 수정했다. 전체 행·BLOB·sequence, 부분 분류·오디오, 운영/백업2개 교차 키 거부를 확인했다. 다음 04-5 비공개 UI.

- 04-5 구현·동작 시험 완료. IndependentBackupView를 RELEASED=False 아래 기존 백업 버튼에 연결했다. 기본 데이터/비밀번호/저장과 펼침 설정의 재사용·복구 키, 비밀 입력 삭제·재확인, 원자 저장 후에만 로컬 완료, 다운로드 요청과 완료 구분을 구현했다. 전용 시험 9개 통과(9.329초): UI 성공/실패·기본 미노출과 WAL·첨부 보존 포함. 다음 04-6 브라우저 검수·추가 장애/한도 시험 및 최종 회귀.

## Phase 03 종료 당시 기록

**Phase 03 완료.** 03-6 및 최종 회귀: `python -m unittest discover -s tests -q` **43개 통과(32.519초)**, 브라우저 검수 6개 조합 통과. 현재 세션은 여기서 종료하며 후속 구현을 시작하지 않는다.

이번 세션의 Phase 03은 사용자 지정 순서인 비밀번호 변경·복구 수단 관리다. 기존 DB 변환 초안은 미검증이다. 최초 계획의 번호와 현재 순서 차이는 IMPLEMENTATION_PLAN 및 DECISIONS에 명시했다.

- 03-6 화면 검수 완료(2026-12-11 KST). 시작 HEAD는 5eb7a9b, main의 status와 diff HEAD는 깨끗했다. 저장소와 상위 경로에서 AGENTS.md는 발견되지 않았다. 03-1~5의 서비스·Database 분기·로그인/설정 호출과 시험을 대조하고 마지막 검증 지점부터 재개했다. password_settings_view.py와 recovery_settings_view.py에 첫 입력 포커스·진행 안내·파일 선택 영역 폭을 보완했다. 실제 Chrome에서 취소 후 재개방 시 이전 비밀번호가 다시 나타나는 문제를 발견해 빈 입력값을 브라우저에 명시적으로 다시 보내도록 수정했다. scripts/check_keyslot_ui.py를 추가했고 .gitignore에 추적 예외를 넣었다. 작은 화면·테마 6개 조합과 재개방 입력 삭제가 통과했다. test_slot_management.py의 파일 선택기는 열린 대화상자로 한정하고 수신 완료를 기다리도록 수정했다. 상세 명령·실패 이력·환경 한계는 TEST_MATRIX 참조.

다음 시작 작업은 **기존 DB 변환의 구형 스키마 fixture·읽기 전용 판정**(최초 계획 03-1)이다. 후속 Phase 번호는 계획의 현재 순서 안내를 따른다. 실제 DEK 교체는 미구현이며 현재 완료 범위에 포함하지 않는다. 운영 데이터·실제 비밀은 읽지 않았고 임시 합성 DB만 사용했다. 일반 설치 기본 전환, push 및 배포는 하지 않았다.

- 03-5. test_slot_management.py에서 서비스 시험 7개와 NiceGUI의 취소·완료 입력 삭제, 보관 확인, 재설정 시험을 실행했다. 동시 변경 두 요청 중 한 건만 성공했고 게시 전/후 중단에서 내부 행이 가리키는 파일로만 열렸다. 다음은 03-6 화면 검수다.

- 03-4. application.py 로그인과 settings의 비밀번호·복구 다이얼로그, 최초 설정의 건너뛰기 안내를 연결했다. NiceGUI의 기존 최초 설정·복구 로그인 회귀 1개와 compileall 통과. 새 화면의 동작 시험은 03-5에서 수행한다.

- 03-3. 복구 키로 현재 DB를 확인한 뒤 새 비밀번호를 설정한다. 운영 파일이 누락되면 저장한 복구 파일과 코드로 DB 내부 식별자·복구 수단 ID를 대조한다. 두 경로로 재설정 후 새 비밀번호 재개방 통과. 다음은 03-4 화면 연결이다.

- 03-2. slot_management.py에서 현재 비밀번호로 파일 내보내기·발급·재발급·제거를 승인한다. 후보는 저장한 복구 파일과 코드로 DB를 확인한 뒤 게시한다. 임시 DB의 발급·확인·재발급·제거 스모크 통과. 다음은 03-3 분실 재설정이다.

- 03-1. database.py와 slot_management.py에 재인증, 비밀번호 재포장, 내부 행과 다음 파일의 일치 확인 및 게시를 연결했다. Windows 임시 DB 스모크에서 변경 전후 DEK 일치, 이전 비밀번호 거부, 새 비밀번호 재개방 통과. 다음은 03-2 복구 키 관리다.

이번 작업 시작 시 main은 eecf3a3이며 git diff HEAD는 비어 있었다. 저장소에서 AGENTS.md는 발견되지 않아 KEY_SLOT_WORKFLOW.md를 따랐다. 아래 Phase 00·01 종료 시점의 안내는 이력이다.

## Phase 02 세션

- 02-4 완료. application.py와 cli.py가 파일 쌍 판정·OS 잠금을 공유한다. 새 형식 생성은 GUI와 CLI 모두 `--keyslots --db <시험 경로>`로 선택한다. 기존 쌍은 옵션 없이도 열린다. 구형 DB는 기본 실행에서 기존 비밀번호로 연다. 최초 설정·로그인·자동 잠금·클라이언트 종료와 복구 파일 확인을 시험했다. 최종 결과와 환경 범위는 [시험표](TEST_MATRIX.md)에 기록했다.
- 키 슬롯 세션은 비밀번호와 비밀번호 파생 백업 자격을 보관하지 않는다. 초기화와 기존 방식의 백업·복원은 합성 시험 DB의 쌍을 손상시키지 않도록 차단한다. 전체 운영 전환은 07-4에서 결정한다.

- 02-3 완료. live_database.py의 기존 게시 루틴에 선택적 복구 파일 재입력 및 후보 DB 재개방을 연결했다. 잘못된 자료는 고정 게시 경로에 진입하기 전에 거부한다. 신규 경로에서 구형 파일 변환과 구형 변환 저널 재개를 차단했다. 전용 시험 5개 통과. 다음은 02-4 GUI·CLI·자동 잠금이다.

- 02-2 완료. eecf3a3에는 내부 제어 행과 공유 OS 임대가 이미 있었지만 전용 시험은 없었다. database.py의 재연결 검사에 스키마 버전을 추가했다. test_live_database.py에서 내부 행 불일치와 두 클라이언트·별도 프로세스의 잠금을 확인했다. 다음은 02-3 신규 쌍 게시와 복구 자료 확인이다.

- 02-1 완료. 기존 미커밋 Phase 00/01 변경을 보존했다. core/database.py에 raw DEK 연결과 구형 백업 자격 경계를 추가하고 database_maintenance, backup_files, partial_backup, partial_backup_files의 직접 _password 참조를 제거했다. compileall 통과, 기존 단위 시험 13개 통과. 다음은 신규 쌍 게시다.

## Phase 00 조사 이력

기준일 2026-12-11 KST. 조사 기준 main, ac41ca88a739baaaa4ca3230d5f556a69af48c6f. 시작 시 git status는 깨끗했고 git diff HEAD 및 기존 keyslots 문서가 없었다.

| 하위 작업 | 완료 내용과 변경 파일 | 확인 |
|---|---|---|
| 00-1 | [설계](DESIGN.md)의 호출부 목록, [호환성](COMPATIBILITY.md)의 형식·범위·설치 조사 | 추적 소스 검색 및 호출부 대조. unittest 발견 0건 |
| 00-2 | [설계](DESIGN.md), [결정](DECISIONS.md)에 슬롯·복구 파일·중단 복구 확정 | Windows 임시 SQLCipher 파일 실험 통과 |
| 00-3 | [위협 모델](THREAT_MODEL.md)에 자산, 경계, 오프라인 한계와 통제 연결 | 서비스 및 화면 경로와 정적 대조 |
| 00-4 | 설계와 호환성 문서에 백업 키 배포, 컨테이너, 안전 사본, 구버전 복원 정책 확정 | 현재 v1~3 판독 조건과 키 분리 실험 대조 |
| 00-5 | [단계 계획](IMPLEMENTATION_PLAN.md), [검증 기록](TEST_MATRIX.md), [공통 규칙](KEY_SLOT_WORKFLOW.md), 이 기록 작성. 루트 .gitignore에 문서 경로 예외 추가 | 테스트 명령과 실제 결과는 검증 기록 참조 |

## Phase 00 종료 당시 재개 위치

Phase 00 설계 완료. 다음 지정 세션은 **01-1**에서 시작한다. 현재 HEAD와 diff를 확인하고 Windows/macOS 대상 Python의 cryptography Argon2id 및 SQLCipher 지원을 검사한다. 01-2에서 고정 형식과 부정 테스트를 먼저 작성한다. 현재 사용자에게 제공되는 기능은 기존 비밀번호 방식이다.

## Phase 01 종료 당시 재개 위치

Phase 01 완료. 시작 상태는 ac41ca88 및 미커밋 Phase 00 문서와 .gitignore였다. 다음 지정 세션은 **02-1**에서 raw/legacy 연결과 세션 핸들을 구현한다. 이번 작업에서는 Database와 UI를 연결하지 않았다.

| 하위 작업 | 변경 파일과 검증 |
|---|---|
| 01-1 | requirements/base.txt, resources/licenses/manifest.json, THIRD_PARTY_NOTICES.md, libraries/cryptography-bsd.txt. 공식 wheel 설치 후 pip check 통과. cffi·pycparser는 기존 환경에서 재사용했다. 최초 기본 pip 조회 실패 후 공식 PyPI 설치 성공 |
| 01-2 | maeumnarae/core/key_manager.py에 난수·Base32 체크섬·Argon2id·HKDF·AES-GCM·AAD 구현. Windows 프로필 비용 비교 및 공개 벡터 검증 |
| 01-3 | 같은 모듈에 구조/MAC 검사, 슬롯 변경·삭제, 복구 파일, 파일 단독 원자 게시 구현. 파일의 ID·세대·revision은 실제 DB 내부 행과 대조해야 한다 |
| 01-4 | tests/test_key_manager.py, .gitignore, DESIGN·DECISIONS·COMPATIBILITY·PROGRESS·TEST_MATRIX 갱신. 실행 결과와 미검증 환경은 [시험표](TEST_MATRIX.md)의 Phase 01 참조 |

남은 검증은 저사양 학교 PC·macOS 실행, Intel Mac 배포 전략, 동결 배포본 네이티브 라이선스, DB/파일 쌍의 정전 복구다. 공개된 문서를 잠금 권한으로 취급하지 않는다. 원자 파일 교체는 반드시 대상 DB의 잠금과 게시 저널 아래에서 수행한다. 운영 데이터 경로는 사용하지 않았다.

구형 설치본의 실물 호환성도 미검증이다. 기존 앱이 동시에 열린 상태, 공간 부족, 이전 세대만 남은 상태에서는 원본을 보존한다. 업데이트 전 복구 가능한 사본 및 새 복구 자료 확인이 필수다.
