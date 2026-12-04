"""
Helpers shared by the GitHub, GitLab and Codeberg imports (osgl.sync.github_import, osgl.sync.gitlab_import,
osgl.sync.codeberg_import): which repositories of an entry are looked at, how the statistics are stored in the comment
of a repository and the report of the findings.

The statistics of a repository are stored as notes in its comment in the field "Code repository" of an entry, e.g.
"https://github.com/example/game.git (@created 2010, @stars 123, @forks 45)", plus "@archived" for archived
repositories. Other parts of the comment (e.g. "mirror" or "@add") are kept.

The statistics dictionaries come from the wrappers osgl.external.github, osgl.external.gitlab and
osgl.external.codeberg and have the keys name, url, archived, created, last activity, stars, forks and languages.

The report judges the activity per entry, not per repository: an entry is reported as archived only if its main
repository (the first one of the field "Code repository", on this service and not a mirror) is archived, and as
inactive or reactivated by the latest activity of all its looked at repositories on the service (without mirrors,
only if the main repository is on the service).
Secondary repositories, mirrors and entries whose main repository is on another host therefore do not cause these
findings.

Backups (repositories under BACKUP_PREFIXES, made by this project, e.g. imports of old CVS or SVN repositories) are
queried (not found, moved) and their languages are reported, but they get no statistics notes (existing ones are
removed) and never make an entry archived, inactive or reactivated: their creation year, stars, forks and activity are
those of the backup, not of the game.
"""

import datetime
import re
from collections.abc import Callable

from osgl import constants as c, osg, parse

STATISTICS_NOTES = ('@archived', '@created', '@stars', '@forks')  # notes in the comment replaced by every update
INACTIVE_REPORT_YEARS = 3  # active entries whose repository had no activity for this many years are reported
BACKUP_PREFIXES = ('https://codeberg.org/osgames/',)  # repositories that are backups made by this project

# languages reported by the services that are not suggested for the entries
IGNORED_LANGUAGES = ('CSS', 'HTML', 'CMake', 'XSLT', 'ShaderLab', 'Shell', 'Roff', 'Makefile', 'Batchfile')
# names of languages of the services that are named differently in the entries
LANGUAGE_ALIASES = {'VBA': 'Visual Basic', 'Common Lisp': 'Lisp', 'Game Maker Language': 'GameMaker Language',
                    'NewLisp': 'Lisp', 'Awk': 'AWK', 'Visual Basic': 'Basic', 'FreeBasic': 'Basic',
                    'Visual Basic 6.0': 'Visual Basic', 'Vue': 'JavaScript'}


def select_repos(entry: dict, prefix: str) -> list[str]:
    """
    Returns the repositories of an entry on a service (URLs starting with prefix) that are looked at: the first one
    and all others marked with "@add" in their comment (the same rule as for the local archive, see
    osgl.maintenance.outputs).
    """
    repos = [repo for repo in entry.get('Code repository', []) if repo.startswith(prefix)]
    selected = repos[:1] + [repo for repo in repos[1:] if '@add' in (getattr(repo, 'comment', None) or '')]
    return list(dict.fromkeys(str(repo) for repo in selected))


def repo_comments(entry: dict) -> dict[str, str]:
    """
    Returns the comments of the repositories of an entry by repository URL (an empty string for repositories without
    a comment).
    """
    return {str(repo): getattr(repo, 'comment', None) or '' for repo in entry.get('Code repository', [])}


def is_mirror(comment: str | None) -> bool:
    """
    Returns whether the comment of a repository marks it as a mirror (contains the word "mirror").
    """
    return re.search(r'\bmirror\b', comment or '', re.IGNORECASE) is not None


def is_backup(url: str) -> bool:
    """
    Returns whether a repository is a backup made by this project (URL starts with one of BACKUP_PREFIXES, ignoring
    the case).
    """
    return str(url).casefold().startswith(tuple(prefix.casefold() for prefix in BACKUP_PREFIXES))


