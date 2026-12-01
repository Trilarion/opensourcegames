"""
Maintenance actions for the inspirations (inspirations.md): checks for similar and ambiguous names, orphans, media
links (offline, online and with the Wikipedia API), the search for missing Wikipedia links and the consistency with
the entries.

The entries are the single source of truth for which inspirations an entry has, the field "Inspired entries" of the
inspirations is derived from them (see osgl.maintenance.database.update_inspirations_from_entries, done when saving).

The checks are split into plain functions working on the inspirations (tested in tests/test_inspirations.py) and the
actions action(database, task) that report their results, see osgl.maintenance.task. The actions are listed in
ACTIONS for the maintenance app (osgl.maintenance.app).
"""

# TODO search fandom
# TODO which inspirations have wikipedia entries with open source games category but aren't included
# TODO if update included entries are included, update entries with media too
# TODO series always with lowercase

import re
import time
from urllib.parse import unquote
from osgl import osg, links, utils
from osgl.external import wikipedia
from osgl.maintenance.database import Database
from osgl.maintenance.task import Task, Action, ENTRIES, INSPIRATIONS, GROUP_INSPIRATIONS, GROUP_ONLINE

valid_duplicates = ('Age of Empires', 'ARMA', 'Catacomb', 'Civilization', 'Company of Heroes', 'Descent', 'Duke Nukem', 'Dungeon Keeper',
                    'Final Fantasy', 'Heroes of Might and Magic', 'Jazz Jackrabbit', 'Marathon', 'Master of Orion', 'Quake',
                    'RollerCoaster Tycoon', 'Star Wars Jedi Knight', 'The Settlers', 'Ultima', 'Ship Simulator', 'Prince of Persia',
                    'Panzer General', 'LBreakout', 'Jagged Alliance')

# Wikipedia article title with a disambiguation containing a year, e.g. "Battlezone_(1980_video_game)"
WIKIPEDIA_YEAR_PATTERN = re.compile(r'wikipedia\.org/wiki/[^?#]*_\(([^)]*(?<!\d)(\d{4})(?!\d)[^)]*)\)')


def find_year_mismatches(inspirations) -> list[tuple[str, str, str]]:
    """
    Find inspirations whose name may be ambiguous: a Wikipedia link in Media disambiguates the game by a release year
    (e.g. Battlezone_(1980_video_game)) but the name does not contain that year. These names may refer to several
    games (remakes, reboots) or the link may point to the wrong game, both should be reviewed manually.

    inspirations: the inspirations (as returned by osg.read_inspirations)
    Returns a list of (name, url, year) tuples.
    """
    mismatches = []
    for name, inspiration in inspirations.items():
        for url in inspiration.get('Media', []):
            url = str(url)
            match = WIKIPEDIA_YEAR_PATTERN.search(unquote(url))
            if match and match.group(2) not in name:
                mismatches.append((name, url, match.group(2)))
    return mismatches


def find_media_problems(inspirations) -> tuple[list[tuple[str, str]], list[tuple[str, list[str]]]]:
    """
    Find malformed media links (osg.is_url) and media links listed in several variants (http/https, www, trailing
    slash, case; osg.find_duplicate_urls) of each inspiration. Works offline, the URLs are not requested.

    inspirations: the inspirations (as returned by osg.read_inspirations)
    Returns a tuple of a list of (name, url) for the malformed links and a list of (name, group) for the duplicates,
    with group the list of variants of the same URL.
    """
    malformed = []
    duplicates = []
    for name, inspiration in inspirations.items():
        media = [str(url) for url in inspiration.get('Media', [])]
        malformed.extend((name, url) for url in media if not osg.is_url(url))
        duplicates.extend((name, group) for group in osg.find_duplicate_urls(media))
    return malformed, duplicates


def fix_wikipedia_redirects(inspirations, checked) -> list[tuple[str, str, str]]:
    """
    Replace the Wikipedia media links of the inspirations that are plain redirects by the URL of the redirect target
    (see wikipedia.fixed_url). Section redirects, disambiguation pages and the other problems are left unchanged.

    inspirations: the inspirations (as returned by osg.read_inspirations), changed in place
    checked: the results of wikipedia.check_urls (URL -> (language, result))
    Returns a list of (name, old url, new url) for the replaced links.
    """
    fixed = []
    for name, inspiration in inspirations.items():
        media = inspiration.get('Media', [])
        for index, url in enumerate(media):
            url = str(url)
            if url not in checked:
                continue
            new_url = wikipedia.fixed_url(url, *checked[url])
            if new_url:
                media[index] = new_url
                fixed.append((name, url, new_url))
    return fixed


