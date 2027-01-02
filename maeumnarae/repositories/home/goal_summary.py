"""홈에는 건수만, 상담자 목록에는 선택한 조건의 한 페이지씩 반환한다."""

from datetime import datetime, time, timedelta

from maeumnarae.core.dates import KST
from maeumnarae.repositories.shared._support import utc_text

PAGE_SIZE = 20
METRICS = ('active', 'upcoming', 'past', 'achieved', 'unrated')

# 목록과 집계가 같은 경계일·평가 정의를 쓴다. 개입·변화만 기록한 행은 평가에서 제외한다.
_FLAGS = """
WITH measured AS (
    SELECT r.goal_id, max(r.reviewed_on) AS last_day
    FROM case_goal_reviews r
    LEFT JOIN counseling j ON j.id=r.counseling_id AND j.case_id=r.case_id
    WHERE r.reviewed_on<=:today AND (r.counseling_id IS NULL OR
          (j.status='completed' AND j.starts_at<=:now))
      AND (r.score IS NOT NULL OR (json_extract(r.criteria_json,'$.evaluation')='narrative'
           AND length(trim(r.notes))>0))
    GROUP BY r.goal_id
), achieved_dates AS (
    SELECT goal_id, max(changed_at) AS reached
    FROM case_goal_changes
    WHERE action='edit' AND changed_at>=:recent AND changed_at<=:now
      AND json_extract(changes_json,'$.status')='achieved'
      AND json_extract(before_json,'$.status')!='achieved'
    GROUP BY goal_id
), flags AS (
    SELECT g.id, g.case_id, g.status='active' AS active,
           g.status NOT IN ('ended','achieved') AND g.review_on BETWEEN :today AND :until AS upcoming,
           g.status NOT IN ('ended','achieved') AND g.review_on<:today AS past,
           g.status='achieved' AND a.reached IS NOT NULL AS achieved,
           g.status='active' AND coalesce(m.last_day,g.set_on,date(g.created_at,'+9 hours'))<=:cutoff AS unrated,
           m.last_day, a.reached
    FROM case_goals g LEFT JOIN measured m ON m.goal_id=g.id
    LEFT JOIN achieved_dates a ON a.goal_id=g.id
)
"""


def query_goals(database, today, ahead, gap, metric=None, offset=0):
    params = dict(today=today.isoformat(), until=(today + timedelta(days=ahead)).isoformat(),
                  cutoff=(today - timedelta(days=gap)).isoformat(),
                  recent=utc_text(datetime.combine(today - timedelta(days=29), time.min, KST)),
                  now=utc_text(datetime.now(KST)), limit=PAGE_SIZE + 1, offset=offset)
    with database.session() as con:
        if metric is None:
            columns = ', '.join(f'count(*) FILTER (WHERE {key}) AS {key}' for key in METRICS)
            return dict(con.execute(_FLAGS + f'SELECT {columns} FROM flags', params).fetchone())
        if metric not in METRICS or offset < 0:
            raise ValueError('목록 조건을 확인하세요.')
        rows = con.execute(_FLAGS + f"""
            SELECT c.student_id, c.id AS case_id, c.created_at, c.title, s.name, g.id, g.goal,
                   g.review_on, f.last_day, date(f.reached,'+9 hours') AS reached
            FROM flags f JOIN case_goals g ON g.id=f.id
            JOIN counseling_cases c ON c.id=f.case_id JOIN students s ON s.id=c.student_id
            WHERE f.{metric}
            ORDER BY f.reached DESC, g.review_on IS NULL, g.review_on, g.id LIMIT :limit OFFSET :offset
        """, params)
        return [dict(row) for row in rows]
