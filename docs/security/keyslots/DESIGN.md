# 운영 키와 백업 키 설계

## Phase 06-B 운영 키 교체 · 2026-12-12

1. 키 슬롯 DB에서만 현재 비밀번호를 확인한다. 프로세스 임대와 경로 잠금 아래 다른 활성 클라이언트, 미완료 게시, SQLite 사용 중 상태를 거부한다. 체크포인트 후 배타적으로 무결성·외래 키와 여유 공간(DB 두 벌 + 32 MiB)을 검사한다.
2. 같은 볼륨의 비공개 작업 폴더에 암호화된 previous.db와 previous.db.keyslots.json을 만들고 원본 해시와 비교한다. 현재 비밀번호로 사본을 다시 열어 검증한다. 기존 복구 슬롯이 없어도 가능하다.
3. db_id를 유지하고 generation을 1 증가시킨다. revision은 1로 시작한다. 새 난수 32바이트, 새 비밀번호, 새 복구 키 및 자동 백업용 보호 정보를 생성한다. 저장한 복구 파일과 재입력한 코드, 새 비밀번호가 같은 키를 복원해야 한다. 확인 중에는 잠금을 풀고, 적용 직전에 재인증과 세션·바인딩·원본 및 사본 해시 검사를 반복한다.
4. 새 키를 적용한 SQLCipher 연결에 페이지를 복사한다. 스키마와 모든 행을 대조하고 내부 바인딩만 갱신한다. 복구 자료로 다시 열어 검사한 뒤 Phase 02 manifest에 previous_slots 해시를 추가해 게시한다.
5. .key-update 게시 전에는 기존 쌍이 유효하다. 게시 시 기존 세션을 무효화하고 키 참조를 해제한다. 이후에는 새 자격으로만 재개한다. 두 파일을 한 번에 바꾸는 파일시스템 연산은 없다. 경로 잠금과 OS 임대 아래 각 파일을 원자적으로 교체하고, 재시작 시 해시·세대·내부 행과 무결성을 검증하여 중간 상태를 앱에 노출하지 않는다. 불일치는 자동 초기화나 구세대 복귀 없이 중단한다.
6. 검증한 저널을 DB 이름 뒤에 .before-rotation-과 작업 UUID가 붙은 폴더로 옮긴다. 변경 전 상태가 필요하면 보존 폴더 전체를 별도 위치에 복사하고 그 안의 previous.db를 당시 비밀번호로 연다. 현재 DB 위에 덮어쓰지 않는다.

## Phase 05 복원 계약 · 2026-12-12

이 절과 DECISIONS의 Phase 05 항목이 아래 초기 설계 및 이전 단계의 상태 설명보다 우선한다.

1. `backup_files.prepare_restore`는 명시적 입력 사본과 대상 경로·존재·세대·쓰기 번호·키 바인딩 및 DB/WAL 파일 상태를 사용한다. 확장자는 파일 선택 힌트다. `restore_source.open_source`는 ZIP 로컬 헤더 또는 끝 레코드를 발견하면 제한된 컨테이너 파서만 호출한다. 다른 입력은 구형 파일 한도·페이지 정렬과 당시 비밀번호를 검사한다. 두 경로 모두 실제 SQLCipher 개방과 내부 테이블 검사가 필요하다.
2. 사본은 읽기 전용·immutable 연결에서 trusted_schema를 끄고 query_only를 적용한다. 신규 파일은 슬롯·manifest 인증, 암호문 해시, 암호화 내부 문맥과 실제 형식·종류·버전을 대조한다. 외부 뷰·가상 테이블·숨은 열·알 수 없는 테이블과 앱 정의 이외의 트리거·명시 인덱스를 거부한다. 외부 테이블의 SQL 문자열을 재실행하지 않는다. 전체는 버전별 허용 열 이름으로 읽고, 부분은 기존 분류와 v1~3 판독기를 사용한다.
3. `restore_staging`은 매번 별도 32바이트 난수 키로 앱 스키마를 구성한다. 전체는 열별 바인딩, 과거 학적·녹음 열 변환, 작성자와 시퀀스 보존을 적용한다. 부분은 학교 설정 분리, 영역별 교체, 캘린더 ID 재배정과 녹음 복사를 따른다. 제약·FK·무결성 확인 뒤 요약과 후보 해시를 단일 사용 계획에 담는다. 업로드 자격은 계획에 저장하지 않는다.
4. 확인 후 대상 잠금과 변경 여부를 검사한다. 기존 대상은 전체 안전 사본을 게시하고 같은 복원 사전 검사로 재개방한다. 후보 해시와 쓰기 번호를 재확인하고 최종 적용 중 취소를 차단한다. 부분은 현재 DB 트랜잭션에서 교체와 무결성 검사를 마친 뒤 커밋한다. 전체는 정규화된 후보만 대상 자격으로 다시 복사하고 현재 바인딩을 넣어 재개방한다. WAL 체크포인트와 DELETE 저널 확인 후 같은 볼륨에서 교체한다. 슬롯 파일은 바꾸지 않는다. 빈 대상은 새 키와 새 비밀번호로 기존 신규 쌍 게시 저널을 사용한다.
5. 성공 시 공유 세대를 올리고 세션과 인쇄 자료를 무효화한다. 실패·취소 시 임시 후보를 닫고 게시된 안전 사본을 남긴다. 기존 bytes API와 복구 점검도 같은 사전 검사 경로를 사용한다. 복원 전 백업 및 신규 설치의 자격 정책은 DECISIONS 참조.

