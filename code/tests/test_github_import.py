"""
Tests for the GitHub import (osgl.sync.github_import) and the GitHub wrapper (osgl.external.github) with a fake
GraphQL requester and fake clients. No network access.
"""

import pathlib
from types import SimpleNamespace

import pytest
from github import GithubException, UnknownObjectException

from osgl.external import github
from osgl.sync import github_import


class FakeRequester:
    """
    Answers GraphQL statistics queries like GitHub: known repositories by name, NOT_FOUND errors for all others,
    raised as exceptions with the partial data like PyGithub does.
    """

    def __init__(self, known: dict[str, dict]) -> None:
        """
        known: GraphQL nodes by the requested owner/name
        """
        self.known = known
        self.queries = []

    def graphql_query(self, query: str, variables: dict) -> tuple[dict, dict]:
        """
        Returns the nodes of the known repositories, raises for unknown ones.
        """
        self.queries.append(query)
        data = {}
        errors = []
        for key in (key for key in variables if key.startswith('o')):
            alias = 'r' + key[1:]
            name = f"{variables[key]}/{variables['n' + key[1:]]}"
            data[alias] = self.known.get(name)
            if data[alias] is None:
                errors.append({'type': 'NOT_FOUND', 'path': [alias], 'message': f'Could not resolve {name}'})
        response = {'data': data}
        if errors:
            response['errors'] = errors
            if len(errors) == 1:
                raise UnknownObjectException(404, response, {}, errors[0]['message'])
            raise GithubException(400, response, {})
        return {}, response


def make_node(name: str, archived=False, pushed='2025-03-04T05:06:07Z', language='C') -> dict:
    """
    Returns a GraphQL repository node.
    """
    return {'nameWithOwner': name, 'url': f'https://github.com/{name}', 'isArchived': archived,
            'createdAt': '2010-01-02T03:04:05Z', 'pushedAt': pushed, 'stargazerCount': 7, 'forkCount': 2,
            'primaryLanguage': {'name': language} if language else None}


@pytest.fixture
def fake_requester(monkeypatch):
    """
    Replaces the GitHub client by one with a fake requester knowing a/a, b/b and old/c (moved to new/c).
    """
    requester = FakeRequester({'a/a': make_node('a/a'), 'b/b': make_node('b/b', archived=True, pushed=None,
                                                                          language=None),
                               'old/c': make_node('new/c')})
    monkeypatch.setattr(github, 'client', lambda token=None: SimpleNamespace(requester=requester))
    return requester


def test_statistics_query():
    """
    Every repository gets an alias and two variables.
    """
    query, variables = github._statistics_query(['a/a', 'b/b'])
    assert variables == {'o0': 'a', 'n0': 'a', 'o1': 'b', 'n1': 'b'}
    assert query.startswith('query($o0: String!, $n0: String!, $o1: String!, $n1: String!) { r0: repository(owner: '
                            '$o0, name: $n0) {')
    assert 'r1: repository(owner: $o1, name: $n1)' in query


def test_retrieve_repos_statistics(fake_requester):
    """
    Repositories are queried in batches, the partial data of failing batches is used, missing repositories are None.
    """
    reports = []
    result = github.retrieve_repos_statistics(['a/a', 'x/one', 'b/b', 'x/two', 'old/c'], 'token', batch_size=2,
                                              progress=lambda done, total: reports.append((done, total)))
    assert len(fake_requester.queries) == 3
    assert reports == [(1, 3), (2, 3), (3, 3)]
    assert result['x/one'] is None and result['x/two'] is None
    assert result['a/a']['created'].year == 2010
    assert result['a/a']['last activity'].year == 2025
    assert result['a/a']['languages'] == ['C'] and result['a/a']['stars'] == 7 and result['a/a']['forks'] == 2
    assert result['b/b']['archived'] and result['b/b']['last activity'] is None and result['b/b']['languages'] == []
    assert result['old/c']['name'] == 'new/c'


