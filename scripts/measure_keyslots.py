"""Windows-only synthetic lifecycle measurement. Never accepts a DB or user path."""

import ctypes
from contextlib import contextmanager
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter, process_time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from maeumnarae.core import live_database as live, key_manager as km, key_rotation
from maeumnarae.services.data_management import backup_files as files, independent_backup as backup


def working_set():
    # PROCESS_MEMORY_COUNTERS has two DWORDs followed by eight SIZE_Ts.
    counters = (ctypes.c_size_t * 9)()
    counters[0] = ctypes.sizeof(counters)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(counters), counters[0]):
        raise ctypes.WinError()
    return counters[2] / 2**20


@contextmanager
def measure(label):
    done = Event()
    samples = [working_set()]

    def poll():
        while not done.wait(.01):
            samples.append(working_set())

    worker = Thread(target=poll)
    worker.start()
    start, cpu = perf_counter(), process_time()
    try:
        yield
    finally:
        done.set()
        worker.join()
    samples.append(working_set())
    print(f'{label:18s} {perf_counter()-start:.3f} s  {process_time()-cpu:.3f} cpu_s  '
          f'{samples[0]:.1f} -> {max(samples):.1f} MiB', flush=True)


def seed(db):
    with db.session(write=True) as con:
        con.execute("INSERT INTO transcripts(filename,roles,segments,title) VALUES('test.wav','{}','[]','sample')")
        con.executemany('INSERT INTO transcript_audio VALUES(1,?,zeroblob(1048576))', ((i,) for i in range(64)))
        con.execute("INSERT INTO students(id,name,grade,classroom,guardian_contact,notes,created_at,updated_at) VALUES(1,'sample',1,'1','','','2026-01-01','2026-01-01')")
        con.execute("INSERT INTO counseling_cases(id,student_id,title,created_at,updated_at) VALUES(1,1,'sample','2026-01-01','2026-01-01')")
        con.execute("""INSERT INTO counseling(id,student_id,case_id,starts_at,duration_minutes,category,status,title,
            content_markdown,follow_up,created_at,updated_at)
            VALUES(1,1,1,'2026-01-01',30,'','completed','sample','sample','','2026-01-01','2026-01-01')""")
        con.execute("INSERT INTO journal_attachments(id,counseling_id,filename,content,created_at) VALUES(1,1,'test.bin',zeroblob(8388608),'2026-01-01')")


def run(root):
    print(platform.platform(), sys.version)
    for _ in range(3):
        with measure('argon2id'):
            km._kek('password', b'synthetic only', b'0' * 16)
    path = root / 'live' / 'sample.db'
    old, migrated, current, new = '1234', 'synthetic migrated', 'synthetic replacement', 'synthetic rotation'
    db = live.open_live_database(old, path, legacy=True, create=True)
    seed(db)
    print('source bytes', path.stat().st_size)
    # Exercise the internal conversion without enabling it in the application.
    with measure('migration'), db.session_guard():
        work = root / 'transaction'
        work.mkdir()
        live._prepare(work, db, migrated, False, None, False)
        live._move(work, live._pending(path))
        live._resume(db, migrated, allow_legacy=True).lock()
        db.lock()
    with measure('unlock'):
        db = live.open_live_database(migrated, path)
    with measure('password'):
        db.change_password(migrated, current)
    with measure('rotation'):
        plan, code = key_rotation.prepare_rotation(db, current, new)
        try:
            key_rotation.confirm_rotation(db, current, new, plan, code)
        finally:
            plan.close()
    db = live.open_live_database(new, path)
    for kind in ('full', 'counseling_school'):
        with measure('save ' + kind):
            archive = backup.create(db, root / (kind + '.mnbak'), current, kind=kind)
        with measure('restore ' + kind):
            prepared = files.prepare_restore(db, archive, current, expected_kind=kind)
            files.apply_restore(db, prepared, current_password=new)
        db = live.open_live_database(new, path)
        with db.session() as con:
            assert con.execute('SELECT sum(length(content)) FROM transcript_audio').fetchone()[0] == 64 * 2**20
            assert con.execute('SELECT length(content) FROM journal_attachments').fetchone()[0] == 8 * 2**20
    db.lock()


if __name__ == '__main__':
    if sys.platform != 'win32' or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise SystemExit('Run with Windows x64 Python')
    with TemporaryDirectory(prefix='heartwings-perf-') as folder:
        run(Path(folder))
