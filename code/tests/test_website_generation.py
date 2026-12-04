"""
Fast end-to-end test of the website generator (osgl.website.generate) with a small database (three entries,
developers, inspirations, one screenshot) in a temporary folder. The generation of the real database is covered by
the slow test in test_website.py.
"""

import json
import os
import pathlib
import re

import pytest
from PIL import Image

from conftest import SAMPLE_ENTRY
from osgl import constants as c, osg
from osgl.maintenance.database import update_developers_from_entries, update_inspirations_from_entries
from osgl.website import generate as g

SECOND_ENTRY = SAMPLE_ENTRY.replace('# Sample Game', '# Beta Tool').replace(
    'Keyword: strategy, remake or clone', 'Keyword: tool').replace(
    'Developer: Jane Doe, "Studio, Inc."', 'Developer: John Smith').replace('Inspiration: Master of Orion',
                                                                          'Inspiration: Doom')
THIRD_ENTRY = SAMPLE_ENTRY.replace('# Sample Game', '# Zed Quest').replace('Master of Orion', 'Doom').replace(
    'Keyword: strategy, remake or clone', 'Keyword: puzzle')


def broken_links(website: pathlib.Path, pages: dict) -> list[str]:
    """
    Returns the relative links (page -> target) of the pages that point to files that do not exist.
    """
    broken = []
    for name, file in pages.items():
        text = file.read_text(encoding='utf-8')
        for target in re.findall(r'(?:href|src)="([^"#:]+?)(?:#[^"]*)?"', text):
            if target.startswith(('//', 'mailto')):
                continue
            if not (file.parent / target).resolve().exists():
                broken.append(f'{name} -> {target}')
    return broken


@pytest.fixture
def mini_website(tmp_path, monkeypatch):
    """
    Creates a small database in a temporary folder, redirects all input and output paths there and returns the folder
    of the website.
    """
    entries_path = tmp_path / 'entries'
    screenshots_path = entries_path / 'screenshots'
    screenshots_path.mkdir(parents=True)
    for name, text in (('sample_game.md', SAMPLE_ENTRY), ('beta_tool.md', SECOND_ENTRY), ('zed_quest.md', THIRD_ENTRY)):
        (entries_path / name).write_text(text, encoding='utf-8')
    Image.new('RGB', (200, 128)).save(screenshots_path / 'sample_game_01.jpg')
    for name, value in (('entries_path', entries_path), ('screenshots_path', screenshots_path),
                        ('screenshots_file', screenshots_path / 'README.md'),
                        ('developer_file', tmp_path / 'developers.md'),
                        ('inspirations_file', tmp_path / 'inspirations.md')):
        monkeypatch.setattr(c, name, value)
    web_path = tmp_path / 'docs'
    for name, value in (('web_path', web_path), ('web_css_path', web_path / 'css'), ('web_js_path', web_path / 'js'),
                        ('web_screenshots_path', web_path / 'screenshots'), ('web_data_path', web_path / 'data'),
                        ('json_db_file', web_path / 'data' / 'entries.json')):
        monkeypatch.setattr(c, name, value)
    monkeypatch.setattr(g, 'previous_files', {})
    (screenshots_path / 'README.md').write_text('# Screenshots\n', encoding='utf-8')
    osg.write_screenshots_overview({'sample_game': {1: [200, 128, 'https://example.org/shot']}})
    entries = osg.read_entries()
    developers, inspirations = {}, {}
    update_developers_from_entries(developers, entries)
    update_inspirations_from_entries(inspirations, entries)
    osg.write_developers(developers)
    osg.write_inspirations(inspirations)
    return web_path


