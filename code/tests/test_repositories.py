"""
Tests for the helpers shared by the GitHub and GitLab imports (osgl.sync.repositories): selection of the repositories,
statistics notes in the comments and the report. No network access.
"""

import datetime
import pathlib

import pytest

from osgl import parse
from osgl.external import github, gitlab
from osgl.sync import repositories

GITHUB = 'https://github.com/'
GITLAB = 'https://gitlab.com/'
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


def test_suggested_languages():
    """
    Languages are renamed by the aliases, ignored and unknown languages and those already in the entry are skipped.
    """
    entry = make_entry('a.md', [], languages=['C'])
    assert repositories.suggested_languages(entry, ['C', 'Common Lisp', 'CSS', 'NoSuchLanguage', 'Python']) == [
        'Lisp', 'Python']


def test_create_report():
    """
    The report lists not queried, missing, moved and archived repositories, inactivity and languages, in sections
    with their number of items.
    """
    entries = [
        make_entry('a.md', [f'{GITHUB}a/a.git']),
        make_entry('b.md', [f'{GITHUB}b/b.git']),
        make_entry('c.md', [f'{GITHUB}Old/c.git']),
        make_entry('d.md', [f'{GITHUB}d/d.git'], state=('beta', 'inactive since 2015')),
        make_entry('e.md', [f'{GITHUB}organization']),
    ]
    statistics = {
        f'{GITHUB}a/a.git': make_statistics('a/a', archived=True, last_activity=2020, languages=['C', 'Python']),
        f'{GITHUB}b/b.git': None,
        f'{GITHUB}c/c.git': None,
        f'{GITHUB}Old/c.git': make_statistics('new/c'),
        f'{GITHUB}d/d.git': make_statistics('d/d', archived=True, last_activity=2015),
    }
    report = repositories.create_report('GitHub', entries, GITHUB, statistics, github.normalize_repo_name, TODAY)
    assert report.startswith('# GitHub repository report 2026-11-30\n\n5 repositories queried, 3 found\n\n')
    assert '## Not a repository URL (not queried) (1)\n\n- e.md: https://github.com/organization\n' in report
    assert '## Repositories not found (1)\n\n- b.md: https://github.com/b/b.git\n' in report
    assert '- c.md: https://github.com/Old/c.git -> https://example.org/new/c\n' in report
    assert '(set "inactive since"?) (1)\n\n- a.md: https://github.com/a/a.git\n' in report
    assert ('for 3 years (1)\n\n- a.md: https://github.com/a/a.git (last activity 2020-01-01, '
            '"inactive since 2020"?)\n') in report
    assert '## Languages of the repository not in the entry (1)\n\n- a.md: https://github.com/a/a.git (Python)\n' in report
    assert 'd.md' not in report  # inactive entries are not reported as archived or without activity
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
