"""1단계 데이터 계층의 수동 실행 도구. 비밀번호는 터미널에서만 입력한다."""

import argparse
import os
import sys
from getpass import getpass
from pathlib import Path

from maeumnarae.core.database import DatabaseError, default_database_path
from maeumnarae.core import key_manager
from maeumnarae.core.live_database import is_new_target, open_live_database, issue_recovery_material


def main() -> int:
    """새 DB를 초기화하거나 기존 DB의 암호와 스키마 버전을 확인한다."""
    parser = argparse.ArgumentParser(description='마음나래 암호화 DB 초기화/확인')
    parser.add_argument('--db', type=Path, default=default_database_path())
    parser.add_argument('--keyslots', action='store_true', help='새 DB에 보안 설정 사용 (시험용)')
    parser.add_argument('--recovery', action='store_true', help='복구 키로 열기')
    parser.add_argument('--recovery-file', type=Path, help='새 DB의 복구 파일을 별도 경로에 저장')
    args = parser.parse_args()
    try:
        create = is_new_target(args.db)
        if args.recovery and create:
            parser.error('복구 키로 열 기존 DB를 선택해 주세요.')
        if args.recovery_file and not (args.keyslots and create):
            parser.error('복구 파일은 --keyslots로 새 DB를 만들 때 발급합니다.')
        password = getpass('복구 키: ' if args.recovery else 'DB 비밀번호: ')
        if create and password != getpass('새 비밀번호 확인: '):
            parser.error('비밀번호가 일치하지 않습니다.')
        material = None
        if args.recovery_file:
            if not sys.stdout.isatty():
                parser.error('복구 키를 확인할 수 있는 대화형 터미널에서 실행해 주세요.')
            reserved = ('', '.key-lock', '.keyslots.json', '.keyslots.next', '.key-update', '.before-keyslots',
                        '-wal', '-shm', '-journal')
            if args.recovery_file.resolve() in {Path(str(args.db.resolve()) + s) for s in reserved}:
                parser.error('DB 파일과 구분되는 복구 파일 이름을 선택해 주세요.')
            data, document, code = issue_recovery_material(password)
            with args.recovery_file.open('xb') as stream:
                stream.write(document)
                stream.flush()
                os.fsync(stream.fileno())
            print('복구 파일과 다른 장소에 이 복구 키를 기록해 주세요.', code)
            del code
            confirmation = getpass('기록한 복구 키: ')
            material = data, key_manager.read_key_file(args.recovery_file), confirmation
        open_live_database(password, args.db, create=create, legacy=not args.keyslots,
                           recovery_material=material, recovery=args.recovery).lock()
    except OSError:
        print('복구 파일을 저장할 수 없습니다. 새 파일 경로와 권한을 확인해 주세요.')
        return 1
    except (DatabaseError, ValueError) as error:
        print(str(error))
        return 1
    print(f'암호화 DB 준비 완료: {args.db.resolve()}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
