"""
Helpers shared by the synchronizations that compare external lists of games with our entries and create new entries
from them (osgl.sync.osgameclones_synchronization, osgl.sync.awesome_lists, osgl.sync.libregamewiki): comparable keys
of URLs, the test against our rejected entries, the matching with our entries by name and URL, the differences of
the fields of matched entries for the reports and the creation of the files of new entries.
"""

import pathlib
import re
from collections import Counter
from collections.abc import Callable, Iterable

from osgl import constants as c, utils as u, osg

# prefixes of our own mirror repositories, they are not expected in external lists (stripped URLs, see url_key)
our_mirror_prefixes: tuple[str, ...] = ('codeberg.org/osgames/', 'gitlab.com/osgames/')


def file_name(entry: dict) -> str:
    """
    Returns the file name of our entry (the field 'File' is the path of the entry file).
    """
    return pathlib.Path(entry['File']).name


def url_key(url: str) -> str:
    """
    Normalizes a URL so that different spellings of the same project give the same key: case-folded, without scheme,
    "www.", fragment, trailing slashes and ".git". Repositories on GitHub, GitLab, Codeberg and Bitbucket are reduced
    to the repository (e.g. a wiki page of a repository gives the repository), the different URLs of a SourceForge
    project (project page, homepage, code hosting) give "sourceforge.net/projects/<name>" and GitHub pages
    "<user>.github.io/<repo>" give the GitHub repository.

    :param url: the URL
    :return: the key, an empty string for an empty URL
    """
    url = url.strip().casefold()
    url = re.sub(r'^[a-z0-9+.-]+://', '', url)
    url = url.split('#')[0]
    if url.startswith('www.'):
        url = url[4:]
    url = url.rstrip('/')
    if url.endswith('.git'):
        url = url[:-4].rstrip('/')
    host, _, path = url.partition('/')
    parts = [part for part in path.split('/') if part]

    # repository hosts
    if host in ('github.com', 'bitbucket.org') and len(parts) >= 2:
        return f'{host}/{parts[0]}/{parts[1]}'
    if host in ('gitlab.com', 'codeberg.org', 'framagit.org') and len(parts) >= 2:
        if '-' in parts:
            parts = parts[:parts.index('-')]
        return '/'.join([host] + parts)
    if host.endswith('.github.io') and host.count('.') == 2:
        user = host[:-len('.github.io')]
        return f'github.com/{user}/{parts[0]}' if parts else f'github.com/{user}/{host}'

    # SourceForge projects
    if host in ('sourceforge.net', 'sf.net') and len(parts) >= 2 and parts[0] in ('projects', 'p'):
        return f'sourceforge.net/projects/{parts[1]}'
    if host in ('git.code.sf.net', 'svn.code.sf.net', 'hg.code.sf.net') and len(parts) >= 2 and parts[0] == 'p':
        return f'sourceforge.net/projects/{parts[1]}'
    for suffix in ('.sourceforge.net', '.sourceforge.io', '.sf.net'):
        if host.endswith(suffix) and host.count('.') == suffix.count('.'):  # exactly <name><suffix>
            name = host[:-len(suffix)]
            if name not in ('downloads', 'prdownloads', 'cvs', 'svn', 'web', 'sourceforge'):
                return f'sourceforge.net/projects/{name}'
    return url


def url_keys(urls: Iterable[str], skip_mirrors: bool = False) -> set[str]:
    """
    Converts URLs to a set of keys (see url_key). Empty URLs are dropped.

    :param urls: the URLs
    :param skip_mirrors: if True, our own mirror repositories (our_mirror_prefixes) are dropped
    :return: set of keys
    """
    keys = {url_key(url) for url in urls if url.strip()}
    keys.discard('')
    if skip_mirrors:
        keys = {key for key in keys if not key.startswith(our_mirror_prefixes)}
    return keys


