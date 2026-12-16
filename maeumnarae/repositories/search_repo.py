"""학생, 일지, 일정, 축어록을 한 번에 찾는 로컬 통합 검색."""

from dataclasses import dataclass

from maeumnarae.core.database import Database
from maeumnarae.core.search_index import SCOPES, SOURCES, build_index, drop_index, index_exists, search_text
from maeumnarae.repositories.shared._support import check_page

PAGE_SIZE = 20
MAX_QUERY = 200
SEARCH_FIELDS = {'all': '전체', 'title': '이름·제목', 'detail': '관련 정보 (학생명, 날짜 등)', 'body': '본문'}


@dataclass(frozen=True)
class SearchHit:
    source: str
    record_id: int
    owner_id: int | None
    title: str
    detail: str
    excerpt: str


def _excerpt(body, terms, width=100):
    if len(body) <= width:
        return body
    folded = body.lower()
    positions = (folded.find(term.lower()) for term in terms)
    first = min((pos for pos in positions if pos >= 0), default=0)
    start = max(0, min(first - 24, len(body) - width))
    end = start + width
    return ('…' if start else '') + body[start:end] + ('…' if end < len(body) else '')


class SearchRepository:
    def __init__(self, database: Database):
        self.database = database

    def rebuild(self):
        with self.database.session(write=True) as connection:
            drop_index(connection)
            build_index(connection)
            return connection.execute('SELECT count(*) FROM search_documents').fetchone()[0]

    def search(self, query: str, scopes=None, *, limit=PAGE_SIZE, offset=0,
               field='all', phrase=False, exclude='') -> list[SearchHit]:
        query = search_text(query)
        exclude = search_text(exclude)
        if field not in SEARCH_FIELDS:
            raise ValueError('검색 위치를 확인해 주세요.')
        if any(len(text) > MAX_QUERY or '\x00' in text for text in (query, exclude)):
            raise ValueError(f'검색어를 {MAX_QUERY}자 이내의 텍스트로 입력해 주세요.')
        check_page(limit, offset)
        selected = SCOPES if scopes is None else set(scopes)
        sources = [name for name, source in SOURCES.items() if source.scope in selected]
        terms = [query] if phrase and query else list(dict.fromkeys(query.split()))
        excluded = list(dict.fromkeys(exclude.split()))
        if not terms or not sources:
            return []
        with self.database.session() as connection:
            if index_exists(connection):
                return self._find(connection, sources, terms, limit, offset, field, excluded)
        # First use of an existing (or restored) DB. Concurrent clients may have
        # built it between the read transaction and acquiring the writer lock.
        with self.database.session(write=True) as connection:
            if not index_exists(connection):
                build_index(connection)
            return self._find(connection, sources, terms, limit, offset, field, excluded)

    @staticmethod
    def _find(connection, sources, terms, limit, offset, field, excluded):
        params = dict(limit=limit, offset=offset)
        for i, source in enumerate(sources):
            params[f's{i}'] = source
        slots = ','.join(f':s{i}' for i in range(len(sources)))
        conditions = [f'd.source IN ({slots})']
        if 'calendar_events' in sources:
            conditions.append("""(d.source != 'calendar_events' OR d.owner_id IN
                (SELECT id FROM calendars WHERE source='custom' AND visible=1))""")
        tables = 'search_documents d'
        order = []
        long_terms = [term for term in terms if len(term) >= 3]
        if long_terms:
            # Double quotes make each term literal, including FTS operators and quotes.
            params['match'] = ' AND '.join('"' + term.replace('"', '""') + '"' for term in long_terms)
            if field != 'all':
                params['match'] = f"{field} : ({params['match']})"
            tables += ' JOIN search_fts ON search_fts.rowid=d.id'
            conditions.append('search_fts MATCH :match')
            order.append('bm25(search_fts, 8.0, 3.0, 1.0)')
        short_scores = []
        columns = ('title', 'detail', 'body') if field == 'all' else (field,)

        def contains(key, term):
            params[key] = '%' + term.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
            like = f"LIKE :{key} ESCAPE '!'"
            return '(' + ' OR '.join(f'd.{column} {like}' for column in columns) + ')'

        for i, term in enumerate(t for t in terms if len(t) < 3):
            conditions.append(contains(f't{i}', term))
            if field == 'all':
                like = f"LIKE :t{i} ESCAPE '!'"
                short_scores.append(f'(CASE WHEN d.title {like} THEN 8 WHEN d.detail {like} THEN 3 ELSE 0 END)')
        for i, term in enumerate(excluded):
            conditions.append('NOT ' + contains(f'e{i}', term))
        if short_scores:
            order.append(' + '.join(short_scores) + ' DESC')
        order.extend(('d.title COLLATE NOCASE', 'd.source', 'd.record_id'))
        rows = connection.execute(f"""SELECT d.source, d.record_id, d.owner_id, d.title, d.detail, d.body
            FROM {tables} WHERE {' AND '.join(conditions)} ORDER BY {', '.join(order)}
            LIMIT :limit OFFSET :offset""", params)
        return [SearchHit(row['source'], row['record_id'], row['owner_id'], row['title'],
                          row['detail'], _excerpt(row['body'], terms)) for row in rows]