def test_retrieve_repos_details(fake_requester):
    """
    With details the query asks for more fields and the result has description, homepage, license, topics, fork and
    the main languages.
    """
    node = make_node('a/a')
    node.update({'description': 'A game', 'homepageUrl': None, 'isFork': False,
                 'licenseInfo': {'spdxId': 'GPL-3.0', 'name': 'GNU General Public License v3.0'},
                 'repositoryTopics': {'nodes': [{'topic': {'name': 'roguelike'}}]},
                 'languages': {'totalSize': 1000, 'edges': [{'size': 900, 'node': {'name': 'C'}},
                                                            {'size': 70, 'node': {'name': 'Lua'}},
                                                            {'size': 30, 'node': {'name': 'CMake'}}]}})
    fake_requester.known['a/a'] = node
    result = github.retrieve_repos_statistics(['a/a'], 'token', details=True)
    assert 'licenseInfo' in fake_requester.queries[0]
    details = result['a/a']
    assert details['license'] == 'GPL-3.0' and details['homepage'] == '' and details['description'] == 'A game'
    assert details['topics'] == ['roguelike'] and details['fork'] is False
    assert details['languages'] == ['C', 'Lua'] and details['stars'] == 7


def test_retrieve_repos_statistics_needs_token():
    """
    Without a token the GraphQL API cannot be used.
    """
    with pytest.raises(RuntimeError, match='token'):
        github.retrieve_repos_statistics(['a/a'], '')


def test_retrieve_repos_statistics_cancel(fake_requester):
    """
    Cancelling stops before the next query and returns None.
    """
    assert github.retrieve_repos_statistics(['a/a'], 'token', wants_cancel=lambda: True) is None
    assert fake_requester.queries == []


def test_graphql_other_errors_are_raised():
    """
    Errors that do not belong to a single repository (no path) are raised.
    """
    class Failing:
        """
        Fails with a query error.
        """

        def graphql_query(self, query, variables):
            """
            Raises like PyGithub for an invalid query.
            """
            raise GithubException(400, {'data': None, 'errors': [{'message': 'syntax error'}]}, {})

    with pytest.raises(RuntimeError, match='GraphQL query failed'):
        github._graphql(Failing(), 'query', {})


def test_retrieve_statistics_by_url(fake_requester):
    """
    The import works with URLs: URLs that are no repositories are not queried, duplicates are queried once.
    """
    urls = ['https://github.com/a/a.git', 'https://github.com/a/a', 'https://github.com/organization',
            'https://github.com/x/missing.git']
    result = github_import.retrieve_statistics(urls, 'token')
    assert set(result) == {'https://github.com/a/a.git', 'https://github.com/a/a', 'https://github.com/x/missing.git'}
    assert result['https://github.com/a/a']['name'] == 'a/a'
    assert result['https://github.com/x/missing.git'] is None


class FakeRateClient:
    """
    A GitHub client with a given rate limit state.
    """

    def __init__(self, remaining: int, reset: int) -> None:
        """
        remaining: requests left, reset: time of the reset (seconds)
        """
        self.rate_limiting = (remaining, 5000)
        self.rate_limiting_resettime = reset


def test_wait_for_rate_limit():
    """
    No waiting with enough requests left, otherwise waiting until shortly after the reset, cancelling stops waiting.
    """
    clock = {'now': 1000.0}

    def sleep(seconds):
        """
        Advances the fake clock.
        """
        clock['now'] += seconds

    lines = []
    assert github.wait_for_rate_limit(FakeRateClient(100, 2000), lines.append, lambda: False, sleep=sleep,
                                      now=lambda: clock['now'])
    assert clock['now'] == 1000 and lines == []
    assert github.wait_for_rate_limit(FakeRateClient(10, 1010), lines.append, lambda: False, sleep=sleep,
                                      now=lambda: clock['now'])
    assert clock['now'] == 1015 and len(lines) == 1
    assert not github.wait_for_rate_limit(FakeRateClient(10, 5000), lines.append, lambda: True, sleep=sleep,
                                          now=lambda: clock['now'])


@pytest.mark.parametrize('name, login, expected', [
    ('Jane Doe', 'jdoe', 'Jane Doe'),
    (None, 'jdoe', 'jdoe'),
    ('‮', 'jdoe', 'jdoe'),
    ('davefancella', 'df', 'Dave Fancella'),
])
def test_contributor_name(name, login, expected):
    """
    The display name is used if usable, otherwise the login; aliases are applied.
    """
    assert github_import.contributor_name(name, login) == expected


@pytest.mark.parametrize('blog, expected', [
    (None, None),
    ('example.org', 'https://example.org'),
    ('http://k776.tumblr.com/', 'https://k776.tumblr.com/'),
    ('https://uto.io', None),
    ('Discord: name#1234', None),
])
def test_contributor_blog(blog, expected):
    """
    Blogs get a scheme, aliases are applied, ignored and implausible ones are dropped.
    """
    assert github_import.contributor_blog(blog, lambda text: None) == expected