상태는 Phase 00 확정 설계다. 실행 결과는 [검증 기록](TEST_MATRIX.md), 기존 파일 판정은 [호환성 정책](COMPATIBILITY.md)을 따른다.

## 현재 코드 지도

줄 번호는 [진행 기록](PROGRESS.md)의 리비전을 기준으로 한다. 다음은 추적 Python 소스에서 확인한 직접 참조 전체다. 경로의 공통 접두어는 maeumnarae/이며 서비스 파일은 services/data_management/ 아래에 있다.

| 파일 | Database 생성 줄 | _password 접근 줄과 용도 |
|---|---|---|
| core/database.py | 634 변경 후 재개방 | 536 저장, 552·556 잠금, 563 연결 키, 605 해제, 611·613 재인증, 641·644 실패/성공 갱신, 730·776 신규 검증 |
| application.py, cli.py | 각각 334 잠금 해제, 19 초기화/확인 | 없음 |
| views/shell/onboarding_view.py | 98 최초 복원용 임시 문맥, 217 새 DB | 없음 |
| database_maintenance.py | 124 스냅샷, 182 검증, 236 복원 후보 | 36·61·80·256 세션 무효화, 124·182 비밀번호 재사용 |
| backup_files.py | 84 업로드 사본, 125·147 정규화 후보 | 213 적용 후 해제 |
| partial_backup.py | 228 v2 출력, 256 입력, 260 스테이징 | 228 키 재사용, 277 무효화 |
| partial_backup_files.py | 38 v3 출력 | 38 키 재사용 |

현재 명시적인 PRAGMA key는 core/database.py:564, rekey는 626이다. _connect는 sqlcipher3.dbapi2를 동적으로 로드한 뒤 연결마다 비밀번호 적용, cipher_version, sqlite_master 실제 읽기, FK 활성화, temp_store=MEMORY를 수행한다. 작업별 연결을 열고 읽기 BEGIN/쓰기 BEGIN IMMEDIATE 후 커밋 또는 롤백하고 닫는다. resolve/normcase 경로별 WeakValueDictionary에 RLock과 세대·쓰기 카운터를 공유한다. lock()은 해당 인스턴스의 참조를 지운다. 초기화·복원 등은 세대를 올려 다른 창을 만료시킨다. 이 카운터는 디스크의 키 세대가 아니다.

application.py:51은 파일 존재 여부로 최초 실행을 판정한다. 로그인은 initialize_app_database로 이어지므로 현재의 열기 자체가 쓰기를 수반할 수 있다. 초기 설정은 학교 정보 및 온보딩 단계를 DB에 기록한다. UI는 127.0.0.1의 NiceGUI와 데스크톱 webview를 사용한다. views/shell/auto_lock.py는 클라이언트별 유휴 잠금을, views/settings/password_settings_view.py는 현재/새 비밀번호 확인 후 change_password를 호출한다. 현재 변경은 EXCLUSIVE 모드에서 rekey 후 새 연결로 확인한다. init_db.py의 CLI도 동일한 신규·기존 판정과 복구 규칙에 편입한다.

core/database.py:726 initialize는 신설 시 최신 DDL, 기존 1~5와 6~8은 버전별 변환, FK 검사 후 user_version=9를 기록한다. 현재 버전에서도 학교 캘린더 캐시를 보완한다. database_maintenance.initialize_app_database는 별도 app_db_version을 기록한다. views/settings/database_settings_view.py의 세 초기화 버튼은 각각 전체 파일 삭제, 인수인계, 상담 데이터 초기화를 호출한다. 인수인계는 위젯/할 일·Google 구독·custom 캘린더·NEIS 인증키를 비우고 상담교사 이름을 교체한다. 상담 초기화는 명시된 명부·상담 테이블과 상담 일정·이관 정보를 지운다. transcripts와 transcript_audio는 삭제 목록에 없고 일부 참조는 ON DELETE SET NULL이다. 실제 보존 결과를 합성 데이터로 고정한 뒤 범위 변경은 별도 결정한다. 전체 삭제는 현재 WAL 체크포인트와 DELETE 저널 전환 후 unlink한다. 세 경로 자체에는 선행 안전 백업이 없다.

