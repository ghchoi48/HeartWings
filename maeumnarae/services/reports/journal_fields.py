"""일지 서식에 공개하는 항목과 가상 미리보기 자료."""
from datetime import datetime, timedelta

from maeumnarae.core.dates import KST
from maeumnarae.services.reports.journal_print_models import KINDS, PrintRecord, PrintSnapshot

COMMON = ('일지종류', '제목', '일시', '날짜', '시작시간', '종료시간', '소요시간', '작성자', '본문')
STUDENT = ('학생명', '학년', '반', '번호', '학년반번호', '학적상태')
FIELDS = {
    'individual': STUDENT + ('사례명', '회기', '상담방법', '상담대상', '상담분야', '후속조치'),
    'group': ('집단명', '진행자', '상담영역', '운영기간', '상담목표', '참여학생', '출석학생', '회기', '후속조치'),
    'special': STUDENT + ('특별교육명', '관련법령', '사건번호', '회기', '교육대상', '후속조치'),
    'consultation': ('교사성명', '자문분야', '회기', '후속조치'),
    'test': STUDENT + ('검사명', '검사대상'),
    'education': ('구분', '교육행사명', '장소', '대상', '참여인원', '담당자'),
}
DETAIL_KEYS = {
    '사례명': '사례/교육명', '특별교육명': '사례/교육명', '상담방법': '상담 방법',
    '상담대상': '상담 대상', '교육대상': '상담 대상', '상담분야': '상담 분야',
    '상담영역': '상담 분야', '진행자': '담당자 / 강사', '담당자': '담당자 / 강사',
    '관련법령': '근거 법률', '사건번호': '사건 번호', '자문분야': '자문 분야',
    '검사대상': '검사 대상', '구분': '유형', '참여인원': '참여 인원',
}


def field_names(kind):
    return COMMON + FIELDS[kind]


def individual_time(record):
    start = record.moment.astimezone(KST)
    if record.minutes is None:
        return start.strftime('%Y-%m-%d %H:%M')
    end = start + timedelta(minutes=record.minutes)
    return start.strftime('%Y-%m-%d %H:%M') + '~' + end.strftime(
        '%H:%M' if start.date() == end.date() else '%Y-%m-%d %H:%M')


def enrollment_text(record):
    if record.enrollment_status and record.enrollment_status != '재학':
        return record.enrollment_status
    return ' '.join(v for v in (
        f'{record.grade}학년' if record.grade is not None else '',
        f'{record.classroom}반' if record.classroom else '',
        f'{record.student_number}번' if record.student_number else '') if v)


def field_values(record):
    """마스킹을 적용한 출력 레코드만 사용한다. 본문은 별도의 서식 블록으로 처리한다."""
    start = record.moment.astimezone(KST)
    end = start + timedelta(minutes=record.minutes) if record.minutes is not None else None
    details = dict(record.details)
    values = {
        '일지종류': KINDS[record.kind], '제목': record.title, '일시': individual_time(record),
        '날짜': start.strftime('%Y-%m-%d'), '시작시간': start.strftime('%H:%M'),
        '종료시간': end.strftime('%H:%M') if end else '',
        '소요시간': f'{record.minutes}분' if end else '', '작성자': record.author,
        '학생명': record.subject, '학년': record.grade, '반': record.classroom,
        '번호': record.student_number, '학년반번호': enrollment_text(record),
        '학적상태': record.enrollment_status, '집단명': record.subject, '교사성명': record.subject,
        '회기': f'{record.session_number}회기' if record.session_number else '',
        '참여학생': ', '.join(name for _, name in record.participants) or
                    ', '.join(a['name'] for a in record.attendance),
        '출석학생': ', '.join(a['name'] for a in record.attendance if a['attended']),
        '검사명': record.title, '교육행사명': record.title, '후속조치': record.follow_up,
    }
    result = {}
    for key in field_names(record.kind):
        if key != '본문':
            value = values.get(key, details.get(DETAIL_KEYS.get(key, key), ''))
            result[key] = '' if value is None else str(value)
    return result


def sample_snapshot(kind, long=False):
    subject_type, name = {
        'consultation': ('teacher', '김예시'), 'group': ('group', '마음 성장반'),
        'education': ('event', '교육/행사'),
    }.get(kind, ('student', '이하늘'))
    title = {'test': '학습 유형 검사', 'education': '친구와 대화하는 법'}.get(kind, KINDS[kind] + ' 예시')
    details = {'사례/교육명': '학교생활 적응', '상담 방법': '대면', '상담 대상': '학생',
               '상담 분야': '교우관계', '담당자 / 강사': '김마음', '운영기간': '2026-03-02 ~ 2026-04-30',
               '상담목표': '생각과 감정을 말로 표현하기', '근거 법률': '예시 법령', '사건 번호': '예시-01',
               '자문 분야': '학교생활', '검사 대상': '학생', '유형': '교육', '참여 인원': '24',
               '장소': '상담실', '대상': '2학년'}
    body = '<p><strong>가상 자료</strong>로 작성한 일지입니다.</p>' + ''.join(
        f'<p>{i}. 오늘 경험한 일을 돌아보고 서로의 마음을 이해하는 방법을 연습했습니다.</p>'
        for i in range(1, 81 if long else 3))
    record = PrintRecord(kind, 1, subject_type, 1, name, datetime(2026, 3, 12, 10, tzinfo=KST),
                         title, '김마음', 'completed', 50, body, 'html', '다음 시간에 실천 경험 나누기',
                         tuple(details.items()), ({'student_id': 1, 'name': '이하늘', 'attended': True},),
                         '재학', 2, '3', '7', 2, ((1, '이하늘'), (2, '박가람')))
    return PrintSnapshot('예시중학교', (record,))
