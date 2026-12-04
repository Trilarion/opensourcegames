"""
Tests for the Codeberg import (osgl.sync.codeberg_import) and the Codeberg wrapper (osgl.external.codeberg) with a fake
HTTP session. No network access.
"""

import pytest
import requests

from osgl.external import codeberg
from osgl.sync import codeberg_import


def make_repo(full_name: str, archived=False, updated='2025-03-04T05:06:07+02:00') -> dict:
    """
    Returns a fake Codeberg repository as the API returns it.
    """
    return {'full_name': full_name, 'html_url': f'https://codeberg.org/{full_name}', 'archived': archived,
            'created_at': '2015-06-07T08:09:10+02:00', 'updated_at': updated, 'stars_count': 4, 'forks_count': 1}


class FakeResponse:
    """
    A fake response of requests with status, JSON content and the rate limit header.
    """

    def __init__(self, status: int, content=None, remaining: int = 1000) -> None:
        """
        status: HTTP status code
        content: the JSON content
        remaining: requests left announced in the header "ratelimit"
        """
        self.status_code = status
        self.content = content
        self.headers = {'ratelimit': f'"baseline";r={remaining};t=600'}

    def raise_for_status(self) -> None:
        """
        Raises like requests for error codes.
        """
        if self.status_code >= 400:
            raise requests.HTTPError(f'{self.status_code}')

    def json(self):
        """
        Returns the JSON content.
        """
        return self.content


class FakeSession:
    """
    A fake HTTP session answering GET requests from a dictionary of responses by path (404 for unknown paths).
    """

    def __init__(self, responses: dict[str, FakeResponse]) -> None:
        """
        responses: responses by path relative to the API URL, for paginated paths with the page as suffix ("?page=2")
        """
        self.responses = responses
        self.headers = {}
        self.requested = []

    def get(self, url: str, params=None, timeout=None) -> FakeResponse:
        """
        Returns the response of a known path or 404.
        """
        path = url[len(codeberg.API_URL):]
        if params and 'page' in params:
            path += f"?page={params['page']}"
        self.requested.append(path)
        return self.responses.get(path, FakeResponse(404))


@pytest.fixture
def fake_session(monkeypatch):
    """
    Replaces the HTTP session of the Codeberg client by a fake one knowing a/a (archived, with languages) and
    o/old (renamed to o/new, without activity and languages).
    """
    session = FakeSession({
        '/repos/a/a': FakeResponse(200, make_repo('a/a', archived=True)),
        '/repos/a/a/languages': FakeResponse(200, {'C++': 8000, 'CMake': 1500, 'Shell': 400, 'Roff': 100}),
        '/repos/o/old': FakeResponse(200, make_repo('o/new', updated=None)),
        '/repos/o/new/languages': FakeResponse(200, {}),
    })
    monkeypatch.setattr(codeberg, 'client', lambda token=None: codeberg.Client(token, session))
    return session


@pytest.mark.parametrize('url, expected', [
    ('https://codeberg.org/osgames/abe.git', 'osgames/abe'),
    ('https://codeberg.org/example/sample/', 'example/sample'),
    ('example/sample', 'example/sample'),
])
def test_normalize_repo_name(url, expected):
    """
    Prefix, trailing slashes and .git are removed.
    """
    assert codeberg.normalize_repo_name(url) == expected


def test_retrieve_repos_statistics(fake_session):
    """
    Known repositories give statistics (languages with at least 5 percent, largest first), missing ones None, renamed
    repositories their current name.
    """
    reports = []
    result = codeberg.retrieve_repos_statistics(['a/a', 'x/missing', 'o/old'],
                                                progress=lambda done, total: reports.append((done, total)))
    assert reports == [(1, 3), (2, 3), (3, 3)]  # missing repositories count as well
    assert result['x/missing'] is None
    statistics = result['a/a']
    assert statistics['archived'] and statistics['created'].year == 2015 and statistics['stars'] == 4
    assert statistics['forks'] == 1 and statistics['last activity'].year == 2025
    assert statistics['languages'] == ['C++', 'CMake']
    assert result['o/old']['name'] == 'o/new' and result['o/old']['url'] == 'https://codeberg.org/o/new'
    assert result['o/old']['last activity'] is None and result['o/old']['languages'] == []
    assert '/repos/o/new/languages' in fake_session.requested


