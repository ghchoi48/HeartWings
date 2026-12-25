"""작성 목적과 출력 단위는 앱이 결정한다. 원문·가설·모델 출력은 지시나 항목 키로 쓰지 않는다."""

from dataclasses import dataclass, field
from datetime import datetime

from maeumnarae.services.case_management.formulation import APPROACHES
from maeumnarae.services.language_models import LanguageModelError

EDIT = dict(polish='문장 다듬기', shorten='간결하게 정리', formal='보고서 문체로 변환',
            dedupe='중복 문장 정리', summarize='선택 영역 요약')
TASKS = {
    'intake': dict(interview='면접 기록 항목별 정리', stt='STT 전사에서 접수 면접 초안 작성',
                   providers='정보 제공자별 진술 정리', missing='미확인 항목과 추가 질문'),
    'formulation': dict(five_p='5P 항목별 분류', related='관련 상담 기록 탐색', supporting='가설을 뒷받침하는 기록',
                        conflicting='가설과 일치하지 않는 기록', recent='이전 개념화 이후 새 기록 요약'),
    'closing': dict(sessions='회기별 진행 과정 요약', compare='초기와 최근 기록 비교',
                    goals='목표별 변화 정리', narrative='종결보고서 서술형 초안'),
}
FOCUS = {'related', 'supporting', 'conflicting'}
REQUIRED = dict(stt='utterance', sessions='journal', compare='journal', goals='goal', related='journal')
RECENT = ('journal', 'test', 'goal', 'plan')
_INSTRUCTIONS = {
    'interview': '선택한 면접 기록을 해당 항목으로 분류하세요.',
    'stt': '전사 발화만 사용하세요. 질문을 답변으로 오인하지 말고 화자와 불명확한 표현을 보존하세요.',
    'providers': '정보 제공자별로 줄을 나누고 각 진술 앞에 제공자를 쓰세요. 서로 다른 진술을 합치지 마세요.',
    'missing': '선택한 자료만으로 확인되지 않는 접수 정보와 추가 질문을 제안하세요. 답을 추정하지 마세요.',
    'five_p': '5P 중 요청한 요인에 해당하는 기록만 분류하세요. 원인이나 인과관계를 추론하지 마세요.',
    'related': '상담자가 제시한 주제와 직접 관련된 회기와 해당 발언·행동을 찾아 인용하세요.',
    'supporting': '상담자 가설을 뒷받침할 수 있는 구체적인 발언이나 행동만 찾으세요. 가설을 확정하지 마세요.',
    'conflicting': '상담자 가설과 어긋나는 발언, 행동, 예외만 찾으세요. 정보 부재는 반증이 아닙니다.',
    'recent': '이전 개념화 저장 이후 새로 등록된 자료만 요약하세요. 기존 판단의 변경을 추정하지 마세요.',
    'sessions': '이 회기의 상담 내용과 진행 과정을 간단히 요약하세요. 회기 번호를 추측하지 마세요.',
    'compare': '시간순으로 제공한 초기와 최근 두 기록을 모두 인용해 같은 주제의 차이와 공통점을 비교하세요.',
    'goals': '이 목표의 평가 주체·시점·척도별로 기록된 변화만 정리하세요. 달성 여부를 판정하지 마세요.',
    'narrative': '종결보고서 해당 부분의 서술형 문단을 작성하세요. 종결 사유나 결정을 추정하지 마세요.',
    'polish': '뜻과 어조를 유지하며 맞춤법과 어색한 문장만 다듬으세요.',
    'shorten': '핵심 의미와 유보 표현을 보존하고 간결하게 줄이세요.',
    'formal': '기록된 의미를 유지하고 중립적인 보고서 문체로 바꾸세요.',
    'dedupe': '중복 문장만 정리하세요. 시점·화자·내용이 다른 문장은 유지하세요.',
    'summarize': '선택한 부분의 핵심만 짧게 요약하세요.',
}
_INTERVIEW = (('presenting_problem', '주호소 내용'), ('client_expectations', '내담자의 기대'),
              ('initial_observation', '상담자 관찰 내용'), ('initial_plan', '초기 상담 계획 및 합의'))
