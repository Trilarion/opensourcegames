"""
Tests for the plain functions of the entry maintenance (osgl.maintenance.entries): the inconsistency report, the
cleanup of the backlog and the rejected list and the collection of the external links.
"""

import pathlib

import pytest

from osgl import constants as c
from osgl.maintenance import entries
from osgl.maintenance.database import Database
from osgl.maintenance.task import Task


class Recorder:
    """
    Collects the log lines of a task for the assertions.
    """

    def __init__(self) -> None:
        """
        Starts without lines.
        """
        self.lines = []

    def __call__(self, text: str) -> None:
        """
        Stores a line.
        """
        self.lines.append(text)


def make_entry(title: str = 'Game', **fields) -> dict:
    """
    Returns a minimal valid entry for the inconsistency report, the fields can be overridden or added.
    """
    entry = {'Title': title, 'File': pathlib.Path(title.lower().replace(' ', '_') + '.md'), 'Keyword': ['strategy'],
             'Code language': ['C++'], 'Platform': ['Linux'], 'Code repository': ['https://github.com/a/b.git']}
    entry.update(fields)
    return entry


def section(report: str, title: str) -> str:
    """
    Returns the body of the section with the title in the report (the lines after the title up to the next section).
    """
    parts = report.split(f'## Inconsistency: {title}\n')
    assert len(parts) == 2, f'section "{title}" not found exactly once'
    return parts[1].split('## ')[0]


@pytest.fixture
def files(tmp_path, monkeypatch):
    """
    Redirects the backlog, rejected, screenshots and inconsistencies files to a temporary folder.
    """
    for name in ('backlog_file', 'rejected_file', 'screenshots_file', 'inconsistencies_file'):
        monkeypatch.setattr(c, name, tmp_path / (name + '.txt'))
    return tmp_path


@pytest.mark.parametrize('license, expected', [
    ('CC0', True), ('Public Domain', True), ('CC-BY-4.0', True), ('Creative Commons Attribution', True),
    ('CC-BY-NC-4.0', False), ('CC-BY-ND', False), ('Proprietary', False), ('Custom', False), ('commercial', False),
    ('?', False), ('', False), ('none', False), ('N/A', False), ('MIT', True), (None, False), (5, False)])
def test_is_open_assets_license(license, expected):
    """
    Open assets licenses are free licenses without NC and ND restrictions, unknown or proprietary ones are not.
    """
    assert entries._is_open_assets_license(license) is expected


def test_assets_license_and_keyword_helpers():
    """
    An entry has open assets only if it has licenses and all of them are open, keywords are matched case-insensitive.
    """
    assert not entries._has_open_assets_license({})
    assert entries._has_open_assets_license({'Assets license': ['CC0', 'MIT']})
    assert not entries._has_open_assets_license({'Assets license': ['CC0', 'Proprietary']})
    assert entries._has_content_open_keyword({'Keyword': ['Content open']})
    assert not entries._has_content_open_keyword({'Keyword': ['content commercial']})
    assert entries._has_commercial_content_keyword({'Keyword': ['strategy', 'Content Commercial']})
    assert not entries._has_commercial_content_keyword({})


@pytest.mark.parametrize('repo, expected', [
    ('https://github.com/a/b.git', True), ('https://CODEBERG.org/a/b', True), ('https://gitlab.com/a/b', True),
    ('https://example.org/repo', False), (None, False)])
def test_is_popular_code_repository(repo, expected):
    """
    Popular repository hosts are recognized case-insensitive, non-strings are not popular.
    """
    assert entries._is_popular_code_repository(repo) is expected


def test_entry_label():
    """
    The label is the text itself, the title of an entry or its file as a fallback.
    """
    assert entries._entry_label('text') == 'text'
    assert entries._entry_label({'Title': 'Game', 'File': 'game.md'}) == 'Game'
    assert entries._entry_label({'File': 'game.md'}) == 'game.md'


def test_report_section_is_sorted_and_deduplicated():
    """
    A section lists the count and the unique labels in case-insensitive order.
    """
    lines = []
    entries._add_inconsistency_section(lines, 'Title', ['b', 'A', 'b'])
    assert lines[:3] == ['## Title', 'Count: 2', 'A, b']
    lines = []
    entries._add_inconsistency_section(lines, 'Empty', [])
    assert lines[:2] == ['## Title'.replace('Title', 'Empty'), 'Count: 0']
    assert len(lines) == 4


