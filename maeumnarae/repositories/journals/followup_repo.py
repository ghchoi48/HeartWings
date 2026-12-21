"""추수 계획과 기존 개인상담 일지를 한 트랜잭션으로 연결한다."""

from dataclasses import dataclass, fields
from datetime import datetime
from uuid import UUID

from maeumnarae.core.case_models import Followup, case_record
from maeumnarae.core.database import ConflictError
from maeumnarae.core.dates import KST
from maeumnarae.core.models import CounselingInput
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository, require_change
from maeumnarae.repositories.journals.counseling_repo import insert_counseling
from maeumnarae.repositories.shared._support import now_text, utc_text, values
from maeumnarae.services.case_management.followups import Appointment, PlanDetails


@dataclass(frozen=True)
class Journal:
    id: int
    created_at: str
    updated_at: str
    title: str
    starts_at: datetime
    duration_minutes: int
    method: str
    status: str


@dataclass(frozen=True)
class Plan:
    record: Followup
    journal: Journal | None

    @property
    def status(self):
        if not self.journal:
            return 'unlinked'
        if self.journal.status == 'scheduled' and self.record.postponed:
            return 'postponed'
        return self.journal.status


_JOURNAL = """j.id AS journal_id, j.created_at AS journal_created_at, j.updated_at AS journal_updated_at,
    j.title AS journal_title, j.starts_at AS journal_starts_at, j.duration_minutes AS journal_duration_minutes,
    j.counseling_method AS journal_method, j.status AS journal_status"""


def _journal(data):
    values = {f.name: data.pop('journal_' + f.name) for f in fields(Journal)}
    if values['id'] is None:
        return None
    values['starts_at'] = datetime.fromisoformat(values['starts_at']).astimezone(KST)
    return Journal(**values)


class FollowupRepository(CaseDataRepository):
    def _plans(self, con, *, plan_id=None):
        rows = con.execute(f"""SELECT f.*,{_JOURNAL} FROM case_followups f
            LEFT JOIN counseling j ON j.id=f.counseling_id AND j.case_id=f.case_id AND j.student_id=?
            WHERE f.case_id=? AND (? IS NULL OR f.id=?) ORDER BY j.starts_at,f.planned_on,f.id""",
            (self.student_id, self.case_id, plan_id, plan_id))
        result = []
        for row in rows:
            data = dict(row)
            journal = _journal(data)
            result.append(Plan(case_record('case_followups', data), journal))
        return result

    def plans(self):
        with self._session() as con:
            return self._plans(con)

    def _available(self, con, journal_id=None):
        return [_journal(dict(row)) for row in con.execute(f"""SELECT {_JOURNAL} FROM counseling j
            WHERE j.student_id=? AND j.case_id=? AND j.status IN ('completed','scheduled')
            AND (? IS NULL OR j.id=?)
            AND NOT EXISTS (SELECT 1 FROM case_followups f WHERE f.counseling_id=j.id)
            ORDER BY j.starts_at DESC,j.id DESC""", (self.student_id, self.case_id, journal_id, journal_id))]

    def available(self):
        with self._session() as con:
            return self._available(con)

    def save(self, details: PlanDetails, target: Appointment | Journal, *, request_key: UUID,
             original: Plan | None = None) -> Plan:
        """새 요청은 입력창별 키로, 수정은 계획과 일지의 조회 당시 값으로 보호한다."""
        data = values(PlanDetails.model_validate(details.model_dump()))
        with self.database.session(write=True, topic='journal') as con:
            self._check_case(con)
            if original:
                record = original.record
                if self._plans(con, plan_id=record.id) != [original]:
                    raise ConflictError('계획이나 일지가 변경되었습니다. 다시 열어 주세요.')
                key = record.request_key or request_key.hex
            else:
                key = request_key.hex
                existing = con.execute('SELECT id FROM case_followups WHERE case_id=? AND request_key=?',
                                       (self.case_id, key)).fetchone()
                if existing:
                    return self._plans(con, plan_id=existing[0])[0]
            current = original.journal if original else None
            if isinstance(target, Journal):
                if self._available(con, target.id) != [target]:
                    raise ConflictError('연결할 수 없는 일지입니다. 목록을 다시 확인하세요.')
                if current:
                    # 완료된 일지를 교체하거나 삭제하지 않는다.
                    require_change(con.execute("""UPDATE counseling SET status='cancelled',updated_at=?
                        WHERE id=? AND status='scheduled'""", (now_text(), current.id)))
                journal_id = target.id
            else:
                target = Appointment.model_validate(target.model_dump())
                journal_id = self._schedule(con, target, current)
            data.update(request_key=key, planned_on=target.starts_at.astimezone(KST).date().isoformat(),
                        counseling_id=journal_id, method=target.method, postponed=target.status == 'postponed')
            saved = self._write(con, 'case_followups', data, original.record.id if original else None,
                                original.record.revision if original else 0)
            return self._plans(con, plan_id=saved.id)[0]

    def _schedule(self, con, target, current):
        status = 'scheduled' if target.status == 'postponed' else target.status
        now = now_text()
        if current:
            if (current.starts_at == target.starts_at and current.duration_minutes == target.duration_minutes
                    and current.method == target.method and current.status == status):
                return current.id
            # 일지 편집기에서 작성한 본문, 제목, 첨부 및 비공개 메모는 건드리지 않는다.
            require_change(con.execute("""UPDATE counseling SET starts_at=?,duration_minutes=?,
                counseling_method=?,status=?,updated_at=? WHERE id=? AND case_id=? AND student_id=?""",
                (utc_text(target.starts_at), target.duration_minutes, target.method, status, now,
                 current.id, self.case_id, self.student_id)))
            return current.id
        entry = CounselingInput(student_id=self.student_id, case_id=self.case_id, title='추수 상담',
                                starts_at=target.starts_at, duration_minutes=target.duration_minutes,
                                counseling_target='학생본인', counseling_method=target.method,
                                status=status, content_format='html')
        return insert_counseling(con, dict(values(entry), created_at=now, updated_at=now))
