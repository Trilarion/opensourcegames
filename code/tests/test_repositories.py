"""
Tests for the helpers shared by the GitHub, GitLab and Codeberg imports (osgl.sync.repositories): selection of the repositories,
statistics notes in the comments and the report. No network access.
"""

import datetime
import pathlib

import pytest

from osgl import parse
from osgl.external import codeberg, github, gitlab
from osgl.sync import repositories

GITHUB = 'https://github.com/'
GITLAB = 'https://gitlab.com/'
CODEBERG = 'https://codeberg.org/'
BACKUP = 'https://codeberg.org/osgames/'
TODAY = datetime.date(2026, 11, 30)


def make_entry(file: str, repos: list, state=('beta',), languages=('C',)) -> dict:
    """
    Returns a minimal entry with the fields used by the repository helpers.
    """
    return {'File': pathlib.Path(file), 'Title': file, 'State': list(state), 'Code repository': list(repos),
            'Code language': list(languages)}


def make_statistics(name: str, archived=False, created=2010, last_activity=2026, stars=12, forks=3,
                    languages=('C',)) -> dict:
    """
    Returns a statistics dictionary as the wrappers of the services return it.
    """
    return {'name': name, 'url': f'https://example.org/{name}', 'archived': archived,
            'created': datetime.datetime(created, 5, 1, tzinfo=datetime.UTC),
            'last activity': datetime.datetime(last_activity, 1, 1, tzinfo=datetime.UTC) if last_activity else None,
            'stars': stars, 'forks': forks, 'languages': list(languages)}


@pytest.mark.parametrize('prefix', [GITHUB, GITLAB])
def test_select_repos(prefix):
    """
    The first repository of a service and all others marked with @add in the comment are selected; @add in the URL
    text does not count, other services are ignored.
    """
    entry = make_entry('a.md', [
        parse.Value('https://example.org/a.git', 'svn'),
        parse.Value(f'{prefix}a/first.git', 'mirror'),
        f'{prefix}a/second.git',
        parse.Value(f'{prefix}a/third.git', '@add'),
        parse.Value(f'{prefix}a/fourth.git', 'mirror, @add, @stars 3'),
    ])
    assert repositories.select_repos(entry, prefix) == [
        f'{prefix}a/first.git', f'{prefix}a/third.git', f'{prefix}a/fourth.git']
    assert repositories.select_repos(make_entry('b.md', []), prefix) == []


def test_collect_repos():
    """
    The selected repositories of all entries are collected sorted and without duplicates.
    """
    entries = [make_entry('a.md', [f'{GITHUB}b/b.git']), make_entry('b.md', [f'{GITHUB}a/a.git']),
               make_entry('c.md', [f'{GITHUB}b/b.git'])]
    assert repositories.collect_repos(entries, GITHUB) == [f'{GITHUB}a/a.git', f'{GITHUB}b/b.git']


def test_statistics_notes():
    """
    Archived repositories get @archived first, then creation year, stars and forks.
    """
    assert repositories.statistics_notes(make_statistics('a/a')) == ['@created 2010', '@stars 12', '@forks 3']
    assert repositories.statistics_notes(make_statistics('a/a', archived=True))[0] == '@archived'


@pytest.mark.parametrize('comment, expected', [
    (None, '@created 2010, @stars 12'),
    ('', '@created 2010, @stars 12'),
    ('mirror', 'mirror, @created 2010, @stars 12'),
    ('@archived, @created 2009, @stars 1, @forks 2', '@created 2010, @stars 12'),
    ('mirror, @add, @created 2009, @old', 'mirror, @add, @old, @created 2010, @stars 12'),
])
def test_update_repo_comment(comment, expected):
    """
    Only the statistics notes are replaced, everything else (also @add) is kept in its order.
    """
    assert repositories.update_repo_comment(comment, ['@created 2010', '@stars 12']) == expected


