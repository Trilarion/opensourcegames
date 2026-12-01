"""
Online checks of external links (entries, developer homepages, inspiration media links): requests the URLs and reports
bad status codes, redirects and exceptions.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional

import requests
import urllib3

from osgl import constants as c

USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; WOW64)'
TIMEOUT = 20


@dataclass
class LinkResult:
    """
    Result of checking a single URL online.

    status: HTTP status code of the final response (None if an exception occurred)
    final_url: URL after following redirects (None if an exception occurred)
    redirect_kind: None (no redirect), 'slash' ("/" added at the end), 'https' (http -> https) or 'other'
    error: name of the exception type if the request failed, otherwise None
    """
    status: Optional[int] = None
    final_url: Optional[str] = None
    redirect_kind: Optional[str] = None
    error: Optional[str] = None


def is_ignored(url: str) -> bool:
    """
    Returns True if the URL cannot be checked online (not http(s)) or starts with one of the ignored URL prefixes.
    """
    return not url.startswith('http') or url.startswith(c.link_check_ignored_urls)


def collect_urls(records, field: str, name_field: str = 'Name') -> dict[str, set[str]]:
    """
    Collects the URLs of a field from records (e.g. developers, inspirations, entries) for check_urls.

    records: the records, each a dict with a name and optionally the field (a list of URL values)
    field: the field holding the URLs (e.g. 'Home', 'Media')
    name_field: the field holding the name of a record ('Name' for the listings, 'Title' for the entries)
    Returns a dict mapping each URL (as string) to the set of names of the records it belongs to. URLs that cannot be
    checked online (is_ignored) are left out.
    """
    urls = {}
    for record in records:
        for url in record.get(field, []):
            url = str(url)
            if is_ignored(url):
                continue
            urls.setdefault(url, set()).add(record[name_field])
    return urls


def classify_redirect(url: str, final_url: str) -> str:
    """
    Classifies a redirect from url to final_url as 'slash' ("/" added at the end), 'https' (http replaced by https)
    or 'other'.
    """
    if final_url == url + '/':
        return 'slash'
    if final_url == 'https' + url[4:]:
        return 'https'
    return 'other'


def check_url(url: str) -> LinkResult:
    """
    Requests a single URL and returns the result without printing anything.

    Uses a HEAD request first and falls back to GET for the status codes 403, 404 and 405 (HEAD is not always
    supported). Redirects are followed. Certificates are not verified for the URL prefixes in
    constants.link_check_no_ssl_verify.
    """
    verify = not url.startswith(c.link_check_no_ssl_verify)
    headers = {'User-Agent': USER_AGENT}
    try:
        response = requests.head(url, headers=headers, timeout=TIMEOUT, allow_redirects=True, verify=verify)
        if response.status_code in (403, 404, 405):
            response = requests.get(url, headers=headers, timeout=TIMEOUT, allow_redirects=True, verify=verify)
    except Exception as e:
        return LinkResult(error=type(e).__name__)
    redirect_kind = classify_redirect(url, response.url) if response.history else None
    return LinkResult(status=response.status_code, final_url=response.url, redirect_kind=redirect_kind)


def format_result(url: str, names, result: LinkResult) -> list[str]:
    """
    Returns the report lines for the result of checking a URL (empty if there is nothing to report).

    names: the names (entries, developers) the URL belongs to, used as prefix of the lines
    """
    if result.error:
        if result.error == 'SSLError' and url.startswith(c.link_check_ssl_error_tolerated):
            return []
        return [f'{names}: {url} - exception {result.error}']
    lines = []
    if result.status != requests.codes.ok:
        lines.append(f'{names}: {url} - {result.status}')
    if result.redirect_kind and url not in c.link_check_redirect_okay:
        text = {'slash': 'redirect "/" at end', 'https': 'redirect "https" at start', 'other': 'redirect'}
        lines.append(f'{names}: {url} -> {result.final_url} - {text[result.redirect_kind]}')
    return lines


def check_urls(urls: dict, label: str, log: Callable[[str], None] = print,
               wants_cancel: Callable[[], bool] = lambda: False,
               progress: Callable[[int, int], None] | None = None) -> None:
    """
    Checks all URLs online and reports those with non OK HTTP responses, redirects or exceptions. Takes a while.

    urls: maps each URL to the collection of names (entries, developers) it belongs to
    label: what is checked, used in the progress messages (e.g. 'external links')
    log: receives the progress messages and the report lines, print by default (the maintenance app passes its log)
    wants_cancel: called before every URL, if it returns True the check stops early (the maintenance app passes the
        cancel flag of the running task)
    progress: called as progress(done, total) with the number of URLs checked after every URL (the maintenance app
        passes the progress function of the running task)
    """
    urllib3.disable_warnings()  # otherwise the URLs with SSL errors cannot be checked without getting warnings
    log(f'found {len(urls)} unique {label}')
    log(f'start checking {label} (can take a while)')
    for number, (url, names) in enumerate(urls.items()):
        if wants_cancel():
            log(f'check of {label} cancelled after {number} of {len(urls)} URLs')
            return
        names = sorted(names)
        if len(names) == 1:
            names = names[0]
        for line in format_result(url, names, check_url(url)):
            log(line)
        if progress:
            progress(number + 1, len(urls))
    log(f'{label} checked')
