"""STEP 15 합성 부하 검사. 입력 DB를 받지 않고 임시 SQLCipher DB를 만들고 정리한다."""

import sys
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from maeumnarae.core.case_models import CaseReportInput, GoalCriteria
from maeumnarae.core.live_database import issue_recovery_material, open_live_database
from maeumnarae.core.models import StudentInput
from maeumnarae.core.report_forms import FormData
from maeumnarae.repositories.journals.case_data_repo import CaseDataRepository
from maeumnarae.repositories.journals.case_reference_repo import CaseReferenceRepository
from maeumnarae.repositories.journals.case_repo import CaseRepository
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.repositories.reports.case_print_repo import CasePrintRepository
from maeumnarae.repositories.search_repo import SearchRepository
from maeumnarae.repositories.students.student_repo import StudentRepository
from maeumnarae.services.case_management.intake import INTAKE
from maeumnarae.services.data_management import backup_files, independent_backup
from maeumnarae.services.reports.case_pdf import build_case_pdf
from maeumnarae.services.reports.case_print_models import CasePrintRequest
from maeumnarae.views.journals.case_management.goal_dialog import chart_options
from maeumnarae.views.journals.case_management.report_dialog import open_document

PASSWORD = 'synthetic benchmark only'
COUNTS = dict(students=1000, counseling_cases=3000, counseling=30000, case_reports=6000,
              case_report_versions=6000, case_goals=9000, case_goal_reviews=36000)


def peak_mib():
    if sys.platform == 'win32':
        import ctypes
        # PROCESS_MEMORY_COUNTERS · 64비트 Windows의 PeakWorkingSetSize.
        counters = (ctypes.c_size_t * 9)()
        counters[0] = ctypes.sizeof(counters)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(counters), counters[0]):
            raise ctypes.WinError()
        return counters[1] / 2**20
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (2**20 if sys.platform == 'darwin' else 1024)


