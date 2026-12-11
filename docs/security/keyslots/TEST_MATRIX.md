# 검증 기록 및 후속 시험표

## Phase 07 · 2026-12-12

[최종 보고서](FINAL_REPORT.md)에 명령, 측정표, Windows 빌드 경로와 보류 항목을 기록했다. 아래 이전 단계의 ‘미실행’은 각 단계 당시의 상태다.

| 범위 | 확인 결과 |
|---|---|
| 07-1, 07-2 | .venv/Scripts/python.exe -m unittest discover -s tests -q 중간 94개(133.964초), 최종 95개(136.239초) OK, 종료 0. tests/test_keyslot_integration.py에서 교체 전 자동 백업 전체 복원, 신규 사용자와 다른 DB 인수인계, 내부 구형 변환 및 구형·신규 백업 복원, 손상과 잔존 보존 폴더 확인. tests/test_slot_management.py에서 이전 창의 DEK와 임대 해제 확인 |
| 07-3 | python scripts/measure_keyslots.py 종료 0. Argon2id 중앙값 97ms, 77,365,248바이트 DB 교체 3.803초, 상담·학교 복원 관측 최고 171.8MiB. 한 기기에서 측정 |
| 07-4, 07-5 | 기본 GUI Splash 실패. 시작 이미지 제외 GUI와 CLI 빌드 및 Inno 컴파일 성공. --verify-distribution keyslots 소스·동결 실행 통과. CLI 파이프 시간 초과 후 터미널 입력 성공. 두 번들의 manifest 일치와 네이티브 모듈 확인. pip check, compileall, git diff --check 통과 |
| 07-6, 07-7 | python scripts/check_keyslot_ui.py 기본·--backup·--restore 종료 0, 375×667 라이트·다크. 개발자 검토만 수행. 실제 업데이트·재설치와 사용자 전환 화면, macOS 및 현장 시험은 배포 전 과제 |

## Phase 06-B · 2026-12-12

- .venv/Scripts/python.exe -m unittest discover -s tests -q 중간 89개 통과, 최종 **91개 통과(104.747초, OK, 종료 0)**. 이전 키와 이전 복구 파일로 현재 DB 접근을 시도할 때 예상한 SQLCipher 인증 실패 진단이 출력됐다. .venv/Scripts/python.exe -m compileall -q maeumnarae tests scripts/check_keyslot_ui.py 및 git diff --check 통과.

- Windows .venv/Scripts/python.exe -m unittest discover -s tests -p test_key_rotation.py -v 초기 2개 통과. SQLCipher 구 DEK 직접 개방 실패, 이전 키 파일·비밀번호와 복구 키 거부, 새 자격 성공, 상담 본문·첨부 BLOB 대조, 이전 쌍 다시 열기와 자동 백업 자격 분리 확인. 공간 부족·권한 실패는 모의 주입했다. 다른 활성 클라이언트와 확인 중 데이터 변경도 거부했다.
- 같은 발견 명령의 -k process_death 시험 통과. 별도 프로세스에서 저널 게시, 키 파일 교체, DB 교체 직후 각각 os._exit(77)로 종료했다. 구 비밀번호 거부, 새 비밀번호로 재개, 세대 2~4와 보존 폴더 3개 확인. -k settings_rotation -k interrupted_publish 2개 통과. NiceGUI 다운로드·재업로드·동의·입력 초기화와 복구 슬롯이 없던 DB에서 게시 권한 오류 후 새 복구 키로 재개를 확인했다.
- .venv/Scripts/python.exe scripts/check_keyslot_ui.py 종료 0. 임시 Chrome 375×667 라이트·다크에서 네 대화상자 첫 포커스, Tab 이동, 가로 넘침 없음, 취소 시 입력 비우기 확인. 카드 본문 검정/흰색 및 흰색/rgb(29,29,29). 설명과 확인 문구는 소스 대조. 실사용자 검수, 물리적 디스크 고갈·ACL 변경, 전원 차단, 대용량, macOS·동결 앱은 미실행.

## Phase 06-A · 2026-12-12