def test_report_clean_entries_have_no_findings(files):
    """
    A consistent entry does not appear in any section (the screenshot check is skipped without a screenshots file).
    """
    report = entries.create_inconsistency_report([make_entry()])
    assert report.endswith('\n')
    assert report.count('Count: 0') == report.count('## ')
    assert 'Game' not in report


def test_report_similar_keywords(files):
    """
    Keywords that are almost equal are reported with their counts.
    """
    report = entries.create_inconsistency_report([make_entry('A', Keyword=['strategy']),
                                                  make_entry('B', Keyword=['strategys', 'strategy'])])
    body = section(report, 'Similar but unequal keywords')
    assert 'strategys (1) - strategy (2)' in body or 'strategy (2) - strategys (1)' in body


def test_report_unknown_dependencies(files):
    """
    Dependencies that are neither entries nor known general libraries nor ignored are reported with their count.
    """
    report = entries.create_inconsistency_report([
        make_entry('A', **{'Code dependency': ['B', 'Mystery Lib', 'zlib']}),
        make_entry('B', **{'Code dependency': ['Mystery Lib']})])
    body = section(report, 'Code dependencies not included as entry')
    assert 'Mystery Lib (2)' in body
    assert 'zlib' not in body


def test_report_play_without_web(files):
    """
    A Play field needs the Web platform.
    """
    report = entries.create_inconsistency_report([
        make_entry('NoWeb', Play=['https://x.org/']),
        make_entry('Fine', Play=['https://x.org/'], Platform=['Web'])])
    # the entry without the Platform field
    del_entries = [make_entry('NoPlatform', Play=['https://x.org/'])]
    del del_entries[0]['Platform']
    body = section(entries.create_inconsistency_report(del_entries), 'Has Play field but not Web as Platform')
    assert 'NoPlatform (missing Platform)' in body
    body = section(report, 'Has Play field but not Web as Platform')
    assert 'NoWeb (missing Web platform)' in body
    assert 'Fine' not in body


def test_report_web_language_without_web_platform(files):
    """
    Entries in a web language need the Web platform, unless they are on the ignore list.
    """
    report = entries.create_inconsistency_report([
        make_entry('Script', **{'Code language': ['JavaScript']}),
        make_entry('Online', **{'Code language': ['PHP'], 'Platform': ['Web']}),
        make_entry('0 AD', **{'Code language': ['JavaScript']}) | {'File': pathlib.Path('0_ad.md')}])
    body = section(report, 'Java/Type/CoffeeScript/PHP as language but not Web in Platform')
    assert 'Script' in body and 'Online' not in body and '0 AD' not in body


def test_report_space_title_without_keyword(files):
    """
    A title with "space" needs the keyword space, unless the entry is on the ignore list.
    """
    report = entries.create_inconsistency_report([
        make_entry('Space Fun'), make_entry('Space Wars', Keyword=['space']),
        make_entry('Burger Space') | {'File': pathlib.Path('burgerspace.md')}])
    body = section(report, '"Space" as part of the name but not "space" as keyword')
    assert 'Space Fun' in body and 'Space Wars' not in body and 'Burger' not in body


def test_report_java_title_without_java(files):
    """
    Titles like jFoo suggest Java as the code language.
    """
    report = entries.create_inconsistency_report([make_entry('jGame'), make_entry('jungle'), make_entry('jJava',
                                                  **{'Code language': ['Java']})])
    body = section(report, 'Starts with j[A-Z] but not java as code language')
    assert 'jGame' in body and 'jungle' not in body and 'jJava' not in body


def test_report_duplicate_keywords(files):
    """
    Duplicate keywords in an entry are named.
    """
    report = entries.create_inconsistency_report([make_entry('Dup', Keyword=['a', 'a', 'b'])])
    assert 'Dup (a, a)' in section(report, 'Duplicate keyword')


