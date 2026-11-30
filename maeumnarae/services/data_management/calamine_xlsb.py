"""Read XLSB values in memory, preserving the coordinates and types used in import hashes."""
from contextlib import contextmanager
from datetime import date, time, timedelta
from io import BytesIO
from itertools import islice
from posixpath import normpath
from struct import unpack_from
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
from python_calamine import CalamineWorkbook

from .xlsb_reader import (
    MAX_ARCHIVE_ENTRIES, MAX_BYTES, MAX_COLUMNS, MAX_ROWS, MAX_UNCOMPRESSED_BYTES, SheetRow,
)

SIZE_ERROR = '시트는 최대 20,000행, 100열까지 지원합니다.'
FORMAT_ERROR = 'XLSB 파일을 읽지 못했습니다. 두 시트와 파일 형식을 확인하세요.'


def _records(data):
    """Iterate length-delimited MS-XLSB records without copying cell payloads."""
    data = memoryview(data)
    pos = 0
    while pos < len(data):
        kind = data[pos]
        pos += 1
        if kind & 128:
            kind = (kind & 127) | (data[pos] << 7)
            pos += 1
        size = 0
        for shift in (0, 7, 14, 21):
            byte = data[pos]
            pos += 1
            size |= (byte & 127) << shift
            if byte < 128:
                break
        else:
            raise ValueError(FORMAT_ERROR)
        end = pos + size
        if end > len(data):
            raise ValueError(FORMAT_ERROR)
        yield kind, data[pos:end]
        pos = end


def _wide(body, offset):
    length, = unpack_from('<I', body, offset)
    end = offset + 4 + length * 2
    if end > len(body):
        raise ValueError(FORMAT_ERROR)
    return bytes(body[offset + 4:end]).decode('utf-16-le'), end


def _sheet_paths(archive):
    rels = fromstring(archive.read('xl/_rels/workbook.bin.rels'))
    targets = {rel.attrib['Id']: rel for rel in rels}
    paths = {}
    rewrite = False
    for kind, body in _records(archive.read('xl/workbook.bin')):
        if kind == 0x9C:  # BrtBundleSh
            if unpack_from('<I', body, 8)[0] == 0xffffffff:
                continue  # Sheet without a relationship.
            rid, offset = _wide(body, 8)
            name, _ = _wide(body, offset)
            rel = targets[rid]
            target = rel.attrib['Target']
            path = normpath(target[1:] if target.startswith('/') else 'xl/' + target)
            if (rel.get('TargetMode', 'Internal') != 'Internal' or not path.startswith('xl/')
                    or name in paths or path not in archive.namelist()):
                raise ValueError('XLSB 시트 경로가 올바르지 않습니다.')
            paths[name] = path
            if target != path[3:]:
                # The native XLSB reader prepends "xl/" even to package-absolute targets.
                rel.set('Target', path[3:])
                rewrite = True
    if rewrite:
        xml = Element('Relationships', xmlns='http://schemas.openxmlformats.org/package/2006/relationships')
        for rel in rels:
            SubElement(xml, 'Relationship', rel.attrib)
        return paths, tostring(xml, encoding='utf-8')
    return paths, None


def _check_bounds(data):
    # Calamine allocates a native rectangular range when the sheet is requested.
    # Check both BrtWsDim and actual row/cell addresses before that allocation.
    width = 0
    last_stored_row = -1
    for kind, body in _records(data):
        if kind == 0x94:
            first_row, last_row, first_col, last_col = unpack_from('<4I', body)
            if first_row > last_row or first_col > last_col:
                raise ValueError(FORMAT_ERROR)
            if last_row >= MAX_ROWS or last_col >= MAX_COLUMNS:
                raise ValueError(SIZE_ERROR)
            width = max(width, last_col + 1)
        elif kind == 0:
            row, = unpack_from('<I', body)
            if row >= MAX_ROWS:
                raise ValueError(SIZE_ERROR)
            if row <= last_stored_row:
                raise ValueError(FORMAT_ERROR)
            last_stored_row = row
        elif 1 <= kind <= 11:
            column, = unpack_from('<I', body)
            if column >= MAX_COLUMNS:
                raise ValueError(SIZE_ERROR)
            width = max(width, column + 1)
    return width


def _stored_value(kind, body, value):
    if kind in (1, 6):  # Blank and inline strings were empty in the original importer.
        return None
    if kind in (3, 11):  # Preserve the original cached Excel error code.
        return hex(body[8])
    if isinstance(value, (date, time, timedelta)):
        # Formatting can hide fractions, the workbook epoch, or Excel's day 60.
        # Recover the original serial directly for date/time-formatted numbers.
        if kind == 2:  # BrtCellRk, compressed IEEE double or signed 30-bit integer
            rk, = unpack_from('<i', body, 8)
            if rk & 2:
                number = float(rk >> 2)
            else:
                high_bits = (rk & 0xfffffffc).to_bytes(4, 'little')
                number, = unpack_from('<d', b'\0' * 4 + high_bits)
            return number / 100 if rk & 1 else number
        return unpack_from('<d', body, 8)[0]
    if type(value) is int:
        return float(value)
    return value


def _sheet_rows(data, sheet, width):
    # Only stored row records count. Empty cells and stored empty strings hash differently.
    values = sheet.iter_rows()
    # iter_rows includes leading rows but starts each row at the first used column.
    first_column = sheet.start[1] if sheet.start else 0
    number = 0
    for kind, body in _records(data):
        if kind == 0:
            if number:
                yield SheetRow(number, tuple(cells))
            row_index, = unpack_from('<I', body)
            source = next(islice(values, row_index - number, None), ())
            number = row_index + 1
            cells = [None] * width
        elif 1 <= kind <= 11 and number:
            column, = unpack_from('<I', body)
            index = column - first_column
            value = source[index] if 0 <= index < len(source) else ''
            cells[column] = _stored_value(kind, body, value)
        elif kind == 0x92:  # BrtEndSheetData
            break
    if number:
        yield SheetRow(number, tuple(cells))


class _Reader:
    def __init__(self, archive, workbook, paths):
        self.archive = archive
        self.workbook = workbook
        self.paths = paths

    @contextmanager
    def read_sheet(self, name):
        data = self.archive.read(self.paths[name])
        width = _check_bounds(data)
        sheet = self.workbook.get_sheet_by_name(name)
        rows = _sheet_rows(data, sheet, width)
        try:
            yield rows
        finally:
            rows.close()


@contextmanager
def open_reader(content):
    if not content or len(content) > MAX_BYTES:
        raise ValueError('10MB 이하의 XLSB 파일을 선택하세요.')
    with BytesIO(content) as stream, ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ARCHIVE_ENTRIES or sum(i.file_size for i in entries) > MAX_UNCOMPRESSED_BYTES:
            raise ValueError('압축 해제 크기가 너무 큽니다.')
        names = [entry.filename.casefold() for entry in entries]
        if 'xl/workbook.xml' in names or len(names) != len(set(names)):
            raise ValueError(FORMAT_ERROR)
        paths, relationships = _sheet_paths(archive)
        with BytesIO(content if relationships is None else b'') as source:
            if relationships is not None:
                with ZipFile(source, 'w') as normalized:
                    for entry in entries:
                        data = relationships if entry.filename == 'xl/_rels/workbook.bin.rels' else archive.read(entry)
                        normalized.writestr(entry.filename, data)
                source.seek(0)
            with CalamineWorkbook.from_filelike(source) as workbook:
                yield _Reader(archive, workbook, paths)