- Windows .venv, 합성 임시 DB로 시험했다. test_automatic_protection.py 단독 7개 통과(10.088초). 자동 생성·외부 사본 적용·안전 백업 재적용, 연속 두 DEK와 운영 DEK의 분리, 잘못된 자격, 당일 중복 방지·다음 날 무변경, 잠금, 설정 파일 손상·삭제, 복구 키 제거와 재발급, 검증 단계 취소, 로컬과 외부 보관 1개, 외부 폴더 연결 실패·재연결, 구형 비밀번호, 별도 Python 프로세스의 설정·성공 기록 유지와 후속 백업을 확인했다. 전체·부분 복원 및 재인증은 test_backup_restore.py에서 함께 검증한다.
- 최초 test_backup_restore.py 단독 실행에서 14개 중 화면 테스트 1개 오류. 복구 슬롯 미등록으로 안전 백업을 만들지 못해 잠금 단언이 실패했고 Windows 임시 작업 폴더 잠금과 NiceGUI reconnect_timeout 진단이 뒤따랐다. 성공 경로의 테스트 DB에 복구 키를 등록하고 별도 제거 시험에서 복원 차단·원본 보존을 확인했다.
- 중간 전체 회귀 82개와 85개는 unittest 결과 OK였으나 PowerShell에서 표준 오류 리디렉션을 사용한 명령 종료 코드는 1이었다. 리디렉션 없이 .venv/Scripts/python.exe -m unittest discover -s tests -q 재실행 결과 **86개 통과(116.484초), OK, 종료 코드 0**. SQLCipher 오인증 진단이 포함됐다. compileall과 git diff --check도 통과했다.
- 미검증 범위는 물리적 USB 제거·정전, 다른 PC, 구형 설치본, macOS, 패키징 앱, 실제 브라우저의 수정 안내문 배치, 대용량 상한에서 재검증 비용이다. 외부 장치 분리는 임시 폴더 이름 변경으로 모사했다. 실제 사용자 자료는 사용하지 않았다.

## Phase 05 · 신규 복원 및 기존 백업 호환성

- 05-6 종료. Windows .venv에서 python -m unittest discover -s tests -q 79개 통과(90.681초, OK). 예상된 중복 ZIP fixture 경고, SQLCipher 오인증 진단 및 asyncio 시간 진단이 있었고 Traceback은 없었다. python scripts/check_keyslot_ui.py --backup 4조합 및 --restore 2조합 종료 0. 임시 프로필의 로컬 headless Chrome(--no-sandbox), 카드 본문 검정/흰색 및 흰색/rgb(29,29,29). python -m compileall -q maeumnarae tests scripts/check_keyslot_ui.py, git diff --check, 문서 상대 링크 확인 통과. 동일 PC 다른 폴더·서로 다른 비밀번호로 이식성을 모사했다. 물리적 다른 PC·구버전 실물·macOS·동결 앱·최대 메모리·정전·전체 접근성·실사용 검수는 미실행.

- 05-6 검수. python -m unittest discover -s tests -q 79개 중 오류 2개(102.072초). 최초 설정에서 미지정 업로드가 복원용 선택기에 전달되어 대기 및 Windows 임시 잠금 정리 실패, 후속 NiceGUI 전역 초기화 오류. 업로드 문맥의 포커스 타이머 Request is not set 진단도 수정했다. 같은 명령에 -k onboarding_and_unlock -k settings_enrollment -k create_download 추가 시 3개 통과(5.425초). python scripts/check_keyslot_ui.py --restore 종료 0. Chrome 임시 프로필 375×667 라이트·다크에서 파일 선택기, 저장한 개인 백업 열기, 비밀번호 첫 포커스, 범위·인증 유지 안내, 기술 정보 숨김, 가로 넘침 없음, Tab 후 모달 안 포커스 확인.

- 05-6 중간. -k create_download 1개 통과(3.328초). 설정 화면과 같은 show_backup=False 경로에서 개인 백업 생성→다운로드→점검→HTTP 업로드→미리보기→확인 전 차단→실행·재개방. -k historical -k invalid 3개 통과(7.963초), -k historical_partial -k partial_rollback 2개 통과(5.402초). 전체 1~8은 과거 열만 구성한 합성 DB, 부분 v1/5·v2/6~8은 현재 출력에서 당시 형식으로 조정한 합성 파일로 후보 검증. 실제 구버전 설치본 아님. 행 순서·버전·후보 변조, 취소, 안전 백업 재인증 실패, 실제 쓰기 뒤 오류 주입을 확인했다.

- 05-5. -k full_restore -k first_install 2개 통과(5.047초). 구형/신규 전체, 새로운 비밀번호와 별도 DEK, sequence 보존. 안전 사본 재검사 연결 후 -k legacy_target -k failed_publish -k full_restore 3개 통과(11.522초). 구형 4자 대상·bytes API, 미리보기 후 변경 및 파일 교체 실패 시 대상 유지.

