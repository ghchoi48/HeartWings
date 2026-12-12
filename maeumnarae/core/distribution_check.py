"""소스 또는 frozen 실행 파일의 XLSB 또는 임시 합성 DB와 고지를 검증한다."""
import argparse
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import sys

from maeumnarae.core.program_info import program_license, third_party_notices, third_party_source
from maeumnarae.services.data_management.legacy_import import read_rows, parse_rows, excel_day


def verify(fixture: Path, school_year: int, period_times: dict) -> dict:
    reader_version = version('python-calamine')

    rows = read_rows(fixture.read_bytes())
    batch = parse_rows(rows, school_year, period_times)
    if batch.errors:
        raise ValueError('XLSB 검증 자료의 모델 변환에 실패했습니다.')
    if 'MIT License' not in program_license():
        raise ValueError('MIT 원문을 찾을 수 없습니다.')
    notices = {entry['name']: entry for entry in third_party_notices()['libraries']}
    reader = notices['python-calamine']
    if reader['version'] != reader_version or not reader['text']:
        raise ValueError('XLSB 리더 버전 또는 라이선스 고지가 올바르지 않습니다.')
    if not notices['python-calamine Rust dependencies']['text']:
        raise ValueError('XLSB 리더의 Rust 의존성 고지가 비어 있습니다.')
    certifi = notices['certifi']
    digest = hashlib.sha256(third_party_source(certifi['source_file'])).hexdigest()
    if not certifi['text'] or digest != certifi['source_sha256']:
        raise ValueError('certifi 라이선스 또는 원본 소스 해시가 올바르지 않습니다.')
    return {'status': 'passed', 'frozen': bool(getattr(sys, 'frozen', False)),
            'python_calamine_version': reader_version, 'fingerprint': batch.fingerprint,
            'people': len(batch.people), 'logs': len(batch.logs),
            'row_numbers': {name: [number for number, _ in values] for name, values in rows.items()},
            'dates': {str(v): excel_day(v).isoformat() for v in (59, 60, 61, 42005, 46200.75)},
            'source_sha256': {'certifi': digest}}


def verify_keyslots() -> dict:
    from tempfile import TemporaryDirectory
    import cryptography
    from cryptography.hazmat.backends.openssl.backend import backend
    from maeumnarae.core import live_database as live, key_rotation, slot_management

    notices = {item['name']: item for item in third_party_notices()['libraries']}
    if notices['cryptography']['version'] != cryptography.__version__ or not notices['cryptography']['text']:
        raise ValueError('cryptography 고지를 확인해 주세요.')
    with TemporaryDirectory(prefix='heartwings-check-') as folder:
        path = Path(folder) / 'synthetic.db'
        first, second = 'synthetic verification', 'synthetic replacement'
        db = live.open_live_database(first, path, create=True)
        try:
            with db.session() as con:
                cipher = con.execute('PRAGMA cipher_version').fetchone()[0]
            plan, code = key_rotation.prepare_rotation(db, first, second)
            try:
                key_rotation.confirm_rotation(db, first, second, plan, code)
            finally:
                plan.close()
        finally:
            db.lock()
        live.open_live_database(second, path).lock()
        reset = 'synthetic reset password'
        slot_management.reset_password(path, code, reset)
        live.open_live_database(reset, path).lock()
    return dict(status='passed', frozen=bool(getattr(sys, 'frozen', False)), sqlcipher=cipher,
                cryptography=cryptography.__version__, openssl=backend.openssl_version_text())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-distribution', type=Path, required=True, metavar='XLSB')
    parser.add_argument('--verification-report', type=Path, required=True)
    parser.add_argument('--school-year', type=int, default=2026)
    parser.add_argument('--period-times', default='{"1":"09:00"}', help='교시별 시작 시간 JSON')
    args = parser.parse_args()
    try:
        if str(args.verify_distribution) == 'keyslots':
            result = verify_keyslots()
        else:
            result = verify(args.verify_distribution, args.school_year, json.loads(args.period_times))
        code = 0
    except Exception as error:
        result = {'status': 'failed', 'error': str(error),
                  'frozen': bool(getattr(sys, 'frozen', False))}
        code = 1
    args.verification_report.parent.mkdir(parents=True, exist_ok=True)
    args.verification_report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return code