def repo_with_git(repo: str) -> str:
    """
    Returns a repository URL in our convention: GitHub, GitLab and Codeberg repositories end with .git.
    """
    repo = repo.strip().rstrip('/')
    if re.match(r'https://(github\.com|gitlab\.com|codeberg\.org)/[^/]+/[^/]+$', repo) and not repo.endswith('.git'):
        repo += '.git'
    return repo


def is_rejected(name: str, urls: Iterable[str],
                rejected_entries: list[dict[str, str | list[str]]]) -> tuple[bool, str | None]:
    """
    Tests if a game of an external list is one of our rejected entries.

    A game is rejected if one of its URLs is also a URL of a rejected entry (compared as keys, see url_key). A game
    with the same name as a rejected entry is rejected too, unless both have URLs and none of them is shared; then
    the names are likely the same by accident and the game is kept, with a warning that should be checked manually.

    :param name: the name of the game
    :param urls: the URLs of the game (home, repositories, ...)
    :param rejected_entries: the rejected entries as read by rejected.read_rejected_file (with 'Title' and 'URLs')
    :return: tuple (is rejected, warning or None)
    """
    keys = url_keys(urls)
    name_matches = []
    for rejected_entry in rejected_entries:
        rejected_keys = url_keys(rejected_entry['URLs'])
        if keys & rejected_keys:
            return True, None
        if rejected_entry['Title'] == name:
            name_matches.append(rejected_keys)
    if not name_matches:
        return False, None
    # same name, rejected if the URLs do not contradict this (one side has no URLs)
    if not keys or any(not rejected_keys for rejected_keys in name_matches):
        return True, None
    warning = (f'{name} has the name of a rejected entry, but no URL in common '
               f'({", ".join(sorted(keys))}), kept, please check')
    return False, warning


class EntryIndex:
    """
    Our entries by title and by the keys of their URLs (home and code repository, without our mirrors, see url_key),
    to find the entry of a game of an external list (see find).
    """

    def __init__(self, our_entries: list[dict]) -> None:
        """
        Indexes our entries. Only URL keys with a path are indexed, a host alone is too generic.
        """
        self.by_title: dict[str, list[dict]] = {}
        self.by_key: dict[str, list[dict]] = {}
        for our_entry in our_entries:
            self.by_title.setdefault(our_entry['Title'], []).append(our_entry)
            keys = url_keys(list(our_entry['Home']) + list(our_entry.get('Code repository', [])), skip_mirrors=True)
            for key in keys:
                if '/' in key:
                    self.by_key.setdefault(key, []).append(our_entry)

    def find(self, name: str, urls: Iterable[str]) -> tuple[list[dict], str]:
        """
        Finds our entries of a game: first by name, then by URL (all our entries with one of the URL keys).

        :param name: the name of the game
        :param urls: the URLs of the game
        :return: tuple (our entries, 'name' or 'url'); no entries if nothing is found
        """
        by_name = self.by_title.get(name, [])
        if by_name:
            return list(by_name), 'name'
        candidates = {}
        for key in url_keys(urls):
            for our_entry in self.by_key.get(key, []):
                candidates[file_name(our_entry)] = our_entry
        return list(candidates.values()), 'url'


# a difference of a field of a matched entry: (field, kind, values), kind is 'only <source>', 'missing with us',
# 'only us' or 'mismatch'
Difference = tuple[str, str, list[str]]


def directed_differences(field: str, only_theirs: list[str], only_us: list[str], we_have_values: bool, source: str,
                         reported_directions: dict[str, set[str]]) -> list[Difference]:
    """
    Returns the differences of a field in the reported directions. The directions of a field are configured by the
    source in reported_directions (all directions if the field is not in there): source (the name of the source,
    e.g. 'osgc') reports values only the source has while we have other values (could be added to our entry),
    'missing' values the source has while we have none at all (missing information with us), 'us' values only we
    have (could be wrong with us or missing in the source).

    :param only_theirs: values only the source has
    :param only_us: values only we have
    :param we_have_values: whether we have any values for this field
    :param source: the name of the source, used in the kind of the differences ('only <source>')
    :return: list of (field, kind, values), kind is 'only <source>', 'missing with us' or 'only us'
    """
    directions = reported_directions.get(field, {source, 'missing', 'us'})
    differences = []
    if only_theirs:
        if we_have_values and source in directions:
            differences.append((field, f'only {source}', only_theirs))
        elif not we_have_values and 'missing' in directions:
            differences.append((field, 'missing with us', only_theirs))
    if only_us and 'us' in directions:
        differences.append((field, 'only us', only_us))
    return differences


