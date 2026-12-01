"""
Maintenance actions for the developers (developers.md): checks for similar names, orphans, homepages and the
consistency with the entries.

The entries are the single source of truth for which developers worked on which entries, the field "Games" of the
developers is derived from them (see osgl.maintenance.database.update_developers_from_entries, done when saving).

All actions are plain functions action(database, task), see osgl.maintenance.task, and are listed in ACTIONS for
the maintenance app (osgl.maintenance.app).

Planned: checks the entries and tries to detect additional developer content, by retrieving websites or logging
information from stored Git repositories.
"""
# TODO name is not unique (not even on GH) so maybe add name to profile name
# TODO for duplicate names, create ignore list
# TODO split devs with multiple gh or sf accounts (unlikely), start with most (like name Adam) - naming convention @01 etc.
# TODO check for devs without contact after gitlab/bitbucket/..
# TODO gitlab/bitbucket import
# TODO wikipedia search for all with more than 3 games
# TODO manually review the duplicate homepages reported by "Check homepages" and run "Check homepages online" from time to time

import time

from osgl import osg, links, utils
from osgl.maintenance.database import Database
from osgl.maintenance.task import Task, Action, ENTRIES, DEVELOPERS, GROUP_DEVELOPERS, GROUP_ONLINE

SIMILARITY_THRESHOLD = 0.85  # developer names with a higher similarity are reported as possible duplicates


def find_missing_developers_in_entries(developers: dict, entries_by_title: dict) -> list[str]:
    """
    Finds games listed in the developers that do not exist as entry or whose entry does not list that developer.
    Normally the games are derived from the entries, so this only finds something if developers.md was edited by hand
    or the developers were not updated from the entries yet.

    developers: the developers (as returned by osg.read_developers)
    entries_by_title: the entries by their title (see Database.entries_by_title)
    Returns the problems as text lines.
    """
    problems = []
    for developer in developers.values():
        developer_name = developer['Name']
        for entry_name in developer['Games']:
            entry = entries_by_title.get(entry_name)
            if entry is None:
                problems.append(f'Entry "{entry_name}" listed as game of developer "{developer_name}" but this entry does not exist')
            elif developer_name not in entry.get('Developer', []):
                problems.append(f'Entry "{entry_name}" listed in developer "{developer_name}" but not listed in that entry')
    return problems


def find_homepage_problems(developers: dict) -> tuple[list[tuple[str, str]], list[tuple[str, list[str]]]]:
    """
    Finds malformed homepage URLs (osg.is_url) and homepages listed in several variants (http/https, www, trailing
    slash, case; osg.find_duplicate_urls) of each developer. Works offline, the URLs are not requested.

    developers: the developers (as returned by osg.read_developers)
    Returns a tuple of a list of (name, url) for the malformed homepages and a list of (name, group) for the
    duplicates, with group the list of variants of the same URL.
    """
    malformed = []
    duplicates = []
    for developer in developers.values():
        homes = [str(url) for url in developer.get('Home', [])]
        malformed.extend((developer['Name'], url) for url in homes if not osg.is_url(url))
        duplicates.extend((developer['Name'], group) for group in osg.find_duplicate_urls(homes))
    return malformed, duplicates


def check_for_duplicates(database: Database, task: Task) -> None:
    """
    Detect potentially duplicate developer names using similarity matching. Compares every pair of names, takes a
    while (can be cancelled).
    """
    start_time = time.process_time()
    developer_names = list(database.developers.keys())
    # progress in compared pairs, the first names are compared with more other names than the last ones
    total = utils.number_of_pairs(len(developer_names))
    for index, name in enumerate(developer_names):
        if task.wants_cancel:
            return
        task.progress(total - utils.number_of_pairs(len(developer_names) - index), total)
        for other_name in developer_names[index + 1:]:
            if osg.name_similarity(str.casefold(name), str.casefold(other_name)) > SIMILARITY_THRESHOLD:
                task.log(f' {name} - {other_name} is similar')
    task.log(f'duplicates checked (took {time.process_time() - start_time:.1f}s)')


def check_for_orphans(database: Database, task: Task) -> None:
    """
    List developers without games.
    """
    for developer in database.developers.values():
        if not developer['Games']:
            task.log(f" {developer['Name']} has no games")
    task.log('orphans checked')


def check_homepages(database: Database, task: Task) -> None:
    """
    Report malformed homepage URLs and homepages listed in several variants (http/https, www, trailing slash,
    case) for each developer (see find_homepage_problems). Works offline, the URLs are not requested.
    """
    malformed, duplicates = find_homepage_problems(database.developers)
    for name, url in malformed:
        task.log(f' {name}: malformed homepage {url}')
    for name, group in duplicates:
        task.log(f" {name}: duplicate homepages {', '.join(group)}")
    developers_with_duplicates = len({name for name, _ in duplicates})
    task.log(f'homepages checked ({len(malformed)} malformed, {developers_with_duplicates} developers with duplicates)')


def check_homepages_online(database: Database, task: Task) -> None:
    """
    Request all developer homepages and report those with non OK HTTP responses, redirects or exceptions.
    Uses the same request and report logic as the external link check of the entries (osgl.links). Takes a
    while (can be cancelled), does only need to be run from time to time.
    """
    links.check_urls(links.collect_urls(database.developers.values(), 'Home'), 'developer homepages', task.log,
                     task.cancel_requested, task.progress)


def remove_orphans(database: Database, task: Task) -> None:
    """
    Remove developers without games from the developer list (in memory, save to keep the change). Update the
    developers from the entries first (saving does that by default), otherwise developers of new entries may count
    as orphans.
    """
    orphans = [name for name, developer in database.developers.items() if not developer['Games']]
    for name in orphans:
        del database.developers[name]
    if orphans:
        database.mark_changed(DEVELOPERS)
    task.log(f'{len(orphans)} orphans removed ({len(database.developers)} developers left)')


def check_for_missing_developers_in_entries(database: Database, task: Task) -> None:
    """
    Validate that the games listed in the developers exist as entries and list that developer (see
    find_missing_developers_in_entries).
    """
    for problem in find_missing_developers_in_entries(database.developers, database.entries_by_title()):
        task.log(problem)
    task.log('missed developer checked')


def update_developers_from_entries(database: Database, task: Task) -> None:
    """
    Rebuild developer-to-games mapping from entry file definitions (single source of truth), in memory (see
    Database.update_developers). Saving does this by default, this action is only needed to see the result before
    saving (e.g. before removing orphans).
    """
    database.update_developers(task)


# the actions for the maintenance app
ACTIONS = [
    Action('Check for duplicates', GROUP_DEVELOPERS, check_for_duplicates, needs=(DEVELOPERS,)),
    Action('Check for orphans', GROUP_DEVELOPERS, check_for_orphans, needs=(DEVELOPERS,)),
    Action('Check homepages', GROUP_DEVELOPERS, check_homepages, needs=(DEVELOPERS,)),
    Action('Check for games in developers not listed', GROUP_DEVELOPERS, check_for_missing_developers_in_entries,
           needs=(DEVELOPERS, ENTRIES)),
    Action('Update developers from entries', GROUP_DEVELOPERS, update_developers_from_entries,
           needs=(DEVELOPERS, ENTRIES), modifies=(DEVELOPERS,)),
    Action('Remove orphans', GROUP_DEVELOPERS, remove_orphans, needs=(DEVELOPERS,), modifies=(DEVELOPERS,)),
    Action('Check developer homepages', GROUP_ONLINE, check_homepages_online, needs=(DEVELOPERS,)),
]
