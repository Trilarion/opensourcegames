"""
Uses the GitHub API to learn more about the GitHub repositories of the entries: the statistics (stars, forks,
creation year, archived state) stored in the comments of the repositories, a report of the findings (moved, missing
or archived repositories, inactivity, languages), the contributors as developers and the repositories not starred yet.

There is no command line interface, the functions are used by the maintenance app (osgl.maintenance.sync, group
"External sources"). They work on the loaded entries and developers in memory, saving is done by the app.

Meant to be run from time to time (e.g. every three months). The statistics need about 15 GraphQL requests, the
developer import several thousand REST requests (it waits for the reset of the rate limit when needed).
"""

# TODO try to identify main developers (number of commits or change of lines...)

from collections.abc import Callable

from github import UnknownObjectException

from osgl import osg
from osgl.external import github
from osgl.sync import repositories

PREFIX = 'https://github.com/'
MINIMAL_CONTRIBUTIONS = 5  # contributors with fewer commits are not imported as developers

blog_alias = {'http://k776.tumblr.com/': 'https://k776.tumblr.com/',
              'http://timpetricola.com': 'https://timpetricola.com',
              'http:/code.schwitzer.ca': 'https://code.schwitzer.ca/',
              'http:\\www.vampier.net': 'https://www.vampier.net/'}
ignored_blogs = ('https://uto.io', r'https://¯\_(°_o)_/¯')

name_aliases = {'Andreas Rosdal': 'Andreas Røsdal', 'davefancella': 'Dave Fancella', 'himiloshpetrov': 'Milosh Petrov',
                'Jeremy Monin': 'Jeremy D. Monin', 'lennertclaeys': 'Lennert Claeys',
                'malignantmanor': 'Malignant Manor',
                'turulomio': 'Turulomio', '_Shaman': 'Shaman', 'alexandreSalconiDenis': 'Alexandre Salconi-Denis',
                'buginator': 'Buginator', 'CiprianKhlud': 'Ciprian Khlud', 'dericpage': 'Deric Page',
                'DI Murat Sari': 'Murat Sari', 'DolceTriade': 'Dolce Triade', 'DreamingPsion': 'Dreaming Psion',
                'edwardlii': 'Edward Lii', 'erik-vos': 'Erik Vos', 'joevenzon': 'Joe Venzon', 'noamgat': 'Noam Gat',
                'Dr. Martin Brumm': 'Martin Brumm', 'South Bound Apps (Android)': 'South Bound Apps'}

# the developer import skips these entries completely (file names, e.g. general frameworks with many contributors)
ignored_entries = ()
# the developer import skips these GitHub logins, for all entries (key '*') or only for an entry (key file name); use
# it for developers that were removed from an entry by hand, otherwise every import adds them again
ignored_contributors: dict[str, tuple[str, ...]] = {'*': ()}


def repo_name(url: str) -> str:
    """
    Returns the name (owner/name) of a GitHub repository URL.
    """
    return github.normalize_repo_name(url)


def is_repo_url(url: str) -> bool:
    """
    Whether a GitHub URL points to a repository (owner/name) and not e.g. to a user or an organization.
    """
    return url.startswith(PREFIX) and len(repo_name(url).split('/')) == 2


def retrieve_statistics(urls: list[str], token: str,
                        wants_cancel: Callable[[], bool] | None = None,
                        progress: Callable[[int, int], None] | None = None) -> dict[str, dict | None] | None:
    """
    Retrieves the statistics of the GitHub repositories with GraphQL (see
    osgl.external.github.retrieve_repos_statistics). URLs that do not point to a repository are not queried.

    wants_cancel, progress: passed on to osgl.external.github.retrieve_repos_statistics
    Returns the statistics by URL (None if not found), or None if cancelled.
    """
    urls = [url for url in urls if is_repo_url(url)]
    names = list(dict.fromkeys(repo_name(url) for url in urls))
    by_name = github.retrieve_repos_statistics(names, token, wants_cancel, progress=progress)
    if by_name is None:
        return None
    return {url: by_name[repo_name(url)] for url in urls}


def contributor_name(name: str | None, login: str) -> str:
    """
    Returns the developer name for a GitHub contributor: the display name (normalized) or the login if there is no
    usable display name (e.g. only invisible characters), renamed by name_aliases.
    """
    name = osg.normalize_developer_name(name or '')
    if osg.check_developer_name(name):
        name = login
    return name_aliases.get(name, name)


def contributor_blog(blog: str | None, log: Callable[[str], None]) -> str | None:
    """
    Returns the homepage of a GitHub contributor from the free text field "blog" or None if it is no plausible URL.
    """
    if not blog:
        return None
    blog = blog_alias.get(blog, blog)
    if not blog.startswith('http'):
        blog = 'https://' + blog
    blog = blog.replace('\\\\', '//')  # this was needed at least once
    if blog in ignored_blogs:
        return None
    # the blog is free text on GitHub (e.g. "Discord: name#1234"), only keep plausible URLs
    if not osg.is_url(blog):
        log(f'  blog "{blog}" is not a valid URL, ignored')
        return None
    return blog


