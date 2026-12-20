"""기존 마크다운과 서식 있는 상담 본문의 표시 변환."""

from html import escape

import markdown2

from maeumnarae.core.rich_text import clean_html, editor_text

__all__ = ['clean_html', 'editor_text', 'editor_html']


def editor_html(content: str, content_format: str = 'markdown') -> str:
    if not content:
        return ''
    if content_format == 'text':
        return clean_html(escape(content).replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br>'))
    html = content if content_format == 'html' else str(markdown2.markdown(
        content, extras=['fenced-code-blocks', 'tables']))
    return clean_html(html)
