"""1단계 데이터 계층의 수동 실행 도구. 비밀번호는 터미널에서만 입력한다."""

import argparse
import os
import sys
from getpass import getpass
from pathlib import Path

from maeumnarae.core.database import DatabaseError, default_database_path
from maeumnarae.core import recovery_pdf
from maeumnarae.core.live_database import is_new_target, open_live_database, issue_recovery_material, needs_previous_password


def main() -> int:
    """새 DB를 초기화하거나 기존 DB의 암호와 스키마 버전을 확인한다."""
    parser = argparse.ArgumentParser(allow_abbrev=False, description='마음나래 암호화 DB 초기화/확인')
    parser.add_argument('--db', type=Path, default=default_database_path())
    parser.add_argument('--keyslots', action='store_true', help='새 DB에 보안 설정 사용 (시험용)')
    parser.add_argument('--recovery-file', type=Path, help='새 DB의 복구 안내문을 별도 PDF 경로에 저장')
    args = parser.parse_args()
    try:
        create = is_new_target(args.db)
        if args.recovery_file and not (args.keyslots and create):
            parser.error('복구 키 PDF는 --keyslots로 새 DB를 만들 때 발급합니다.')
        previous = getpass('업데이트 전 비밀번호: ') if needs_previous_password(args.db) else None
        password = getpass('DB 비밀번호: ')
        if create and password != getpass('새 비밀번호 확인: '):
            parser.error('비밀번호가 일치하지 않습니다.')
        material = None
        if args.recovery_file:
            if not sys.stdout.isatty():
                parser.error('복구 키를 확인할 수 있는 대화형 터미널에서 실행해 주세요.')
            reserved = ('', '.key-lock', '.keyslots.json', '.keyslots.next', '.keyslots.reset', '.key-update', '.before-keyslots',
                        '-wal', '-shm', '-journal')
            if args.recovery_file.resolve() in {Path(str(args.db.resolve()) + s) for s in reserved}:
                parser.error('DB 파일과 구분되는 복구 키 PDF 이름을 선택해 주세요.')
            data, code = issue_recovery_material(password)
            document = recovery_pdf.create(code)
            with os.fdopen(os.open(args.recovery_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
                stream.write(document)
                stream.flush()
                os.fsync(stream.fileno())
            print('PDF에 복구 키가 표시됩니다. 다른 사람과 공유하지 마세요.')
            confirmation = getpass('PDF에 표시된 복구 키: ')
            material = data, confirmation
        open_live_database(password, args.db, create=create, legacy=not args.keyslots,
                           recovery_material=material, previous_password=previous).lock()
    except OSError:
        print('복구 키 PDF를 저장할 수 없습니다. 새 파일 경로와 권한을 확인해 주세요.')
        return 1
    except (DatabaseError, ValueError) as error:
        print(str(error))
        return 1
    print(f'암호화 DB 준비 완료: {args.db.resolve()}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
