"""학생별 심리검사 일지 저장과 조회."""
from maeumnarae.core.database import Database, NotFoundError
from maeumnarae.core.models import PsychologicalTest, PsychologicalTestInput
from maeumnarae.repositories.journals.attachment_repo import insert_attachments
from maeumnarae.repositories.shared._support import check_page, input_values, now_text


class PsychologicalTestRepository:
    def __init__(self, database: Database):
        self.database = database

    def get(self, entry_id: int) -> PsychologicalTest | None:
        with self.database.session() as connection:
            row = connection.execute('SELECT * FROM psychological_tests WHERE id=?', (entry_id,)).fetchone()
            return PsychologicalTest.model_validate(dict(row)) if row else None

    def count(self, student_id: int) -> int:
        with self.database.session() as connection:
            return connection.execute('SELECT COUNT(*) FROM psychological_tests WHERE student_id=?',
                                      (student_id,)).fetchone()[0]

    def list(self, student_id: int, *, limit=20, offset=0) -> list[PsychologicalTest]:
        check_page(limit, offset)
        with self.database.session() as connection:
            rows = connection.execute(
                'SELECT * FROM psychological_tests WHERE student_id=? ORDER BY test_date DESC, id DESC LIMIT ? OFFSET ?',
                (student_id, limit, offset)).fetchall()
            return [PsychologicalTest.model_validate(dict(row)) for row in rows]

    def save(self, value: PsychologicalTestInput, entry_id: int | None = None, *, attachments=()) -> PsychologicalTest:
        data = input_values(value, PsychologicalTestInput)
        data['updated_at'] = now_text()
        with self.database.session(write=True) as connection:
            if entry_id is None:
                cursor = connection.execute('''INSERT INTO psychological_tests
                    (student_id, title, test_date, target, test_time, duration_minutes, content, content_format, created_at, updated_at)
                    VALUES (:student_id, :title, :test_date, :target, :test_time, :duration_minutes, :content, :content_format, :updated_at, :updated_at)''', data)
                entry_id = cursor.lastrowid
            else:
                data['id'] = entry_id
                cursor = connection.execute('''UPDATE psychological_tests SET title=:title,
                    test_date=:test_date, target=:target, test_time=:test_time,
                    duration_minutes=:duration_minutes, content=:content, content_format=:content_format, updated_at=:updated_at
                    WHERE id=:id AND student_id=:student_id''', data)
                if not cursor.rowcount:
                    raise NotFoundError('심리검사 일지를 찾을 수 없습니다.')
            insert_attachments(connection, 'test', entry_id, attachments)
            row = connection.execute('SELECT * FROM psychological_tests WHERE id=?', (entry_id,)).fetchone()
            return PsychologicalTest.model_validate(dict(row))