def find_missing_inspirations_in_entries(inspirations: dict, entries_by_title: dict) -> list[str]:
    """
    Finds inspired entries listed in the inspirations that do not exist as entry or whose entry does not list that
    inspiration. Normally the inspired entries are derived from the entries, so this only finds something if
    inspirations.md was edited by hand or the inspirations were not updated from the entries yet.

    inspirations: the inspirations (as returned by osg.read_inspirations)
    entries_by_title: the entries by their title (see Database.entries_by_title)
    Returns the problems as text lines.
    """
    problems = []
    # loop over all inspirations
    for inspiration in inspirations.values():
        inspiration_name = inspiration['Name']
        # loop over all entry names stored in that inspiration
        for entry_name in inspiration['Inspired entries']:
            entry = entries_by_title.get(entry_name)
            if entry is None:
                problems.append(f'Entry "{entry_name}" listed in inspiration "{inspiration_name}" but this entry does not exist')
            elif inspiration_name not in entry.get('Inspiration', []):
                problems.append(f'Entry "{entry_name}" listed in inspiration "{inspiration_name}" but not listed in this entry')
    return problems


def check_for_duplicates(database: Database, task: Task) -> None:
    """
    Check for inspiration names that sound similar (using a name similarity measure). Names starting with one of
    the valid_duplicates (series) are not compared. Compares every pair of names, takes a while (can be cancelled).
    """
    start_time = time.process_time()
    inspiration_names = list(database.inspirations.keys())
    # progress in compared pairs, the first names are compared with more other names than the last ones
    total = utils.number_of_pairs(len(inspiration_names))
    for index, name in enumerate(inspiration_names):
        if task.wants_cancel:
            return
        task.progress(total - utils.number_of_pairs(len(inspiration_names) - index), total)
        for other_name in inspiration_names[index + 1:]:
            if any((name.startswith(x) and other_name.startswith(x) for x in valid_duplicates)):
                continue
            if osg.name_similarity(str.casefold(name), str.casefold(other_name)) > 0.9:
                task.log(f' {name} - {other_name} is similar')
    task.log(f'duplicates checked took {time.process_time() - start_time:.1f}s')


def check_for_ambiguous_names(database: Database, task: Task) -> None:
    """
    Report inspirations whose Wikipedia link disambiguates the game by a release year that is not part of the name
    (see find_year_mismatches). Either add the year to the name or correct the link.
    """
    mismatches = find_year_mismatches(database.inspirations)
    for name, url, year in mismatches:
        task.log(f' {name}: year {year} not in name ({url})')
    task.log(f'ambiguous names checked ({len(mismatches)} found)')


def check_for_orphans(database: Database, task: Task) -> None:
    """
    Check for inspirations without inspired entries.
    """
    for inspiration in database.inspirations.values():
        if not inspiration['Inspired entries']:
            task.log(f" {inspiration['Name']} has no inspired entries")
    task.log('orphans checked')


def check_for_missing_inspirations_in_entries(database: Database, task: Task) -> None:
    """
    Checks that all entries listed in the inspirations exist and also list that inspiration as inspiration (see
    find_missing_inspirations_in_entries).
    """
    for problem in find_missing_inspirations_in_entries(database.inspirations, database.entries_by_title()):
        task.log(problem)
    task.log('missed inspirations in entries checked')


def check_media(database: Database, task: Task) -> None:
    """
    Report malformed media links and media links listed in several variants for each inspiration (see
    find_media_problems). Works offline, the URLs are not requested.
    """
    malformed, duplicates = find_media_problems(database.inspirations)
    for name, url in malformed:
        task.log(f' {name}: malformed media link {url}')
    for name, group in duplicates:
        task.log(f" {name}: duplicate media links {', '.join(group)}")
    task.log(f'media links checked ({len(malformed)} malformed, {len(duplicates)} duplicates)')


def check_media_online(database: Database, task: Task) -> None:
    """
    Request all media links of the inspirations and report those with non OK HTTP responses, redirects or
    exceptions. Uses the same request and report logic as the external link check of the entries (osgl.links).
    Takes a while (can be cancelled), does only need to be run from time to time.

    Note: Wikipedia serves renamed articles (redirect pages) and disambiguation pages with status 200, so only
    missing articles are found for Wikipedia links.
    """
    links.check_urls(links.collect_urls(database.inspirations.values(), 'Media'), 'inspiration media links', task.log,
                     task.cancel_requested, task.progress)


def check_wikipedia_links_online(database: Database, task: Task) -> None:
    """
    Check the Wikipedia media links of the inspirations with the Wikipedia API and report missing articles,
    invalid titles, disambiguation pages, redirects (renamed or merged articles) and redirects to sections.
    The results are kept for "Fix Wikipedia redirects" (until the inspirations are loaded again). Can be cancelled,
    then only the links checked so far are kept.
    """
    urls = links.collect_urls(database.inspirations.values(), 'Media')
    database.wikipedia_results = wikipedia.report(urls, task.log, task.cancel_requested, task.progress)
    task.log('Wikipedia links checked')