def main_repo(entry: dict, prefix: str) -> str | None:
    """
    Returns the main repository of an entry if it is on the service (URL starts with prefix), not a mirror and not a
    backup (see is_backup), otherwise None. The main repository is the first one of the field "Code repository", on
    any host.
    """
    repos = entry.get('Code repository', [])
    if not repos:
        return None
    first = repos[0]
    if (not str(first).startswith(prefix) or is_mirror(getattr(first, 'comment', None))
            or is_backup(first)):
        return None
    return str(first)


def latest_activity(entry: dict, prefix: str,
                    statistics: dict[str, dict | None]) -> tuple[datetime.datetime, str] | None:
    """
    Returns the latest activity of the looked at repositories (see select_repos) of an entry on the service, without
    mirrors and backups (see is_backup), and the repository with this activity, or None if none of them has a known
    activity.

    statistics: statistics by repository URL
    """
    comments = repo_comments(entry)
    activities = []
    for repo in select_repos(entry, prefix):
        repo_statistics = statistics.get(repo)
        if (is_mirror(comments.get(repo)) or is_backup(repo) or not repo_statistics
                or not repo_statistics['last activity']):
            continue
        activities.append((repo_statistics['last activity'], repo))
    return max(activities, default=None)


def collect_repos(entries: list[dict], prefix: str) -> list[str]:
    """
    Returns the selected repositories (see select_repos) of all entries, sorted and without duplicates.
    """
    return sorted({repo for entry in entries for repo in select_repos(entry, prefix)})


def statistics_notes(statistics: dict) -> list[str]:
    """
    Returns the notes for the comment of a repository from its statistics.
    """
    notes = ['@archived'] if statistics['archived'] else []
    notes += [f"@created {statistics['created'].year}", f"@stars {statistics['stars']}",
              f"@forks {statistics['forks']}"]
    return notes


def update_repo_comment(comment: str | None, notes: list[str]) -> str:
    """
    Replaces the statistics notes (STATISTICS_NOTES) in the comment of a repository by new notes, keeps all other
    parts of the comment (in their order, before the notes).
    """
    parts = [part.strip() for part in (comment or '').split(',')]
    parts = [part for part in parts if part and part.split(' ')[0] not in STATISTICS_NOTES]
    return ', '.join(parts + notes)


def update_entries(entries: list[dict], prefix: str, statistics: dict[str, dict | None]) -> list[dict]:
    """
    Updates the statistics notes of the repositories of the entries (in memory). Repositories without statistics
    (not found or not queried) stay unchanged. Backups (see is_backup) get no statistics notes, existing ones are
    removed.

    statistics: statistics by repository URL
    Returns the changed entries.
    """
    changed = []
    for entry in entries:
        repos = entry.get('Code repository', [])
        entry_changed = False
        for index, repo in enumerate(repos):
            repo_statistics = statistics.get(str(repo))
            if not repo_statistics:
                continue
            comment = getattr(repo, 'comment', None)
            notes = [] if is_backup(repo) else statistics_notes(repo_statistics)
            new_comment = update_repo_comment(comment, notes)
            if new_comment != (comment or ''):
                repos[index] = parse.Value(str(repo), new_comment or None)
                entry_changed = True
        if entry_changed:
            changed.append(entry)
    return changed


def suggested_languages(entry: dict, languages: list[str]) -> list[str]:
    """
    Returns the languages of a repository (as reported by the service) that are known but not yet in the field
    "Code language" of the entry, after renaming them to the names used in the entries.
    """
    suggestions = []
    for language in languages:
        language = LANGUAGE_ALIASES.get(language, language)
        if (language in c.known_languages and language not in IGNORED_LANGUAGES
                and language not in entry.get('Code language', []) and language not in suggestions):
            suggestions.append(language)
    return suggestions


