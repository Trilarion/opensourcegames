"""
Tests for the Wikipedia link check in osgl.external.wikipedia (API requests are replaced, no network access).
"""

import pytest

from osgl.external import wikipedia
from osgl.external.wikipedia import WikipediaResult


@pytest.mark.parametrize('url, expected', [
    ('https://en.wikipedia.org/wiki/Pong', ('en', 'Pong')),
    ('http://fr.wikipedia.org/wiki/Pong', ('fr', 'Pong')),
    ('https://en.wikipedia.org/wiki/Black_%26_White_(video_game)', ('en', 'Black & White (video game)')),
    ('https://en.wikipedia.org/wiki/Curses_%28programming_library%29', ('en', 'Curses (programming library)')),
    ('https://en.wikipedia.org/wiki/Arkanoid#Legacy', ('en', 'Arkanoid')),
    ('https://en.wikipedia.org/w/index.php?title=Pong', None),
    ('https://www.mobygames.com/game/pong', None),
    ('https://runescape.fandom.com/wiki/RuneScape', None),
])
def test_title_from_url(url, expected):
    """
    Language and decoded title are extracted from article URLs, other URLs give None.
    """
    assert wikipedia.title_from_url(url) == expected


@pytest.mark.parametrize('title, fragment, expected', [
    ('Pong', None, 'https://en.wikipedia.org/wiki/Pong'),
    ("Baldur's Gate (video game)", None, 'https://en.wikipedia.org/wiki/Baldur%27s_Gate_(video_game)'),
    ('Command & Conquer: Generals', None, 'https://en.wikipedia.org/wiki/Command_%26_Conquer:_Generals'),
    ('ChuChu Rocket!', None, 'https://en.wikipedia.org/wiki/ChuChu_Rocket!'),
    ('Arkanoid', 'Legacy', 'https://en.wikipedia.org/wiki/Arkanoid#Legacy'),
])
def test_url_from_title(title, fragment, expected):
    """
    URLs are built in the style of the existing links and round trip with title_from_url.
    """
    url = wikipedia.url_from_title('en', title, fragment)
    assert url == expected
    assert wikipedia.title_from_url(url) == ('en', title)


def test_classify_query():
    """
    Normalization, redirects (also to sections and disambiguation pages), missing, invalid and disambiguation pages
    are classified from a canned API response.
    """
    titles = ['Pong', 'pong', 'Old name', 'Merged game', 'Missing game', 'Mercury', 'Redirect to disambiguation',
              'Bad<title', 'wikt:pong']
    response = {'query': {
        'normalized': [{'from': 'pong', 'to': 'Pong'}],
        'redirects': [{'from': 'Old name', 'to': 'New name'},
                      {'from': 'Merged game', 'to': 'Series', 'tofragment': 'Merged game'},
                      {'from': 'Redirect to disambiguation', 'to': 'Mercury'}],
        'interwiki': [{'title': 'wikt:pong', 'iw': 'wikt'}],
        'pages': [{'pageid': 1, 'ns': 0, 'title': 'Pong'},
                  {'pageid': 2, 'ns': 0, 'title': 'New name'},
                  {'pageid': 3, 'ns': 0, 'title': 'Series'},
                  {'ns': 0, 'title': 'Missing game', 'missing': True},
                  {'pageid': 4, 'ns': 0, 'title': 'Mercury', 'pageprops': {'disambiguation': ''}},
                  {'title': 'Bad<title', 'invalidreason': 'illegal characters', 'invalid': True}],
    }}
    assert wikipedia.classify_query(titles, response) == {
        'Pong': WikipediaResult('ok'),
        'pong': WikipediaResult('ok'),
        'Old name': WikipediaResult('redirect', 'New name'),
        'Merged game': WikipediaResult('section redirect', 'Series', 'Merged game'),
        'Missing game': WikipediaResult('missing'),
        'Mercury': WikipediaResult('disambiguation'),
        'Redirect to disambiguation': WikipediaResult('disambiguation', 'Mercury'),
        'Bad<title': WikipediaResult('invalid'),
        'wikt:pong': WikipediaResult('invalid'),
    }


class FakeResponse:
    """
    Minimal stand-in for a requests response of the API (JSON content and headers).
    """

    def __init__(self, data, status_code=200):
        self.data = data
        self.status_code = status_code
        self.headers = {'Retry-After': '0'}

    def raise_for_status(self):
        """
        Raises for HTTP error status codes like requests does.
        """
        if self.status_code >= 400:
            raise wikipedia.requests.HTTPError(f'{self.status_code} error')

    def json(self):
        """
        Returns the canned JSON content.
        """
        return self.data


@pytest.fixture
def fake_api(monkeypatch):
    """
    Replaces requests.get and time.sleep in the wikipedia module. Every title is answered as existing page, except
    when a list of canned responses is given in 'responses'. The requests are recorded in 'calls'.
    """
    state = {'calls': [], 'responses': []}

    def fake_get(url, params=None, **kwargs):
        state['calls'].append((url, params))
        if state['responses']:
            response = state['responses'].pop(0)
            return response if isinstance(response, FakeResponse) else FakeResponse(response)
        titles = params['titles'].split('|')
        return FakeResponse({'query': {'pages': [{'pageid': 1, 'ns': 0, 'title': t} for t in titles]}})

    monkeypatch.setattr(wikipedia.requests, 'get', fake_get)
    monkeypatch.setattr(wikipedia.time, 'sleep', lambda seconds: None)
    return state