## 파일과 신뢰 관계

각 운영 DB 경로 P 옆에 P.keyslots.json을 둔다. 최초에 secrets.token_bytes(32)로 운영 DEK와 별개의 복구 비밀 R을 각각 생성한다. db_id와 slot_id는 CSPRNG UUIDv4, key_generation과 slot_revision은 1부터 증가하는 63비트 양수다. 스키마의 user_version, 슬롯 format_version=1, 백업 container_version=1 및 부분 데이터 버전은 별개다. 운영 DB 내부 앱 전용 단일 행에 db_id, key_generation, slot_revision, 현재 슬롯 파일 해시를 저장한다. 이 제어 행은 부분 백업 테이블 계산에서 명시적으로 제외하고 전체 백업도 앱 소유 데이터만 새 DB로 옮긴다.

- 슬롯 파일 필드는 format_version, purpose=live, db_id, key_generation, slot_revision, slots, backup_context, mac이다. 운영 슬롯은 password 한 개가 필수이고 recovery는 선택 사항이다. 배열 순서는 password, recovery다. 복구 슬롯이 없으면 backup_context는 null이며 복구 파일도 발급할 수 없다. 슬롯에 slot_id, type, kdf, params, salt, nonce, wrapped_dek를 둔다. raw DEK·R·비밀번호는 직렬화하지 않는다.
- v1 인코딩은 정해진 ASCII 키와 값, 정수, 배열 및 객체만 쓴 UTF-8 JSON이다. 중복 키, 미지 필드/버전, BOM, 실수, 과다 깊이(8 초과), 비정규 정수/범위, 초과 길이를 거부한다. 서명·해시는 정렬 키, 공백 없음, ASCII JSON으로 재직렬화한 바이트 기준이다. 이진 필드는 패딩 없는 base64url로 재인코딩 일치와 길이를 검사한다. 전체 슬롯 문서는 최대 64 KiB다.
- 비밀번호는 기존 UTF-8 입력을 정규화·자르지 않고 유지한다. 마이그레이션에서는 짧은 기존 비밀번호도 인증에 허용하며 홈 진입 전에 다른 비밀번호로 한 번 변경해야 한다. 신규/변경 시 8자 이상을 기본 정책으로 삼고 긴 문구 및 붙여넣기를 허용한다. 기존 입력과 새 정책 검사를 분리한다. KEK는 cryptography의 Argon2id v19, salt 16바이트, 출력 32바이트다. v1 읽기/쓰기 허용 프로필은 정확히 m=65536 KiB, t=3, p=1 하나다. KDF 전에 형식·프로필·슬롯 개수를 검사하고 프로세스당 한 작업만 실행한다. 성능 근거 없이 하향하지 않는다.
- 복구 키는 R 32바이트를 그룹화한 Base32 문자열로 표시한다. 입력은 구분자와 대소문자만 정규화하고 정확히 32바이트로 복호화한다. 복구 KEK는 HKDF-SHA256(R, 슬롯별 무작위 16바이트 salt, 용도 구분 info) 32바이트다. 각 wrap은 새 slot_id, 새 salt로 새 KEK를 한 번만 사용하고 12바이트 무작위 nonce로 AESGCM.encrypt한다. 재시도는 재발급하거나 이미 만든 암호문을 그대로 게시한다. 동일 KEK 재암호화를 허용하지 않는다. tag 포함 wrapped_dek 길이는 48바이트다.
- AAD는 purpose, format_version, db_id, key_generation, slot_id, type, 알고리즘 식별자·파라미터·salt·nonce의 정규 객체다. 목록 전체와 revision은 DEK에서 HKDF-SHA256(info=hw/live/metadata/v1, salt=db_id 바이트)로 분리한 HMAC-SHA256 키로 mac 필드 제외 전부를 인증한다. HKDF의 각 용도에 고유한 고정 ASCII info를 등록한다. DB 행에는 mac 포함 문서 SHA-256을 둔다. 열 때 슬롯 태그 → 파일 MAC → raw key로 페이지 읽기 → 내부 행 대조 순으로 확인한다. 정상 세션 발행 전에는 DB 초기화나 업그레이드를 호출하지 않는다.
- 정상 세션은 주어진 DB에 한한 DEK 핸들과 세대만 소유한다. 비밀번호·R·파생 KEK는 인증 후 참조를 놓는다. 연결 시 라이브러리에 32바이트만 허용하고 내부 hex 변환으로 SQLCipher raw literal을 만든다. 추적 콜백, SQL 덤프, 비밀 포함 예외 체인, 입력값 영속화 금지. 운영·백업·레거시 비밀번호 연결 생성자를 분리한다. 잘못된 키로 기존 파일을 열 때 생성 모드나 평문 폴백을 사용하지 않는다.