def test_report_missing_platform_and_repository(files):
    """
    Entries without Platform or without Code repository are listed, and an unpopular first repository.
    """
    no_platform = make_entry('NoPlatform')
    del no_platform['Platform']
    no_repo = make_entry('NoRepo')
    del no_repo['Code repository']
    unpopular = make_entry('Unpopular', **{'Code repository': ['https://example.org/svn', 'https://github.com/a/b']})
    report = entries.create_inconsistency_report([no_platform, no_repo, unpopular])
    assert 'NoPlatform' in section(report, 'entries without platform field')
    assert 'NoRepo' in section(report, 'entries without code repository')
    assert section(report, 'no popular first code repository service').count('Unpopular') == 1
    assert 'NoRepo' not in section(report, 'no popular first code repository service')


def test_report_unknown_language_and_license(files):
    """
    Unknown languages and licenses are reported with the entry.
    """
    report = entries.create_inconsistency_report([make_entry('Odd', **{
        'Code language': ['C++', 'Klingon'], 'Code license': ['GPL-2.0', 'Wild License']})])
    assert 'Odd (Klingon)' in section(report, 'unknown code languages')
    assert 'Odd (Wild License)' in section(report, 'unknown code licenses')
    assert 'C++' not in section(report, 'unknown code languages')


def test_report_developers(files):
    """
    Duplicate and unsorted developers are reported.
    """
    report = entries.create_inconsistency_report([
        make_entry('Dups', Developer=['A', 'A']), make_entry('Unsorted', Developer=['B', 'A']),
        make_entry('Sorted', Developer=['a', 'B'])])
    body = section(report, 'duplicate/unsorted developers')
    assert 'Dups (duplicate developers' in body
    assert 'Unsorted (developers not sorted alphabetically)' in body
    assert 'Sorted' not in body.replace('Unsorted', '')


def test_report_assets_license_and_content_keyword(files):
    """
    Free assets need the keyword content open, the keyword content commercial needs non-free assets.
    """
    report = entries.create_inconsistency_report([
        make_entry('FreeNoKeyword', **{'Assets license': ['CC0']}),
        make_entry('FreeOk', **{'Assets license': ['CC0'], 'Keyword': ['content open']}),
        make_entry('CommercialOpen', **{'Assets license': ['CC0'], 'Keyword': ['content commercial']}),
        make_entry('CommercialOk', **{'Assets license': ['Proprietary'], 'Keyword': ['content commercial']})])
    free = section(report, 'free assets license but not content open')
    assert 'FreeNoKeyword' in free and 'CommercialOpen' in free and 'FreeOk' not in free
    commercial = section(report, 'content commercial keyword but not commercial assets license')
    commercial = section(report, 'content commercial keyword but not commercial assets license')
    assert 'CommercialOpen' in commercial and 'CommercialOk' not in commercial and 'FreeNoKeyword' not in commercial


def test_report_screenshots(files):
    """
    With a screenshots file, entries without a screenshot section are reported, without the file the check is skipped.
    """
    with_screenshot = make_entry('Shot')
    without = make_entry('NoShot')
    assert 'NoShot' not in entries.create_inconsistency_report([with_screenshot, without])
    c.screenshots_file.write_text('# shot\n\n![](a.png)\n', encoding='utf-8')
    body = section(entries.create_inconsistency_report([with_screenshot, without]), 'entry without screenshot')
    assert 'NoShot' in body and 'Shot' not in body.replace('NoShot', '')


def test_check_inconsistencies_writes_report(files):
    """
    The action writes the report to the inconsistencies file and logs it.
    """
    database = Database()
    database.entries = [make_entry()]
    log = Recorder()
    entries.check_inconsistencies(database, Task(log))
    assert c.inconsistencies_file.read_text(encoding='utf-8').startswith('## Inconsistency')
    assert 'inconsistency report written' in log.lines[0]


def test_sort_text_file_removes_duplicates(tmp_path):
    """
    The lines are made unique and sorted case-insensitive, a second run changes nothing.
    """
    file = tmp_path / 'list.txt'
    file.write_text('b\nA\nb\nc', encoding='utf-8')
    log = Recorder()
    entries.sort_text_file(file, 'list', Task(log))
    assert file.read_text(encoding='utf-8') == 'A\nb\nc'
    assert log.lines == ['list contains 3 items']
    entries.sort_text_file(file, 'list', Task(log))
    assert file.read_text(encoding='utf-8') == 'A\nb\nc'


