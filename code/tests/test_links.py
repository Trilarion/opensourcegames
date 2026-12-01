"""
Tests for the online link check in osgl.links (requests are replaced, no network access).
"""

import pytest
import requests

from osgl import links


class FakeResponse:
    """
    Minimal stand-in for a requests response (status code, final URL and redirect history).
    """

    def __init__(self, status_code=200, url='', history=()):
        self.status_code = status_code
        self.url = url
        self.history = list(history)


@pytest.fixture
def fake_requests(monkeypatch):
    """
    Replaces requests.head and requests.get with fakes returning the configured responses and records the calls.
    """
    state = {'head': FakeResponse(), 'get': FakeResponse(), 'calls': []}

    def make(method):
        def fake(url, **kwargs):
            state['calls'].append((method, url, kwargs))
            response = state[method]
            if isinstance(response, Exception):
                raise response
            if not response.url:
                response.url = url
            return response
        return fake

    monkeypatch.setattr(requests, 'head', make('head'))
    monkeypatch.setattr(requests, 'get', make('get'))
    return state


def test_check_url_ok(fake_requests):
    """
    An OK HEAD response without redirects gives status 200 and no GET request.
    """
    result = links.check_url('https://example.org/')
    assert result == links.LinkResult(status=200, final_url='https://example.org/')
    assert [call[0] for call in fake_requests['calls']] == ['head']
    assert fake_requests['calls'][0][2]['verify'] is True


@pytest.mark.parametrize('status', [403, 404, 405])
def test_check_url_falls_back_to_get(fake_requests, status):
    """
    For 403, 404 and 405 on HEAD a GET request is made and its result is used.
    """
    fake_requests['head'] = FakeResponse(status)
    result = links.check_url('https://example.org/')
    assert result.status == 200
    assert [call[0] for call in fake_requests['calls']] == ['head', 'get']


@pytest.mark.parametrize('final_url, kind', [
    ('http://example.org/page/', 'slash'),
    ('https://example.org/page', 'https'),
    ('https://other.org/', 'other'),
])
def test_check_url_redirects(fake_requests, final_url, kind):
    """
    Redirects are classified as trailing slash, http to https or other.
    """
    fake_requests['head'] = FakeResponse(200, final_url, history=[FakeResponse(301)])
    result = links.check_url('http://example.org/page')
    assert result.redirect_kind == kind
    assert result.final_url == final_url


def test_check_url_exception(fake_requests):
    """
    Exceptions are turned into the name of the exception type.
    """
    fake_requests['head'] = requests.exceptions.ConnectionError()
    assert links.check_url('https://example.org/') == links.LinkResult(error='ConnectionError')


def test_check_url_no_ssl_verify(fake_requests):
    """
    Certificates are not verified for the configured URL prefixes.
    """
    links.check_url('https://gitorious.org/some/project')
    assert fake_requests['calls'][0][2]['verify'] is False


@pytest.mark.parametrize('url, ignored', [
    ('https://example.org/', False),
    ('git://example.org/repo.git', True),
    ('https://web.archive.org/web/2010/http://example.org/', True),
])
def test_is_ignored(url, ignored):
    """
    Non http(s) URLs and the configured prefixes are not checked.
    """
    assert links.is_ignored(url) is ignored


def test_format_result():
    """
    Bad status codes, redirects and exceptions are reported, accepted redirects and tolerated SSL errors are not.
    """
    url = 'http://example.org/page'
    assert links.format_result(url, 'A', links.LinkResult(status=200, final_url=url)) == []
    assert links.format_result(url, 'A', links.LinkResult(status=404, final_url=url)) == [f'A: {url} - 404']
    redirect = links.LinkResult(status=200, final_url=url + '/', redirect_kind='slash')
    assert links.format_result(url, 'A', redirect) == [f'A: {url} -> {url}/ - redirect "/" at end']
    okay = 'https://octaforge.org/'
    assert links.format_result(okay, 'A', links.LinkResult(status=200, final_url='x', redirect_kind='other')) == []
    assert links.format_result(url, 'A', links.LinkResult(error='Timeout')) == [f'A: {url} - exception Timeout']
    assert links.format_result('https://gitorious.org/x', 'A', links.LinkResult(error='SSLError')) == []


def test_check_urls_prints_report(fake_requests, capsys):
    """
    check_urls requests every URL once and prints the problems with the names the URL belongs to.
    """
    fake_requests['head'] = FakeResponse(500)
    fake_requests['get'] = FakeResponse(500)
    links.check_urls({'https://example.org/': {'Bob', 'Alice'}}, 'developer homepages')
    output = capsys.readouterr().out
    assert "['Alice', 'Bob']: https://example.org/ - 500" in output
    assert 'developer homepages checked' in output



def test_check_urls_log_and_cancel(fake_requests):
    """
    check_urls passes its output to the log function and stops before the next URL when wants_cancel returns True.
    """
    lines = []
    calls = []

    def wants_cancel():
        """
        Cancels after the first URL.
        """
        calls.append(1)
        return len(calls) > 1

    reports = []
    links.check_urls({'https://a.org/': {'A'}, 'https://b.org/': {'B'}}, 'links', lines.append, wants_cancel,
                     lambda done, total: reports.append((done, total)))
    assert [call[1] for call in fake_requests['calls']] == ['https://a.org/']
    assert reports == [(1, 2)]
    assert lines[-1] == 'check of links cancelled after 1 of 2 URLs'


def test_collect_urls():
    """
    collect_urls maps each checkable URL of a field to the names of the records it belongs to.
    """
    records = [
        {'Name': 'Alice', 'Home': ['https://example.org/', 'mailto:alice@example.org']},
        {'Name': 'Bob', 'Home': ['https://example.org/', 'http://bob.example.org']},
        {'Name': 'Carol'},
    ]
    assert links.collect_urls(records, 'Home') == {
        'https://example.org/': {'Alice', 'Bob'},
        'http://bob.example.org': {'Bob'},
    }
    assert links.collect_urls(records, 'Media') == {}
    entries = [{'Title': 'Game', 'Media': ['https://example.org/']}]
    assert links.collect_urls(entries, 'Media', name_field='Title') == {'https://example.org/': {'Game'}}
