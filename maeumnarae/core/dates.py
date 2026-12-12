"""한국 표준시 기준 날짜와 학년도 계산."""

from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def today_kst() -> date:
    return datetime.now(KST).date()


def school_year(day: date) -> int:
    """3월 1일에 시작하는 학년도의 시작 연도를 반환한다."""
    return day.year if day.month >= 3 else day.year - 1


def current_school_year() -> int:
    return school_year(today_kst())