def test_add_contributor():
    """
    New developers are added to the entry and the developers, existing ones get the GitHub contact and homepage once,
    a different GitHub contact is not merged.
    """
    entry = {'File': pathlib.Path('game.md'), 'Title': 'Game', 'Developer': ['Old Dev']}
    developers = {'Old Dev': {'Name': 'Old Dev', 'Games': ['Game']},
                  'Other': {'Name': 'Other', 'Contact': ['other@GH'], 'Games': []}}
    lines = []
    assert github_import.add_contributor(entry, developers, 'New Dev', 'new', 'https://new.org', lines.append) == (
        True, True)
    assert entry['Developer'] == ['Old Dev', 'New Dev']
    assert developers['New Dev'] == {'Name': 'New Dev', 'Contact': ['new@GH'], 'Games': ['Game'],
                                     'Home': ['https://new.org']}
    assert github_import.add_contributor(entry, developers, 'Old Dev', 'old', 'https://old.org', lines.append) == (
        False, True)
    assert developers['Old Dev']['Contact'] == ['old@GH'] and developers['Old Dev']['Home'] == ['https://old.org']
    assert github_import.add_contributor(entry, developers, 'Old Dev', 'old', 'http://www.old.org/', lines.append) == (
        False, False)
    github_import.add_contributor(entry, developers, 'Other', 'second', None, lines.append)
    assert developers['Other']['Contact'] == ['other@GH']
    assert developers['Other']['Games'] == ['Game']
    assert any('different GitHub contact' in line for line in lines)


def test_is_ignored_contributor(monkeypatch):
    """
    Contributors are ignored for all entries or for single entries.
    """
    monkeypatch.setattr(github_import, 'ignored_contributors', {'*': ('bot',), 'game.md': ('removed',)})
    entry = {'File': pathlib.Path('game.md')}
    other = {'File': pathlib.Path('other.md')}
    assert github_import.is_ignored_contributor(entry, 'bot') and github_import.is_ignored_contributor(other, 'bot')
    assert github_import.is_ignored_contributor(entry, 'removed')
    assert not github_import.is_ignored_contributor(other, 'removed')


@pytest.mark.parametrize('url, expected', [
    ('https://github.com/a/b.git', True),
    ('https://github.com/a/b/.git', True),
    ('https://github.com/organization', False),
    ('https://gitlab.com/a/b.git', False),
])
def test_is_repo_url(url, expected):
    """
    Only URLs of the style owner/name on GitHub are repositories.
    """
    assert github_import.is_repo_url(url) == expected


# --- import_developers

class FakeContributor(SimpleNamespace):
    """
    A contributor as returned by the GitHub API (only the used attributes).
    """

    def __init__(self, login: str, contributions: int = 10, name: str | None = None, blog: str | None = None,
                 type: str = 'User') -> None:
        """
        Creates a contributor.
        """
        super().__init__(login=login, contributions=contributions, name=name, blog=blog, type=type)


class FakeRepository:
    """
    A repository with fixed contributors, or one that does not exist.
    """

    def __init__(self, contributors) -> None:
        """
        contributors: the contributors, largest number of commits first
        """
        self.contributors = contributors

    def get_contributors(self):
        """
        Returns the contributors.
        """
        return iter(self.contributors)


class FakeClient:
    """
    A GitHub client with repositories by name and enough requests left.
    """

    rate_limiting = (5000, 5000)
    rate_limiting_resettime = 0

    def __init__(self, repositories: dict) -> None:
        """
        repositories: name (owner/name) -> repository
        """
        self.repositories = repositories
        self.requested = []

    def get_repo(self, name: str):
        """
        Returns the repository or raises UnknownObjectException.
        """
        self.requested.append(name)
        if name not in self.repositories:
            raise UnknownObjectException(404, {}, {})
        return self.repositories[name]


def make_import_entry(title: str, *urls: str) -> dict:
    """
    Returns a minimal entry with code repositories.
    """
    return {'Title': title, 'File': pathlib.Path(title.lower() + '.md'), 'Code repository': list(urls)}


def run_import(monkeypatch, entries, repositories, developers=None, wants_cancel=lambda: False, progress=None):
    """
    Runs import_developers with a fake client, returns the result, the log lines, the developers and the client.
    """
    client = FakeClient(repositories)
    monkeypatch.setattr(github_import.github, 'client', lambda token: client)
    developers = {} if developers is None else developers
    lines = []
    result = github_import.import_developers(entries, developers, 'token', lines.append, wants_cancel, progress)
    return result, lines, developers, client