def test_generate_small_website(mini_website, capsys):
    """
    The generator writes the pages, the table data, the statistics and the static files for a small database, all
    internal links resolve and a second run writes identical files.
    """
    g.main()
    pages = {file.relative_to(mini_website).as_posix(): file for file in mini_website.rglob('*.html')}
    for page in ('index.html', 'table.html', 'contribute.html', 'games/index.html', 'games/S.html',
                 'frameworks/index.html', 'inspirations/index.html', 'developers/index.html',
                 'statistics/index.html'):
        assert page in pages, page
    for static in ('css/osgl.min.css', 'js/osgl.js', 'favicon.svg', 'sitemap.xml', 'screenshots/sample_game_01.jpg'):
        assert (mini_website / static).is_file(), static
    assert not (mini_website / 'invalid.html').exists()

    # one table row per entry
    table = json.loads((mini_website / 'data' / 'entries.json').read_text(encoding='utf-8'))
    assert len(table['data']) == 3

    # the entries are on the page of their first letter, the screenshot with its link, the developer cross-linked
    games = (mini_website / 'games' / 'S.html').read_text(encoding='utf-8')
    assert 'Sample Game' in games and 'sample_game_01.jpg' in games and 'https://example.org/shot' in games
    assert 'Jane Doe' in games
    assert (mini_website / 'developers' / 'J.html').is_file()
    assert 'Sample Game' in (mini_website / 'developers' / 'J.html').read_text(encoding='utf-8')

    # no unresolved template code
    for name, file in pages.items():
        text = file.read_text(encoding='utf-8')
        assert '{{' not in text and '{%' not in text, name

    # all relative links point to existing files (including those to the non-game entries)
    assert broken_links(mini_website, pages) == []

    # sitemap lists every page but the non-pages
    sitemap = (mini_website / 'sitemap.xml').read_text(encoding='utf-8')
    assert sitemap.count('<loc>') == len([name for name in pages if pathlib.Path(name).name not in g.non_page_files])

    # regenerating gives the same files
    before = {file: file.read_bytes() for file in mini_website.rglob('*') if file.is_file()
              and file.name != 'sitemap.xml'}
    g.main()
    after = {file: file.read_bytes() for file in mini_website.rglob('*') if file.is_file()
             and file.name != 'sitemap.xml'}
    assert before == after
    assert 'removed 0 outdated files' in capsys.readouterr().out


def test_generate_removes_outdated_pages(mini_website):
    """
    Pages that are not written again (e.g. of renamed entries) are removed after the generation.
    """
    g.main()
    stale = mini_website / 'games' / 'stale.html'
    stale.write_text('<html></html>', encoding='utf-8')
    os.utime(stale, (0, 0))
    g.main()
    assert not stale.exists()


def test_write_rejects_invalid_html(mini_website):
    """
    Pages that cannot be parsed are saved as invalid.html for inspection and reported as an error.
    """
    original = g.html5parser

    class Failing:
        """
        A parser that always fails.
        """

        @staticmethod
        def parse(text):
            """
            Fails.
            """
            raise ValueError('broken')

    g.html5parser = Failing
    mini_website.mkdir(parents=True, exist_ok=True)
    try:
        with pytest.raises(RuntimeError, match='broken'):
            g.write('<p>x</p>', 'page.html')
    finally:
        g.html5parser = original
    assert (mini_website / 'invalid.html').read_text(encoding='utf-8') == '<p>x</p>'


def test_write_keeps_unchanged_page(mini_website):
    """
    A page whose normalized content did not change keeps its previous text (e.g. with the old build date).
    """
    mini_website.mkdir(parents=True, exist_ok=True)
    target = mini_website / 'page.html'
    old = '<p>\n  This website is built old\n</p>'
    g.previous_files[target] = {'hash': g.file_hash(old), 'text': old}
    g.write('<p>\n  This website is built new\n</p>', 'page.html')
    assert target.read_text(encoding='utf-8') == old


def test_links_to_non_game_entries_resolve(mini_website):
    """
    All links to the entries of the framework, library and tool pages point to existing files.
    """
    g.main()
    pages = {file.relative_to(mini_website).as_posix(): file for file in mini_website.rglob('*.html')}
    assert broken_links(mini_website, pages) == []
    developer_page = (mini_website / 'developers' / 'J.html').read_text(encoding='utf-8')
    assert 'href="../frameworks/tool.html#beta_tool"' in developer_page
    assert 'id="beta_tool"' in (mini_website / 'frameworks' / 'tool.html').read_text(encoding='utf-8')
