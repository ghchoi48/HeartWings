"""학생·사례와 독립적인 로컬 상담목표 서식."""

from functools import lru_cache

from pydantic import TypeAdapter

from maeumnarae.core.case_models import GoalTemplate, GoalTemplateInput
from maeumnarae.core.paths import RESOURCE_ROOT
from maeumnarae.services.case_management.goals import DIRECTIONS, METHODS


@lru_cache(maxsize=1)
def examples() -> tuple[GoalTemplateInput, ...]:
    path = RESOURCE_ROOT / 'templates' / 'counseling_goals.json'
    return TypeAdapter(tuple[GoalTemplateInput, ...]).validate_json(path.read_bytes())


def matches(item, source, area, query):
    if source != 'all' and (source == 'mine') != isinstance(item, GoalTemplate):
        return False
    if area and item.area != area:
        return False
    text = ' '.join((item.name, item.area, item.goal, item.indicator, item.intervention,
                     METHODS[item.evaluation], DIRECTIONS.get(item.direction, ''))).casefold()
    return all(word in text for word in query.casefold().split())