- 05-4. -k partial 2개 통과(14.743초). 구형 v2·v3 및 신규 각 두 영역을 다른 비밀번호·DB로 복원, 대상 DEK·바인딩·슬롯 바이트·비선택 영역 확인. 대상 비밀번호와 복구 키 재개방, 안전 백업 독립 확인, 계획 재사용 및 적용 오류 거부.

- 05-3. -k credentials 1개 통과(1.994초). 해당 백업 복구 키 성공, 다른 비밀번호·복구 키와 손상 파일 거부, 신규 판정 후 구형 재시도 없음. 구형 파일에 복구 키 모드 거부.

- 05-2. -k detect -k untrusted 2개 통과(6.196초). 외부 뷰·추가 트리거 거부. python -m unittest discover -s tests -p test_backup_container.py -q 10개 통과(3.850초). 절대 경로·압축·중복·비정상 JSON·미지원 KDF·다른 백업의 슬롯/manifest 등 거부. 중복 생성 경고 발생.

- 05-1. -k detect 1개 통과(4.972초). 확장자를 서로 바꾼 합성 6종에서 내용·메타데이터 판정, query_only 확인. 적용 미실행.

2026-12-12 Windows 개발 가상환경. 합성 임시 파일만 사용. 시험 약식 명령은 `python -m unittest discover -s tests -p test_backup_restore.py -v` 뒤의 필터다.

## Phase 04 · 독립 전체·부분 백업

- 04-6 최종 회귀(2026-12-12). Windows 개발 가상환경 `.\.venv\Scripts\python.exe -m unittest discover -s tests -q` **64개 통과(49.805초), OK**. SQLCipher 오인증 부정 시험의 페이지 오류와 asyncio 실행 시간 진단이 출력됐다. `python -m compileall -q maeumnarae tests scripts/check_keyslot_ui.py` 및 `git diff --check` 통과(Git 줄바꿈 경고). 임시 합성 자료만 사용했다. macOS·동결 앱·정전·실제 장치 분리·저사양 PC 미실행. Phase 05 외부 파일 복원은 미착수다.
- 04-6 한도. `python -m unittest discover -s tests -v -k directory_and_real_size` 1개 통과(1.619초). backup_container.py와 test_backup_container.py에서 고정 길이 불일치·ZIP64 위치 표시·컨테이너 상한+1을 ZIP 판독 전 거부하고 512MiB+1 payload를 출력 생성 전에 거부했다. 초과 파일은 임시 파일 길이를 늘려 시험했다. 정확한 상한의 정상 생성·재개방은 축소 한도에서만 확인했다.

- 04-6 저장·화면. `python -m unittest discover -s tests -v -k interrupted_save -k cancel_at_publication` 2개 통과(2.493초). NiceGUI 중단 반환값 주입 시 저장 성공 오표시 없음, 다운로드 준비 중단 시 로컬 사본 유지·임시 폴더 정리, 게시 직전 취소 및 게시 중 취소 차단·동명 파일과 원본 쌍 보존을 확인했다.
- `python scripts/check_keyslot_ui.py --backup` 강화 후 전체 input을 공백 검사한 첫 실행 실패. 비밀번호 입력란으로 한정한 뒤 4조합 통과(종료 0). 임시 프로필과 합성 DB, 로컬 headless Chrome(--no-sandbox), 375×667에서 기본/추가 설정 각각 라이트·다크, 비밀번호 첫 포커스·공백, 재개방 시 접힘, 복구 키 확인란 표시, Tab 이동 및 대화상자 안 포커스, 가로 넘침 없음 확인. 카드 글자/배경은 검정/흰색 및 흰색/rgb(29,29,29). 데이터 선택·저장·닫기와 별도 보관·분실 영향·이전 키 안내, 작업 상태·취소 문구는 소스 대조. 전체 키보드 순서·명암비·스크린리더·비전문가 실사용은 미검증.

- 04-6 재개(1510217, Windows 개발 가상환경). `python -m unittest discover -s tests -v -k strict_members -k internal_binding -k size_boundary -k process_exit_workspace` 4개 통과(1.538초). test_backup_container.py의 제한 멤버·내부 불일치·축소 한도 경계와 test_independent_backup.py의 별도 프로세스 종료 후 잔여물 정리 및 활성 임대 보존을 확인했다. 중복 멤버 fixture 작성 시 zipfile 경고가 발생했다. `python scripts/check_keyslot_ui.py --backup` 종료 코드 0, 375×667 라이트/다크 기본·추가 설정 4개 조합 통과. 다음은 중단 시 UI 처리와 최종 회귀다.