def test_update_entries():
    """
    The comments of repositories with statistics are updated, only changed entries are returned and repositories
    without statistics stay unchanged.
    """
    changed_entry = make_entry('a.md', [parse.Value(f'{GITHUB}a/a.git', 'mirror, @stars 1'), 'https://example.org/x'])
    same_entry = make_entry('b.md', [parse.Value(f'{GITHUB}b/b.git', '@created 2010, @stars 12, @forks 3')])
    missing_entry = make_entry('c.md', [f'{GITHUB}c/c.git'])
    statistics = {f'{GITHUB}a/a.git': make_statistics('a/a', archived=True),
                  f'{GITHUB}b/b.git': make_statistics('b/b'), f'{GITHUB}c/c.git': None}
    changed = repositories.update_entries([changed_entry, same_entry, missing_entry], GITHUB, statistics)
    assert changed == [changed_entry]
    repo = changed_entry['Code repository'][0]
    assert repo == f'{GITHUB}a/a.git'
    assert repo.comment == 'mirror, @archived, @created 2010, @stars 12, @forks 3'
    assert changed_entry['Code repository'][1] == 'https://example.org/x'
    assert missing_entry['Code repository'] == [f'{GITHUB}c/c.git']


def test_update_entries_backups():
    """
    Backups get no statistics notes, existing ones are removed (other notes are kept), other Codeberg repositories
    get them.
    """
    entry = make_entry('a.md', [parse.Value(f'{BACKUP}a.git', 'backup of cvs, @created 2018, @stars 1, @forks 0'),
                                parse.Value(f'{BACKUP}b.git', '@stars 1'), f'{CODEBERG}c/c.git'])
    statistics = {f'{BACKUP}a.git': make_statistics('osgames/a', archived=True),
                  f'{BACKUP}b.git': make_statistics('osgames/b'), f'{CODEBERG}c/c.git': make_statistics('c/c')}
    assert repositories.update_entries([entry], CODEBERG, statistics) == [entry]
    repos = entry['Code repository']
    assert repos[0].comment == 'backup of cvs'
    assert repos[1] == f'{BACKUP}b.git' and repos[1].comment is None
    assert repos[2].comment == '@created 2010, @stars 12, @forks 3'
    assert repositories.update_entries([entry], CODEBERG, statistics) == []  # nothing left to change


@pytest.mark.parametrize('url, expected', [
    (f'{BACKUP}a.git', True), ('https://codeberg.org/OSGames/a.git', True), (f'{CODEBERG}a/a.git', False),
    ('https://github.com/osgames/a.git', False)])
def test_is_backup(url, expected):
    """
    Backups are the repositories under the backup prefixes (case-insensitive).
    """
    assert repositories.is_backup(url) == expected


def test_suggested_languages():
    """
    Languages are renamed by the aliases, ignored and unknown languages and those already in the entry are skipped.
    """
    entry = make_entry('a.md', [], languages=['C'])
    assert repositories.suggested_languages(entry, ['C', 'Common Lisp', 'CSS', 'NoSuchLanguage', 'Python']) == [
        'Lisp', 'Python']


def test_main_repo():
    """
    The main repository is the first one of the entry, only if it is on the service and not a mirror.
    """
    assert repositories.main_repo(make_entry('a.md', [f'{GITHUB}a/a.git', f'{GITHUB}b/b.git']), GITHUB) == \
        f'{GITHUB}a/a.git'
    assert repositories.main_repo(make_entry('a.md', [f'{GITLAB}a/a.git', f'{GITHUB}a/a.git']), GITHUB) is None
    mirror = parse.Value(f'{GITHUB}a/a.git', 'mirror, @stars 3')
    assert repositories.main_repo(make_entry('a.md', [mirror]), GITHUB) is None
    assert repositories.main_repo(make_entry('a.md', []), GITHUB) is None
    assert repositories.main_repo(make_entry('a.md', [f'{BACKUP}a.git']), CODEBERG) is None
    assert repositories.main_repo(make_entry('a.md', [f'{CODEBERG}a/a.git']), CODEBERG) == f'{CODEBERG}a/a.git'


@pytest.mark.parametrize('comment, expected', [
    ('mirror', True), ('Mirror, @add', True), ('@add, mirror of the svn', True), ('mirrored', False), ('', False),
    (None, False)])