def set_difference(field: str, their_values: Iterable[str], our_values: Iterable[str], source: str,
                   ignored_values: dict[str, set[str]], reported_directions: dict[str, set[str]],
                   key: Callable[[str], str] = lambda x: x) -> list[Difference]:
    """
    Compares the values of a field on both sides by a key function, ignoring the values configured for the field in
    ignored_values (on both sides), and returns the differences in the reported directions (see
    directed_differences).

    :param source: the name of the source (see directed_differences)
    :param key: values with the same key are regarded as equal
    :return: list of (field, kind, values)
    """
    ignored = ignored_values.get(field, set())
    their_values = [x for x in their_values if x not in ignored]
    our_values = [x for x in our_values if x not in ignored]
    their_keys = {key(x) for x in their_values}
    our_keys = {key(x) for x in our_values}
    only_theirs = sorted({x for x in their_values if key(x) not in our_keys}, key=str.casefold)
    only_us = sorted({x for x in our_values if key(x) not in their_keys}, key=str.casefold)
    return directed_differences(field, only_theirs, only_us, bool(our_values), source, reported_directions)


def format_differences(differences: list[Difference]) -> list[str]:
    """
    Formats the differences of an entry as report lines.
    """
    return [f'  {field} : {kind} : {", ".join(values)}' for field, kind, values in differences]


def summarize_differences(all_differences: list[Difference], top: int = 15) -> list[str]:
    """
    Summarizes the differences of all entries: number per field and kind and the most frequent values (candidates
    for the mappings or the comparison configuration if they are noise).

    :param all_differences: the differences of all entries
    :param top: number of most frequent values listed per field and kind
    :return: the lines of the summary
    """
    counts = Counter((field, kind) for field, kind, _ in all_differences)
    values = {}
    for field, kind, entry_values in all_differences:
        values.setdefault((field, kind), Counter()).update(entry_values)
    lines = []
    for (field, kind), count in sorted(counts.items(), key=lambda x: -x[1]):
        frequent = ', '.join(f'{value} ({number})' for value, number in values[(field, kind)].most_common(top))
        lines.append(f'{field} : {kind} : {count} entries')
        lines.append(f'    {frequent}')
    return lines


def new_entry_file_name(title: str, existing_files: set[str]) -> str | None:
    """
    Returns the file name of a new entry: the canonical name of the title, or with -2 to -9 appended if that file
    already exists (the entry check allows these suffixes).

    :param existing_files: file names of the existing entries
    :return: the file name or None if all variants exist
    """
    name = osg.canonical_name(title)
    for candidate in [f'{name}.md'] + [f'{name}-{number}.md' for number in range(2, 10)]:
        if candidate not in existing_files:
            return candidate
    return None


def write_new_entry(entry: dict) -> str | None:
    """
    Writes a new entry to the entries folder. New entries are usually incomplete; they are written even if they do
    not pass the entry check (osg.check_entry_content) and must be completed manually before the entries can be
    loaded again.

    :return: None if the entry passes the check, otherwise its problems
    """
    content = osg.create_entry_content(entry)
    problems = None
    try:
        osg.check_entry_content(content, entry['File'])
    except RuntimeError as e:
        problems = str(e).removeprefix(f"{entry['File']} - ").replace('\n', ' ').strip()
    u.write_text(c.entries_path / entry['File'], content)
    return problems
