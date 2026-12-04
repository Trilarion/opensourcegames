"""
Everything specific to the GitHub API.

Uses PyGithub (https://pygithub.readthedocs.io/en/latest/index.html) for the REST API (contributors, starred
repositories) and its GraphQL access (Requester.graphql_query) for the repository statistics, which are queried for
many repositories at once (see retrieve_repos_statistics), optionally with details (description, homepage, license,
topics, fork, all main languages) for new entries.

The token is a personal access token (read from private.properties by the callers). The GraphQL API cannot be used
without a token.
"""

import datetime
import time
from collections.abc import Callable

from github import Auth, Github, GithubException

GRAPHQL_BATCH_SIZE = 100  # repositories per GraphQL query (one query costs about one point of the 5000 per hour)
RATE_LIMIT_RESERVE = 50  # wait for the reset of the REST rate limit when fewer requests than this are left

LANGUAGE_MINIMAL_SHARE = 5  # with details, languages with a smaller share of the code (in percent) are not reported

# fields of a repository queried with GraphQL (see _statistics_from_node)
_STATISTICS_FIELDS = 'nameWithOwner url isArchived createdAt pushedAt stargazerCount forkCount primaryLanguage { name }'
# additional fields for the details (see _details_from_node)
_DETAILS_FIELDS = ('description homepageUrl isFork licenseInfo { spdxId name } '
                   'repositoryTopics(first: 20) { nodes { topic { name } } } '
                   'languages(first: 10, orderBy: {field: SIZE, direction: DESC}) { totalSize edges { size node { name } } }')


def normalize_repo_name(repo: str) -> str:
    """
    Brings a repository URL to the style owner/name (removes the GitHub prefix, a trailing slash and the suffix .git).
    Names that are already in this style are returned unchanged.
    """
    prefix = 'https://github.com/'
    if repo.startswith(prefix):
        repo = repo[len(prefix):]
    repo = repo.rstrip('/')
    suffix = '.git'
    if repo.endswith(suffix):
        repo = repo[:-len(suffix)]
    return repo.rstrip('/')


def client(token: str | None = None) -> Github:
    """
    Returns a GitHub client, authenticated with the token if one is given (otherwise anonymous, with much lower rate
    limits and without GraphQL).
    """
    if token:
        return Github(auth=Auth.Token(token))
    return Github()


def _parse_time(text: str | None) -> datetime.datetime | None:
    """
    Converts a GraphQL time stamp (e.g. "2010-05-01T12:00:00Z") to a datetime, None stays None.
    """
    if not text:
        return None
    return datetime.datetime.fromisoformat(text)


def _statistics_query(names: list[str], fields: str = _STATISTICS_FIELDS) -> tuple[str, dict[str, str]]:
    """
    Builds the GraphQL query for the statistics of several repositories, every repository gets an alias (r0, r1, ...)
    and two variables for owner and name.

    names: repository names in the style owner/name
    fields: the queried fields of every repository
    Returns the query text and the variables.
    """
    definitions = []
    selections = []
    variables = {}
    for index, name in enumerate(names):
        owner, repository = name.split('/', 1)
        variables[f'o{index}'] = owner
        variables[f'n{index}'] = repository
        definitions.append(f'$o{index}: String!, $n{index}: String!')
        selections.append(f'r{index}: repository(owner: $o{index}, name: $n{index}) {{ {fields} }}')
    query = f"query({', '.join(definitions)}) {{ {' '.join(selections)} }}"
    return query, variables


def _statistics_from_node(node: dict) -> dict:
    """
    Converts the GraphQL result of a repository to the statistics dictionary shared with the GitLab wrapper:
    name (owner/name as GitHub knows it now), url, archived, created, last activity (last push), stars, forks and
    languages (only the primary language, if any).
    """
    language = node.get('primaryLanguage')
    return {'name': node['nameWithOwner'], 'url': node['url'], 'archived': node['isArchived'],
            'created': _parse_time(node['createdAt']), 'last activity': _parse_time(node.get('pushedAt')),
            'stars': node['stargazerCount'], 'forks': node['forkCount'],
            'languages': [language['name']] if language else []}


