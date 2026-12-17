"""Session-scoped transcripts, optimistic edits and optional encrypted audio chunks."""
from dataclasses import dataclass
from datetime import datetime
import json
from typing import NamedTuple

from maeumnarae.core.database import ConflictError, NotFoundError
from maeumnarae.core.models import CounselingInput, GroupLogInput, ConsultationInput, SpecialEducationInput
from maeumnarae.repositories.shared._support import now_text, values


class JournalType(NamedTuple):
    table: str
    link: str
    subjects: str
    subject_id: str


JOURNALS = {
    '개인상담': JournalType('counseling', 'counseling_id', 'students', 'student_id'),
    '집단상담': JournalType('group_counseling_logs', 'group_log_id', 'counseling_groups', 'group_id'),
    '특별교육': JournalType('special_education_logs', 'special_log_id', 'students', 'student_id'),
    '자문': JournalType('consultations', 'consultation_id', 'teachers', 'teacher_id'),
}


@dataclass
class Transcript:
    filename: str
    roles: dict
    segments: list
    audio: bytes = b''
    id: int | None = None
    revision: int = 0
    title: str = ''
    has_journal: bool = False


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

    def link_options(self, key):
        with self.database.session() as connection:
            links = connection.execute('SELECT counseling_id,group_log_id,special_log_id,consultation_id '
                                       'FROM transcripts WHERE id=?', (key,)).fetchone()
            subjects = {}
            sessions = {}
            cases = {}
            current = None
            for kind, spec in JOURNALS.items():
                subjects[kind] = {row['id']: f"{row['name']} (#{row['id']})" for row in connection.execute(
                    f'SELECT id,name FROM {spec.subjects} ORDER BY name,id')}
                sessions[kind] = [dict(row) for row in connection.execute(
                    f'SELECT id,{spec.subject_id} AS subject,title,starts_at,created_at FROM {spec.table} '
                    'ORDER BY starts_at DESC,id DESC')]
                if links and links[spec.link] is not None:
                    current = (kind, links[spec.link])
            for kind, table in [('개인상담', 'counseling_cases'), ('특별교육', 'special_educations')]:
                cases[kind] = [dict(row) for row in connection.execute(
                    f'SELECT id,student_id,title FROM {table} ORDER BY id DESC')]
            return subjects, sessions, cases, current

    def overview(self, key=None):
        joins = ' '.join(f'LEFT JOIN {s.table} ON {s.table}.id=t.{s.link} '
                         f'LEFT JOIN {s.subjects} AS s_{s.link} ON s_{s.link}.id={s.table}.{s.subject_id}'
                         for s in JOURNALS.values())
        names = ','.join(f's_{s.link}.name' for s in JOURNALS.values())
        starts = ','.join(f'{s.table}.starts_at' for s in JOURNALS.values())
        created = ','.join(f'{s.table}.created_at' for s in JOURNALS.values())
        with self.database.session() as connection:
            return [dict(row) for row in connection.execute(
                f'''SELECT t.id,t.title,t.filename,t.counseling_id,coalesce({created}) AS created_at,
                           coalesce({starts}) AS starts_at,coalesce({names}) AS name
                    FROM transcripts t {joins} {'WHERE t.id=?' if key is not None else ''}
                    ORDER BY t.id DESC''', (key,) if key is not None else ())]

    def link(self, draft, kind, subject, journal, created_at=None, *, title='', case=None, law=None):
        """일지 생성과 연결 변경을 같은 트랜잭션으로 커밋한다."""
        with self.database.session(write=True, topic='journal') as connection:
            links = {spec.link: None for spec in JOURNALS.values()}
            if kind is not None:
                spec = JOURNALS[kind]
                if journal is None:
                    journal, created_at = self._new_journal(connection, kind, subject, title, case, law)
                elif not connection.execute(
                        f'SELECT 1 FROM {spec.table} WHERE id=? AND {spec.subject_id}=? AND created_at=?',
                        (journal, subject, created_at)).fetchone():
                    raise NotFoundError('선택한 일지가 변경되었거나 삭제되었습니다.')
                links[spec.link] = journal
            key = draft.id
            revision = draft.revision
            if key is None:
                key = insert_transcript(connection, None, draft)
                revision = 1
            assignments = ','.join(f'{column}=?' for column in links)
            updated = connection.execute(f'UPDATE transcripts SET {assignments},revision=revision+1 '
                                         'WHERE id=? AND revision=?', (*links.values(), key, revision))
            if not updated.rowcount:
                raise ConflictError('축어록이 변경되었습니다. 다시 열어 주세요.')
            return key, revision + 1, links['counseling_id'], created_at

    @staticmethod
    def _new_journal(connection, kind, subject, title, case, law):
        now = now_text()
        common = dict(title=title, starts_at=datetime.fromisoformat(now), status='completed')
        if kind in ('개인상담', '특별교육'):
            table = 'counseling_cases' if kind == '개인상담' else 'special_educations'
            if case is None:
                if kind == '개인상담':
                    case = connection.execute("INSERT INTO counseling_cases(student_id,title,created_at,updated_at) "
                                              "VALUES (?,'기본 상담 사례',?,?)", (subject, now, now)).lastrowid
                else:
                    entry = SpecialEducationInput(student_id=subject, title=title, law=law)
                    case = connection.execute('INSERT INTO special_educations(student_id,title,law,created_at,updated_at) '
                                              'VALUES (?,?,?,?,?)', (subject, entry.title, entry.law, now, now)).lastrowid
            elif not connection.execute(f'SELECT 1 FROM {table} WHERE id=? AND student_id=?', (case, subject)).fetchone():
                raise NotFoundError('선택한 사례가 변경되었거나 삭제되었습니다.')
            data = values(CounselingInput(student_id=subject, case_id=case, category=kind, content_format='html', **common))
            if kind == '특별교육':
                del data['private_note_html']
        elif kind == '집단상담':
            data = values(GroupLogInput(group_id=subject, **common))
            data['attendance'] = json.dumps(data['attendance'])
        else:
            data = values(ConsultationInput(teacher_id=subject, **common))
        data.update(created_at=now, updated_at=now)
        columns = ','.join(data)
        params = ','.join('?' for _ in data)
        key = connection.execute(f'INSERT INTO {JOURNALS[kind].table} ({columns}) VALUES ({params})',
                                 tuple(data.values())).lastrowid
        return key, now

    def list(self, owner):
        with self.database.session() as connection:
            return [(row[0], row[1]) for row in connection.execute(
                'SELECT id,filename FROM transcripts WHERE counseling_id=? ORDER BY id', (owner,))]

    def journal_transcripts(self, kind, owner):
        spec = JOURNALS[kind]
        with self.database.session() as connection:
            return [dict(row) for row in connection.execute(
                f'''SELECT t.id,coalesce(nullif(t.title,''),t.filename) AS title,j.created_at
                    FROM transcripts t JOIN {spec.table} j ON j.id=t.{spec.link}
                    WHERE j.id=? ORDER BY t.id''', (owner,))]

    def journal_texts(self, kind, owner):
        """현재 일지의 발화만 읽는다. 새 일지와 미연결 축어록은 서로 연결되지 않는다."""
        if owner is None:
            return []
        column = JOURNALS[kind].link
        with self.database.session() as connection:
            rows = connection.execute(
                f'SELECT roles, segments FROM transcripts WHERE {column}=? ORDER BY id', (owner,)).fetchall()
        texts = []
        for roles, segments in rows:
            speakers = json.loads(roles)
            text = '\n'.join(f'{speakers[row["speaker"]]}: {row["text"].strip()}'
                             for row in json.loads(segments) if row['text'].strip())
            if text:
                texts.append(text)
        return texts

    def linked_journal(self, key):
        """이동할 때 현재 연결된 일지와 대상자를 함께 조회한다."""
        queries = [
            f'SELECT ? AS kind,j.id,j.{spec.subject_id} AS subject FROM transcripts t '
            f'JOIN {spec.table} j ON j.id=t.{spec.link} WHERE t.id=?'
            for spec in JOURNALS.values()
        ]
        with self.database.session() as connection:
            row = connection.execute(' UNION ALL '.join(queries),
                                     [value for kind in JOURNALS for value in (kind, key)]).fetchone()
            return tuple(row) if row else None

    def export_text(self, key):
        with self.database.session() as connection:
            row = connection.execute('SELECT filename,roles,segments FROM transcripts WHERE id=?', (key,)).fetchone()
            if row is None:
                raise NotFoundError('축어록을 찾을 수 없습니다.')
            draft = Transcript(row['filename'], json.loads(row['roles']), json.loads(row['segments']))
            return draft.filename, plain_text(draft)

    def load(self, owner, key, kind='개인상담'):
        with self.database.session() as connection:
            column = JOURNALS[kind].link
            row = connection.execute(f'SELECT * FROM transcripts WHERE id=? AND {column} IS ?', (key, owner)).fetchone()
            if row is None:
                raise NotFoundError('축어록을 찾을 수 없습니다.')
            audio = b''.join(part[0] for part in connection.execute(
                'SELECT content FROM transcript_audio WHERE transcript_id=? ORDER BY part', (key,)))
            return Transcript(row['filename'], json.loads(row['roles']), json.loads(row['segments']),
                              audio, key, row['revision'], row['title'] or row['filename'],
                              has_journal=any(row[spec.link] is not None for spec in JOURNALS.values()))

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