def test_clean_rejected(files):
    """
    The rejected list is sorted and made unique.
    """
    c.rejected_file.write_text('z\na\nz', encoding='utf-8')
    entries.clean_rejected(Database(), Task(Recorder()))
    assert c.rejected_file.read_text(encoding='utf-8') == 'a\nz'


def test_clean_backlog(files):
    """
    URLs of entries, of the rejected list and the originals of web archive links are removed from the backlog, the
    rest is sorted and made unique, and a second run changes nothing.
    """
    database = Database()
    database.entries = [{'File': pathlib.Path('a.md'), 'Home': ['https://example.org/a/'],
                         'Code repository': ['https://web.archive.org/web/2020/https://old.example.org/b']}]
    c.rejected_file.write_text('- Rejected (https://rejected.example.org/, http://other.example.org)\n',
                               encoding='utf-8')
    c.backlog_file.write_text('\n'.join([
        'https://www.example.org/a', 'https://old.example.org/b/', 'http://rejected.example.org',
        'other.example.org', 'https://keep.example.org/z', 'https://Keep.example.org/a',
        'https://keep.example.org/z']), encoding='utf-8')
    log = Recorder()
    entries.clean_backlog(database, Task(log))
    assert c.backlog_file.read_text(encoding='utf-8') == 'https://keep.example.org/a'.replace(
        'keep', 'Keep') + '\nhttps://keep.example.org/z'
    assert log.lines == ['backlog contains 2 items', 'backlog cleaned']
    before = c.backlog_file.read_text(encoding='utf-8')
    entries.clean_backlog(database, Task(Recorder()))
    assert c.backlog_file.read_text(encoding='utf-8') == before


def test_collect_external_links(tmp_path, monkeypatch):
    """
    The links of the whole entry content are collected and adapted so that they can be requested.
    """
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'a.md').write_text('\n'.join([
        'https://example.org/page', 'https://bitbucket.org/u/r.git', 'https://svn.code.sf.net/p/x/code',
        'https://git.savannah.gnu.org/git/foo', 'https://example.org/repo.git', 'https://repo.or.cz/r.git',
        'ftp://example.org/file', 'https://git.code.sf.net/p/x/y']), encoding='utf-8')
    (tmp_path / 'b.md').write_text('see https://example.org/page again', encoding='utf-8')
    monkeypatch.setattr(c, 'entries_path', tmp_path)
    urls = entries.collect_external_links()
    assert {p.name for p in urls['https://example.org/page']} == {'a.md', 'b.md'}
    assert 'https://bitbucket.org/u/r/commits/' in urls
    assert 'http://svn.code.sf.net/p/x/code/' in urls
    assert 'https://git.savannah.gnu.org/git/foo/' in urls
    assert 'https://example.org/repo' in urls
    assert 'https://repo.or.cz/r.git' in urls
    assert not any(url.startswith(('ftp', 'https://git.code.sf.net/')) for url in urls)


def test_external_link_actions_pass_on_to_the_link_checks(monkeypatch):
    """
    The online actions call the shared checks with the collected links, the log and the cancel and progress callbacks.
    """
    calls = []
    monkeypatch.setattr(entries.links, 'check_urls', lambda *args: calls.append(('links', args)))
    monkeypatch.setattr(entries, 'collect_external_links', lambda: {'https://x.org/': {'a.md'}})
    monkeypatch.setattr(entries.wikipedia, 'report', lambda *args: calls.append(('wikipedia', args)))
    database = Database()
    database.entries = [{'Title': 'T', 'Media': ['https://en.wikipedia.org/wiki/T']}]
    task = Task(Recorder())
    entries.check_external_links(database, task)
    entries.check_wikipedia_links(database, task)
    assert calls[0][0] == 'links' and calls[0][1][0] == {'https://x.org/': {'a.md'}}
    assert calls[1][0] == 'wikipedia' and 'en.wikipedia.org/wiki/T' in str(calls[1][1][0])
