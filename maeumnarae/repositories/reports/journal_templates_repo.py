"""현재 암호화 DB의 개인별 일지 서식. 첫 등록 시에만 테이블을 만든다."""
from dataclasses import dataclass
from contextlib import contextmanager
from datetime import datetime

from maeumnarae.core.dates import KST
from maeumnarae.core.database import DatabaseError
from maeumnarae.services.reports.journal_hwpx import MAX_BYTES, TemplateError, parse_hwpx
from maeumnarae.services.reports.journal_print_models import KINDS

TEMPLATE_SCHEMA = f"""CREATE TABLE IF NOT EXISTS journal_pdf_templates (
    kind TEXT PRIMARY KEY NOT NULL CHECK(kind IN {tuple(KINDS)}),
    filename TEXT NOT NULL CHECK(length(filename) BETWEEN 1 AND 255),
    content BLOB NOT NULL CHECK(length(content) BETWEEN 1 AND {MAX_BYTES}),
    is_default INTEGER NOT NULL CHECK(is_default IN (0, 1)),
    updated_at TEXT NOT NULL
)"""


@dataclass(frozen=True)
class TemplateInfo:
    filename: str
    is_default: bool
    updated_at: str


def validate_file(kind, filename, content):
    if (not isinstance(filename, str) or not filename.lower().endswith('.hwpx')
            or len(filename) > 255 or not filename.isprintable() or any(c in filename for c in '/\\:')):
        raise TemplateError('파일 이름을 확인하고 .hwpx 파일을 선택해 주세요.')
    return parse_hwpx(kind, content)


def _exists(connection):
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='journal_pdf_templates'").fetchone() is not None


def _list(connection):
    if not _exists(connection):
        return {}
    return {kind: TemplateInfo(filename, bool(enabled), stamp)
            for kind, filename, enabled, stamp in connection.execute(
                'SELECT kind, filename, is_default, updated_at FROM journal_pdf_templates')}


class JournalTemplates:
    def __init__(self, database):
        self.database = database

    def list(self):
        with self.database.session() as connection:
            return _list(connection)

    def read(self, kind, expected):
        with self.database.session() as connection:
            if expected is None or _list(connection).get(kind) != expected:
                raise DatabaseError('서식이 변경되었습니다. 다시 확인해 주세요.')
            return connection.execute('SELECT content FROM journal_pdf_templates WHERE kind=?',
                                      (kind,)).fetchone()[0]

    def load(self, selected):
        return {kind: validate_file(kind, info.filename, self.read(kind, info))
                for kind, info in selected.items()}

    @contextmanager
    def _edit(self, kind, expected, cancelled):
        with self.database.session(write=True, topic='journal_pdf_templates') as connection:
            if _list(connection).get(kind) != expected:
                raise DatabaseError('서식이 변경되었습니다. 다시 확인해 주세요.')
            yield connection
            if cancelled is not None and cancelled.is_set():
                raise DatabaseError('서식 변경이 취소되었습니다.')

    def save(self, kind, expected, filename, content, enabled, *, cancelled=None):
        validate_file(kind, filename, content)
        with self._edit(kind, expected, cancelled) as connection:
            connection.execute(TEMPLATE_SCHEMA)
            connection.execute(
                '''INSERT INTO journal_pdf_templates (kind, filename, content, is_default, updated_at)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT(kind) DO UPDATE SET
                   filename=excluded.filename, content=excluded.content,
                   is_default=excluded.is_default, updated_at=excluded.updated_at''',
                (kind, filename, content, int(enabled), datetime.now(KST).isoformat(timespec='microseconds')))

    def set_default(self, kind, expected, enabled, *, cancelled=None):
        with self._edit(kind, expected, cancelled) as connection:
            connection.execute('UPDATE journal_pdf_templates SET is_default=?, updated_at=? WHERE kind=?',
                               (int(enabled), datetime.now(KST).isoformat(timespec='microseconds'), kind))

    def delete(self, kind, expected, *, cancelled=None):
        with self._edit(kind, expected, cancelled) as connection:
            connection.execute('DELETE FROM journal_pdf_templates WHERE kind=?', (kind,))