- 04-5: `python -m unittest discover -s tests -p test_independent_backup.py -q` 9개, 9.329초, OK. 기존 6개에 WAL 미체크포인트 행, 실제 UI 다운로드→백업 전용 복구 키 재개방, 실패 시 저장 완료 알림 없음 시험을 추가했다. fixture에 학생·상담·작성자·첨부파일을 추가하여 전체/부분 보존 검증 범위를 넓혔다. UI는 명시적인 시험 preview에서만 열었고 제품 플래그는 False다.

- 04-3~04: `python -m unittest discover -s tests -p test_independent_backup.py -v` 6개, 6.794초, OK. 전체 업무 테이블 비교·녹음 조각·sqlite_sequence=99 보존, 운영/백업2개 DEK의 모든 교차 개방 거부, 부분 테이블/열/조건 및 오디오 비교, 백업 전용 복구·재입력 인증, 취소·용량 한도·공간/게시 실패의 마지막 백업 보존 확인. 최초 전체 시험은 작성자 트리거로 3개 실패했으며 트리거 생성 시점을 복사 후로 옮긴 뒤 통과했다. 예상된 SQLCipher 교차 키 오류가 stderr에 출력됐다.

- 04-1~02: `.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_backup_container.py -v` 5개, 1.758초, OK. 임시 SQLCipher 데이터에서 비밀번호/복구 키 재개방, DEK·salt 독립, 운영 슬롯 거부, KDF 전 비용 제한, 슬롯/manifest/payload 변조 및 후행/잘린 컨테이너 거부와 원본 보존을 확인했다. 전체/부분 생성·UI·저장 장애 시험은 다음 작업이다.

## Phase 03 · 비밀번호 변경 및 복구 키 관리

- 최종 회귀: `.\.venv\Scripts\python.exe -m unittest discover -s tests -q` **43개 통과, 32.519초, OK**. 기존 로컬 시험도 포함한다. 잘못된 쌍을 여는 부정 시험의 SQLCipher 페이지 인증 오류 출력은 예상 결과다.

- 03-6(2026-12-11 KST). `python scripts/check_keyslot_ui.py` 종료 코드 0. Windows 로컬 Chrome/CDP, 별도 임시 프로필·합성 DB·다운로드 폴더에서 375×667의 비밀번호 변경, 복구 키 발급(코드·파일 선택 단계), 비밀번호 분실 재설정(파일 선택 펼침)을 각각 라이트/다크로 검사했다. 6개 조합 모두 카드 가로 넘침 없음, 화면 폭 안에 표시, 첫 입력 포커스, Tab 이동과 모달 안 포커스 유지, 취소 후 재개방 시 입력 공백 확인. 본문 계산색은 라이트 검정/흰 배경, 다크 흰색/rgb(29,29,29) 배경이었다. 모든 컨트롤의 명암비·스크린리더·사람이 수행한 사용성 시험은 아니며 후속 배포 검수에서 확인한다.
- 브라우저 검수 중 취소 후 서버 값은 공백이지만 재개방한 입력에는 이전 비밀번호가 남는 현상을 재현했다. 입력의 빈 props를 서버 값 변경 여부와 관계없이 다시 보내도록 두 설정 모듈의 clear를 수정한 뒤 재개방·같은 비밀번호 붙여넣기 발급을 통과했다. 진행 중 안내, 텍스트 버튼, 복구 자료 분리 보관·분실 영향·과거 백업 자료 보관·실제 키 교체 미제공 안내는 소스와 화면 경로를 대조했다.
- 실패 이력: 최초 Chrome 실행은 샌드박스 안 GPU 프로세스 오류로 실패했다. 시험 전용 임시 프로필의 headless Chrome에 `--no-sandbox`를 사용하여 로컬 합성 화면만 검사했다. 도구 초기 탐색/버튼 선택 오류도 수정했다. UI 시뮬레이터는 전체 업로드 요소 중 하나를 임의 선택해 숨겨진 재설정 창에 파일을 올리는 문제가 있었다(전용 실행 7/8, 전체 실행 42/43). 열린 발급 대화상자의 업로드로 한정하고 수신 콜백 완료를 기다리게 수정했다. 중간 실패는 통과에 포함하지 않는다.
- 변경한 두 설정 모듈, 브라우저 검사 스크립트, 서비스 시험 파일의 `compileall -q` 및 `git diff --check` 통과. macOS·동결 배포본·물리적 정전·저사양 PC·전체 접근성 검수는 미실행이다. 테스트에서 실제 사용자 자료는 사용하지 않았다.

