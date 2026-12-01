"""
Maintenance actions that synchronize the entries with external sources (group "External sources"): the statistics
of the GitHub and GitLab repositories with a report of the findings, the import of the GitHub contributors as
developers and the lists of repositories not starred yet. Meant to be run from time to time (e.g. every three
months); the logic is in osgl.sync.github_import, osgl.sync.gitlab_import and osgl.sync.repositories.

The tokens are read from private.properties (JSON or Java properties, keys "github-token" and "gitlab-token", not
tracked in Git).

All actions are plain functions action(database, task), see osgl.maintenance.task, and are listed in ACTIONS for
the maintenance app (osgl.maintenance.app).
"""

import datetime
import json
import pathlib
from types import ModuleType

from osgl import constants as c, utils
from osgl.maintenance.database import Database
from osgl.maintenance.task import Task, Action, ENTRIES, DEVELOPERS, GROUP_SYNC
from osgl.sync import github_import, gitlab_import, repositories

GITHUB_TOKEN = 'github-token'
GITLAB_TOKEN = 'gitlab-token'


def read_token(key: str) -> str | None:
    """
    Returns a token from private.properties or None if the file or the key does not exist. The file is either JSON
    ({"github-token": "..."}) or a Java properties file (github-token = ...).
    """
    file = c.private_properties_file
    if not file.is_file():
        return None
    try:
        properties = json.loads(utils.read_text(file))
    except json.JSONDecodeError:
        properties = utils.load_properties(file)
    return properties.get(key) or None


def _update_statistics(database: Database, task: Task, service: str, module: ModuleType, token: str | None,
                       report_file: pathlib.Path) -> None:
    """
    Updates the repository statistics of the entries on a service (in memory) and writes the report.

    module: the import module of the service (github_import or gitlab_import)
    """
    urls = repositories.collect_repos(database.entries, module.PREFIX)
    task.log(f'{len(urls)} {service} repositories')
    statistics = module.retrieve_statistics(urls, token, task.cancel_requested, task.progress)
    if statistics is None:
        task.log('cancelled, nothing changed')
        return
    # the report is created before the update, it needs the previous notes (archived repositories already marked)
    report = repositories.create_report(service, database.entries, module.PREFIX, statistics, module.repo_name,
                                        datetime.date.today())
    changed = repositories.update_entries(database.entries, module.PREFIX, statistics)
    if changed:
        database.mark_changed(ENTRIES)
    task.log(f'statistics of {len(changed)} entries updated (in memory, save to keep them)')
    utils.write_text(report_file, report)
    task.log(f'report written to {report_file}')


def update_github_statistics(database: Database, task: Task) -> None:
    """
    Updates the statistics (stars, forks, creation year, archived) in the comments of the GitHub repositories of the
    entries (in memory, save to keep them) with about 15 GraphQL requests. Writes a report (code/github_report.txt)
    of moved, missing and archived repositories, inactivity and languages to check by hand. Needs github-token in
    private.properties.
    """
    token = read_token(GITHUB_TOKEN)
    if not token:
        task.log(f'{GITHUB_TOKEN} missing in {c.private_properties_file}, the GitHub GraphQL API needs a token')
        return
    _update_statistics(database, task, 'GitHub', github_import, token, c.github_report_file)


def update_gitlab_statistics(database: Database, task: Task) -> None:
    """
    Updates the statistics (stars, forks, creation year, archived) in the comments of the GitLab repositories of the
    entries (in memory, save to keep them) with two requests per repository. Writes a report (code/gitlab_report.txt)
    of moved, missing and archived repositories, inactivity and languages to check by hand. Uses gitlab-token in
    private.properties if available.
    """
    _update_statistics(database, task, 'GitLab', gitlab_import, read_token(GITLAB_TOKEN), c.gitlab_report_file)


def import_github_developers(database: Database, task: Task) -> None:
    """
    Imports the contributors of the GitHub repositories with at least 5 commits as developers of the entries and into
    the developers (in memory, save to keep them). Skips the ignored entries and contributors (see
    osgl.sync.github_import). Takes long (several thousand requests, waits for the reset of the rate limit), can be
    cancelled, the developers imported so far are kept. Needs github-token in private.properties.
    """
    token = read_token(GITHUB_TOKEN)
    if not token:
        task.log(f'{GITHUB_TOKEN} missing in {c.private_properties_file}')
        return
    changed_entries, developers_changed = github_import.import_developers(
        database.entries, database.developers, token, task.log, task.cancel_requested, task.progress)
    if changed_entries:
        database.mark_changed(ENTRIES)
    if developers_changed:
        database.mark_changed(DEVELOPERS)
    task.log(f'developers imported, {changed_entries} entries changed (in memory, save to keep them)')


def _list_unstarred(database: Database, task: Task, service: str, module: ModuleType, token_key: str) -> None:
    """
    Logs the repositories of the entries on a service that are not starred yet by the owner of the token.
    """
    token = read_token(token_key)
    if not token:
        task.log(f'{token_key} missing in {c.private_properties_file}')
        return
    unstarred = module.list_unstarred_repos(database.entries, token)
    for url in unstarred:
        task.log(url)
    task.log(f'{len(unstarred)} {service} repositories not starred yet')


def list_unstarred_github_repos(database: Database, task: Task) -> None:
    """
    Lists the GitHub repositories of the entries that are not starred yet by the owner of the token (github-token in
    private.properties).
    """
    _list_unstarred(database, task, 'GitHub', github_import, GITHUB_TOKEN)


def list_unstarred_gitlab_repos(database: Database, task: Task) -> None:
    """
    Lists the GitLab repositories of the entries that are not starred yet by the owner of the token (gitlab-token in
    private.properties).
    """
    _list_unstarred(database, task, 'GitLab', gitlab_import, GITLAB_TOKEN)


# the actions for the maintenance app
ACTIONS = [
    Action('GitHub: update repository statistics (writes report)', GROUP_SYNC, update_github_statistics,
           needs=(ENTRIES,), modifies=(ENTRIES,)),
    Action('GitHub: import developers (takes long)', GROUP_SYNC, import_github_developers,
           needs=(ENTRIES, DEVELOPERS), modifies=(ENTRIES, DEVELOPERS),
           confirm='The developer import needs several thousand GitHub requests and may take hours. Continue?'),
    Action('GitHub: list repositories not starred', GROUP_SYNC, list_unstarred_github_repos, needs=(ENTRIES,)),
    Action('GitLab: update repository statistics (writes report)', GROUP_SYNC, update_gitlab_statistics,
           needs=(ENTRIES,), modifies=(ENTRIES,)),
    Action('GitLab: list repositories not starred', GROUP_SYNC, list_unstarred_gitlab_repos, needs=(ENTRIES,)),
]
