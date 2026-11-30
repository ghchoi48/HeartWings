import hashlib
from io import BytesIO
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from maeumnarae.core.database import Database, LEGACY_IMPORT_SCHEMAS
from maeumnarae.repositories.data_management.legacy_import_repo import ALREADY_IMPORTED, LegacyImportRepository
from maeumnarae.services.data_management import legacy_import, xlsb_reader


FIXTURES = Path(__file__).parent / 'fixtures' / 'legacy_import'
CONTENT = (FIXTURES / 'synthetic.xlsb').read_bytes()
BASELINE = json.loads((FIXTURES / 'baseline.json').read_bytes())
PERSON = '인적사항등록'
LOG = '상담대장'
SHEET = 'xl/worksheets/sheet1.bin'
RELS = 'xl/_rels/workbook.bin.rels'


def modified_workbook(change):
    with ZipFile(BytesIO(CONTENT)) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    change(parts)
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return output.getvalue()


class CalamineImportTests(unittest.TestCase):
    def test_original_cells_models_and_fingerprint(self):
        self.assertEqual(hashlib.sha256(CONTENT).hexdigest(), BASELINE['fixture_sha256'])
        with xlsb_reader.open_workbook(CONTENT) as workbook:
            for name, expected in BASELINE['raw_cells'].items():
                with workbook.read_sheet(name) as rows:
                    cells = [[[row.number - 1, col, value] for col, value in enumerate(row.values)]
                             for row in rows]
                self.assertEqual(cells, expected)
        rows = legacy_import.read_rows(CONTENT)
        self.assertEqual(json.loads(json.dumps(rows)), BASELINE['rows'])
        batch = legacy_import.parse_rows(rows, 2026, {'1': '09:00'})
        self.assertEqual(batch.fingerprint, BASELINE['fingerprint'])
        self.assertEqual(list(batch.errors), BASELINE['errors'])
        for kind in ('people', 'logs'):
            records = [dict(vars(item), value=item.value.model_dump(mode='json'))
                       for item in getattr(batch, kind)]
            self.assertEqual(records, BASELINE[kind])
        for serial, iso in BASELINE['dates'].items():
            self.assertEqual(legacy_import.excel_day(float(serial)).isoformat(), iso)

    def test_original_fingerprint_blocks_preview_and_save(self):
        with TemporaryDirectory() as directory:
            db = Database('test-password-123', Path(directory) / 'synthetic.db')
            db.initialize()
            repo = LegacyImportRepository(db)
            batch = repo.preview(CONTENT, 2026, {'1': '09:00'})
            with db.session(write=True) as connection:
                connection.execute(LEGACY_IMPORT_SCHEMAS['legacy_imports'])
                connection.execute('INSERT INTO legacy_imports(fingerprint, imported_at) VALUES (?, ?)',
                                   (BASELINE['fingerprint'], '2026-01-01'))
            self.assertEqual(repo.preview(CONTENT, 2026, {'1': '09:00'}).errors, (ALREADY_IMPORTED,))
            with self.assertRaisesRegex(ValueError, ALREADY_IMPORTED):
                repo.save(batch)

    def test_source_rows_for_corrections_and_exclusions(self):
        batch = legacy_import.parse_legacy(CONTENT, 2026, {'1': '09:00'},
            corrections={(PERSON, 7): {'비고': '수정'}}, excluded={(LOG, 6)})
        self.assertEqual(batch.people[0].value.notes, '수정')
        self.assertEqual(batch.logs, ())
        self.assertEqual(batch.fingerprint, BASELINE['fingerprint'])

    def test_date_formatted_cached_formula_and_absolute_target(self):
        def change(parts):
            # Cell XF 0 = general, XF 1 = built-in date format 14.
            parts['xl/styles.bin'] = (bytes.fromhex('e90404') + pack('<I', 2)
                                      + bytes.fromhex('2f0400000000 2f0400000e00'))
            raw = pack('<IId', 7, 0, 42005)
            parts[SHEET] = parts[SHEET].replace(b'\x05\x10' + raw,
                b'\x09\x10' + pack('<IId', 7, 1, 42005.123456789))
            parts[RELS] = parts[RELS].replace(b'Target="worksheets/', b'Target="/xl/worksheets/')

        rows = legacy_import.read_rows(modified_workbook(change))
        self.assertEqual(rows[PERSON][0][1]['생년월일'], 42005.123456789)

    def test_leading_empty_columns_and_typed_cells(self):
        def change(parts):
            # First stored cell is D4. The last row has no stored cells.
            parts[SHEET] = (bytes.fromhex('810100 940110') + pack('<4I', 3, 7, 3, 7)
                + bytes.fromhex('910100 0004') + pack('<I', 3)
                + b'\x02\x0c' + pack('<IIi', 3, 0, (123 << 2) | 3)
                + b'\x0a\x09' + pack('<IIB', 4, 0, 1)
                + b'\x08\x0c' + pack('<III', 5, 0, 0)
                + b'\x0b\x09' + pack('<IIB', 7, 0, 7)
                + b'\x00\x04' + pack('<I', 7) + bytes.fromhex('920100 820100'))
        with xlsb_reader.open_workbook(modified_workbook(change)) as book, book.read_sheet(PERSON) as rows:
            self.assertEqual(list(rows), [
                xlsb_reader.SheetRow(4, (None, None, None, 1.23, True, '', None, '0x7')),
                xlsb_reader.SheetRow(8, (None,) * 8),
            ])

    def test_uncompressed_size_limit(self):
        with patch('maeumnarae.services.data_management.calamine_xlsb.MAX_UNCOMPRESSED_BYTES', 128):
            with self.assertRaisesRegex(ValueError, '압축 해제 크기'):
                legacy_import.read_rows(CONTENT)

    def test_invalid_inputs(self):
        def edit(part, old, new):
            def change(parts):
                self.assertIn(old, parts[part])
                parts[part] = parts[part].replace(old, new, 1)
            return modified_workbook(change)

        dim = bytes.fromhex('940110') + pack('<4I', 0, 9, 0, 10)
        row = b'\x00\x04' + pack('<I', 6)
        inputs = [
            b'invalid', b'x' * (xlsb_reader.MAX_BYTES + 1),
            modified_workbook(lambda parts: parts.update({'xl/workbook.xml': b''})),
            modified_workbook(lambda parts: parts.pop(SHEET)),
            modified_workbook(lambda parts: parts.update({str(i): b'' for i in range(512)})),
            edit(SHEET, dim, bytes.fromhex('940110') + pack('<4I', 0, 9, 0, 100)),
            edit(SHEET, row, b'\x00\x04' + pack('<I', 20000)),
            edit(RELS, b'Id="rId1"', b'TargetMode="External" Id="rId1"'),
            edit('xl/sharedStrings.bin', ' 사례번호 '.encode('utf-16le'), ' 없음번호 '.encode('utf-16le')),
            edit('xl/sharedStrings.bin', '안내열'.encode('utf-16le'), '학 년'.encode('utf-16le')),
        ]
        for index, data in enumerate(inputs):
            with self.subTest(index=index), self.assertRaises(ValueError):
                legacy_import.read_rows(data)