- 03-5. test_slot_management.py 서비스 시험 7개와 SecurityPageTests 1개 통과. 쿠키나 사용자 DB 없이 임시 DB를 사용했다. UI 시험 초기에 시뮬레이터 페이지 등록 및 숨겨진 대화상자의 중복 라벨 선택이 실패해 실제 열린 다이얼로그의 입력을 선택하도록 수정했다.

- 03-4. `python -m unittest discover -s tests -p test_live_database.py -k LivePageTests -q` 1개 및 `compileall -q maeumnarae` 통과.

- 03-3. 임시 SQLCipher 쌍에서 코드만으로 재설정 후 재개방, 운영 설정 파일을 제거한 뒤 저장한 파일+코드로 재설정 후 재개방 통과.

- 03-2. 합성 DB에서 prepare_recovery/confirm_recovery 2회, 내보낸 파일 비교와 각 코드로 DB 열기, 제거 후 코드 거부 통과.

- 03-1. Windows 가상환경에서 TemporaryDirectory의 신규 쌍으로 change_password 호출 후 메모리 DEK 비교, 기존 비밀번호 거부 및 신규 비밀번호로 실제 DB 재개방 통과.

## Phase 02 · Windows 개발 환경

- 02-4 최종 회귀. Windows Python 3.14.10 가상환경에서 `python -m unittest discover -s tests -q`로 **35개 통과(21.729초)**. 이 체크아웃의 기존 로컬 시험도 포함한다. test_live_database.py의 11개는 합성 임시 DB만 사용한다. `python -m compileall -q maeumnarae tests/test_live_database.py`, `python -m pip check`, `git diff --check` 통과. 다른 DB의 슬롯으로 개방을 시도한 부정 시험에서 SQLCipher가 예상된 페이지 인증 오류를 stderr에 기록했다.
- CLI 최초 생성·재개방·복구 파일 발급, 구형 4자 비밀번호, 빈 DB·한쪽 파일 누락·다른 쌍·지원하지 않는 버전·알 수 없는 게시 단계의 거부를 확인했다. NiceGUI 사용자 시뮬레이션으로 복구 파일 다운로드·HTTP 재업로드·키 확인·학교 설정 진입·클라이언트 삭제·복구 키 재로그인을 확인했다. 타이머 만료 후 세션 접근 거부도 확인했다. 중간 GUI 시험은 시뮬레이터 클라이언트를 닫지 않아 Windows 임시 폴더 정리에 실패했고, 실제 클라이언트 삭제 이벤트를 실행하도록 수정한 뒤 통과했다.
- 헤드리스 Chrome에서 임시 DB의 최초 화면을 375×667로 열어 라이트·다크 모드 전환, 가로 넘침 없음, 비밀번호 입력에서 Tab으로 다음 컨트롤에 포커스가 이동함을 확인했다. 전체 화면의 명암비·보조기기 실사용, macOS·동결 배포본·물리적 정전 시험은 미실행이다.

- 02-3. 같은 전용 시험 명령 5개 통과. 저장한 합성 복구 파일과 코드로 생성·재개방, 잘못된 파일/코드에서 미게시, DB 누락 보존, 슬롯 게시 직후 DB 이동 실패 주입과 재시도 성공을 확인했다. 물리적 정전 시험은 미실행이다.

- 02-2. 처음에는 현재 가상환경에 cryptography가 없어 import 실패. 공식 PyPI의 고정 wheel 설치 후 `python -m unittest discover -s tests -p test_live_database.py -v` 2개 통과. 임시 경로에서 내부 행 변경 후 기존/새 핸들 거부, 한 창 잠금 후 다른 프로세스 거부, 마지막 창 잠금 후 별도 프로세스 재개방을 확인했다.

02-1 기준선: Windows 개발 환경에서 `python -m unittest discover -s tests -q` 13개 통과, 변경된 연결·서비스 모듈 compileall 통과. 애플리케이션 Python 소스의 직접 _password 참조 검색 결과 0건.

## Phase 01 · 2026-12-11

Windows 개발 가상환경 Python 3.14, cryptography 51.0.1, wheel 백엔드 OpenSSL 4.1.1. 모든 자격과 파일은 합성 데이터다.

