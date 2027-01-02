"""도식 한 종류만 읽고 쓴다. 접수 원본, 학생, 보고서 버전은 수정하지 않는다."""

from contextlib import contextmanager
from datetime import datetime

from pydantic import TypeAdapter

from maeumnarae.core.case_models import DiagramRecord, case_record
from maeumnarae.core.database import ConflictError, DatabaseError, NotFoundError
from maeumnarae.core.models import FamilyMember
from maeumnarae.core.relationship_maps import Ecomap, Genogram, Member
from maeumnarae.repositories.journals.case_data_repo import CaseScope, insert, require_change, stamp
from maeumnarae.repositories.shared._support import now_text

_FAMILY = TypeAdapter(list[FamilyMember])


def location(student_id, case_id, kind):
    if kind == 'genogram':
        return 'student_genograms', 'student_id', student_id
    if kind == 'ecomap' and case_id is not None:
        return 'case_diagrams', 'case_id', case_id
    raise ValueError('도식 종류를 확인하세요.')


def read_diagram(con, student_id, case_id, kind) -> DiagramRecord | None:
    table, key, owner = location(student_id, case_id, kind)
    row = con.execute(f'SELECT * FROM {table} WHERE {key}=? AND kind=?', (owner, kind)).fetchone()
    try:
        return case_record(table, row) if row else None
    except (ValueError, TypeError, RecursionError):
        raise DatabaseError('도식의 형식이나 버전을 확인할 수 없습니다. 원본을 유지합니다.') from None


class _DiagramStore:
    def family_members(self):
        with self._session() as con:
            row = con.execute('SELECT family_members FROM students WHERE id=?', (self.student_id,)).fetchone()
            if not row:
                raise NotFoundError('학생을 다시 선택하세요.')
            return [Member(name=m.name, relationship=m.relationship, age=m.age,
                           cohabitation='동거' if m.lives_together else '비동거')
                    for m in _FAMILY.validate_json(row[0]) if m.name or m.relationship]

    def get(self, kind):
        with self._session() as con:
            return read_diagram(con, self.student_id, self.case_id, kind)

    def save(self, data: Genogram | Ecomap, *, revision: int) -> DiagramRecord:
        model = Genogram if isinstance(data, Genogram) else Ecomap
        value = model.model_validate(data.model_dump())
        body = value.model_dump_json()
        with self._session(write=True) as con:
            previous = read_diagram(con, self.student_id, self.case_id, value.kind)
            if type(revision) is not int or revision != (previous.revision if previous else 0):
                raise ConflictError('다른 창에서 도식을 변경했습니다. 작성 내용은 유지됩니다. 다시 열어 주세요.')
            table, key, owner = location(self.student_id, self.case_id, value.kind)
            if previous:
                require_change(con.execute(f"""
                    UPDATE {table} SET data_json=?, revision=revision+1, updated_at=?
                    WHERE {key}=? AND kind=? AND revision=?""",
                    (body, now_text(), owner, value.kind, revision)))
            else:
                insert(con, table, {key: owner, 'kind': value.kind, 'data_json': body, 'revision': 1, **stamp(con)})
            return read_diagram(con, self.student_id, self.case_id, value.kind)


class DiagramRepository(_DiagramStore, CaseScope):
    """상담 사례의 생태도와 해당 학생의 가계도."""


class StudentGenogramRepository(_DiagramStore):
    case_id = None

    def __init__(self, database, student):
        self.database = database
        self.student_id = student.id
        self.created_at = student.created_at
        self.generation = database.session_generation

    @contextmanager
    def _session(self, *, write=False):
        with self.database.session(write=write) as con:
            if self.database.session_generation != self.generation:
                raise ConflictError('세션이 변경되었습니다. 학생을 다시 선택하세요.')
            row = con.execute('SELECT created_at FROM students WHERE id=?', (self.student_id,)).fetchone()
            if not row or datetime.fromisoformat(row[0]) != self.created_at:
                raise NotFoundError('학생을 다시 선택하세요.')
            yield con