_GROUPS = dict(interview=_INTERVIEW, stt=_INTERVIEW[:2],
               five_p=tuple((key, label) for key, label, _ in APPROACHES['five_p'][1][:5]),
               narrative=(('initial_concern', '초기 주호소'), ('events', '진행 과정과 주요 사건'),
                          ('difficulties', '남은 어려움과 확인할 사항')))


@dataclass(frozen=True)
class Writing:
    task: str
    focus: str = field(default='', repr=False)
    excerpt: str = field(default='', repr=False)
    since: datetime | None = None

    @property
    def instruction(self):
        return _INSTRUCTIONS[self.task]

    def steps(self, kind, materials):
        """각 결과에 사용할 원문 번호(0부터 시작)를 확정한 뒤 모델을 연다."""
        task = self.task
        if task not in TASKS[kind] and task not in EDIT:
            raise LanguageModelError('보고서와 작성 작업을 확인하세요.')
        if task in EDIT:
            if materials or not self.excerpt.strip():
                raise LanguageModelError('편집 중인 항목에서 문장을 선택하세요.')
            return [('', EDIT[task], (0,))]
        if self.excerpt or not materials or (task in REQUIRED and any(
                m.item.source != REQUIRED[task] for m in materials)):
            raise LanguageModelError('작업에 맞는 기록을 선택하세요.')
        if task in FOCUS and not 0 < len(self.focus.strip()) <= 2000:
            raise LanguageModelError('검색 주제 또는 상담자 가설을 2,000자 이내로 입력하세요.')
        if task == 'recent' and (not self.since or any(m.item.source not in RECENT or
                datetime.fromisoformat(m.item.created) <= self.since for m in materials)):
            raise LanguageModelError('이전 개념화 저장 이후에 등록한 자료만 선택하세요.')
        indices = tuple(range(len(materials)))
        if task in ('sessions', 'compare'):
            indices = tuple(sorted(indices, key=lambda i: (materials[i].moment, materials[i].item.key)))
            if task == 'compare':
                if len(indices) < 2 or materials[indices[0]].moment == materials[indices[-1]].moment:
                    raise LanguageModelError('시각이 다른 초기·최근 일지를 선택하세요.')
                indices = (indices[0], indices[-1])
        if task == 'providers' and all(m.item.source == 'utterance' for m in materials):
            speakers = {}
            for i, material in enumerate(materials):
                speaker = material.text.partition(' · ')[0]
                speakers.setdefault(speaker, []).append(i)
            return [('', speaker + ' 진술', tuple(group)) for speaker, group in speakers.items()]
        if task in ('sessions', 'goals'):
            return [('events', materials[i].item.title, (i,)) for i in indices]
        sections = _GROUPS.get(task, (('', TASKS[kind][task]),))
        return [(key, title, indices) for key, title in sections]


# 항목 설명은 기본 서식의 고정 문구만 사용한다.
_HINTS = {key: hint for key, _, hint in APPROACHES['five_p'][1][:5]}
_HINTS.update(
    presenting_problem='학생이 현재 호소하는 어려움만 쓰세요.',
    client_expectations='학생이 직접 밝힌 바람만 쓰세요.',
    initial_observation='상담자가 직접 관찰한 행동만 쓰세요. 학생의 자기보고는 관찰이 아닙니다.',
    initial_plan='명시적으로 합의한 계획만 쓰세요. 개인의 바람이나 제안은 합의가 아닙니다.',
    initial_concern='초기 호소만 쓰세요.', events='기록된 상담 진행과 사건만 쓰세요.',
    difficulties='남아 있다고 명시된 어려움만 쓰세요.',
)


def section_instruction(task, key):
    if task not in _GROUPS:
        return ''
    title = dict(_GROUPS[task])[key]
    return (f'이번 항목은 “{title}”입니다. {_HINTS[key]} 다른 항목의 내용을 반복하지 마세요. '
            f'“{title}”의 직접 근거가 없다면 basis와 text 모두 "확인 필요"로 답하세요.')