| 하위 작업 | 명령 또는 방법 | 실제 결과 |
|---|---|---|
| 01-1 | 가상환경 pip show 및 pip check, PyPI 51.0.1 배포 JSON 조회 | 첫 설치 전 cryptography/argon2-cffi 미설치. wheel 설치 후 기존 cffi 2.1.1·pycparser 3.12 재사용. No broken requirements found. Windows AMD64·macOS arm64 wheel 확인. Intel macOS wheel 없음 |
| 01-2 | Argon2id(length=32, iterations=3, salt=b'synthetic-vector')에 합성 입력을 넣어 timeit.repeat(number=1, repeat=7) 중앙값 측정 | 65536 KiB/1 lane 134.9 ms, 131072 KiB/1 lane 250.9 ms, 65536 KiB/4 lanes 63.1 ms. 메모리는 요청 비용이고 프로세스 최대 RSS는 미측정 |
| 01-2~04 | `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` | 13개, 1.482초, OK. 양 슬롯의 DEK 일치·자격 오류·파일 MAC/태그/nonce/salt·슬롯 교환·KDF 호출 전 거부·필수 슬롯·복구 파일·공개 벡터·wire 상호운용·fsync/replace 실패 및 기존 파일 보존 검증 |
| 01-4 | compileall -q maeumnarae/core/key_manager.py tests/test_key_manager.py, git diff --check, git diff --exit-code HEAD -- maeumnarae/core/database.py maeumnarae/views | 통과. 라이선스 원문과 wheel의 LICENSE.BSD SHA-256 일치 |

macOS·동결 앱 실행, 저사양 PC 시간/최대 메모리, 여러 프로세스에서의 DB/파일 게시·강제 종료 및 디렉터리 내구성, 실제 UI/로그 수집은 후속 검증이다.

## Phase 00 기준선

2026-12-11 Windows, Python 3.14 가상환경. 아래 Phase 00 결과는 기존 동작과 설계 전제를 검사한 것이다. 새 슬롯·컨테이너·UI의 구현 시험은 아직 실행하지 않았다.

