"""홈 위젯 등록부. 각 위젯의 UI와 동작은 개별 모듈에서 관리한다."""

from maeumnarae.widgets.today import Today
from maeumnarae.widgets.weather import Weather
from maeumnarae.widgets.memo import Memo
from maeumnarae.widgets.meal import Meal
from maeumnarae.widgets.digital_clock import DigitalClock
from maeumnarae.widgets.todo_list import TodoList
from maeumnarae.widgets.teacher_search import TeacherSearch
from maeumnarae.widgets.scheduled_journals import ScheduledJournals
from maeumnarae.widgets.school_timetable import SchoolTimetable
from maeumnarae.widgets.calendar import CalendarWidget
from maeumnarae.widgets.followups import Followups
from maeumnarae.widgets.goals import Goals

WIDGETS = {widget.kind: widget for widget in (Today, DigitalClock, TodoList, TeacherSearch, Meal, Memo, Weather,
                                           ScheduledJournals, Followups, Goals, SchoolTimetable, CalendarWidget)}