def create_report(service: str, entries: list[dict], prefix: str, statistics: dict[str, dict | None],
                  repo_name: Callable[[str], str], today: datetime.date) -> str:
    """
    Creates the report of the findings of a statistics update: repositories that were not queried (not a repository
    URL) or not found, moved or renamed repositories, repositories used by several entries, active entries with an
    archived main repository (see main_repo; "already marked" if its comment contains "@archived", so the report must
    be created before the statistics notes are updated), active entries without activity for INACTIVE_REPORT_YEARS
    years, inactive entries with activity in these years and after their year of inactivity (both see
    latest_activity) and languages that are not in the entry (without mirrors, with backups).

    service: name of the service (for the title)
    statistics: statistics by repository URL, None for not found repositories, repositories that were not queried
        are missing
    repo_name: gives the name of a repository URL as the service reports it (e.g. owner/name), to detect moves
    today: date of the report (also the reference for the inactivity)
    Returns the text of the report.
    """
    sections = {'Not a repository URL (not queried)': [], 'Repositories not found': [],
                'Moved or renamed repositories (update the URL)': [],
                'Repositories in several entries (duplicate entries?)': [],
                'Active entries with an archived main repository (set "inactive since"?)': [],
                f'Active entries without activity in their repositories for {INACTIVE_REPORT_YEARS} years': [],
                f'Inactive entries with activity in the last {INACTIVE_REPORT_YEARS} years (reactivated?)': [],
                'Languages of the repository not in the entry': []}
    keys = list(sections)
    inactive_limit = today - datetime.timedelta(days=round(365.25 * INACTIVE_REPORT_YEARS))
    entries_by_repo = {}
    for entry in sorted(entries, key=lambda x: x['File'].name):
        file = entry['File'].name
        active = not osg.is_inactive(entry)
        comments = repo_comments(entry)
        for repo in select_repos(entry, prefix):
            entries_by_repo.setdefault(repo, []).append(file)
            if repo not in statistics:
                sections[keys[0]].append(f'{file}: {repo}')
                continue
            repo_statistics = statistics[repo]
            if repo_statistics is None:
                sections[keys[1]].append(f'{file}: {repo}')
                continue
            if repo_statistics['name'].casefold() != repo_name(repo).casefold():
                sections[keys[2]].append(f"{file}: {repo} -> {repo_statistics['url']}")
            if not is_mirror(comments.get(repo)):
                languages = suggested_languages(entry, repo_statistics['languages'])
                if languages:
                    sections[keys[7]].append(f"{file}: {repo} ({', '.join(languages)})")
        main = main_repo(entry, prefix)
        main_statistics = statistics.get(main) if main else None
        if active and main_statistics and main_statistics['archived']:
            marked = ' (already marked)' if '@archived' in comments[main] else ''
            sections[keys[4]].append(f'{file}: {main}{marked}')
        activity = latest_activity(entry, prefix, statistics) if main else None
        if activity:
            last_activity, repo = activity
            if active and last_activity.date() < inactive_limit:
                sections[keys[5]].append(f'{file}: {repo} (last activity {last_activity.date().isoformat()}, '
                                         f'"inactive since {last_activity.year}"?)')
            inactive_year = osg.extract_inactive_year(entry)
            if inactive_year and last_activity.year > inactive_year and last_activity.date() >= inactive_limit:
                sections[keys[6]].append(f'{file}: {repo} (inactive since {inactive_year}, last activity '
                                         f'{last_activity.date().isoformat()})')
    sections[keys[3]] = [f"{repo}: {', '.join(files)}" for repo, files in sorted(entries_by_repo.items())
                         if len(files) > 1]
    found = sum(1 for value in statistics.values() if value)
    not_found = sum(1 for value in statistics.values() if value is None)
    lines = [f'# {service} repository report {today.isoformat()}', '',
             f'{len(statistics)} repositories queried, {found} found, {not_found} not found', '']
    for title, items in sections.items():
        lines.append(f'## {title} ({len(items)})')
        lines.append('')
        lines.extend(f'- {item}' for item in items)
        if items:
            lines.append('')
    return '\n'.join(lines).rstrip('\n') + '\n'
