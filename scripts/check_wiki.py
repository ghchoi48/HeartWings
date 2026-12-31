"""Check static wiki links, anchors, optional screenshots and search freshness."""

import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

from generate_wiki_search import build_index

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'website'


class Document(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = []
        self.links = []
        self.screenshots = []
        self.feed(path.read_text(encoding='utf-8'))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.append(attrs['id'])
        for key in ('href', 'src'):
            if key in attrs:
                self.links.append(attrs[key])
        if 'data-screenshot' in attrs:
            assert tag == 'figure' and 'hidden' in attrs, 'Optional screenshot must start hidden'
            self.screenshots.append(attrs['data-screenshot'])


def resolve_target(source, url_path):
    if not url_path:
        return source
    base = SITE if url_path.startswith('/') else source.parent
    target = (base / unquote(url_path.lstrip('/'))).resolve()
    assert target.is_relative_to(SITE), f'Link outside website in {source.name}: {url_path}'
    return target / 'index.html' if target.is_dir() else target


def check():
    documents = {p.resolve(): Document(p) for p in SITE.rglob('*.html')}
    count = 0
    shots = set()
    for path, doc in documents.items():
        assert len(doc.ids) == len(set(doc.ids)), f'Duplicate IDs in {path}'
        optional = {resolve_target(path, urlsplit(name).path) for name in doc.screenshots}
        shots.update(optional)
        for value in doc.links:
            url = urlsplit(value)
            if url.scheme or url.netloc:
                continue
            target = resolve_target(path, url.path)
            if target in optional:
                assert target.parent == (SITE / 'assets/wiki').resolve()
                continue
            assert target.is_file(), f'Missing link in {path.name}: {value}'
            if url.fragment and target in documents:
                assert unquote(url.fragment) in documents[target].ids, f'Missing anchor: {value}'
            count += 1
    assert len(shots) == 14, f'Expected 14 screenshot slots, found {len(shots)}'
    index = json.loads((SITE / 'wiki/search-index.json').read_text(encoding='utf-8'))
    assert index == build_index(), 'Search index stale: run generate_wiki_search.py'
    for entry in index:
        url = urlsplit(entry['url'])
        target = resolve_target(SITE / 'wiki/index.html', url.path)
        assert target in documents and unquote(url.fragment) in documents[target].ids, f'Missing search target: {entry["url"]}'
        assert entry['text'], f'Empty search entry: {entry["url"]}'
    for query in ('백업', '집단 상담', '학년도', '백업 비밀번호'):
        assert any(all(term in f'{e["title"]} {e["heading"]} {e["text"]}' for term in query.split()) for e in index), query
    assert not any('존재하지않는검색어98765' in e['text'] for e in index)
    sitemap = ET.parse(SITE / 'sitemap.xml')
    urls = {e.text for e in sitemap.iter('{http://www.sitemaps.org/schemas/sitemap/0.9}loc')}
    for path in (SITE / 'wiki').glob('*.html'):
        suffix = '' if path.name == 'index.html' else path.name
        assert 'https://xn--910bu6k7xbp1x.kr/wiki/' + suffix in urls
    print(f'PASS: {count} local links, {len(index)} search sections, {len(shots)} optional screenshots, sitemap.')


if __name__ == '__main__':
    check()
