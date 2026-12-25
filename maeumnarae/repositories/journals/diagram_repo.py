"""도식 한 종류만 읽고 쓴다. 접수 원본, 학생, 보고서 버전은 수정하지 않는다."""

from maeumnarae.core.case_models import CaseDiagram, case_record
from maeumnarae.core.database import ConflictError, DatabaseError
from maeumnarae.core.relationship_maps import Ecomap, Genogram, TITLES
from maeumnarae.repositories.journals.case_data_repo import CaseScope, insert, require_change, stamp
from maeumnarae.repositories.shared._support import now_text


def read_diagram(con, case_id, kind) -> CaseDiagram | None:
    if kind not in TITLES:
        raise ValueError('도식 종류를 확인하세요.')
    row = con.execute('SELECT * FROM case_diagrams WHERE case_id=? AND kind=?', (case_id, kind)).fetchone()
    try:
        return case_record('case_diagrams', row) if row else None
    except (ValueError, TypeError, RecursionError):
        raise DatabaseError('도식의 형식이나 버전을 확인할 수 없습니다. 원본을 유지합니다.') from None


class DiagramRepository(CaseScope):
    def get(self, kind):
        with self._session() as con:
            return read_diagram(con, self.case_id, kind)

    def save(self, data: Genogram | Ecomap, *, revision: int) -> CaseDiagram:
        model = Genogram if isinstance(data, Genogram) else Ecomap
        value = model.model_validate(data.model_dump())
        body = value.model_dump_json()
        with self._session(write=True) as con:
            previous = read_diagram(con, self.case_id, value.kind)
            if type(revision) is not int or revision != (previous.revision if previous else 0):
                raise ConflictError('다른 창에서 도식을 변경했습니다. 작성 내용은 유지됩니다. 다시 열어 주세요.')
            if previous:
                require_change(con.execute("""
                    UPDATE case_diagrams SET data_json=?, revision=revision+1, updated_at=?
                    WHERE case_id=? AND kind=? AND revision=?""",
                    (body, now_text(), self.case_id, value.kind, revision)))
            else:
                insert(con, 'case_diagrams', dict(case_id=self.case_id, kind=value.kind, data_json=body,
                                                   revision=1, **stamp(con)))
            return read_diagram(con, self.case_id, value.kind)
