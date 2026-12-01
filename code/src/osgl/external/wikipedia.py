"""
Everything specific to Wikipedia: search (using https://github.com/goldsmith/Wikipedia) and the online check of
Wikipedia links (using the MediaWiki API directly, because the wikipedia package follows redirects silently and
cannot query several titles at once).
"""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import quote, unquote

import requests
import wikipedia

wikipedia.set_lang('en')  # just in case that isn't so already

# generic client name without contact data, Wikimedia asks for a descriptive User-Agent for automated requests
API_USER_AGENT = 'link-check/1.0 (Wikipedia link check of a game list; python-requests)'
API_TIMEOUT = 30
API_BATCH_SIZE = 50  # maximal number of titles per query for normal users
API_PAUSE = 2  # seconds between two requests
API_MAX_RETRIES = 4  # retries if the servers are lagging (maxlag) or limit the requests (HTTP 429, 503)
API_RETRY_WAIT = 10  # seconds to wait before a retry (times the attempt) if the server gives no Retry-After

# article URL, e.g. https://en.wikipedia.org/wiki/Pong or https://de.wikipedia.org/wiki/Pong#Geschichte
WIKIPEDIA_URL_PATTERN = re.compile(r'https?://([a-z][a-z-]*)\.wikipedia\.org/wiki/([^?#]+)(?:#(.*))?')

# characters kept unencoded in article URLs (as in the existing links, apostrophes and ampersands are encoded)
URL_SAFE_CHARACTERS = "/:()!,;@$*+="


def search(search_term: str, results: int = 3) -> list[str]:
    """
    Performs a search on Wikipedia and delivers an amount of results
    """
    return wikipedia.search(search_term, results=results)


def pages(titles: list[str]) -> list[Any]:
    """
    Retrieves pages from wikipedia (only exact matches to titles?)
    """
    pages_list: list[Any] = []
    for title in titles:
        try:
            page = wikipedia.page(title, auto_suggest=False)
        except wikipedia.exceptions.DisambiguationError:
            continue  # here we silently eat the exception
        pages_list.append(page)
    return pages_list


@dataclass
class WikipediaResult:
    """
    Result of checking a Wikipedia article title with the MediaWiki API.

    status: 'ok', 'redirect' (renamed or merged article), 'section redirect' (redirect to a section of another
            article), 'disambiguation' (disambiguation page, possibly reached by a redirect), 'missing' or 'invalid'
    target: title of the article the title redirects to (None if there is no redirect)
    fragment: section of the target article for section redirects (otherwise None)
    """
    status: str
    target: Optional[str] = None
    fragment: Optional[str] = None


def title_from_url(url: str) -> Optional[tuple[str, str]]:
    """
    Extracts language and article title from a Wikipedia article URL.

    The title is percent-decoded and underscores are replaced by spaces, a section (fragment) is dropped.
    Returns (language, title), e.g. ('en', 'Black & White (video game)'), or None if the URL is no Wikipedia article URL.
    """
    match = WIKIPEDIA_URL_PATTERN.fullmatch(url)
    if not match:
        return None
    return match.group(1), unquote(match.group(2)).replace('_', ' ')


def url_from_title(language: str, title: str, fragment: Optional[str] = None) -> str:
    """
    Builds a Wikipedia article URL from language, title and optionally a section (fragment), in the style of the
    existing links (underscores instead of spaces, also in the section; apostrophes and ampersands percent-encoded,
    parentheses not).
    """
    url = f'https://{language}.wikipedia.org/wiki/' + quote(title.replace(' ', '_'), safe=URL_SAFE_CHARACTERS)
    if fragment:
        url += '#' + fragment.replace(' ', '_')
    return url


