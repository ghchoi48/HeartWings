# 기존 DB와 백업의 호환성

## Phase 06-B 키 교체

키 슬롯 형식과 DB 스키마는 유지한다. 기존 비밀번호 방식 DB의 변환이나 기본 설치 경로 변경은 포함하지 않는다. 교체 도중에는 06-B 이상에서 새 비밀번호나 새 복구 키로 마무리한다. 이전 자동 백업은 당시 복구 키로, 다음 자동 백업은 새 복구 키로 연다. 수동 백업의 독립 자격은 그대로다.

## Phase 05 현재 상태

| 파일 | 잠금 해제와 판정 | 복원 후 |
|---|---|---|
| 기존 전체 SQLCipher | 당시 비밀번호, user_version 1~9와 해당 업무 열 검사 | 현재 대상 자격 유지. 첫 설치는 새 비밀번호·새 운영 키 |
| 기존 부분 | 당시 비밀번호, v1/5·v2/6~9·v3/9, 종류와 행·녹음 검사 | 현재 인증 수단과 비선택 영역 유지 |
| 신규 전체 .mnbak | 해당 백업 비밀번호 또는 해당 백업 복구 키, 컨테이너 1·전체 1·스키마 9 | 기존 전체와 같은 대상 정책 |
| 신규 개인·상담 .mnbak | 해당 백업 비밀번호 또는 해당 백업 복구 키, 컨테이너 1·부분 3·스키마 9 | 기존 부분과 같은 교체 범위. 빈 DB에 부분 복원 금지 |

백업 파일을 선택한 뒤 자격을 입력하고 복원 범위와 수량을 확인한 후 적용한다. 전체 복원 후 백업 당시 비밀번호로 로그인하던 기존 동작은 변경되었다. 기존 대상은 현재 비밀번호로 다시 연다. 키 슬롯 DB에 복원할 때는 안전 사본을 위해 현재 비밀번호를 재확인한다. 초기 복원에서는 새 마음나래 비밀번호를 두 번 입력한다. 구형 DB의 수동 생성은 기존 형식을 유지한다. 키 슬롯 DB에서는 신규 수동 백업을 사용한다. 메타데이터가 없는 목록 항목도 복원 시 내용으로 판정한다.

아래는 Phase 04 및 이전 단계의 이력이다. 구버전 실물 설치본과 합성 열 구성의 검증 범위는 TEST_MATRIX를 참조한다.

## Phase 04 현재 상태

최신 사용자 지정 순서에서 백업은 Phase 04, 신규 복원은 Phase 05다. `.mnbak` 생성·자체 생성물 검증을 내부 서비스에 구현했으나 `independent_backup.RELEASED=False`로 정식 노출하지 않는다. 운영 키 슬롯 파일의 복사 없이 백업 비밀번호 필수/백업 전용 복구 키 선택 정책을 사용한다. 기존 `.db` 생성·목록·자동/안전 백업·구형 복원 호출은 유지한다. 키 슬롯 DB의 구형 자동/안전 백업 차단도 유지한다. 아래 Phase 05·06 표기는 최초 계획 이력이다.

Phase 05 시작점: `backup_container.inspect`의 인증/제한 파서를 재사용하되 외부 payload의 신뢰 스키마 검증·복원 계획·안전 사본·원자 적용을 별도로 구현한다. 부분 복원은 운영 비밀번호와 복구 키를 유지한다. 신규 형식의 실패를 레거시 SQLCipher로 재시도하지 않는다. 자체 생성물 무결성 통과만으로 외부 파일의 복원 안전성을 주장하지 않는다.

Phase 02의 GUI와 CLI는 신규 경로에서 `--keyslots`를 지정하면 비밀번호 및 선택적 복구 키로 운영 쌍을 생성한다. 일반 신규 설치는 기존 비밀번호 형식을 사용한다. 기존 키 슬롯 DB는 옵션 없이 열 수 있으며, 불완전한 쌍이나 해석할 수 없는 게시 기록은 보존한다. 구형 백업의 읽기 경로는 유지한다. 키 슬롯 DB에서 사용할 백업 형식 및 복원은 각각 Phase 05·06 범위다.

아래의 현재 동작은 ac41ca88의 판독 코드 기준이다. 향후 형식 변환은 임시 암호화 사본에서만 수행한다. 지원한다는 판정과 실제 fixture 통과 결과는 [검증 기록](TEST_MATRIX.md)에서 구별한다.