### SQLCipher 입력 계약

신규 연결의 첫 명령은 `PRAGMA key = "x'<64 hex>'"`이다. 문자열 비밀번호 경로와 혼용하지 않는다. SQLCipher가 기본 암호화 헤더의 첫 16바이트에 파일별 salt를 관리한다. 슬롯 KDF salt와 독립적이다. 96 hex는 32바이트 키와 명시적 16바이트 salt를 합치는 별도 형식이다. v1은 기본 암호화 헤더와 64 hex를 사용한다. key 명령 성공만으로 인증하지 않고 실제 페이지를 읽는다. Windows 로컬 버전과 두 형식 검증 결과는 [검증 기록](TEST_MATRIX.md)에 있다. [SQLCipher 공식 API](https://www.zetetic.net/sqlcipher/sqlcipher-api/) · [SQLCipher 파일 설계](https://www.zetetic.net/sqlcipher/design/)

### 키 관리 파일 분실과 복구

R만으로 임의의 운영 DEK를 재생성할 수 없다. 발급 시 사용자가 R을 따로 보관하고 별도 복구 파일을 저장한다. 파일에는 복구 슬롯 전체와 db_id, 세대, 형식, purpose 및 복구 슬롯 검증에 필요한 AAD 필드를 담는다. R이나 비밀번호 슬롯은 넣지 않는다. 복구 파일과 R로 DEK를 풀고 기존 DB를 읽기 전용으로 열어 내부 ID·세대와 현재 유효한 recovery slot_id를 확인한다(내부 행에 이 ID도 저장). 이 경로는 정상 로그인과 구별되는 명시적인 복구 절차다. 현재 슬롯 파일이 있으면 같은 조건으로 R만 입력해 재설정할 수 있다. 잃어버린 슬롯 파일과 복구 파일이 모두 없으면 R만으로는 운영 파일 복구가 불가능하다. 별도로 검증된 백업에서 복원한다.

비밀번호 변경/분실 재설정은 현재 비밀번호 또는 R로 재인증하고 새 비밀번호 슬롯, 파일 MAC과 DB 내부 행만 교체한다. DEK 및 복구 슬롯은 유지한다. 파일 분실 시 R에서 백업 문맥을 다시 유도한다. R 재발급은 새 복구 슬롯·복구 파일·백업 문맥을 함께 만들고 이전 복구 slot_id를 만료시킨다. 과거 메타데이터가 유출된 상황에서는 예전 자격으로 같은 DEK를 얻을 수 있으므로 **실제 키 교체**를 제공한다. 교체 시 새 DEK/세대, 현재 또는 새 비밀번호로 새 슬롯, 새 R과 복구 파일을 만들고 DB 전체를 새 키로 복사한다. 이전 백업을 열기 위해서는 그때의 R을 보관해야 한다.

## Phase 01 구현 계약

모듈은 `maeumnarae/core/key_manager.py`다. 저장되는 바이트는 정렬 키·공백 없는 ASCII JSON이며 파일 끝에 개행을 붙이지 않는다. 읽기도 같은 정규 형식을 요구한다. 바이너리는 패딩 없는 base64url, UUID는 소문자 하이픈 표기다. 정수에 bool을 허용하지 않는다. 비밀번호 params는 version=19, memory_kib=65536, iterations=3, lanes=1로 각 값의 최소와 최대가 같다. recovery는 kdf=hkdf-sha256과 빈 params를 사용한다. 복구 KEK의 info는 hw/live/recovery/v1이다. 슬롯 AAD는 최상위 format_version, purpose, db_id, key_generation과 wrapped_dek 제외 슬롯 필드, aead=aes-256-gcm을 한 객체로 합친 정규 JSON이다. 슬롯 종류·ID 중복을 거부한다.

복구 코드 원문은 32바이트 난수와 SHA-256(난수)의 앞 3바이트다. Base32 56자를 4자씩 나누고 대소문자·ASCII 공백·하이픈을 허용한다. 체크섬은 입력 오류 감지용이고 DEK 인증은 항상 GCM 태그와 문서 MAC으로 한다. backup_context는 salt, nonce, wrapped_root를 담는다. AAD는 최상위 네 헤더와 use=backup-context다. recovery를 재발급하면 새 문맥을 만들고 삭제하면 null로 돌린다. 복구 슬롯 없이 신규 백업을 제공할 때에는 Phase 05에서 사용자에게 독립 백업 자격을 발급·확인하는 경로가 필요하다. null 상태에서 자격 없는 백업을 성공 처리하지 않는다.

| Phase 02 호출 인터페이스 | 입력과 결과 |
|---|---|
| generate_recovery_key, create_key_file | 코드는 선택적으로 생성해 recovery_key 인자로 전달한다. create는 (정규 bytes, DEK)를 반환한다. db_id 생략 시 UUIDv4, generation 기본 1. existing_password=True는 확인된 레거시 이관 전용이다 |
| read_key_file, inspect_key_file | 전자는 한도 내의 미인증 bytes를 읽고 후자는 구조 검사 후 KeyFileInfo(db_id, generation, revision, recovery_slot_id, digest)를 반환한다. 이 결과만으로 로그인하지 않는다 |
| unlock_password, unlock_recovery | 자격과 명시적인 db_id·generation을 받고 검증된 DEK를 반환한다. 최초에는 문서의 ID·세대가 힌트다. DB 개방 후 내부 행의 ID·세대·revision·슬롯 ID·32바이트 SHA-256과 비교해야 세션을 발급할 수 있다 |
| change_slot, delete_slot | 원래 문서와 DEK를 인증한 뒤 revision이 증가한 새 bytes 반환. 비밀번호 삭제 금지. 메모리 결과를 만들 뿐 디스크 쓰기는 호출자 책임이다 |
| export_recovery_file, open_recovery_file | 파일은 네 헤더와 recovery slot 하나다. open은 R·db_id·generation·slot_id가 필요하다. 내부 행과의 결합 확인은 Phase 02/04의 책임이다 |
| save_key_file | 대상 경로·문서·DEK·ID·세대가 필요하다. 동일 디렉터리 임시 파일 fsync 후 기본은 hard link로 신규 게시하며 대상 존재 시 실패한다. replace_existing=True는 명시적 교체다. 프로세스 잠금·DB와의 다중 파일 저널·디렉터리 내구성은 후속 게시 계층이 담당한다 |

## 게시와 중단 후 복구

복구 자료 발급 화면에서는 생성한 코드를 한 번 보여 주고 사용자가 별도 장소에 기록하도록 한다. 저장한 복구 파일을 다시 읽고 기록한 코드로 같은 후보 DB를 열어 확인한 뒤에만 신규 생성·변환·교체를 확정한다. 저장 취소, 코드 불일치, 이전 세대 파일 선택은 준비 단계로 되돌아간다. 파일 선택과 확인 입력에 사용한 코드나 파일 내용을 브라우저 영속 저장소에 남기지 않는다.

1. GUI·CLI 공통으로 정규 DB 경로의 OS 파일 잠금을 열기 전부터 세션 종료까지 프로세스 단위로 독점한다(같은 프로세스 내 창은 기존 RLock 공유). 구버전과 동시 사용은 지원할 수 없으므로 종료를 확인하고 SQLCipher 잠금·체크포인트 실패 시 중지한다. 심볼릭 링크/재분석 지점, 네트워크 볼륨 등 원자성·잠금을 검증하지 못한 운영 경로에서는 변환을 중지한다.
2. 최초 생성은 DB, 슬롯, 작업 기록, 보존 사본의 존재를 함께 판정한다. 누락·빈 파일·미지원 버전은 복구 화면으로 보낸다. 레거시 판정은 명시적 비밀번호로 기존 파일을 읽기 전용으로 연 후 구형 스키마와 내부 제어 행 부재를 확인한다. 원본에 initialize() 또는 in-place rekey를 호출하지 않는다.
3. 마이그레이션·키 교체·전체 복원은 쓰기를 배제하고 WAL을 반영한 암호화 안전 사본을 먼저 독립 재개방한다. 레거시 변환의 변경 전 사본은 기존 비밀번호로 연다. 정상 운영의 안전 백업은 아래 백업 키로 만든다. 동일 볼륨 비공개 작업 디렉터리에 새 DB와 슬롯을 만들고 데이터 검증 → 복구 자료 저장/재개방 확인 → 파일 flush/fsync 순으로 준비한다. 외부 입력은 신뢰 DDL과 바인딩된 행 복사로 정규화한다. SQLCipher 페이지/HMAC, integrity_check, FK, schema, ID·세대, 행 수·PK·BLOB 해시·sqlite_sequence를 원본 의미와 대조한다.
4. 파일 두 개의 rename은 원자적이지 않다. 기존 일관된 DB/슬롯 쌍을 별도 보존하고, 고정된 역할 이름과 이전·신규 파일 해시, 작업 ID·단계를 담은 길이 제한 작업 기록을 먼저 내구 저장한다. 저널이 제공한 경로는 사용하지 않는다. 모든 연결을 닫고 WAL·SHM·저널이 이전 세대와 섞이지 않도록 DELETE 모드 전환 확인 후 임시 파일을 순서대로 교체한다. 단계 기록도 임시 쓰기+fsync+replace로 갱신한다. 디렉터리 동기화 또는 플랫폼 지원 동등 수단을 검증한다. 게시 중에는 취소 불가다.
5. 재시작은 정상 UI보다 먼저 작업 기록과 후보를 검사한다. 준비만 끝난 경우 완전한 기존 쌍을 사용한다. 일부 게시됐으면 사용자가 인증한 완전한 신규 쌍을 검증해 마저 게시하거나 기존 쌍으로 되돌린다. 게시 완료 뒤 새 연결 검증까지 이전 쌍을 보존한다. 양쪽 판정 불가 시 파일을 보존하고 복구 경로를 제시한다. 저널/해시 자체는 자격 증명이 아니다. 신규 생성은 대상이 생겼으면 덮어쓰지 않는다.
6. 슬롯만 변경할 때에는 DB 전체 복사를 정상 경로에 넣지 않는다. 이전/신규 슬롯 파일을 내구 저장 → DB 내부 행을 단일 트랜잭션으로 전환 → 신규 슬롯 게시. 재시작은 두 후보 중 인증 및 현재 내부 행 해시가 일치하는 파일을 선택한다. 비밀번호 변경 중 데이터 페이지 전체 재암호화가 없다. 완료 시 메모리 세션 세대를 올리고 기존 핸들을 폐기한다.
7. 삭제·인수인계·상담 초기화는 전체 안전 백업의 실제 복원 가능성 확인과 사용자 확인 뒤 진행한다. 인수인계에서 접근권까지 넘길 때 새 비밀번호·새 R·새 DEK를 발급한다. 이전 상담자가 가진 사본의 접근권은 회수할 수 없다. 전체 삭제도 DB와 슬롯을 한 복구 단위로 처리하고, 삭제 완료가 확인될 때까지 변경 전 사본을 보존한다.

## Phase 04 백업 구현 계약 (현재)

Phase 06-A에서 자동·안전 백업은 [결정 기록](DECISIONS.md)에 따라 아래 대칭키 루트 설계를 사용한다. 다음 Phase 04 기록은 수동 백업에 적용한다.

Phase 04 지시에 따라 아래 Phase 00의 운영 R/백업 루트 초안 대신 **백업별 비밀번호 필수·독립 복구 키 선택**을 구현한다. `backup_keys.py`, `backup_container.py`, `independent_backup.py`가 현재 계약이다. 운영 `backup_context`는 신규 백업에 사용하지 않는다. 복원·자동 백업의 신규 형식 활성화는 이번 범위가 아니다.

- 공개 `context` 필드는 purpose=backup, container_version=1, encryption_version=1, schema_version=9, payload_version(full=1, partial=3), kind, backup_id, source_id, created_at(UTC ISO 초 단위), app_version이다. 키 슬롯 운영 DB의 source_id는 인증된 db_id, 레거시 DB는 해당 백업에서 생성한 비식별 UUID다. 파일 경로/학교/학생/교사 이름은 넣지 않는다.
- `keyslots.json`은 context, slots, mac이다. password 한 개와 선택적 recovery 한 개만 허용하며 슬롯 구조·Argon2id 비용은 운영 v1과 같지만 문서와 AAD는 분리한다. 매 백업마다 새 32바이트 DEK, 각 슬롯마다 새 slot_id·16바이트 salt·12바이트 nonce를 만든다. 복구 HKDF info는 `hw/backup/recovery/v1`이며 AAD는 `{context,aead:aes-256-gcm,slot:<wrapped_dek 제외 필드>}`의 정규 JSON이다.
- 슬롯 문서 MAC은 DEK에서 HKDF(salt=backup_id UUID bytes, info=`hw/backup/keyslots/v1`)로 분리한 HMAC-SHA256이다. manifest는 context, payload_size, payload_sha256, keyslots_sha256, mac을 담고 MAC의 HKDF info는 `hw/backup/manifest/v1`이다. manifest의 mac 제외 객체를 인증한다. 모든 JSON은 운영과 같은 엄격한 정규 ASCII JSON/64KiB 상한을 적용한다.
- 암호화 payload의 `hw_backup_metadata(id=1,metadata)`에는 `{context,keyslots_sha256}`를 저장한다. 전체는 user_version=9, 부분은 기존 v3처럼 user_version=0이며 partial_backup의 schema_version=9·version=3·kind도 대조한다. 공개 문맥/슬롯 AAD/MAC/내부 행을 함께 확인한다. 자체 생성 파일 재개방 검증 함수는 외부 백업의 신뢰 스키마 판정이나 복원 구현이 아니다.
- 전체 백업은 한 읽기 트랜잭션에서 앱 소유 DDL과 명시 열로 업무 행을 복사하고, 작성자 이력을 바꾸지 않도록 트리거는 복사 후 생성한다. 행·BLOB 해시 및 sequence·FK를 대조한다. 운영 hw_key_binding·운영 슬롯·삭제 페이지를 복사하지 않는다. 전체는 행 단위, 부분은 기존 v3 행/녹음 조각 단위로 처리한다. Python 메모리는 전체 DB 대신 현재 행 크기에 영향을 받으며 파일 포장은 1MiB 청크다.
- 부분 백업의 `_tables/_columns/_where/stream_data` 및 `HomeRepository._ensure_storage()` 사전 정규화 정책은 기존과 같다. 최초 홈 위젯 정규화는 기존처럼 원본 DB/기기 설정의 이전 작업을 수행할 수 있다. 이미 정규화된 합성 원본에서 백업 전후 DB/슬롯 바이트 동일을 검증했다. 분류에서 임의 항목을 추가/제외하지 않는다. 첨부 20MiB 제약, 부분 행·오디오 32MiB 제한을 유지한다.
- payload 최대 512MiB, 컨테이너 최대 512MiB+256KiB(데이터 한도를 늘린 것이 아님), JSON 각각 64KiB다. ZIP_STORED의 세 고정 멤버/순서만 허용한다. 중앙 디렉터리는 고정 헤더와 ASCII 이름 길이의 합인 174바이트·3항목만 허용하고 ZIP64 위치 표시를 거부한 뒤 라이브러리에 전달한다. 압축·중복·경로·링크·추가 필드·주석·후행 데이터·데이터 디스크립터·ZIP64를 거부한다. 추출은 호출자 소유 새 고정 경로에만 암호화 payload를 기록한다.
- 대상 볼륨의 제한 권한 BackupWorkspace에서 생성→fsync→비밀번호와 선택한 복구 키로 독립 재개방→덮어쓰지 않는 write-through 게시 순서다. 이전 백업을 삭제하지 않는다. 취소/실패는 임시 작업을 정리하고 강제 종료 잔여물은 OS 임대로 정리한다. 최종 게시만 취소 불가다.
- `independent_backup.RELEASED=False`이며 기존 화면은 신규 다이얼로그를 생성하지 않는다. 명시적 내부 `preview=True`는 시험 전용이다. 사용자는 기본 데이터 선택·백업 비밀번호·저장, 선택적 재사용/복구 키만 본다. 부분 복원 시 운영 비밀번호·복구 키 유지, 4단계 복원 및 데이터 교체/보존 안내는 Phase 05에서 구현한다. 현재 구형 복원 경로에 신규 파일을 전달하지 않는다.

## 백업 및 복원 (Phase 00 초안 이력)

아래 운영 R 파생 자격 및 backup-recovery 단일 슬롯 제안은 Phase 04의 위 계약으로 대체되었다. 나머지 복원·배포 조건은 후속 단계 설계 참고다.

이전 세대 보존 사본은 작업 기록에서 위치와 용도를 식별하고 일반 백업 자동 정리 대상에서 제외한다. 재개방 및 새 복구 자료 확인 뒤 사용자가 이전 자격으로 열 수 있는 사본의 보관·삭제를 결정한다. 유출 대응 시 이전 사본 보존의 영향을 알리고, 외부에 복제된 사본이나 SSD에서 삭제한 파일의 완전 소거를 약속하지 않는다.

백업마다 독립적인 32바이트 BDEK, 무작위 backup_id를 생성한다. R로부터 HKDF-SHA256(info=hw/backup/root/v1, salt=원본 db_id)로 백업 전용 32바이트 루트를 유도한다. 잠금 해제 후 자동 백업을 위해 이 루트만 운영 DEK에서 별도 HKDF(info=hw/live/backup-context/v1, 매번 새 16바이트 salt)로 유도한 일회용 키로 AES-GCM 포장하여 **운영 슬롯 파일의 backup_context**에 둔다. AAD에 db_id·세대·용도를 결합한다. 공개 메타데이터나 백업 DB에 운영 슬롯/DEK/R/백업 루트를 넣지 않는다. 수동·자동·안전 백업은 같은 방식으로 루트에서 HKDF(info=hw/backup/wrap/v1, 매번 새 슬롯 salt)를 유도해 BDEK만 포장한다. 잠금 후 백업을 중단한다. 다른 컴퓨터에서는 당시의 R과 컨테이너 내부 원본 db_id만으로 **그 백업**을 열 수 있다. R 재발급 전의 백업은 기존 R 또는 그에 해당하는 기존 백업 자격이 필요하다.

| .mnbak v1 멤버 | 내용과 인증 |
|---|---|
| manifest.json | container_version, backup_id, 원본 db_id, full/personal/counseling_school, UTC 생성시각, 앱·스키마·payload 버전, payload 길이와 SHA-256, keyslots 정규 문서 SHA-256, mac. BDEK로 HKDF(info=hw/backup/manifest/v1, salt=backup_id)를 유도해 mac 제외 정규 문서에 HMAC-SHA256. 이름·학교·상담 내용 제외 |
| keyslots.json | purpose=backup, format_version=1, backup_id, 원본 db_id, 백업 키 세대 1, backup-recovery 슬롯 하나. AAD에 두 ID, 형식·용도·세대·슬롯 필드 결합. 운영 슬롯과 파서 문맥을 분리 |
| payload.db | BDEK로 처음부터 암호화한 SQLCipher. 전체는 앱 소유 업무 스키마로 논리 복사하고 제어 행/비밀을 내보내지 않는다. 부분은 기존 v3 행/오디오 규칙. payload 형식 및 실제 구조를 manifest와 대조 |

ZIP_STORED 단일 파일로 고정한다. 전체 파일 한도는 기존 512 MiB payload를 수용하도록 512 MiB + 256 KiB, 각 JSON은 64 KiB, payload는 512 MiB, 정확히 세 정규 파일만 허용한다. ZIP64·압축·암호화 ZIP·분할·주석·추가 필드·데이터 디스크립터·링크·중복/겹침·경로 성분과 후행 데이터는 거부한다. 쓰기는 seek 가능한 파일로 한다. 업로드 크기 검사 후 중앙 디렉터리 크기·엔트리 수를 제한하고 로컬 헤더/범위와 일치하는지 확인한다. 멤버명을 OS 경로로 쓰지 않고 사전 지정한 파일로 1 MiB씩 복사한다. 선언 길이와 실제 누적 바이트, 가용 공간, 취소 신호를 각각 확인한다. 복호화 전에 파서 제한, 슬롯 인증 후 manifest MAC·slot 해시·payload 해시 확인, 이후 SQLCipher 검사와 데이터 검증 순이다. 인증은 백업 보유자의 자격을 증명할 뿐 공급된 SQL의 안전성을 보장하지 않는다.

수동/자동/복원 전 모두 동일 볼륨 임시 파일을 닫아 fsync 후 다시 열어 인증·복원 검증하고 고유 이름에 게시한다. 실패 시 마지막 성공 백업을 유지하며 보존 수 정리는 게시 후 수행한다. 512 MiB 초과 시 어느 경로도 복원 불가능한 파일을 성공 처리하지 않는다. 큰 운영 DB의 변환·키 교체는 업로드 한도 밖의 **로컬 전용** 암호화 쌍 보존 및 전용 복귀 경로를 실검증할 때까지 진행하지 않는다. 초과 DB의 일반 복원/초기화는 검증된 되돌리기 수단 없이는 차단한다. 외부 보관은 게시된 컨테이너를 그대로 복사하고 원본/대상 스트리밍 해시, 경로 소유권, 실제 파일·링크 여부를 재확인한다. 목록 sidecar는 표시용이다. 이전 소유의 파일을 새 db_id의 보존 정리에 편입하지 않는다.

기존 DB에 전체 복원할 때에는 자격을 유지하고 현재 운영 키로 새 후보를 작성한다. 내부 제어 행은 현재 대상 기준으로 재작성한다. 첫 실행 복원은 새 비밀번호·복구 자료·운영 DEK로 신규 쌍을 만든다. 부분 복원은 검증된 후보로부터 선택 영역만 기존 DB의 트랜잭션에 적용한다. 미리보기는 대상 ID·세대·revision·존재 상태·후보 해시에 묶고 적용 직전 다시 확인한다. 검사 이후 다른 쓰기가 있으면 재검사한다. 원본 백업을 수정하지 않는다.
