# 진행 기록

## 현재 재개 지점

이번 세션의 Phase 03은 사용자 지정 순서인 비밀번호 변경·복구 수단 관리다. 기존 DB 변환 초안은 미검증이다.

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