| 작업 | 실행/근거 | 실제 결과 |
|---|---|---|
| 00-1 S0 | git status --short --branch, git diff HEAD --stat, git ls-files tests packaging, rg -in으로 Python의 _password·Database(·PRAGMA key/rekey 및 서비스/UI 호출부 검색 | 시작 시 main 깨끗함. 직접 참조 전부 DESIGN 표에 기록. tests 추적 파일 없음 |
| 00-1 S0 | .\.venv\Scripts\python.exe -m unittest discover -s tests -v | 0건, NO TESTS RAN, 종료 코드 1. BUILDING.md의 XLSB 시험 안내와 현재 체크아웃의 시험 파일 상태가 다름 |
| 00-2 S0 | 아래 SQLCipher 실험. Zetetic 공식 API raw key 및 명시적 salt 설명과 대조 | sqlcipher3 0.6.4 / SQLCipher 4.19.0 community / SQLite 3.53.4. raw64·raw96 및 교차 키 실패 확인, 종료 코드 0. 예상된 오입력은 네이티브 HMAC 오류를 stderr에 출력 |
| 00-3 | 경계별 현재 소스와 내부 위협 모델 대조 | 읽기 전용 정적 검토 완료. 오프라인 전체 롤백과 같은 계정 메모리 접근 한계를 기록 |
| 00-4 C0 | 아래 합성 스키마 9 서비스 실험 | personal·counseling_school v3, full 실제 복원 및 안전 사본 존재/재개방 성공. v2 두 종류 사전 검사 성공, automatic created, 종료 코드 0 |
| 00-5 | 문서 집합·링크 검사 및 git diff --check | 문서 8개, UTF-8, 상대 문서 링크와 줄 끝 공백 검사. 변경 범위 확인 |

### Windows에서 S0와 C0를 재실행하는 방법

다음 두 블록을 각각 PowerShell here-string으로 `.\.venv\Scripts\python.exe -`에 전달한다. 실행한 명령 형식은 `@'` 다음 줄에 블록 본문을 놓고 닫는 줄에 `'@ | .\.venv\Scripts\python.exe -`를 넣는 방식이다. 생성물은 TemporaryDirectory 안에만 있다. 첫 블록의 오입력 검증 시 네이티브 오류가 표시될 수 있다.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from secrets import token_bytes
from contextlib import closing
from importlib.metadata import version
from sqlcipher3 import dbapi2 as db
def op(path, material):
    c = db.connect(str(path))
    c.execute("""PRAGMA key = "x'%s'" """ % material.hex())
    return closing(c)
with TemporaryDirectory() as tmp:
    p,q,r = [Path(tmp)/n for n in ('a.db','b.db','c.db')]
    a,b,s = token_bytes(32),token_bytes(32),token_bytes(16)
    with op(p,a) as c:
        print(version('sqlcipher3'), c.execute('pragma cipher_version').fetchone()[0], c.execute('select sqlite_version()').fetchone()[0])
        c.execute('create table sample(n)')
        c.execute('insert into sample values (7)')
        c.execute('pragma user_version=9')
        c.commit()
        with op(q,b) as dest:
            c.backup(dest)
    with op(q,b) as c:
        assert c.execute('select n from sample').fetchone()==(7,)
        assert c.execute('pragma user_version').fetchone()==(9,)
        assert not list(c.execute('pragma cipher_integrity_check'))
    with op(p,a) as c:
        assert c.execute('select n from sample').fetchone()==(7,)
    assert p.read_bytes()[:16] != q.read_bytes()[:16]
    with op(r,b+s) as c:
        c.execute('create table sample(n)')
        c.commit()
    assert r.read_bytes()[:16]==s
    for path,key in [(p,b),(q,a)]:
        with op(path,key) as c:
            try: c.execute('select count(*) from sqlite_master').fetchone()
            except db.DatabaseError: continue
            raise AssertionError('cross-open')
    print('PASS raw64 raw96 salt cross-key backup reopen user_version integrity')
```

```python
from tempfile import TemporaryDirectory
from pathlib import Path
from secrets import token_hex
from maeumnarae.core.database import Database
from maeumnarae.services.data_management.database_maintenance import initialize_app_database
from maeumnarae.services.data_management.backup_files import create_local_backup, prepare_restore, apply_restore
from maeumnarae.services.data_management.partial_backup import create_partial_backup
from maeumnarae.services.data_management.automatic_backup import run_automatic_backup
with TemporaryDirectory() as tmp:
    root = Path(tmp)
    secret = token_hex(16)
    def live(): return Database(secret, root/'synthetic.db')
    db = live()
    initialize_app_database(db)
    for kind in ('personal','counseling_school','full'):
        path = create_local_backup(db, kind=kind)
        plan = prepare_restore(db,path,secret,expected_kind=kind)
        assert plan.kind == kind
        assert apply_restore(db,plan).is_file()
        db = live()
        with db.session() as c: assert c.execute('pragma user_version').fetchone()[0] == 9
        print('file restore',kind,'PASS')
    for kind in ('personal','counseling_school'):
        path = root/(kind+'.db')
        path.write_bytes(create_partial_backup(db,kind))
        plan = prepare_restore(db,path,secret,expected_kind=kind)
        assert plan.kind==kind
        plan.close()
        print('v2 preflight',kind,'PASS')
    result = run_automatic_backup(db)
    print('automatic',result['status'])
    assert (db.path.parent/'backups').glob('automatic-*')
    assert any((db.path.parent/'backups').glob('automatic-*.db'))
    db.lock()
```

## 구현 단계별 합격 시험

| ID | 환경·입력 | 관찰해야 할 결과 | 현재 상태 |
|---|---|---|---|
| K1 | Argon2id/AES-GCM/HKDF 고정 벡터, 한글·따옴표·긴 기존 비밀번호, 과다 m/t/p·슬롯 수·중복 키·길이 | 표준 벡터 일치, 잘못된 형식은 KDF 호출 전 실패. 저사양 PC 시간·메모리 기록 | Phase 01 독립 시험 통과, 저사양 실측 대기 |
| K2 | 다른 DB/슬롯/용도/세대, 바뀐 nonce·tag·슬롯 삭제/중복, 재시도·로그 캡처 | 매번 새 KEK/nonce, 변경 거부, 민감 정보 미출력 | Phase 01 독립 시험 통과, 실제 세션 로그 검증 대기 |
| R1 | 비밀번호 분실, 슬롯 파일 누락, 복구 파일만/R만/둘 모두, 옛 복구 파일 | 유효 자료 조합만 복구, 구형 슬롯 차단, 실패 시 원본 보존. 새 비밀번호 변경에서 전체 복사·rekey 없음 | 02 신규 발급·복구 로그인 및 03 비밀번호 변경·분실 재설정·파일 누락 재구성·잘못된 자료 보존 통과. 변경 전후 DEK 동일 및 raw 경로에 복사/rekey 호출 없음 확인 |
| R2 | DEK 유출 및 교체, 복구 키 재발급, 이전 슬롯+당시 비밀번호·이전 백업 | 교체 후 새 자료로만 현재 DB 개방, 이전 백업은 당시 자격으로 복원. 동일 DEK 재포장의 한계를 독립 검증 | 06-B 실제 SQLCipher 교체, 구 키 거부, 보존 쌍 개방 및 교체 전후 자동 백업 키 분리 통과. 교체 전 자동 백업의 전체 복원 모의훈련은 07에서 확인 |
| M1 | 합성 legacy schema 1~9, 기존 짧은 비밀번호, WAL 미반영 행, 녹음·첨부·관계·시퀀스 | 원본 해시·자격과 안전 사본 확인, 데이터 의미와 FK 보존 | 미실행 |
| M2 | 준비·각 fsync/rename·내부 행 커밋·게시 후 재개방 경계의 종료, 읽기전용/공간부족, 동시 창·CLI·재시도 | 이전 또는 신규 쌍만 사용, 모호하면 정지, 복구 저널 임의 경로 거부. 오래된 전체 쌍의 탐지 한계 명시 | 미실행 |
| B1 | 수동/자동/안전 백업 각 2개, 잠긴 앱·다른 PC, 큰 오디오, 과거 복구 키 | 키 독립, 코드만으로 이식 복원, 운영 키/루트 및 제어 행 부재, 복사 시 일정한 버퍼 | 04 수동 백업의 키 독립·제어 행 제외·복구 키 재개방·잠금 거부 통과. 자동/안전·별도 PC·대용량 메모리 실측 미실행 |
| B2 | 잘못된 태그/manifest·payload, 손상/초과/경계 크기·중복/링크/압축 항목·비표준 SQL 스키마 | 경로 밖 생성 0건, KDF·메모리/디스크 상한, 취소·오류 시 원본 유지 | 04 컨테이너·변조·크기·취소 시험 통과. 05 외부 뷰·트리거·비정상 부분 행 거부 통과. 리소스 최대치 실측 미실행 |
| B3 | 자동 변경 없음/잠금/재시도, 이전·새 형식 혼재, 외장 장치 분리/소유 불명, 최신 사본 소실 | 재시도·보존 정책 유지, 원본·마지막 검증본 보호, 복원 초과 한도 성공 처리 금지 | 04 수동 저장 실패·중단·동명 파일 보존 통과. 자동/혼재 목록·외장 장치 분리 미실행 |
| L1 | 구형 전체 1~9, 부분 v1/5·v2/6~9·v3/9와 미지원 조합. 두 영역에 서로 다른 표식·첨부·오디오/캘린더 ID 충돌 배치 | 지원 형식만 허용, 변경/보존 영역과 바이트·작성자·연결 ID·개수 비교, 전체 원본 미변경 | 05 합성 전체 1~8 및 v1/5·v2/6~8 후보 검증, 9 전체 및 v2·v3 영역 교체 통과. 구형 실물·모든 ID 충돌 조합 미실행 |
| L2 | 첫 실행 복원, 기존 대상 전체/부분 복원·세 종류 초기화, 검사 뒤 다른 창에서 쓰기 | 안전 사본 복원, 자격·세대 정책 일치, 계획 재사용 거부, 초기화 후 실제 transcripts/audio 동작 기록 | 05 첫 설치·다른 대상·안전 사본·검사 후 변경·재사용 거부 통과. 초기화 세 종류는 후속 |
| D1 | Windows/macOS 개발/동결 앱·CLI, 폴더 권한·DLL·동시 프로세스·자동 잠금 | SQLCipher·Argon2id 로드, raw 키 재개방, 입력 해제, WAL/교체 내구성, 권한 및 비밀 로그 검사 | Windows 개발판 02의 GUI·CLI, 두 프로세스 및 잠금 시험 통과. 배포·타 플랫폼·정전은 대기 |
| D2 | Inno 설치/업데이트, DMG 설치, 작은 화면·키보드·포커스·라이트/다크 | 비전문가가 복구 자료 저장부터 재설정·복원까지 완료. 문구와 취소 불가 구간 확인 | 02 최초 화면 및 03의 세 대화상자, 04 백업 및 05 복원 미리보기의 작은 화면·테마·포커스 검사 통과. 설치본·전체 접근성·비전문가 실사용 미실행 |
