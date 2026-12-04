"""
Everything specific to the Codeberg API (codeberg.org, a Forgejo instance).

Uses the Forgejo REST API (https://codeberg.org/api/swagger) with requests. The statistics of the repositories
(optionally with details for new entries: description, website, license, topics, fork) are public and can be retrieved without a token; listing the starred repositories needs a token (read from
private.properties by the callers).

Codeberg limits the number of requests and announces the limit in the response header "ratelimit" (e.g.
'"baseline";r=1996;t=600': 1996 requests left, reset in 600 seconds). The statistics retrieval waits for the reset when
the limit is almost used up (see wait_for_rate_limit).
"""

import datetime
import re
import time
from collections.abc import Callable

import requests

URL = 'https://codeberg.org'
API_URL = URL + '/api/v1'
LANGUAGE_MINIMAL_SHARE = 5  # languages with a smaller share of the code (in percent) are not reported
RATE_LIMIT_RESERVE = 20  # wait for the reset of the rate limit when fewer requests than this are left
PAGE_SIZE = 50  # items per page of paginated results (the maximum of Codeberg)
TIMEOUT = 30  # seconds per request


def normalize_repo_name(repo: str) -> str:
    """
    Brings a repository URL to the style owner/name (removes the Codeberg prefix, a trailing slash and the suffix
    .git). Names that are already in this style are returned unchanged.
    """
    prefix = URL + '/'
    if repo.startswith(prefix):
        repo = repo[len(prefix):]
    repo = repo.rstrip('/')
    suffix = '.git'
    if repo.endswith(suffix):
        repo = repo[:-len(suffix)]
    return repo.rstrip('/')


class Client:
    """
    A minimal client for the Codeberg REST API: GET requests with JSON results, authenticated with a token if one is
    given, remembers the rate limit of the last response.
    """

    def __init__(self, token: str | None = None, session: requests.Session | None = None,
                 now: Callable[[], float] = time.time) -> None:
        """
        token: optional Codeberg access token
        session: the HTTP session to use (a new one if None)
        now: the clock for the reset time of the rate limit
        """
        self.session = session or requests.Session()
        self.session.headers['Accept'] = 'application/json'
        if token:
            self.session.headers['Authorization'] = f'token {token}'
        self.now = now
        self.remaining: int | None = None  # requests left until the reset (None: not known yet)
        self.reset_time = 0.0  # time (as given by now) when the rate limit is reset

    def get(self, path: str, params: dict | None = None):
        """
        Sends a GET request to the API (path relative to API_URL, e.g. /repos/owner/name) and returns the JSON result,
        or None if not found (404). Other errors are raised (requests.HTTPError).
        """
        response = self.session.get(API_URL + path, params=params, timeout=TIMEOUT)
        self._read_rate_limit(response)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def get_all_pages(self, path: str) -> list:
        """
        Returns all items of a paginated result (requests pages of PAGE_SIZE items until a page is not full).
        """
        items = []
        page = 1
        while True:
            result = self.get(path, {'page': page, 'limit': PAGE_SIZE}) or []
            items.extend(result)
            if len(result) < PAGE_SIZE:
                return items
            page += 1

    def _read_rate_limit(self, response: requests.Response) -> None:
        """
        Reads the rate limit from the header "ratelimit" of a response (keeps the previous values if it is missing).
        """
        match = re.search(r'\br=(\d+)\s*;\s*t=(\d+)', response.headers.get('ratelimit', ''))
        if match:
            self.remaining = int(match.group(1))
            self.reset_time = self.now() + int(match.group(2))


def client(token: str | None = None) -> Client:
    """
    Returns a Codeberg client, authenticated with the token if one is given.
    """
    return Client(token)


