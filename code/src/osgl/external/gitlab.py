"""
Everything specific to the GitLab API (gitlab.com).

Uses python-gitlab (https://python-gitlab.readthedocs.io/en/stable/). The statistics of the projects (optionally with
details for new entries: description, license, topics, fork) are public and can be retrieved without a token; listing the starred projects needs a token (read from private.properties by the
callers).
"""

from collections.abc import Callable

from dateutil import parser
from gitlab import Gitlab
from gitlab.exceptions import GitlabGetError

URL = 'https://gitlab.com'
LANGUAGE_MINIMAL_SHARE = 5  # languages with a smaller share of the code (in percent) are not reported


def normalize_repo_name(repo: str) -> str:
    """
    Brings a repository URL to the style namespace/name (removes the GitLab prefix, a trailing slash and the suffix
    .git). The namespace may contain subgroups (group/subgroup/name). Names that are already in this style are
    returned unchanged.
    """
    prefix = URL + '/'
    if repo.startswith(prefix):
        repo = repo[len(prefix):]
    repo = repo.rstrip('/')
    suffix = '.git'
    if repo.endswith(suffix):
        repo = repo[:-len(suffix)]
    return repo.rstrip('/')


def client(token: str | None = None) -> Gitlab:
    """
    Returns a GitLab client for gitlab.com, authenticated with the token if one is given.
    """
    if token:
        return Gitlab(URL, private_token=token)
    return Gitlab(URL)


def _statistics_from_project(project, languages: dict[str, float]) -> dict:
    """
    Converts a project to the statistics dictionary shared with the GitHub wrapper: name (path with namespace as
    GitLab knows it now), url, archived, created, last activity (any activity, also issues), stars, forks and
    languages (with a share of at least LANGUAGE_MINIMAL_SHARE percent, largest first).
    """
    shares = sorted(((share, language) for language, share in languages.items()
                     if share >= LANGUAGE_MINIMAL_SHARE), reverse=True)
    last_activity = project.last_activity_at
    return {'name': project.path_with_namespace, 'url': project.web_url, 'archived': project.archived,
            'created': parser.isoparse(project.created_at),
            'last activity': parser.isoparse(last_activity) if last_activity else None,
            'stars': project.star_count, 'forks': project.forks_count,
            'languages': [language for _, language in shares]}


def _details_from_project(project, languages: dict[str, float]) -> dict:
    """
    Converts a project retrieved with its license to the statistics dictionary (see _statistics_from_project) with the
    additional keys shared with the GitHub and Codeberg wrappers: description, homepage (GitLab has none, always an
    empty string), license (the license key of GitLab in upper case, e.g. "GPL-3.0", which is mostly the SPDX
    identifier, "OTHER" for a license GitLab does not recognize, None without license), topics and fork.
    """
    statistics = _statistics_from_project(project, languages)
    license_info = getattr(project, 'license', None)
    statistics.update({'description': getattr(project, 'description', None) or '', 'homepage': '',
                       'license': license_info['key'].upper() if license_info else None,
                       'topics': list(getattr(project, 'topics', None) or []),
                       'fork': getattr(project, 'forked_from_project', None) is not None})
    return statistics


def retrieve_repos_statistics(names: list[str], token: str | None = None,
                              wants_cancel: Callable[[], bool] | None = None,
                              progress: Callable[[int, int], None] | None = None,
                              details: bool = False) -> dict[str, dict | None] | None:
    """
    Retrieves the statistics of several projects, two requests per project (project and languages).

    names: project names in the style namespace/name
    token: optional GitLab token (higher rate limits)
    wants_cancel: checked before every project, if it returns True the retrieval stops
    progress: called as progress(done, total) with the number of projects done after every project
    details: also retrieve the details (see _details_from_project, used for new entries)
    Returns the statistics (see _statistics_from_project and _details_from_project) by name, None for projects that
    were not found, or None as a whole if cancelled.
    """
    gitlab_client = client(token)
    result = {}
    for number, name in enumerate(names):
        if wants_cancel and wants_cancel():
            return None
        try:
            project = gitlab_client.projects.get(name, license=True) if details else gitlab_client.projects.get(name)
        except GitlabGetError as exception:
            if exception.response_code != 404:
                raise
            result[name] = None
        else:
            languages = project.languages()
            assert isinstance(languages, dict)
            result[name] = (_details_from_project if details else _statistics_from_project)(project, languages)
        if progress:
            progress(number + 1, len(names))
    return result


def get_starred_repos(token: str) -> set[str]:
    """
    Returns the names (namespace/name) of all projects starred by the owner of the token.
    """
    if not token:
        raise RuntimeError('Listing the starred GitLab projects needs a token (gitlab-token in private.properties)')
    return {project.path_with_namespace for project in client(token).projects.list(starred=True, iterator=True)}