| 입력 | 판정과 현재 동작 | 전환 후 처리 |
|---|---|---|
| 기존 운영 DB, 전체 .db/.sqlite/.sqlite3 | SQLCipher 비밀번호로 실제 페이지 읽기, user_version 1~9, students/counseling 존재, integrity_check 및 FK 확인. 현재 전체 복원은 업로드 사본에 initialize 후 스냅샷 | 원본 보존, 지원 버전별 신뢰 스키마/열/제약을 확인하고 앱 소유 스키마로 값만 복사. 1~8은 복사본에서 9로 이전. 기존 운영 사용자의 비밀번호 유지 |
| 부분 v1 | partial_backup의 FORMAT, v1, schema 5. 상담 자료에 transcripts·audio 빈 배열 보완 | 현행 읽기 호환 유지 |
| 부분 v2 | schema 6~9, 단일 JSON payload, Base64 BLOB. 상담·학교에는 별도 transcript_audio 필수. schema 6의 제목을 파일명으로 채우고 9 미만의 연결 ID 3개 보완 | 256 MiB 제한, JSON 깊이·행·BLOB·메모리 상한 검사와 앱 소유 staging에 검증. 개인/상담 영역을 서로 대입하지 않는다 |
| 부분 v3 | schema 9, partial_backup 한 행, manifest의 테이블 존재 표시, partial_rows의 table_name/position/payload. 상담·학교는 별도 오디오 테이블 | 허용 객체 및 열, 행과 오디오 각 32 MiB, 512 MiB 파일 한도. 각 행 순회 및 FK 검사. v3 데이터 버전을 슬롯 버전과 별도 판정 |
| 신규 .mnbak | Phase 04 내부 생성·검증 가능, 정식 UI와 복원은 비활성 | magic·구조·인증 결과로 판정. 손상된 신규 형식을 구형 DB로 재시도하지 않는다. 슬롯은 파일에 포함하며 비밀번호/선택적 백업 복구 키는 따로 보관 |
| 미지원/빈 파일, 키 누락, 슬롯만 남음, 알 수 없는 스키마 | 자동 새 파일 생성 시 데이터 혼동 위험 | 쓰기 전 중단. 원본 그대로 다른 파일/자격 선택 또는 복구 파일 안내 |

## 어떤 데이터를 옮기는가

partial_backup.py의 _tables, _columns, _where, _apply와 partial_backup_files.read_rows가 기준이다. PERSONAL은 home_preferences, home_todos, home_widget_state, google_calendar_subscriptions다. school_settings는 id를 기준으로 개인 영역의 counselor_name·neis_api_key와 나머지 학교 정보를 나눈다. calendars와 calendar_events는 custom 캘린더 및 그 일정만 개인 영역이다. calendar_preferences는 현행 분류상 상담·학교에 속한다. 나머지 허용 업무 테이블(명부, 상담, 심리검사, 첨부파일, 축어록, 오디오 등)은 상담·학교에 속한다. 두 영역 모두 calendar 및 event ID를 대상에 맞게 재배정하고 관계와 작성자 스냅샷을 보존한다. optional 이관·학교 캐시·온보딩 테이블의 구형 부재를 허용한다. 테마와 글꼴은 DB 외부에 있다. 신규 보안 제어 테이블을 자동으로 상담 영역에 편입하는 보완집합 구현을 수정한다.

현재 _schema는 앱 DDL로 열/FK 순서를 계산할 때만 표준 sqlite3 :memory:를 사용한다. 사용자 데이터는 담지 않는다. 후속 설계에서는 신뢰 스키마 명세 또는 키를 설정한 SQLCipher로 이를 대체한다. 평문 저장소 폴백은 허용하지 않는다.

## 저장·복원 호출 경로