def classify_query(titles, response: dict) -> dict[str, WikipediaResult]:
    """
    Evaluates the response of a MediaWiki API query (action=query, formatversion=2, redirects, prop=pageprops with
    ppprop=disambiguation) for the given titles. Does not access the network.

    Titles are first normalized (e.g. underscores, first letter), then redirects are followed (only one step, as the
    API does), the pages tell if the final title is missing, invalid or a disambiguation page. A pure normalization
    is not reported.

    titles: the queried titles
    response: the decoded JSON response
    Returns a dict mapping each title to its result.
    """
    query = response.get('query', {})
    normalized = {item['from']: item['to'] for item in query.get('normalized', [])}
    redirects = {item['from']: item for item in query.get('redirects', [])}
    pages_by_title = {page['title']: page for page in query.get('pages', [])}

    results = {}
    for title in titles:
        current = normalized.get(title, title)
        redirect = redirects.get(current)
        if redirect:
            current = redirect['to']
        page = pages_by_title.get(current)
        if page is None or page.get('invalid'):
            # titles that are not in the pages (e.g. interwiki links) cannot be checked as articles
            results[title] = WikipediaResult('invalid')
            continue
        target = current if redirect else None
        if page.get('missing'):
            status = 'missing'
        elif 'disambiguation' in page.get('pageprops', {}):
            status = 'disambiguation'
        elif redirect and redirect.get('tofragment'):
            status = 'section redirect'
        elif redirect:
            status = 'redirect'
        else:
            status = 'ok'
        fragment = redirect.get('tofragment') if redirect else None
        results[title] = WikipediaResult(status, target, fragment)
    return results


def _retry_wait(response, attempt: int) -> int:
    """
    Returns the seconds to wait before repeating a request: the Retry-After header if given in seconds, otherwise
    a wait growing with the attempt.
    """
    retry_after = response.headers.get('Retry-After', '')
    return int(retry_after) if retry_after.isdigit() else API_RETRY_WAIT * (attempt + 1)


def _api_query(endpoint: str, params: dict) -> dict:
    """
    Sends one request to the MediaWiki API and returns the decoded JSON response. The request is repeated (up to
    API_MAX_RETRIES times) if the servers are lagging (maxlag) or limit the requests (HTTP 429, 503).

    Raises RuntimeError if the API reports an error and requests.HTTPError for other HTTP errors.
    """
    headers = {'User-Agent': API_USER_AGENT}
    for attempt in range(API_MAX_RETRIES + 1):
        response = requests.get(endpoint, params=params, headers=headers, timeout=API_TIMEOUT)
        last_attempt = attempt == API_MAX_RETRIES
        if response.status_code in (429, 503) and not last_attempt:
            time.sleep(_retry_wait(response, attempt))
            continue
        response.raise_for_status()
        data = response.json()
        error = data.get('error')
        if not error:
            return data
        if error.get('code') != 'maxlag' or last_attempt:
            raise RuntimeError(f"Wikipedia API error {error.get('code')}: {error.get('info')}")
        time.sleep(_retry_wait(response, attempt))
    raise AssertionError('not reached')