def _details_from_node(node: dict) -> dict:
    """
    Converts the GraphQL result of a repository queried with details to the statistics dictionary (see
    _statistics_from_node) with the additional keys shared with the GitLab and Codeberg wrappers: description,
    homepage (empty string if none), license (SPDX identifier, "NOASSERTION" for a license file GitHub does not
    recognize, None without license file), topics, fork, and the languages with a share of at least
    LANGUAGE_MINIMAL_SHARE percent (largest first) instead of only the primary one.
    """
    statistics = _statistics_from_node(node)
    license_info = node.get('licenseInfo')
    languages = node.get('languages') or {}
    total = languages.get('totalSize') or 0
    statistics['languages'] = [edge['node']['name'] for edge in languages.get('edges', [])
                               if total and 100 * edge['size'] / total >= LANGUAGE_MINIMAL_SHARE]
    statistics.update({'description': node.get('description') or '', 'homepage': node.get('homepageUrl') or '',
                       'license': license_info['spdxId'] if license_info else None,
                       'topics': [topic['topic']['name'] for topic in node['repositoryTopics']['nodes']],
                       'fork': node['isFork']})
    return statistics


def _graphql(requester, query: str, variables: dict) -> tuple[dict, list[dict]]:
    """
    Runs a GraphQL query and returns its data and its errors.

    PyGithub raises an exception as soon as the response contains any error, even if only a single repository of the
    query was not found and all others were answered. In this case the partial data is taken from the exception.
    Errors that do not belong to a single repository of the query (no path) are raised as RuntimeError.
    """
    try:
        _, response = requester.graphql_query(query, variables)
    except GithubException as exception:
        response = exception.data if isinstance(exception.data, dict) else {}
        errors = response.get('errors') or []
        if response.get('data') is None or not errors or any(not error.get('path') for error in errors):
            raise RuntimeError(f'GitHub GraphQL query failed: {exception}') from exception
    return response.get('data') or {}, response.get('errors') or []


def retrieve_repos_statistics(names: list[str], token: str,
                              wants_cancel: Callable[[], bool] | None = None,
                              batch_size: int = GRAPHQL_BATCH_SIZE,
                              progress: Callable[[int, int], None] | None = None,
                              details: bool = False) -> dict[str, dict | None] | None:
    """
    Retrieves the statistics of many repositories with GraphQL, batch_size repositories per query (so about 15
    queries for all repositories of the database).

    names: repository names in the style owner/name
    token: GitHub personal access token (required, GraphQL does not work anonymously)
    wants_cancel: checked before every query, if it returns True the retrieval stops
    progress: called as progress(done, total) with the number of queries done after every query
    details: also retrieve the details (see _details_from_node, used for new entries)
    Returns the statistics (see _statistics_from_node and _details_from_node) by name, None for repositories that were
    not found (or are not accessible), or None as a whole if cancelled.
    """
    if not token:
        raise RuntimeError('The GitHub GraphQL API needs a token (github-token in private.properties)')
    requester = client(token).requester
    result = {}
    queries = -(-len(names) // batch_size)  # rounded up
    for number, start in enumerate(range(0, len(names), batch_size)):
        if wants_cancel and wants_cancel():
            return None
        batch = names[start:start + batch_size]
        query, variables = _statistics_query(batch, f'{_STATISTICS_FIELDS} {_DETAILS_FIELDS}' if details
                                             else _STATISTICS_FIELDS)
        data, _ = _graphql(requester, query, variables)
        convert = _details_from_node if details else _statistics_from_node
        for index, name in enumerate(batch):
            node = data.get(f'r{index}')
            result[name] = convert(node) if node else None
        if progress:
            progress(number + 1, queries)
    return result


def wait_for_rate_limit(github_client: Github, log: Callable[[str], None], wants_cancel: Callable[[], bool],
                        reserve: int = RATE_LIMIT_RESERVE, sleep: Callable[[float], None] = time.sleep,
                        now: Callable[[], float] = time.time) -> bool:
    """
    Waits until the REST rate limit is reset if fewer than reserve requests are left. Waits in steps of a second and
    checks wants_cancel in between, so that waiting can be cancelled.

    github_client: the GitHub client, its rate limit is known from the last response (one extra request if there was none)
    Returns False if cancelled while waiting, otherwise True.
    """
    remaining, _ = github_client.rate_limiting
    if remaining >= reserve:
        return True
    reset = github_client.rate_limiting_resettime
    log(f'GitHub rate limit almost used up ({remaining} requests left), waiting until '
        f'{datetime.datetime.fromtimestamp(reset):%H:%M:%S}')
    while now() < reset + 5:  # some seconds more, the clocks may differ a bit
        if wants_cancel():
            return False
        sleep(1)
    return True


def get_starred_repos(token: str) -> set[str]:
    """
    Returns the names (owner/name) of all repositories starred by the owner of the token.
    """
    if not token:
        raise RuntimeError('Listing the starred GitHub repositories needs a token (github-token in private.properties)')
    return {repository.full_name for repository in client(token).get_user().get_starred()}
