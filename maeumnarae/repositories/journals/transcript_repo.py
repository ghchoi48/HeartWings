"""Session-scoped transcripts, optimistic edits and optional encrypted audio chunks."""
from dataclasses import dataclass
import json

from maeumnarae.core.database import ConflictError, NotFoundError


@dataclass
class Transcript:
    filename: str
    roles: dict
    segments: list
    audio: bytes = b''
    id: int | None = None
    revision: int = 0
    title: str = ''


def timestamp(seconds):
    seconds = int(seconds)
    return f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}'


def plain_text(draft):
    return '\n'.join(f'[{timestamp(row["start"])}] {draft.roles[row["speaker"]]}: {row["text"]}'
                     for row in draft.segments)


def insert_transcript(connection, owner, draft):
    cursor = connection.execute(
        'INSERT INTO transcripts(counseling_id,filename,roles,segments,title) VALUES (?,?,?,?,?)',
        (owner, draft.filename, json.dumps(draft.roles, ensure_ascii=False),
         json.dumps(draft.segments, ensure_ascii=False), draft.title.strip() or draft.filename))
    size = 1024 * 1024
    for offset in range(0, len(draft.audio), size):
        connection.execute('INSERT INTO transcript_audio VALUES (?,?,?)',
                           (cursor.lastrowid, offset // size, draft.audio[offset:offset + size]))
    return cursor.lastrowid


class TranscriptRepository:
    def __init__(self, database):
        self.database = database

    def destinations(self):
        with self.database.session() as connection:
            return [dict(row) for row in connection.execute(
                '''SELECT c.id, c.created_at, c.starts_at, c.title, s.name, k.title AS case_title
                   FROM counseling c JOIN students s ON s.id=c.student_id
                   JOIN counseling_cases k ON k.id=c.case_id ORDER BY c.starts_at DESC, c.id DESC''')]

    def overview(self):
        with self.database.session() as connection:
            return [dict(row) for row in connection.execute(
                '''SELECT t.id, t.title, t.filename, t.counseling_id, c.created_at, c.starts_at, s.name
                   FROM transcripts t LEFT JOIN counseling c ON c.id=t.counseling_id
                   LEFT JOIN students s ON s.id=c.student_id ORDER BY t.id DESC''')]

    def list(self, owner):
        with self.database.session() as connection:
            return [(row[0], row[1]) for row in connection.execute(
                'SELECT id,filename FROM transcripts WHERE counseling_id=? ORDER BY id', (owner,))]

    def load(self, owner, key):
        with self.database.session() as connection:
            row = connection.execute('SELECT * FROM transcripts WHERE id=? AND counseling_id IS ?', (key, owner)).fetchone()
            if row is None:
                raise NotFoundError('축어록을 찾을 수 없습니다.')
            audio = b''.join(part[0] for part in connection.execute(
                'SELECT content FROM transcript_audio WHERE transcript_id=? ORDER BY part', (key,)))
            return Transcript(row['filename'], json.loads(row['roles']), json.loads(row['segments']),
                              audio, key, row['revision'], row['title'] or row['filename'])

    def save(self, owner, created_at, draft):
        with self.database.session(write=True) as connection:
            if owner is not None and not connection.execute('SELECT 1 FROM counseling WHERE id=? AND created_at=?',
                                      (owner, created_at)).fetchone():
                raise NotFoundError('선택한 회기가 변경되었거나 삭제되었습니다.')
            if draft.id is None:
                return insert_transcript(connection, owner, draft)
            updated = connection.execute(
                '''UPDATE transcripts SET roles=?, segments=?, title=?, counseling_id=?, revision=revision+1
                   WHERE id=? AND revision=?''',
                (json.dumps(draft.roles, ensure_ascii=False), json.dumps(draft.segments, ensure_ascii=False),
                 draft.title.strip() or draft.filename, owner, draft.id, draft.revision))
            if not updated.rowcount:
                raise ConflictError('축어록이 변경되었습니다. 다시 열어 주세요.')
            if draft.audio and not connection.execute('SELECT 1 FROM transcript_audio WHERE transcript_id=? LIMIT 1', (draft.id,)).fetchone():
                size = 1024 * 1024
                for offset in range(0, len(draft.audio), size):
                    connection.execute('INSERT INTO transcript_audio VALUES (?,?,?)',
                                       (draft.id, offset // size, draft.audio[offset:offset + size]))
            return draft.id