def fix_redirects(database: Database, task: Task) -> None:
    """
    Replace the Wikipedia media links that are plain redirects by the URL of the redirect target, using the
    results of the last online check of the Wikipedia links (see fix_wikipedia_redirects). Changes the inspirations
    in memory, save to keep the changes.
    """
    if database.wikipedia_results is None:
        task.log('Wikipedia links not yet checked online (run "Check Wikipedia links of inspirations" first)')
        return
    fixed = fix_wikipedia_redirects(database.inspirations, database.wikipedia_results)
    for name, url, new_url in fixed:
        task.log(f' {name}: {url} -> {new_url}')
    if fixed:
        database.mark_changed(INSPIRATIONS)
    database.wikipedia_results = None  # the links changed, check again before the next fix
    task.log(f'{len(fixed)} Wikipedia redirects fixed (save to keep the changes)')


def search_wikipedia_links(database: Database, task: Task) -> None:
    """
    Check the inspirations that haven't yet have a Wikipedia link in their Media field by searching for them on
    Wikipedia, and add the best matching video game article as media link (in memory, save to keep the changes).
    Takes a while (can be cancelled).

    Inspirations that are themselves included as entries are skipped, their entries contain the media links.
    """
    entry_titles = {entry['Title'] for entry in database.entries}
    added = 0
    for index, inspiration in enumerate(database.inspirations.values()):
        if task.wants_cancel:
            break
        task.progress(index, len(database.inspirations))
        if osg.is_included_inspiration(inspiration, entry_titles):
            continue
        if 'Media' in inspiration and any(('https://en.wikipedia.org/wiki/' in x for x in inspiration['Media'])):
            continue
        name = inspiration['Name']
        # search in wikipedia
        results = wikipedia.search(inspiration['Name'])

        # throw out all (disambiguation) pages
        results = [r for r in results if not any(x in r for x in ('disambiguation', 'film'))]

        # throw out those too dissimilar
        results = [r for r in results if osg.name_similarity(str.casefold(inspiration['Name']), str.casefold(r)) > 0.6]

        # get pages for the remaining
        pages = wikipedia.pages(results)

        # throw out those that are no video games
        pages = [page for page in pages if any('video games' in category for category in page.categories)]

        # sort by similarity to title and only keep highest
        pages.sort(key=lambda page: osg.name_similarity(str.casefold(name), str.casefold(page.title)))
        pages = pages[:min(1, len(pages))]

        # if there is still one left, use it
        if pages:
            url = pages[0].url
            inspiration['Media'] = inspiration.get('Media', []) + [url]
            database.mark_changed(INSPIRATIONS)
            added += 1
            task.log(f'{name} : {url}')
    task.log(f'finished checking for Wikipedia links ({added} added, save to keep the changes)')


def update_inspirations_from_entries(database: Database, task: Task) -> None:
    """
    Rebuild inspiration-to-entries mapping from entry file definitions (single source of truth), in memory (see
    Database.update_inspirations). Saving does this by default, this action is only needed to see the result before
    saving.
    """
    database.update_inspirations(task)


# the actions for the maintenance app
ACTIONS = [
    Action('Check for duplicates', GROUP_INSPIRATIONS, check_for_duplicates, needs=(INSPIRATIONS,)),
    Action('Check for ambiguous names', GROUP_INSPIRATIONS, check_for_ambiguous_names, needs=(INSPIRATIONS,)),
    Action('Check for orphans', GROUP_INSPIRATIONS, check_for_orphans, needs=(INSPIRATIONS,)),
    Action('Check for inspirations not listed', GROUP_INSPIRATIONS, check_for_missing_inspirations_in_entries,
           needs=(INSPIRATIONS, ENTRIES)),
    Action('Check media links', GROUP_INSPIRATIONS, check_media, needs=(INSPIRATIONS,)),
    Action('Update inspirations from entries', GROUP_INSPIRATIONS, update_inspirations_from_entries,
           needs=(INSPIRATIONS, ENTRIES), modifies=(INSPIRATIONS,)),
    Action('Fix Wikipedia redirects', GROUP_INSPIRATIONS, fix_redirects, needs=(INSPIRATIONS,),
           modifies=(INSPIRATIONS,)),
    Action('Check media links of inspirations', GROUP_ONLINE, check_media_online, needs=(INSPIRATIONS,)),
    Action('Check Wikipedia links of inspirations', GROUP_ONLINE, check_wikipedia_links_online,
           needs=(INSPIRATIONS,)),
    Action('Search Wikipedia links for inspirations (adds them)', GROUP_ONLINE, search_wikipedia_links,
           needs=(INSPIRATIONS, ENTRIES), modifies=(INSPIRATIONS,)),
]