def is_ignored_contributor(entry: dict, login: str) -> bool:
    """
    Whether a GitHub login is ignored for an entry (see ignored_contributors).
    """
    return login in ignored_contributors.get('*', ()) or login in ignored_contributors.get(entry['File'].name, ())


def add_contributor(entry: dict, developers: dict, name: str, login: str, blog: str | None,
                    log: Callable[[str], None]) -> tuple[bool, bool]:
    """
    Adds a contributor as developer to an entry and to the developers (in memory). An existing developer with the same
    name gets the GitHub contact (login@GH) and the homepage, unless it already has a different GitHub contact (then
    it is probably a different person, only a warning is logged).

    Returns whether the entry and whether the developers changed.
    """
    entry_changed = developers_changed = False
    title = entry['Title']
    nickname = f'{login}@GH'
    if name not in entry.get('Developer', []):
        log(f'  developer "{name}" added to {entry["File"].name}')
        entry['Developer'] = entry.get('Developer', []) + [name]
        entry_changed = True
    developer = developers.get(name)
    if developer is None:
        log(f'  developer "{name}" ({nickname}) added to developers')
        developer = {'Name': name, 'Contact': [nickname], 'Games': [title]}
        if blog:
            developer['Home'] = [blog]
        developers[name] = developer
        return entry_changed, True
    contacts = developer.get('Contact', [])
    if nickname not in contacts:
        if any(contact.endswith('@GH') for contact in contacts):
            log(f'warning: developer "{name}" has a different GitHub contact than {nickname}, not added, check manually')
        else:
            log(f'  developer "{name}" got GitHub contact {nickname}')
            developer['Contact'] = contacts + [nickname]
            developers_changed = True
    # compare normalized, so that variants (http/https, www, trailing slash) are not added again
    homes = developer.get('Home', [])
    if blog and osg.url_identity(blog) not in {osg.url_identity(url) for url in homes}:
        developer['Home'] = homes + [blog]
        developers_changed = True
    if title not in developer.get('Games', []):
        developer['Games'] = developer.get('Games', []) + [title]
        developers_changed = True
    return entry_changed, developers_changed


def import_developers(entries: list[dict], developers: dict, token: str, log: Callable[[str], None],
                      wants_cancel: Callable[[], bool],
                      progress: Callable[[int, int], None] | None = None) -> tuple[int, bool]:
    """
    Imports the contributors of the GitHub repositories (see repositories.select_repos) with at least
    MINIMAL_CONTRIBUTIONS commits as developers of the entries and into the developers (in memory, see
    add_contributor). Skips ignored_entries and ignored_contributors. Waits for the reset of the rate limit when
    needed, can be cancelled (the changes made so far are kept).

    progress: called as progress(done, total) with the number of entries done after every entry
    Returns the number of changed entries and whether the developers changed.
    """
    client = github.client(token)
    changed_entries = 0
    developers_changed = False
    for index, entry in enumerate(entries):
        if entry['File'].name in ignored_entries:
            continue
        urls = [url for url in repositories.select_repos(entry, PREFIX) if is_repo_url(url)]
        entry_changed = False
        for url in urls:
            if wants_cancel() or not github.wait_for_rate_limit(client, log, wants_cancel):
                log('cancelled')
                return changed_entries + entry_changed, developers_changed
            log(f'{entry["File"].name} ({index + 1}/{len(entries)}): {url}')
            try:
                repository = client.get_repo(repo_name(url))
                contributors = repository.get_contributors()  # sorted by the number of commits, largest first
                for contributor in contributors:
                    if contributor.contributions < MINIMAL_CONTRIBUTIONS:
                        break
                    if contributor.type != 'User' or is_ignored_contributor(entry, contributor.login):
                        continue
                    if not github.wait_for_rate_limit(client, log, wants_cancel):
                        break
                    # name and blog need an extra request per contributor
                    name = contributor_name(contributor.name, contributor.login)
                    blog = contributor_blog(contributor.blog, log)
                    changes = add_contributor(entry, developers, name, contributor.login, blog, log)
                    entry_changed |= changes[0]
                    developers_changed |= changes[1]
            except UnknownObjectException:
                log(f'  repository {url} not found')
        changed_entries += entry_changed
        if progress:
            progress(index + 1, len(entries))
    return changed_entries, developers_changed


def list_unstarred_repos(entries: list[dict], token: str) -> list[str]:
    """
    Returns the GitHub repositories of the entries (see repositories.collect_repos) that the owner of the token has
    not starred yet.
    """
    starred = {name.casefold() for name in github.get_starred_repos(token)}
    return [url for url in repositories.collect_repos(entries, PREFIX)
            if is_repo_url(url) and repo_name(url).casefold() not in starred]