def test_query_titles_batches(fake_api):
    """
    Titles are queried in batches of API_BATCH_SIZE (duplicates only once) at the endpoint of the language.
    """
    titles = [f'Game {i}' for i in range(wikipedia.API_BATCH_SIZE + 10)] + ['Game 0']
    reports = []
    results = wikipedia.query_titles('de', titles, progress=lambda done, total: reports.append((done, total)))
    assert reports == [(1, 2), (2, 2)]
    assert wikipedia.number_of_batches(titles) == 2
    assert len(results) == wikipedia.API_BATCH_SIZE + 10
    assert all(result == WikipediaResult('ok') for result in results.values())
    assert [len(params['titles'].split('|')) for _, params in fake_api['calls']] == [wikipedia.API_BATCH_SIZE, 10]
    assert all(url == 'https://de.wikipedia.org/w/api.php' for url, _ in fake_api['calls'])



def test_query_titles_cancel(fake_api):
    """
    A cancelled check stops before the next batch and returns only the titles checked so far, check_urls leaves out
    the URLs that were not checked.
    """
    titles = [f'Game {i}' for i in range(wikipedia.API_BATCH_SIZE + 10)]
    calls = []

    def wants_cancel():
        """
        Cancels after the first batch.
        """
        calls.append(1)
        return len(calls) > 1

    results = wikipedia.query_titles('en', titles, wants_cancel)
    assert len(results) == wikipedia.API_BATCH_SIZE
    assert len(fake_api['calls']) == 1
    assert wikipedia.check_urls(['https://en.wikipedia.org/wiki/Pong'], lambda: True) == {}

def test_query_titles_retries_on_maxlag(fake_api):
    """
    A maxlag error is retried, other errors raise.
    """
    fake_api['responses'] = [{'error': {'code': 'maxlag', 'info': 'lagging'}}]
    assert wikipedia.query_titles('en', ['Pong']) == {'Pong': WikipediaResult('ok')}
    assert len(fake_api['calls']) == 2
    fake_api['responses'] = [{'error': {'code': 'badvalue', 'info': 'bad'}}]
    with pytest.raises(RuntimeError):
        wikipedia.query_titles('en', ['Pong'])


def test_query_titles_retries_on_too_many_requests(fake_api):
    """
    HTTP 429 is retried, after API_MAX_RETRIES retries the HTTP error is raised.
    """
    fake_api['responses'] = [FakeResponse({}, 429)]
    assert wikipedia.query_titles('en', ['Pong']) == {'Pong': WikipediaResult('ok')}
    assert len(fake_api['calls']) == 2
    fake_api['responses'] = [FakeResponse({}, 429) for _ in range(wikipedia.API_MAX_RETRIES + 1)]
    with pytest.raises(wikipedia.requests.HTTPError):
        wikipedia.query_titles('en', ['Pong'])


def test_check_urls_groups_by_language(fake_api):
    """
    Only Wikipedia article URLs are checked, grouped by language.
    """
    urls = ['https://en.wikipedia.org/wiki/Pong', 'https://en.wikipedia.org/wiki/Pong#History',
            'https://de.wikipedia.org/wiki/Pong', 'https://www.mobygames.com/game/pong']
    reports = []
    checked = wikipedia.check_urls(urls, progress=lambda done, total: reports.append((done, total)))
    assert checked == {url: (url[8:10], WikipediaResult('ok')) for url in urls[:3]}
    assert len(fake_api['calls']) == 2
    assert reports == [(1, 2), (2, 2)]  # one request per language, counted over all languages


def test_fixed_url():
    """
    Only plain redirects are fixed, a section of the original URL is kept.
    """
    url = 'https://en.wikipedia.org/wiki/Old_name#Legacy'
    assert wikipedia.fixed_url(url, 'en', WikipediaResult('redirect', "New's name")) == \
        'https://en.wikipedia.org/wiki/New%27s_name#Legacy'
    assert wikipedia.fixed_url(url, 'en', WikipediaResult('section redirect', 'Series', 'Old name')) is None
    assert wikipedia.fixed_url(url, 'en', WikipediaResult('disambiguation', 'Mercury')) is None
    assert wikipedia.fixed_url(url, 'en', WikipediaResult('ok')) is None


def test_format_result():
    """
    Problems are reported with the target URL if there is one, OK results not at all.
    """
    url = 'https://en.wikipedia.org/wiki/Merged_game'
    assert wikipedia.format_result(url, 'A', 'en', WikipediaResult('ok')) == []
    assert wikipedia.format_result(url, 'A', 'en', WikipediaResult('missing')) == [f'A: {url} - missing']
    old = 'https://en.wikipedia.org/wiki/Old#Legacy'
    assert wikipedia.format_result(old, 'A', 'en', WikipediaResult('redirect', 'New')) == \
        [f'A: {old} -> https://en.wikipedia.org/wiki/New#Legacy - redirect']
    result = WikipediaResult('section redirect', 'Series', 'Merged game')
    assert wikipedia.format_result(url, 'A', 'en', result) == \
        [f'A: {url} -> https://en.wikipedia.org/wiki/Series#Merged_game - section redirect']


def test_report_prints_grouped(fake_api, capsys):
    """
    report prints the problems grouped by status with the names the URL belongs to.
    """
    fake_api['responses'] = [{'query': {'pages': [{'ns': 0, 'title': 'Gone', 'missing': True}]}}]
    wikipedia.report({'https://en.wikipedia.org/wiki/Gone': {'Bob', 'Alice'}})
    output = capsys.readouterr().out
    assert '1 missing:' in output
    assert "['Alice', 'Bob']: https://en.wikipedia.org/wiki/Gone - missing" in output