def test_is_mirror(comment, expected):
    """
    A repository is a mirror if its comment contains the word "mirror".
    """
    assert repositories.is_mirror(comment) == expected


def test_latest_activity():
    """
    The latest activity of the looked at repositories of an entry, mirrors and unknown activities are left out.
    """
    entry = make_entry('a.md', [f'{GITHUB}a/a.git', parse.Value(f'{GITHUB}b/b.git', '@add'),
                                parse.Value(f'{GITHUB}c/c.git', '@add, mirror'), f'{GITHUB}d/d.git'])
    statistics = {f'{GITHUB}a/a.git': make_statistics('a/a', last_activity=2018),
                  f'{GITHUB}b/b.git': make_statistics('b/b', last_activity=2022),
                  f'{GITHUB}c/c.git': make_statistics('c/c', last_activity=2026),
                  f'{GITHUB}d/d.git': make_statistics('d/d', last_activity=2026)}  # not looked at (no @add)
    activity = repositories.latest_activity(entry, GITHUB, statistics)
    assert activity == (datetime.datetime(2022, 1, 1, tzinfo=datetime.UTC), f'{GITHUB}b/b.git')
    statistics[f'{GITHUB}b/b.git'] = None
    statistics[f'{GITHUB}a/a.git'] = make_statistics('a/a', last_activity=None)
    assert repositories.latest_activity(entry, GITHUB, statistics) is None
    backup_entry = make_entry('b.md', [f'{CODEBERG}a/a.git', parse.Value(f'{BACKUP}a.git', '@add')])
    statistics = {f'{CODEBERG}a/a.git': make_statistics('a/a', last_activity=2018),
                  f'{BACKUP}a.git': make_statistics('osgames/a', last_activity=2026)}
    assert repositories.latest_activity(backup_entry, CODEBERG, statistics) == (
        datetime.datetime(2018, 1, 1, tzinfo=datetime.UTC), f'{CODEBERG}a/a.git')


def test_create_report_backups():
    """
    Backups are reported when not found or moved and with their languages, but never as archived, inactive or
    reactivated.
    """
    entries = [
        make_entry('a.md', [f'{BACKUP}a.git'], languages=['C']),
        make_entry('b.md', [f'{BACKUP}b.git'], state=('beta', 'inactive since 2015')),
        make_entry('c.md', [f'{BACKUP}c.git']),
        make_entry('d.md', [f'{BACKUP}old.git']),
    ]
    statistics = {
        f'{BACKUP}a.git': make_statistics('osgames/a', archived=True, last_activity=2012, languages=['C', 'Python']),
        f'{BACKUP}b.git': make_statistics('osgames/b', last_activity=2026),
        f'{BACKUP}c.git': None,
        f'{BACKUP}old.git': make_statistics('osgames/new'),
    }
    report = repositories.create_report('Codeberg', entries, CODEBERG, statistics, codeberg.normalize_repo_name,
                                        TODAY)
    assert '## Repositories not found (1)\n\n- c.md: https://codeberg.org/osgames/c.git\n' in report
    assert '- d.md: https://codeberg.org/osgames/old.git -> https://example.org/osgames/new\n' in report
    assert ('## Languages of the repository not in the entry (1)\n\n'
            '- a.md: https://codeberg.org/osgames/a.git (Python)\n') in report
    assert '(set "inactive since"?) (0)' in report
    assert 'for 3 years (0)' in report
    assert '(reactivated?) (0)' in report
    assert 'b.md' not in report