- views/data_management/backup_restore_view.py는 파일 기반 업로드, 사전 점검·요약, 확인·적용을 나눈다. backup_files.prepare_restore는 파일 크기, 여유 공간, 복사본의 무결성·종류를 검사한다. apply_restore는 단일 사용 계획의 후보 해시·대상 경로·세대·쓰기 revision 및 존재 상태를 재확인한다. 기존 대상은 before-restore/before-partial-restore 안전 백업 후 전체는 체크포인트와 os.replace, 부분은 트랜잭션을 쓴다. 빈 경로의 최초 복원은 전체만 허용하고 os.link로 기존 대상 생성을 감지한다. 현재 전체 복원은 백업 당시 비밀번호, 부분 복원은 현재 비밀번호를 쓴다. 신규 정책에서는 기존 대상의 전체 복원도 대상 자격을 유지한다고 미리보기 문구를 바꾼다.
- database_maintenance._snapshot은 동일 비밀번호로 연 대상에 online backup(pages=256)을 수행해 WAL 포함 일관된 사본을 만든다. _verify는 전체 외부 SQL 객체가 신뢰할 만한지까지 확인하지 않는다. 기존 bytes API와 CLI에도 동일한 인증·스키마 검증을 적용한다. 구형 DDL 차이는 버전별 신뢰 템플릿에 명시한다. 외부 trigger/view/virtual table/확장 로딩을 거부하고, 신뢰하지 않은 스키마에서 마이그레이션 DDL이나 쓰기를 실행하지 않는다.
- backup_io.BackupWorkspace는 backups/.work 아래 UUID 작업 폴더, .lock/.ready와 OS 임대로 중단 잔여물을 식별한다. 1 MiB 복사, 크기 재확인, 32 MiB 여유, fsync 및 취소를 사용한다. 이 청소 대상에서 아직 복구에 필요한 쌍과 게시 기록을 분리한다. recovery_check는 원본 해시 전후 비교와 임시 후보 검증을 수행한다. 복구 점검 JSON의 파일명·요약 개수는 비암호화 상태이므로 새 형식에 개인 식별 정보를 추가하지 않는다. backup_download는 일회용 URL·응답 종료·클라이언트 종료·900초 만료로 사본을 정리한다.
- automatic_backup은 열린 화면의 60초 타이머, 하루 성공 여부·DB/WAL 변경, 잠금·busy·15분 재시도, 기본 7개(1~30개) 보관을 사용한다. backup_catalog의 source_id는 정규 경로 해시이며 DB의 암호학적 식별자가 아니다. 기존 목록은 파일명/크기/mtime과 .json을 대조해 관리 항목을 구분한다. before-update는 등록 가능한 사유다. 일반 로그인마다 업데이트 안전 백업이 실행된다고 가정하지 않는다.
- external_backup은 설정된 외부 폴더의 소유 마커와 링크를 확인한다. 최근 관리 전체 백업을 대상 볼륨 작업 폴더에 복사하고 양쪽 SHA-256 확인·게시·등록 후 해당 소유 사본만 정리한다. 기존 copy-*.db와 신규 .mnbak를 함께 표시하고 알 수 없는 파일을 삭제하지 않는다. USB 제거·공간 부족은 로컬 성공 기록과 분리한다. 백업 목록·파일 선택기·다운로드 이름·복구 점검·보존 정책에 두 확장자를 함께 반영한다.

## 배포 및 하위 버전

requirements/base.txt는 sqlcipher3>=0.6.2,<0.7, desktop.txt는 pywebview, build.txt는 PyInstaller를 포함한다. Phase 01부터 운영 키용 cryptography==51.0.1을 직접 요구한다. Windows AMD64 및 macOS 11+ arm64용 cp311-abi3 wheel을 확인했다. 이 버전은 Intel macOS wheel을 게시하지 않았으므로 x86_64 지원을 선언하려면 해당 플랫폼 소스 빌드·테스트 또는 다른 검증 버전 선택이 필요하다. [배포 파일](https://pypi.org/project/cryptography/51.0.1/#files) packaging/maeumnarae.spec는 sqlcipher3의 metadata·동적 라이브러리·hidden import를 수집하고, maeumnarae-data.spec도 별도 CLI를 패키징한다. scripts/build_desktop.py는 Windows Inno Setup(.iss), macOS 앱/DMG를 생성한다. 양쪽 spec의 암호화 네이티브 모듈과 라이선스 고지·소스 배포 자료, BUILDING.md의 재현 정보를 함께 확인한다. resources/licenses/manifest.json은 엔진 4.19.0과 과거 macOS arm64 기록을 구분한다. 이 기록은 이번 세션의 macOS 실행 결과를 대신하지 않는다.

이전 앱은 신규 운영 키 파일이나 .mnbak를 읽지 못한다. 다운그레이드는 변경 전에 보존한 레거시 사본과 당시 비밀번호로 별도 경로에서 수행한다. 변경 후의 데이터를 과거 사본에 병합하지 않는다. 구형 백업을 읽기 위해 구형 비밀번호를 저장하지 않는다. 복원마다 당시 자격을 요청한다.
