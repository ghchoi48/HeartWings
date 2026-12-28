"""설치본에 포함한 Desktop OAuth 값은 사용자에게 공개될 수 있다."""
import os
from pathlib import Path
import re
import sys

DESKTOP_CLIENT_FILE = 'google-desktop-client.txt'
CLIENT_ID = re.compile(r'[A-Za-z0-9_-]+\.apps\.googleusercontent\.com')


def bundle_data(workpath):
    value = os.environ.get('MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID', '')
    secret = os.environ.get('MAEUMNARAE_BUILD_GOOGLE_CLIENT_SECRET', '')
    if not value and not secret:
        return []
    if not CLIENT_ID.fullmatch(value) or value.startswith('GOCSPX-'):
        raise ValueError('Google Desktop app의 공개 Client ID만 지정하세요.')
    if secret and not re.fullmatch(r'GOCSPX-[A-Za-z0-9_-]+', secret):
        raise ValueError('Desktop app의 Client Secret 형식을 확인하세요.')
    path = Path(workpath) / DESKTOP_CLIENT_FILE
    if secret:
        value += '\n' + secret
    path.write_text(value, encoding='ascii')
    return [(str(path), '.')]


def configured_client():
    if getattr(sys, 'frozen', False):
        try:
            path = Path(sys._MEIPASS) / DESKTOP_CLIENT_FILE
            value, _, secret = path.read_text(encoding='ascii').partition('\n')
        except (AttributeError, OSError, UnicodeError):
            return '', None
        return value, secret or None
    return (os.environ.get('MAEUMNARAE_GOOGLE_CLIENT_ID', ''),
            os.environ.get('MAEUMNARAE_GOOGLE_CLIENT_SECRET'))