def seed(db):
    StudentRepository(db).create_many([
        StudentInput(name=f'가상학생{i:04}', grade=1, classroom=str((i-1)//25+1),
                     student_number=str((i-1)%25+1)) for i in range(1, 1001)])
    intake = FormData.new(INTAKE).updated({'presenting_problem': '친구와 먼저 대화하기'})
    text = '<p>' + '이번 주에 먼저 인사하고 대화를 시작한 상황을 일지에 적어 보았다. ' * 5 + '</p>'
    with db.session(write=True) as con:
        for n in range(1, 4):
            con.execute("""INSERT INTO counseling_cases(student_id,title,created_at,updated_at,report_html)
                SELECT id,?,created_at,updated_at,'<p>현재개념화</p>' FROM students ORDER BY id""", (f'적응 {n}',))
        con.execute("""INSERT INTO case_reports(case_id,kind,format,revision,created_at,updated_at,author)
            SELECT id,'formulation','legacy_html',3,created_at,updated_at,author FROM counseling_cases""")
        for revision in (1, 2):
            con.execute("""INSERT INTO case_report_versions(case_id,kind,format,revision,created_at,updated_at,author,html)
                SELECT id,'formulation','legacy_html',?,created_at,updated_at,author,? FROM counseling_cases""",
                        (revision, f'<p>과거개념화 {revision}</p>'))
        con.execute("""INSERT INTO case_reports(case_id,kind,format,revision,created_at,updated_at,author,
                    template_id,template_version,schema_version,data_json)
            SELECT id,'intake','structured',1,created_at,updated_at,author,?,?,1,? FROM counseling_cases""",
                    (INTAKE.template_id, INTAKE.template_version, intake.model_dump_json()))
        for n in range(1, 11):
            con.execute("""INSERT INTO counseling(student_id,case_id,title,starts_at,duration_minutes,category,
                    status,content_markdown,content_format,follow_up,private_note_html,created_at,updated_at)
                SELECT student_id,id,? || id,?,40,'개인상담','completed',?,'html','','비공개표식',created_at,updated_at
                FROM counseling_cases""", (f'{n}회기 합성번호', f'2026-03-{n:02}T01:00:00.000000+00:00', text))
        for n in range(3):
            criteria = GoalCriteria(goal=f'대화 연습 {n}', evaluation='ten', direction='higher', target='8')
            con.execute("""INSERT INTO case_goals(case_id,position,goal,method,baseline,target,scale,status,
                        revision,created_at,updated_at,author,evaluation,direction)
                SELECT id,?,?,'','','8','','active',1,created_at,updated_at,author,'ten','higher'
                FROM counseling_cases""", (n, criteria.goal))
            con.execute("""INSERT INTO case_goal_reviews(case_id,goal_id,counseling_id,reviewed_on,score,
                        notes,criteria_json,revision,created_at,updated_at,author,evaluator)
                SELECT g.case_id,g.id,c.id,date(c.starts_at),2*cast(strftime('%d',c.starts_at) AS INTEGER)-2,
                       '목표 관찰',?,1,c.created_at,c.updated_at,c.author,'client'
                FROM case_goals g JOIN counseling c ON g.case_id=c.case_id
                WHERE g.position=? AND c.starts_at<'2026-03-05'""", (criteria.model_dump_json(), n))
        counts = {k: con.execute(f'SELECT count(*) FROM {k}').fetchone()[0] for k in COUNTS}
        assert counts == COUNTS and not con.execute('PRAGMA foreign_key_check').fetchall()
        print(counts)


def measure(label, operation, count=20):
    times = []
    cpu = process_time()
    for _ in range(count):
        start = perf_counter()
        result = operation()
        times.append((perf_counter() - start) * 1000)
    print(f'{label} n={count} median={median(times):.2f}ms max={max(times):.2f}ms '
          f'cpu_total={process_time()-cpu:.3f}s peak={peak_mib():.1f}MiB', flush=True)
    return result


def reads(db, label, operation):
    # 시간 측정과 분리하고 쿼리 원문이나 바인딩 값은 보관하지 않는다.
    sessions = statements = 0
    session = db.session

    def trace(sql):
        nonlocal statements
        if sql.lstrip().upper().startswith(('SELECT ', 'WITH ')):
            statements += 1

    @contextmanager
    def traced(*args, **kwargs):
        nonlocal sessions
        sessions += 1
        with session(*args, **kwargs) as con:
            con.set_trace_callback(trace)
            try:
                yield con
            finally:
                con.set_trace_callback(None)

    with patch.object(db, 'session', traced):
        operation()
    print(f'{label} transactions={sessions} reads={statements}')


def restore(path, kind):
    # 각 백업을 색인이 이미 있는 별도 대상에 실제 적용하고 재인증한다.
    target_path = path.parent / kind / 'test.db'
    target = open_live_database(PASSWORD, target_path, create=True, recovery_material=issue_recovery_material(PASSWORD))
    try:
        StudentRepository(target).create(StudentInput(name='교체전표식', grade=1, classroom='가'))
        SearchRepository(target).rebuild()
        plan = measure(f'{kind} prepare', lambda: backup_files.prepare_restore(
            target, path, PASSWORD, expected_kind=kind), 1)
        safety = measure(f'{kind} apply', lambda: backup_files.apply_restore(
            target, plan, current_password=PASSWORD), 1)
        assert target.is_locked and safety.is_file()
    finally:
        target.lock()
    restored = open_live_database(PASSWORD, target_path)
    try:
        with restored.session() as con:
            counts = {k: con.execute(f'SELECT count(*) FROM {k}').fetchone()[0] for k in COUNTS}
            assert counts == dict(COUNTS, case_report_versions=6020)
            assert not con.execute('PRAGMA foreign_key_check').fetchall()
        search = SearchRepository(restored)
        hits = measure(f'{kind} search', lambda: search.search('정식기록번호20'), 1)
        assert len(hits) == 1 and hits[0].record_id == 2500
        assert not search.search('교체전표식') and not search.search('비공개표식')
    finally:
        restored.lock()


def run(db):
    measure('seed', lambda: seed(db), 1)
    cases = CaseRepository(db)
    student = StudentRepository(db).get(500)
    case = cases.summaries(student.id)[0]
    refs = CaseReferenceRepository(db, case)
    reports = CaseReportRepository(db, case)
    data = CaseDataRepository(db, case)
    goal = data.goals()[0]
    printer = CasePrintRepository(db, case)
    search = SearchRepository(db)
    query = f'합성번호{case.id}'
    print(f'before index={db.path.stat().st_size / 2**20:.1f}MiB')
    hits = measure('first FTS', lambda: search.search(query), 1)
    assert len(hits) == 10
    print(f'after index={db.path.stat().st_size / 2**20:.1f}MiB')
    assert not search.search('비공개표식') and not search.search('과거개념화')

    def chart():
        points, = data.goal_history(goal.id).series()
        return chart_options(points)['series'][0]['data']

    for label, task, size in [
        ('list', lambda: cases.summaries(student.id), 3),
        ('refs', lambda: refs.page('journal', limit=8), 8),
        ('graph', chart, 4),
        ('FTS', lambda: search.search(query), 10),
        ('short', lambda: search.search('인사'), 20),
        ('history', lambda: reports.versions('formulation', 'legacy_html'), 2),
        ('goals+charts', lambda: printer.snapshot(CasePrintRequest(sections=('goals', 'charts'))).documents, 2),
    ]:
        result = measure(label, task)
        assert len(result) == size
        reads(db, label, task)
    assert chart() == [0, 2, 4, 6]
    total = measure('1000 student lists', lambda: sum(len(cases.summaries(i)) for i in range(1, 1001)), 1)
    assert total == COUNTS['counseling_cases']
    editor = measure('open', lambda: open_document(db, case, 'intake', student))
    reads(db, 'open', lambda: open_document(db, case, 'intake', student))
    current = editor.original

    def save():
        nonlocal case, current
        body = current.data.updated(dict(presenting_problem=f'정식기록번호{current.revision}'))
        case, current = cases.save_document(student, case.title, CaseReportInput.from_form(body), expected=case,
                                            revision=current.revision, generation=db.session_generation)

    measure('save', save)
    assert current.revision == 21 and len(search.search('정식기록번호20')) == 1
    request = CasePrintRequest(legacy=('formulation',))
    pdf = measure('combined PDF', lambda: build_case_pdf(printer.snapshot(request)), 5)
    assert pdf.startswith(b'%PDF')
    for kind in ('full', 'counseling_school'):
        path = db.path.parent.parent / f'{kind}.mnbak'
        measure(kind, lambda: independent_backup.create(db, path, PASSWORD, kind=kind), 1)
        print(f'{kind}={path.stat().st_size / 2**20:.1f}MiB')
        restore(path, kind)


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        db = open_live_database(PASSWORD, Path(folder).resolve() / 'source' / 'test.db', create=True)
        try:
            run(db)
        finally:
            db.lock()