def wait_for_rate_limit(codeberg_client: Client, wants_cancel: Callable[[], bool] | None = None,
                        reserve: int = RATE_LIMIT_RESERVE, sleep: Callable[[float], None] = time.sleep) -> bool:
    """
    Waits until the rate limit is reset if fewer than reserve requests are left (known from the last response). Waits
    in steps of a second and checks wants_cancel in between, so that waiting can be cancelled.

    Returns False if cancelled while waiting, otherwise True.
    """
    if codeberg_client.remaining is None or codeberg_client.remaining >= reserve:
        return True
    while codeberg_client.now() < codeberg_client.reset_time + 5:  # some seconds more, the clocks may differ a bit
        if wants_cancel and wants_cancel():
            return False
        sleep(1)
    codeberg_client.remaining = None
    return True


def _statistics_from_repo(repo: dict, languages: dict[str, int]) -> dict:
    """
    Converts a repository to the statistics dictionary shared with the GitHub and GitLab wrappers: name (owner/name as
    Codeberg knows it now), url, archived, created, last activity (time of the last update, mostly the last push),
    stars, forks and languages (with a share of at least LANGUAGE_MINIMAL_SHARE percent, largest first).

    languages: number of bytes by language
    """
    total = sum(languages.values())
    shares = sorted(((100 * size / total, language) for language, size in languages.items()
                     if total and 100 * size / total >= LANGUAGE_MINIMAL_SHARE), reverse=True)
    updated = repo.get('updated_at')
    return {'name': repo['full_name'], 'url': repo['html_url'], 'archived': repo['archived'],
            'created': datetime.datetime.fromisoformat(repo['created_at']),
            'last activity': datetime.datetime.fromisoformat(updated) if updated else None,
            'stars': repo['stars_count'], 'forks': repo['forks_count'],
            'languages': [language for _, language in shares]}


def _details_from_repo(repo: dict, languages: dict[str, int]) -> dict:
    """
    Converts a repository to the statistics dictionary (see _statistics_from_repo) with the additional keys shared
    with the GitHub and GitLab wrappers: description, homepage (the website, empty string if none), license (the first
    SPDX identifier detected by Codeberg, None if none was detected), topics and fork.
    """
    statistics = _statistics_from_repo(repo, languages)
    licenses = repo.get('licenses') or []
    statistics.update({'description': repo.get('description') or '', 'homepage': repo.get('website') or '',
                       'license': licenses[0] if licenses else None, 'topics': list(repo.get('topics') or []),
                       'fork': bool(repo.get('fork'))})
    return statistics


def retrieve_repos_statistics(names: list[str], token: str | None = None,
                              wants_cancel: Callable[[], bool] | None = None,
                              progress: Callable[[int, int], None] | None = None,
                              details: bool = False) -> dict[str, dict | None] | None:
    """
    Retrieves the statistics of several repositories, two requests per repository (repository and languages). Waits
    for the reset of the rate limit when needed (see wait_for_rate_limit).

    names: repository names in the style owner/name
    token: optional Codeberg token
    wants_cancel: checked before every repository (and while waiting), if it returns True the retrieval stops
    progress: called as progress(done, total) with the number of repositories done after every repository
    details: also return the details (see _details_from_repo, used for new entries, no additional requests)
    Returns the statistics (see _statistics_from_repo and _details_from_repo) by name, None for repositories that were
    not found, or None as a whole if cancelled.
    """
    codeberg_client = client(token)
    result = {}
    for number, name in enumerate(names):
        if (wants_cancel and wants_cancel()) or not wait_for_rate_limit(codeberg_client, wants_cancel):
            return None
        repo = codeberg_client.get(f'/repos/{name}')
        if repo is None:
            result[name] = None
        else:
            # renamed repositories are redirected, the languages are requested with the current name
            languages = codeberg_client.get(f"/repos/{repo['full_name']}/languages") or {}
            result[name] = (_details_from_repo if details else _statistics_from_repo)(repo, languages)
        if progress:
            progress(number + 1, len(names))
    return result


def get_starred_repos(token: str) -> set[str]:
    """
    Returns the names (owner/name) of all repositories starred by the owner of the token.
    """
    if not token:
        raise RuntimeError('Listing the starred Codeberg repositories needs a token (codeberg-token in '
                           'private.properties)')
    return {repo['full_name'] for repo in client(token).get_all_pages('/user/starred')}
