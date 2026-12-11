# 설계 결정 기록

## Phase 01 확정 사항

사용자 요청에 따라 password는 필수, recovery는 선택으로 바꿨다. 복구 코드 없이 시작한 사용자는 별도 복구 파일을 발급할 수 없다. 이후 복구 슬롯을 추가하면 같은 DEK를 보호한다. 기존 문서 전체에 대한 MAC을 먼저 확인한 뒤에만 새 슬롯 집합을 만든다.

RFC 9106의 메모리 제한 권장은 64 MiB, 3회, 4 lanes다. 여기서는 Phase 00의 1 lane을 유지해 한 작업의 CPU 병렬 사용량을 제한한다. Windows 개발 PC에서 7회 중앙값은 64 MiB/1 lane 134.9 ms, 128 MiB/1 lane 250.9 ms, 64 MiB/4 lanes 63.1 ms였다. 학교 PC 실측과 macOS 실측은 남아 있다. 별도 argon2-cffi 패키지 없이 cryptography wheel의 Argon2id를 사용한다. [RFC 9106 §4](https://www.rfc-editor.org/rfc/rfc9106.html#section-4)

2026-12-11 기준. 세부 형식·게시 순서는 [설계](DESIGN.md)가 기준이다.

| 결정 | 근거와 사용자에게 미치는 영향 |
|---|---|
| 운영 키는 SQLCipher 32바이트 raw key | 비밀번호 변경 비용을 슬롯 및 내부 제어 행 갱신으로 한정한다. 기본 파일 salt를 SQLCipher에 맡겨 별도 salt 파일 의존성을 피한다. [공식 API](https://www.zetetic.net/sqlcipher/sqlcipher-api/) |
| cryptography의 Argon2id, AESGCM, HKDF, HMAC 사용 | 직접 암호 알고리즘을 구현하지 않는다. 64 MiB/3회/1 lane은 이 프로젝트 v1 프로필이다. 배포판의 OpenSSL 지원과 학교 PC의 지연은 Phase 01에서 측정한다. [라이브러리 문서](https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/) |
| 인증 방법 추가·변경과 키 교체를 분리 | 이전 슬롯의 복사본이 존재하면 비밀번호 변경만으로 같은 DEK를 회수할 수 없다. 유출·인수인계 시 새 DEK, 새 복구 자료, 재검증된 DB로 교체한다 |
| 복구 키와 암호화된 복구 파일을 분리 | 키 관리 파일이 사라졌을 때 사용자가 보관한 복구 슬롯으로 DEK를 풀 수 있다. 백업과 당시 복구 키는 운영 파일 없이도 다른 PC에서 쓸 수 있다 |
| 백업마다 새 키, 자동 백업에는 백업 전용 파생 루트 | 평소 잠금 해제 중 추가 입력 없이 자동 백업을 유지한다. 백업에 운영 슬롯을 넣으면 파일마다 키를 바꾼 효과가 훼손된다. R 재발급 전 백업의 당시 자격을 안내한다 |
| ZIP_STORED .mnbak와 인증된 manifest | 암호화 DB는 추가 압축의 실익이 적다. 제한된 멤버와 고정 저장 방식을 사용하면 스트리밍 검증과 용량 계산이 가능하다 |
| 소스 비밀번호와 복원 대상 자격 분리 | 기존 대상은 현재 자격 유지, 최초 복원은 새 자격 발급. 과거 담당자가 작성한 백업으로 현 담당자의 잠금 수단이 교체되는 일을 방지한다 |
| 저널이 있는 파일 교체, 온라인 단독 파일 rekey 제외 | DB와 슬롯의 부분 교체·정전·WAL까지 복구 단위로 다룬다. CPU·디스크 비용과 임시 공간이 늘어도 이전 쌍을 검증할 수 있다 |
| 경로 해시와 DB ID 분리, 로컬 오프라인 모델 유지 | 같은 경로의 신규 DB를 기존 DB로 간주하여 백업을 정리하는 일을 방지한다. 완전한 과거 쌍의 악의적 롤백 탐지는 보장하지 않는다 |
