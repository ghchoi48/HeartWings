"""기존 마크다운과 서식 있는 상담 본문의 표시 변환."""

from html import escape, unescape
import re

import markdown2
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


def editor_html(content: str, content_format: str = 'markdown') -> str:
    if not content:
        return ''
    if content_format == 'text':
        return clean_html(escape(content).replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br>'))
    html = content if content_format == 'html' else str(markdown2.markdown(
        content, extras=['fenced-code-blocks', 'tables']))
    return clean_html(html)
