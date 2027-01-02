"""소스 또는 frozen 실행 파일의 XLSB, 임시 합성 DB, 관계도 및 고지를 검증한다."""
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
    import asyncio
    from tempfile import TemporaryDirectory
    import zoneinfo
    import tzdata
    from maeumnarae.services.calendar import google_sync, google_calendar
    import cryptography
    from cryptography.hazmat.backends.openssl.backend import backend
    from maeumnarae.core import live_database as live, key_rotation, slot_management

    notices = {item['name']: item for item in third_party_notices()['libraries']}
    if notices['cryptography']['version'] != cryptography.__version__ or not notices['cryptography']['text']:
        raise ValueError('cryptography 고지를 확인해 주세요.')
    if notices['tzdata']['version'] != tzdata.__version__ or not notices['tzdata']['text']:
        raise ValueError('시간대 자료와 고지를 확인해 주세요.')
    # macOS에서도 OS 시간대 자료와 이미 읽은 캐시 없이 번들의 대체 경로를 검증한다.
    original_path = zoneinfo.TZPATH
    try:
        zoneinfo.reset_tzpath(())
        zoneinfo.ZoneInfo.no_cache('Asia/Seoul')
        zoneinfo.ZoneInfo.no_cache('America/New_York')
    finally:
        zoneinfo.reset_tzpath(original_path)
    with TemporaryDirectory(prefix='heartwings-check-') as folder:
        path = Path(folder).resolve() / 'synthetic.db'
        first, second = 'synthetic verification', 'synthetic replacement'
        db = live.open_live_database(first, path, create=True)
        try:
            with db.session() as con:
                cipher = con.execute('PRAGMA cipher_version').fetchone()[0]
            # 실행 환경의 계정 설정은 쓰지 않는다. 빈 시험 DB에서 서비스의 시작과 종료를 확인한다.
            async def check_calendar():
                service = google_sync.GoogleSyncService(db, 'test-only.apps.googleusercontent.com')
                try:
                    if await service.auth.accounts() or await service.refresh():
                        raise ValueError('시험 DB가 비어 있지 않습니다.')
                finally:
                    await service.close()

            asyncio.run(check_calendar())
            google_calendar.parse_calendar(b'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n')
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
    return dict(status='passed', frozen=bool(getattr(sys, 'frozen', False)), sqlcipher=cipher, calendar='offline',
                tzdata=tzdata.__version__, cryptography=cryptography.__version__, openssl=backend.openssl_version_text())


def verify_relationship_maps() -> dict:
    """사용자 DB를 열지 않고 번들 파일, 두 표시 모델과 한글 PDF를 검사한다."""
    import pypdfium2 as pdfium

    from maeumnarae.core.paths import PROJECT_ROOT, RESOURCE_ROOT
    from maeumnarae.core.relationship_maps import CENTER, Ecomap, FamilyLink, Genogram, Member, Resource, ResourceLink
    from maeumnarae.services.reports.case_pdf import build_case_pdf
    from maeumnarae.services.reports.case_print_models import CasePrintRequest, CaseSnapshot, Document
    from maeumnarae.views.journals.case_management.relationship_x6 import X6_PATH, graph_data

    script = RESOURCE_ROOT / X6_PATH / 'x6.min.js'
    component = PROJECT_ROOT / 'maeumnarae/views/journals/case_management/relationship_x6.js'
    notice = next(n for n in third_party_notices()['libraries'] if n['name'] == 'AntV X6')
    if X6_PATH != 'x6-' + notice['version'] or not notice['text'] or not component.stat().st_size:
        raise ValueError('관계도 구성 요소 또는 라이선스 고지를 확인하세요.')
    family = Genogram(nodes=[Member(id='a', name='합성가족'), Member(id='b')],
                      links=[FamilyLink(start='a', end='b', kind='parent')])
    network = Ecomap(nodes=[Resource(id='r', category='school', name='합성기관')],
                     links=[ResourceLink(start=CENTER, end='r', kind='both', direction='both')])
    for data in (family, network):
        view = graph_data(data)
        if len(view['nodes']) != 2 or not view['edges'][0]['strokes']:
            raise ValueError('관계도 변환을 확인하세요.')
        doc = Document(data.kind, (), relationship_map=data)
        content = build_case_pdf(CaseSnapshot(CasePrintRequest(target=data.kind), (doc,), '', ()))
        with pdfium.PdfDocument(content) as pdf:
            page = pdf[0]
            if data.nodes[0].name not in page.get_textpage().get_text_bounded():
                raise ValueError('관계도 한글 출력을 확인하세요.')
    return dict(status='passed', frozen=bool(getattr(sys, 'frozen', False)), x6=notice['version'],
                sha256=hashlib.sha256(script.read_bytes()).hexdigest())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-distribution', type=Path, required=True, metavar='XLSB|keyslots|relationship-maps')
    parser.add_argument('--verification-report', type=Path, required=True)
    parser.add_argument('--school-year', type=int, default=2026)
    parser.add_argument('--period-times', default='{"1":"09:00"}', help='교시별 시작 시간 JSON')
    args = parser.parse_args()
    try:
        if str(args.verify_distribution) == 'keyslots':
            result = verify_keyslots()
        elif str(args.verify_distribution) == 'relationship-maps':
            result = verify_relationship_maps()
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
