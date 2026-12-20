"""상담 본문의 HTML 정제와 일반 텍스트 변환. 화면과 검색이 같은 규칙을 쓴다."""

from html import unescape
import re

import nh3


def clean_html(content: str) -> str:
    return nh3.clean(content, attributes={
        '*': {'style'}, 'a': {'href', 'title'},
    }, filter_style_properties={'text-align', 'font-weight', 'font-style', 'text-decoration'})


def editor_text(content: str) -> str:
    """서식, 링크 주소, 숨은 스크립트를 빼고 본문의 문단 경계를 보존한다."""
    blocks = {'br', 'p', 'div', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'td', 'th', 'blockquote', 'pre'}
    cleaned = nh3.clean(content, tags=blocks, attributes={})
    text = unescape(re.sub(r'</?[a-z0-9]+>', '\n', cleaned))
    return '\n'.join(line.strip() for line in text.splitlines() if line.strip())