def number_of_batches(titles) -> int:
    """
    Returns the number of API requests query_titles needs for these titles (duplicates are queried once).
    """
    return -(-len(set(titles)) // API_BATCH_SIZE)  # rounded up


def query_titles(language: str, titles, wants_cancel: Callable[[], bool] = lambda: False,
                 progress: Callable[[int, int], None] | None = None) -> dict[str, WikipediaResult]:
    """
    Checks article titles of one language Wikipedia with the MediaWiki API, in batches of API_BATCH_SIZE titles with
    a pause between the requests.

    wants_cancel: called before every batch, if it returns True the check stops early and only the titles checked so
        far are in the result (the maintenance app passes the cancel flag of the running task)
    progress: called as progress(done, total) with the number of batches (requests) done after every batch
    Returns a dict mapping each (checked) title to its result (see classify_query).
    Raises RuntimeError if the API reports an error.
    """
    endpoint = f'https://{language}.wikipedia.org/w/api.php'
    titles = sorted(set(titles))
    results = {}
    batches = number_of_batches(titles)
    for number, start in enumerate(range(0, len(titles), API_BATCH_SIZE)):
        if wants_cancel():
            break
        if start > 0:
            time.sleep(API_PAUSE)
        batch = titles[start:start + API_BATCH_SIZE]
        params = {'action': 'query', 'format': 'json', 'formatversion': 2, 'redirects': 1, 'prop': 'pageprops',
                  'ppprop': 'disambiguation', 'maxlag': 5, 'titles': '|'.join(batch)}
        results.update(classify_query(batch, _api_query(endpoint, params)))
        if progress:
            progress(number + 1, batches)
    return results


def check_urls(urls, wants_cancel: Callable[[], bool] = lambda: False,
               progress: Callable[[int, int], None] | None = None) -> dict[str, tuple[str, WikipediaResult]]:
    """
    Checks Wikipedia article URLs with the MediaWiki API (grouped by language). URLs that are no Wikipedia article
    URLs (see title_from_url) are left out.

    urls: the URLs to check
    wants_cancel: see query_titles, after a cancel only the URLs checked so far are in the result
    progress: called as progress(done, total) with the number of requests done over all languages after every request
    Returns a dict mapping each checked URL to (language, result).
    """
    by_language = {}
    for url in urls:
        language_title = title_from_url(url)
        if language_title:
            by_language.setdefault(language_title[0], {})[url] = language_title[1]
    checked = {}
    total = sum(number_of_batches(url_titles.values()) for url_titles in by_language.values())
    offset = 0
    for language, url_titles in by_language.items():
        language_progress = None
        if progress:
            def language_progress(done: int, _: int, offset: int = offset) -> None:
                """
                Reports the progress of one language as progress over all languages.
                """
                progress(offset + done, total)
        results = query_titles(language, url_titles.values(), wants_cancel, language_progress)
        offset += number_of_batches(url_titles.values())
        for url, title in url_titles.items():
            if title in results:
                checked[url] = (language, results[title])
    return checked


def fixed_url(url: str, language: str, result: WikipediaResult) -> Optional[str]:
    """
    Returns the URL of the redirect target for a plain redirect (keeping a section of the original URL), otherwise
    None. Section redirects, disambiguation pages and the other problems need a manual decision.
    """
    if result.status != 'redirect' or result.target is None:
        return None
    fragment = url.partition('#')[2] or None
    return url_from_title(language, result.target, fragment)


def format_result(url: str, names, language: str, result: WikipediaResult) -> list[str]:
    """
    Returns the report lines for the result of checking a Wikipedia URL (empty if there is nothing to report).

    names: the names (entries, inspirations) the URL belongs to, used as prefix of the lines
    """
    if result.status == 'ok':
        return []
    if result.target:
        # for plain redirects the URL fixed_url would write (keeping the section of the original URL)
        target_url = fixed_url(url, language, result) or url_from_title(language, result.target, result.fragment)
        return [f'{names}: {url} -> {target_url} - {result.status}']
    return [f'{names}: {url} - {result.status}']


def report(urls: dict, log: Callable[[str], None] = print,
           wants_cancel: Callable[[], bool] = lambda: False,
           progress: Callable[[int, int], None] | None = None) -> dict[str, tuple[str, WikipediaResult]]:
    """
    Checks the Wikipedia URLs online and reports the problems (grouped by status). Takes a few seconds per 50 titles.

    urls: maps each URL to the collection of names (entries, inspirations) it belongs to, other URLs are left out
    log: receives the report lines, print by default (the maintenance app passes its log)
    wants_cancel: see query_titles, after a cancel only the URLs checked so far are reported and returned
    progress: see check_urls
    Returns the results of check_urls.
    """
    checked = check_urls(urls, wants_cancel, progress)
    if wants_cancel():
        log('check of the Wikipedia links cancelled, only the links checked so far are reported')
    log(f'checked {len(checked)} Wikipedia links')
    for status in ('missing', 'invalid', 'disambiguation', 'redirect', 'section redirect'):
        lines = []
        for url, (language, result) in checked.items():
            if result.status == status:
                names = sorted(urls[url])
                lines.extend(format_result(url, names[0] if len(names) == 1 else names, language, result))
        if lines:
            log(f'{len(lines)} {status}:')
            for line in lines:
                log(' ' + line)
    return checked
