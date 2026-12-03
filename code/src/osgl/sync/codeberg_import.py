"""
Uses the Codeberg API to learn more about the Codeberg (codeberg.org) repositories of the entries: the statistics
(stars, forks, creation year, archived state) stored in the comments of the repositories, a report of the findings
(moved, missing or archived repositories, inactivity, languages) and the repositories not starred yet.

Most Codeberg repositories of the entries are backups made by this project (codeberg.org/osgames, see
osgl.sync.repositories.BACKUP_PREFIXES): they are checked (not found, moved) and their languages are reported, but
they get no statistics notes, do not cause archived or inactivity findings and are not listed as not starred.

There is no command line interface, the functions are used by the maintenance app (osgl.maintenance.sync, group
"External sources"). They work on the loaded entries in memory, saving is done by the app.

Meant to be run from time to time (e.g. every three months), it needs two requests per repository. There is no
developer import: most repositories are backups and the API has no list of contributors with their accounts.
"""

from collections.abc import Callable

from osgl.external import codeberg
from osgl.sync import repositories

PREFIX = 'https://codeberg.org/'


def repo_name(url: str) -> str:
    """
    Returns the name (owner/name) of a Codeberg repository URL.
    """
    return codeberg.normalize_repo_name(url)


def is_repo_url(url: str) -> bool:
    """
    Whether a Codeberg URL points to a repository (owner/name) and not e.g. to a user or an organization.
    """
    return url.startswith(PREFIX) and len(repo_name(url).split('/')) == 2


def retrieve_statistics(urls: list[str], token: str | None = None,
                        wants_cancel: Callable[[], bool] | None = None,
                        progress: Callable[[int, int], None] | None = None) -> dict[str, dict | None] | None:
    """
    Retrieves the statistics of the Codeberg repositories (see osgl.external.codeberg.retrieve_repos_statistics). URLs
    that do not point to a repository are not queried.

    wants_cancel, progress: passed on to osgl.external.codeberg.retrieve_repos_statistics
    Returns the statistics by URL (None if not found), or None if cancelled.
    """
    urls = [url for url in urls if is_repo_url(url)]
    names = list(dict.fromkeys(repo_name(url) for url in urls))
    by_name = codeberg.retrieve_repos_statistics(names, token, wants_cancel, progress=progress)
    if by_name is None:
        return None
    return {url: by_name[repo_name(url)] for url in urls}


def list_unstarred_repos(entries: list[dict], token: str) -> list[str]:
    """
    Returns the Codeberg repositories of the entries (see repositories.collect_repos) that the owner of the token has
    not starred yet, without the backups (see repositories.is_backup).
    """
    starred = {name.casefold() for name in codeberg.get_starred_repos(token)}
    return [url for url in repositories.collect_repos(entries, PREFIX)
            if is_repo_url(url) and not repositories.is_backup(url) and repo_name(url).casefold() not in starred]