def test_retrieve_repos_details(fake_session):
    """
    With details (no additional requests) the result has description, website, the first detected license, topics
    and fork.
    """
    repo = fake_session.responses['/repos/a/a'].content
    repo.update({'description': 'A game', 'website': 'https://a.org', 'licenses': ['MIT', 'CC-BY-SA-4.0'],
                 'topics': ['godot'], 'fork': False})
    details = codeberg.retrieve_repos_statistics(['a/a'], details=True)['a/a']
    assert details['license'] == 'MIT' and details['homepage'] == 'https://a.org' and details['description'] == 'A game'
    assert details['topics'] == ['godot'] and details['fork'] is False and details['languages'] == ['C++', 'CMake']
    assert len(fake_session.requested) == 2
    repo['licenses'] = None
    assert codeberg.retrieve_repos_statistics(['a/a'], details=True)['a/a']['license'] is None


def test_retrieve_repos_statistics_cancel(fake_session):
    """
    Cancelling stops before the next repository and returns None.
    """
    assert codeberg.retrieve_repos_statistics(['a/a'], wants_cancel=lambda: True) is None
    assert fake_session.requested == []


def test_other_errors_are_raised(monkeypatch):
    """
    Errors other than not found are raised.
    """
    session = FakeSession({'/repos/a/a': FakeResponse(500)})
    monkeypatch.setattr(codeberg, 'client', lambda token=None: codeberg.Client(token, session))
    with pytest.raises(requests.HTTPError):
        codeberg.retrieve_repos_statistics(['a/a'])


def test_token_header():
    """
    A token is sent in the header Authorization, without token there is no such header.
    """
    assert codeberg.Client('abc', FakeSession({})).session.headers['Authorization'] == 'token abc'
    assert 'Authorization' not in codeberg.Client(None, FakeSession({})).session.headers


def test_wait_for_rate_limit():
    """
    The rate limit is read from the last response, waiting happens only if fewer than reserve requests are left and
    lasts until some seconds after the reset; it can be cancelled.
    """
    clock = [1000.0]
    session = FakeSession({'/repos/a/a': FakeResponse(200, make_repo('a/a'), remaining=3)})
    client = codeberg.Client(None, session, now=lambda: clock[0])
    assert codeberg.wait_for_rate_limit(client, sleep=lambda seconds: None)  # nothing known yet, no waiting
    client.get('/repos/a/a')
    assert client.remaining == 3 and client.reset_time == 1600.0
    assert codeberg.wait_for_rate_limit(client, reserve=3, sleep=lambda seconds: None)  # enough left
    assert not codeberg.wait_for_rate_limit(client, lambda: True, reserve=10)

    def sleep(seconds):
        """
        Advances the fake clock.
        """
        clock[0] += seconds

    assert codeberg.wait_for_rate_limit(client, lambda: False, reserve=10, sleep=sleep)
    assert clock[0] == 1605.0 and client.remaining is None


def test_get_starred_repos(monkeypatch):
    """
    The starred repositories are read page by page until a page is not full; a token is required.
    """
    first = [{'full_name': f'a/{index}'} for index in range(codeberg.PAGE_SIZE)]
    session = FakeSession({'/user/starred?page=1': FakeResponse(200, first),
                           '/user/starred?page=2': FakeResponse(200, [{'full_name': 'b/b'}])})
    monkeypatch.setattr(codeberg, 'client', lambda token=None: codeberg.Client(token, session))
    assert codeberg.get_starred_repos('token') == {f'a/{index}' for index in range(codeberg.PAGE_SIZE)} | {'b/b'}
    assert session.requested == ['/user/starred?page=1', '/user/starred?page=2']
    with pytest.raises(RuntimeError):
        codeberg.get_starred_repos('')


def test_retrieve_statistics_by_url(fake_session):
    """
    The import works with URLs: URLs that are no repositories are not queried, the same repository is queried once.
    """
    urls = ['https://codeberg.org/a/a.git', 'https://codeberg.org/osgames', 'https://codeberg.org/a/a',
            'https://codeberg.org/o/old.git']
    result = codeberg_import.retrieve_statistics(urls)
    assert set(result) == {'https://codeberg.org/a/a.git', 'https://codeberg.org/a/a', 'https://codeberg.org/o/old.git'}
    assert [path for path in fake_session.requested if not path.endswith('/languages')] == ['/repos/a/a', '/repos/o/old']


def test_list_unstarred_repos(monkeypatch):
    """
    Starred repositories are compared case-insensitively with the selected repositories of the entries, backups of
    this project are not listed.
    """
    monkeypatch.setattr(codeberg, 'get_starred_repos', lambda token: {'A/A'})
    entries = [{'Code repository': ['https://codeberg.org/a/a.git']},
               {'Code repository': ['https://codeberg.org/b/b.git']},
               {'Code repository': ['https://codeberg.org/osgames/c.git']}]
    assert codeberg_import.list_unstarred_repos(entries, 'token') == ['https://codeberg.org/b/b.git']
