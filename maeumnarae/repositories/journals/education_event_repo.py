"""교육/행사 기록의 조회와 저장."""
from maeumnarae.core.database import Database, NotFoundError
from maeumnarae.core.models import EducationEvent, EducationEventInput
from maeumnarae.repositories.journals.attachment_repo import insert_attachments
from maeumnarae.repositories.shared._support import check_page, input_values, now_text


class EducationEventRepository:
    def __init__(self, database: Database):
        self.database = database

    def list(self, *, limit=100, offset=0) -> list[EducationEvent]:
        check_page(limit, offset)
        with self.database.session() as connection:
            rows = connection.execute(
                'SELECT * FROM education_events ORDER BY event_date DESC, id DESC LIMIT ? OFFSET ?',
                (limit, offset)).fetchall()
            return [EducationEvent.model_validate(dict(row)) for row in rows]

    def list_summaries(self, *, limit=100, offset=0) -> list[dict]:
        check_page(limit, offset)
        with self.database.session() as connection:
            rows = connection.execute(
                '''SELECT id, title, category, event_date FROM education_events
                   ORDER BY event_date DESC, id DESC LIMIT ? OFFSET ?''',
                (limit, offset))
            return [dict(row) for row in rows]

    def get(self, event_id: int) -> EducationEvent | None:
        with self.database.session() as connection:
            row = connection.execute('SELECT * FROM education_events WHERE id=?', (event_id,)).fetchone()
            return EducationEvent.model_validate(dict(row)) if row else None

    def save(self, value: EducationEventInput, event_id: int | None = None, *, attachments=()) -> EducationEvent:
        data = input_values(value, EducationEventInput)
        data['updated_at'] = now_text()
        with self.database.session(write=True, topic='calendar') as connection:
            if event_id is None:
                cursor = connection.execute('''INSERT INTO education_events
                    (title, category, event_date, event_time, duration_minutes, location, audience, participant_count, facilitator, content, content_format, created_at, updated_at)
                    VALUES (:title, :category, :event_date, :event_time, :duration_minutes, :location, :audience, :participant_count, :facilitator, :content, :content_format,
                            :updated_at, :updated_at)''', data)
                event_id = cursor.lastrowid
            else:
                data['id'] = event_id
                cursor = connection.execute('''UPDATE education_events SET title=:title, category=:category,
                    event_date=:event_date, event_time=:event_time, duration_minutes=:duration_minutes,
                    location=:location, audience=:audience, participant_count=:participant_count, facilitator=:facilitator,
                    content=:content, content_format=:content_format, updated_at=:updated_at WHERE id=:id''', data)
                if not cursor.rowcount:
                    raise NotFoundError('교육/행사를 찾을 수 없습니다.')
            insert_attachments(connection, 'education', event_id, attachments)
            row = connection.execute('SELECT * FROM education_events WHERE id=?', (event_id,)).fetchone()
            return EducationEvent.model_validate(dict(row))
