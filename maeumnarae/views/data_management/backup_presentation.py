"""백업 화면에서 사용하는 날짜 표시."""
from datetime import datetime


def backup_time(value):
    if not value:
        return '기록 없음'
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return str(value)
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return moment.strftime('%Y년 %m월 %d일 %H:%M')