def test_create_report():
    """
    The report lists not queried, missing, moved and shared repositories, archived and inactive entries, reactivated
    entries and languages, in sections with their number of items.
    """
    entries = [
        make_entry('a.md', [f'{GITHUB}a/a.git']),
        make_entry('b.md', [f'{GITHUB}b/b.git']),
        make_entry('c.md', [f'{GITHUB}Old/c.git']),
        make_entry('d.md', [f'{GITHUB}d/d.git'], state=('beta', 'inactive since 2015')),
        make_entry('e.md', [f'{GITHUB}organization']),
        make_entry('f.md', [parse.Value(f'{GITHUB}f/f.git', '@archived, @stars 3')]),
        make_entry('g.md', [f'{GITHUB}g/g.git', parse.Value(f'{GITHUB}g/old.git', '@add')]),
        make_entry('h.md', [parse.Value(f'{GITHUB}h/h.git', 'mirror')], languages=['Java']),
        make_entry('i.md', [f'{GITLAB}i/i.git', f'{GITHUB}i/i.git']),
        make_entry('j.md', [f'{GITHUB}j/j.git'], state=('beta', 'inactive since 2015')),
        make_entry('k.md', [f'{GITHUB}a/a.git']),
    ]
    statistics = {
        f'{GITHUB}a/a.git': make_statistics('a/a', archived=True, last_activity=2020, languages=['C', 'Python']),
        f'{GITHUB}b/b.git': None,
        f'{GITHUB}c/c.git': None,
        f'{GITHUB}Old/c.git': make_statistics('new/c'),
        f'{GITHUB}d/d.git': make_statistics('d/d', archived=True, last_activity=2015),
        f'{GITHUB}f/f.git': make_statistics('f/f', archived=True),
        f'{GITHUB}g/g.git': make_statistics('g/g', last_activity=2026),
        f'{GITHUB}g/old.git': make_statistics('g/old', archived=True, last_activity=2012),
        f'{GITHUB}h/h.git': make_statistics('h/h', archived=True, last_activity=2012, languages=['Python']),
        f'{GITHUB}i/i.git': make_statistics('i/i', archived=True, last_activity=2012),
        f'{GITHUB}j/j.git': make_statistics('j/j', last_activity=2025),
    }
    report = repositories.create_report('GitHub', entries, GITHUB, statistics, github.normalize_repo_name, TODAY)
    assert report.startswith('# GitHub repository report 2026-11-30\n\n11 repositories queried, 9 found, '
                             '2 not found\n\n')
    assert '## Not a repository URL (not queried) (1)\n\n- e.md: https://github.com/organization\n' in report
    assert '## Repositories not found (1)\n\n- b.md: https://github.com/b/b.git\n' in report
    assert '- c.md: https://github.com/Old/c.git -> https://example.org/new/c\n' in report
    assert '(duplicate entries?) (1)\n\n- https://github.com/a/a.git: a.md, k.md\n' in report
    assert ('(set "inactive since"?) (3)\n\n- a.md: https://github.com/a/a.git\n'
            '- f.md: https://github.com/f/f.git (already marked)\n- k.md: https://github.com/a/a.git\n') in report
    assert ('for 3 years (2)\n\n- a.md: https://github.com/a/a.git (last activity 2020-01-01, '
            '"inactive since 2020"?)\n') in report
    assert ('(reactivated?) (1)\n\n- j.md: https://github.com/j/j.git (inactive since 2015, last activity '
            '2025-01-01)\n') in report
    assert ('## Languages of the repository not in the entry (2)\n\n- a.md: https://github.com/a/a.git (Python)\n'
            '- k.md: https://github.com/a/a.git (Python)\n') in report
    assert 'd.md' not in report  # inactive entries are not reported as archived or without activity
    assert 'g.md' not in report  # an archived and old secondary repository does not make the entry inactive
    assert 'h.md' not in report  # mirrors are not reported as archived or without activity, no languages
    assert 'i.md' not in report  # the main repository is on another service
    assert report.endswith('\n') and not report.endswith('\n\n')


@pytest.mark.parametrize('module, url, expected', [
    (github, 'https://github.com/example/sample/.git', 'example/sample'),
    (github, 'https://github.com/example/sample/', 'example/sample'),
    (gitlab, 'https://gitlab.com/group/sub/project.git', 'group/sub/project'),
])
def test_normalize_repo_name_trailing_slash(module, url, expected):
    """
    Trailing slashes (also before .git) are removed, GitLab subgroups are kept.
    """
    assert module.normalize_repo_name(url) == expected
