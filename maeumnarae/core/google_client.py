"""Google Desktop OAuth 공개 ID만 데스크톱 번들에 포함한다."""
import os
from pathlib import Path
import re
import sys

PUBLIC_ID_FILE = 'google-desktop-id.txt'
CLIENT_ID = re.compile(r'[A-Za-z0-9_-]+\.apps\.googleusercontent\.com')


def bundle_data(workpath):
    value = os.environ.get('MAEUMNARAE_BUILD_GOOGLE_CLIENT_ID', '')
    if not value:
        return []
    if not CLIENT_ID.fullmatch(value) or value.startswith('GOCSPX-'):
        raise ValueError('Google Desktop app의 공개 Client ID만 지정하세요.')
    path = Path(workpath) / PUBLIC_ID_FILE
    path.write_text(value, encoding='ascii')
    return [(str(path), '.')]


def configured_client():
    if getattr(sys, 'frozen', False):
        try:
            value = (Path(sys._MEIPASS) / PUBLIC_ID_FILE).read_text(encoding='ascii')
        except (AttributeError, OSError, UnicodeError):
            value = ''
        return value, None
    return (os.environ.get('MAEUMNARAE_GOOGLE_CLIENT_ID', ''),
            os.environ.get('MAEUMNARAE_GOOGLE_CLIENT_SECRET'))
