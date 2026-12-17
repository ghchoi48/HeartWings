<div align="center">
  <img src="resources/icons/logo.png" width="88" alt="마음나래 로고">
  <h1>마음나래 · HeartWings</h1>
  <p>학교와 Wee센터에서 학생별 상담 기록, 예약, 통계를 관리하는 데스크톱 앱입니다.</p>
  <p>
    <a href="https://github.com/ghchoi48/HeartWings/releases/latest"><strong>Windows용 다운로드</strong></a> ·
    <a href="https://ghchoi48.github.io/HeartWings/">홈페이지</a> ·
    <a href="https://ghchoi48.github.io/HeartWings/wiki/">사용 설명서</a> ·
    <a href="BUILDING.md">개발 및 빌드</a>
  </p>
</div>

![오늘의 일정과 위젯을 한눈에 볼 수 있는 마음나래 홈 화면](website/assets/home.png)

## 첫 상담 일지 작성하기

1. [최신 릴리스](https://github.com/ghchoi48/HeartWings/releases/latest)에서 이름이 `-windows-x64-setup.exe`로 끝나는 설치 파일을 내려받아 실행합니다.
2. 마음나래를 열고 DB 비밀번호를 정합니다. 화면에 표시되는 **복구 키**를 따로 보관한 뒤 학교 또는 Wee센터 정보를 입력합니다.
3. **학생 관리**에서 학생을 직접 등록하거나 [엑셀 명부를 가져옵니다](https://ghchoi48.github.io/HeartWings/wiki/students.html).
4. 학생을 선택하고 **상담 일지 → 새 상담 사례**에서 사례명을 저장합니다. 이후 같은 사례의 상담은 기존 사례를 선택해 이어서 기록합니다.
5. **새 상담 일지**에서 일시와 소요 시간, 상담 내용을 입력하고 **일지 저장**을 누릅니다. 상담을 마쳤다면 상태를 **완료**로 바꿔야 상담 통계에 반영됩니다.

## 상담 업무별 사용법

| 하려는 일 | 사용 방법 |
| --- | --- |
| 통합 검색 | 상단 **통합 검색** 버튼이나 **Ctrl+F**로 빠른 검색창을 엽니다. 검색어 입력란에서 **Enter**를 누르면 통합 검색 페이지에서 검색 대상, 검색 위치, 일치 방식과 제외할 단어를 지정할 수 있습니다. 결과를 선택하면 해당 기록이 열립니다. **설정 → 일반**에서 검색 대상을 선택하고 인덱스를 재구축할 수 있습니다. |
| [기존 기록 이관](https://ghchoi48.github.io/HeartWings/wiki/import.html) | 울산형 상담기록관리 XLSB 파일을 검사하고 학생 정보와 상담 기록을 가져옵니다. |
| [상담 예약](https://ghchoi48.github.io/HeartWings/wiki/calendar.html) | 캘린더에서 상담을 예약하고, 상담 후 예약에 연결된 일지를 열어 작성합니다. |
| [집단 상담](https://ghchoi48.github.io/HeartWings/wiki/journals.html#group) | 회기별로 상담 내용을 기록하고 참여 학생마다 출석과 참여 태도를 입력합니다. |
| [녹음 축어록](https://ghchoi48.github.io/HeartWings/wiki/journals.html#transcripts) | 참여자 동의를 확인하고 **설정 → AI**에서 [음성 모델을 설치합니다](https://ghchoi48.github.io/HeartWings/wiki/data.html#voice-model). 반복이나 머뭇거림을 살리려면 **Cohere Transcribe 2.0** 또는 **Nano**를 선택하세요. **자동(권장)**은 이 기기의 GPU를 먼저 시도하고, 사용할 수 없으면 CPU로 전환합니다. 화자별 발화를 검토해 일지에 연결합니다. |
| [상담일지 초안 작성](https://ghchoi48.github.io/HeartWings/wiki/journals.html#draft) | **설정 → AI → 언어 모델(LLM)**에서 모델을 설치하고 **LLM 채팅**에서 시험해 보세요. 일지 본문의 **상담일지 초안 작성**을 누르면 이 컴퓨터에서 현재 본문과 연결된 축어록을 정리합니다. 초안을 원문과 대조한 뒤 본문에 반영하고 일지를 저장하세요. |
| [통계와 보고서](https://ghchoi48.github.io/HeartWings/wiki/reports.html) | 기간별 실적을 확인하고 일지 PDF, 나이스(NEIS) 업로드용 XLSX 또는 내부결재용 상담대장을 만듭니다. |

| 학생별 상담 이력 | 월간 캘린더 |
| :---: | :---: |
| [![학생별 상담 타임라인](website/assets/wiki/student-history.png)](website/assets/wiki/student-history.png) | [![월별 일정과 상담 예약](website/assets/wiki/calendar.png)](website/assets/wiki/calendar.png) |

## 자료 보관과 복원

상담 기록과 첨부파일은 사용자 컴퓨터의 SQLCipher 암호화 데이터베이스에 저장됩니다. 기본적인 일지 작성과 조회는 오프라인에서도 가능합니다. 학교 정보·급식·날씨 조회, 외부 캘린더 연동, 음성·언어 모델 다운로드와 업데이트 확인에는 인터넷 연결이 필요합니다.

> [!IMPORTANT]
> 복구 키는 비밀번호를 잊었을 때와 자동 백업을 복원할 때 필요합니다. 키를 새로 발급해도 복구 키로 보호된 이전 자동 백업을 열려면 **백업 당시의 복구 키**가 필요합니다. 복구 키와 백업 파일은 서로 다른 안전한 곳에 보관하세요.

**설정 → 데이터·백업 → 백업·복원**에서 다음 작업을 할 수 있습니다.

- **컴퓨터를 옮기기 전**에는 전체 백업을 만들고 **이 컴퓨터에 보관된 백업**에서 **내보내기**를 누릅니다. 저장한 위치에 `.mnbak` 파일이 있는지 확인하세요.
- **자료를 복원할 때**는 보관 목록에서 복원할 항목을 선택하거나 백업 파일을 불러옵니다. 수동 백업에는 만들 때 정한 백업 비밀번호나 해당 파일 전용으로 발급한 복구 키를 사용하세요. 미리보기에서 교체되는 자료와 유지되는 자료를 확인한 뒤 복원을 확정하세요.

## 소스에서 실행하기

Python 3.14와 NiceGUI로 개발하며 데스크톱 창에는 pywebview를 사용합니다. [빌드 안내](BUILDING.md)에서 운영체제별 준비 사항, 가상환경 구성, 테스트, 설치 파일 생성과 검증 방법을 확인하세요.

문제가 생기면 [문제 해결 안내](https://ghchoi48.github.io/HeartWings/wiki/troubleshooting.html)를 확인하거나 [GitHub Issues](https://github.com/ghchoi48/HeartWings/issues)에 앱 버전, 운영체제와 재현 순서를 남겨 주세요. 학생 정보, 상담 내용, 비밀번호, 복구 키가 담긴 파일이나 화면은 올리지 마세요.
