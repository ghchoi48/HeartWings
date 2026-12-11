# 진행 기록

## Phase 02 세션

- 02-1 완료. 기존 미커밋 Phase 00/01 변경을 보존했다. core/database.py에 raw DEK 연결과 구형 백업 자격 경계를 추가하고 database_maintenance, backup_files, partial_backup, partial_backup_files의 직접 _password 참조를 제거했다. compileall 통과, 기존 단위 시험 13개 통과. 다음은 신규 쌍 게시다.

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

## 현재 진행 및 재개 위치

Phase 01 완료. 시작 상태는 ac41ca88 및 미커밋 Phase 00 문서와 .gitignore였다. 다음 지정 세션은 **02-1**에서 raw/legacy 연결과 세션 핸들을 구현한다. 이번 작업에서는 Database와 UI를 연결하지 않았다.

| 하위 작업 | 변경 파일과 검증 |
|---|---|
| 01-1 | requirements/base.txt, resources/licenses/manifest.json, THIRD_PARTY_NOTICES.md, libraries/cryptography-bsd.txt. 공식 wheel 설치 후 pip check 통과. cffi·pycparser는 기존 환경에서 재사용했다. 최초 기본 pip 조회 실패 후 공식 PyPI 설치 성공 |
| 01-2 | maeumnarae/core/key_manager.py에 난수·Base32 체크섬·Argon2id·HKDF·AES-GCM·AAD 구현. Windows 프로필 비용 비교 및 공개 벡터 검증 |
| 01-3 | 같은 모듈에 구조/MAC 검사, 슬롯 변경·삭제, 복구 파일, 파일 단독 원자 게시 구현. 파일의 ID·세대·revision은 실제 DB 내부 행과 대조해야 한다 |
| 01-4 | tests/test_key_manager.py, .gitignore, DESIGN·DECISIONS·COMPATIBILITY·PROGRESS·TEST_MATRIX 갱신. 실행 결과와 미검증 환경은 [시험표](TEST_MATRIX.md)의 Phase 01 참조 |

남은 검증은 저사양 학교 PC·macOS 실행, Intel Mac 배포 전략, 동결 배포본 네이티브 라이선스, DB/파일 쌍의 정전 복구다. 공개된 문서를 잠금 권한으로 취급하지 않는다. 원자 파일 교체는 반드시 대상 DB의 잠금과 게시 저널 아래에서 수행한다. 운영 데이터 경로는 사용하지 않았다.

구형 설치본의 실물 호환성도 미검증이다. 기존 앱이 동시에 열린 상태, 공간 부족, 이전 세대만 남은 상태에서는 원본을 보존한다. 업데이트 전 복구 가능한 사본 및 새 복구 자료 확인이 필수다.
