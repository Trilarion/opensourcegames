"""
Uses the GitLab API to learn more about the GitLab (gitlab.com) repositories of the entries: the statistics (stars,
forks, creation year, archived state) stored in the comments of the repositories, a report of the findings (moved,
missing or archived repositories, inactivity, languages) and the repositories not starred yet.

There is no command line interface, the functions are used by the maintenance app (osgl.maintenance.sync, group
"External sources"). They work on the loaded entries in memory, saving is done by the app.

Meant to be run from time to time (e.g. every three months), it needs two requests per repository. There is no
developer import: the GitLab API only gives the names and emails of the commit authors, not their GitLab accounts.
"""

from collections.abc import Callable

from osgl.external import gitlab
from osgl.sync import repositories

PREFIX = 'https://gitlab.com/'


def repo_name(url: str) -> str:
    """
    Returns the name (namespace/name, the namespace may contain subgroups) of a GitLab repository URL.
    """
    return gitlab.normalize_repo_name(url)


def is_repo_url(url: str) -> bool:
    """
    Whether a GitLab URL points to a repository (namespace/name) and not e.g. to a user or a group only.
    """
    return url.startswith(PREFIX) and len(repo_name(url).split('/')) >= 2


def retrieve_statistics(urls: list[str], token: str | None = None,
                        wants_cancel: Callable[[], bool] | None = None,
                        progress: Callable[[int, int], None] | None = None) -> dict[str, dict | None] | None:
    """
    Retrieves the statistics of the GitLab repositories (see osgl.external.gitlab.retrieve_repos_statistics). URLs
    that do not point to a repository are not queried.

    wants_cancel, progress: passed on to osgl.external.gitlab.retrieve_repos_statistics
    Returns the statistics by URL (None if not found), or None if cancelled.
    """
    urls = [url for url in urls if is_repo_url(url)]
    names = list(dict.fromkeys(repo_name(url) for url in urls))
    by_name = gitlab.retrieve_repos_statistics(names, token, wants_cancel, progress=progress)
    if by_name is None:
        return None
    return {url: by_name[repo_name(url)] for url in urls}


def list_unstarred_repos(entries: list[dict], token: str) -> list[str]:
    """
    Returns the GitLab repositories of the entries (see repositories.collect_repos) that the owner of the token has
    not starred yet.
    """
    starred = {name.casefold() for name in gitlab.get_starred_repos(token)}
    return [url for url in repositories.collect_repos(entries, PREFIX)
            if is_repo_url(url) and repo_name(url).casefold() not in starred]