def test_import_developers(monkeypatch):
    """
    Contributors with enough commits become developers of the entry and the developers, others are skipped: too few
    commits (the loop ends there), bots, ignored contributors, ignored entries, unknown repositories, non-GitHub
    repositories. The progress is reported for every entry.
    """
    monkeypatch.setattr(github_import, 'ignored_contributors', {'*': ('ignored',)})
    monkeypatch.setattr(github_import, 'ignored_entries', ('skipped.md',))
    entries = [make_import_entry('Game', 'https://github.com/a/game.git'),
               make_import_entry('Skipped', 'https://github.com/a/skipped.git'),
               make_import_entry('Gone', 'https://github.com/a/gone.git'),
               make_import_entry('Other', 'https://gitlab.com/a/other.git')]
    repositories = {'a/game': FakeRepository([
        FakeContributor('alice', 50, 'Alice Smith', 'alice.example.org'), FakeContributor('robot', 40, type='Bot'),
        FakeContributor('ignored', 30), FakeContributor('bob', 9), FakeContributor('minor', 4, 'Minor'),
        FakeContributor('late', 3, 'Late')]), 'a/skipped': FakeRepository([FakeContributor('x')])}
    progress = []
    (changed, developers_changed), lines, developers, client = run_import(
        monkeypatch, entries, repositories, progress=lambda done, total: progress.append((done, total)))
    assert (changed, developers_changed) == (1, True)
    assert entries[0]['Developer'] == ['Alice Smith', 'bob']
    assert set(developers) == {'Alice Smith', 'bob'}
    assert developers['Alice Smith']['Contact'] == ['alice@GH']
    assert developers['Alice Smith']['Home'] == ['https://alice.example.org']
    assert 'Developer' not in entries[1] and 'Developer' not in entries[2] and 'Developer' not in entries[3]
    assert client.requested == ['a/game', 'a/gone']
    assert '  repository https://github.com/a/gone.git not found' in lines
    assert progress == [(1, 4), (3, 4), (4, 4)]


def test_import_developers_existing_developer(monkeypatch):
    """
    An existing developer of the entry is not added again, an unchanged result reports no changes.
    """
    entry = make_import_entry('Game', 'https://github.com/a/game.git')
    entry['Developer'] = ['Alice']
    developers = {'Alice': {'Name': 'Alice', 'Contact': ['alice@GH'], 'Games': ['Game']}}
    result, lines, _, _ = run_import(monkeypatch, [entry], {'a/game': FakeRepository([FakeContributor('alice', 10,
                                                                                                      'Alice')])},
                                     developers)
    assert result == (0, False) and entry['Developer'] == ['Alice']


def test_import_developers_cancel(monkeypatch):
    """
    Cancelling stops before the next repository and returns what was changed so far.
    """
    entries = [make_import_entry('One', 'https://github.com/a/one.git'),
               make_import_entry('Two', 'https://github.com/a/two.git')]
    repositories = {'a/one': FakeRepository([FakeContributor('alice', 10, 'Alice')]),
                    'a/two': FakeRepository([FakeContributor('bob', 10, 'Bob')])}
    cancel = {'flag': False}

    def progress(done, total):
        """
        Cancels after the first entry.
        """
        cancel['flag'] = True

    (changed, developers_changed), lines, developers, client = run_import(
        monkeypatch, entries, repositories, wants_cancel=lambda: cancel['flag'], progress=progress)
    assert (changed, developers_changed) == (1, True) and lines[-1] == 'cancelled'
    assert client.requested == ['a/one'] and set(developers) == {'Alice'}


def test_import_developers_cancel_while_waiting_for_rate_limit(monkeypatch):
    """
    If cancelled while waiting for the rate limit nothing is requested.
    """
    monkeypatch.setattr(github_import.github, 'wait_for_rate_limit', lambda *args: False)
    entries = [make_import_entry('One', 'https://github.com/a/one.git')]
    result, lines, _, client = run_import(monkeypatch, entries, {'a/one': FakeRepository([])})
    assert result == (0, False) and lines == ['cancelled'] and client.requested == []


def test_list_unstarred_repos(monkeypatch):
    """
    The repositories of the entries that are not in the starred ones (any case) are listed.
    """
    monkeypatch.setattr(github_import.github, 'get_starred_repos', lambda token: {'A/Starred'})
    entries = [make_import_entry('One', 'https://github.com/a/starred.git'),
               make_import_entry('Two', 'https://github.com/b/open.git')]
    assert github_import.list_unstarred_repos(entries, 'token') == ['https://github.com/b/open.git']
