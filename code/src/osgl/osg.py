"""
Specific functions working on the games.
"""

import re
import os
import pathlib
import unicodedata
from difflib import SequenceMatcher
from collections.abc import Callable
from functools import cache
from urllib.parse import urlsplit

from osgl import parse, utils as u, constants as c

regex_sanitize_name = re.compile(r"[^A-Za-z 0-9-+]+")
regex_sanitize_name_space_eater = re.compile(r" +")
# (lower case) letters that are not decomposed into a base letter and accents by Unicode normalization
canonical_name_letter_map = str.maketrans({'ł': 'l', 'ø': 'o', 'ı': 'i', 'æ': 'ae', 'œ': 'oe', 'đ': 'd', 'ð': 'd', 'þ': 'th'})

# URL candidates: a valid prefix followed by everything up to whitespace or <>" (the end is trimmed afterwards)
regex_url_candidate = re.compile('(?:' + '|'.join(re.escape(prefix) for prefix in c.valid_url_prefixes) + r')[^\s<>"]+')
regex_url_host = re.compile(r"[\w.-]+")
url_trailing_characters = ',.;:?\'`'  # not ! and * because they end real URLs (Wikipedia titles, web archive wildcards)


def name_similarity(a, b):
    """
    Computes similarity between two strings (normalize to lower case and compute ratio).
    """
    return SequenceMatcher(None, str.casefold(a), str.casefold(b)).ratio()


def entry_iterator():
    """
    Generator that yields all the entry files content in the entry folder.
    """

    # iterate over all entries
    for entry in c.entries_path.iterdir():
        # ignore directories
        if entry.is_dir():
            continue

        # read entry
        content = u.read_text(entry)

        # yield
        yield entry, entry.name, content


def canonical_name(name):
    """
    Derives a canonical name from an actual name (suitable for file names, anchor names, ...)

    The name is case folded, accents are stripped (Unicode NFD normalization, e.g. "č" becomes "c"), some special
    letters are mapped to ASCII (e.g. "ł" becomes "l"), all remaining characters other than letters, digits, spaces,
    "-" and "+" are removed (also non-Latin scripts and symbols like "²" or "™") and spaces become underscores.
    """
    name = name.casefold()
    name = name.translate(canonical_name_letter_map)
    name = ''.join(character for character in unicodedata.normalize('NFD', name) if not unicodedata.combining(character))
    name = regex_sanitize_name.sub('', name)
    name = regex_sanitize_name_space_eater.sub('_', name)
    name = name.replace('_-_', '-')
    name = name.replace('--', '-').replace('--', '-')

    return name


def normalize_developer_name(name):
    """
    Cleans a developer name as shown by external sources (GitHub, SourceForge, commit logs, ...).

    Invisible characters (Unicode control and format characters like right-to-left overrides, zero width spaces or
    soft hyphens) are removed, all kinds of space (non-breaking, thin, ideographic, ...) become normal spaces, repeated
    spaces are collapsed and leading and trailing spaces are removed. Finally, the name is NFC normalized. Everything
    else (non-Latin scripts, accents, decorative combining marks) is kept. The result may be empty, the caller then has
    to fall back to an account name or skip the developer.
    """
    characters = []
    for character in name:
        category = unicodedata.category(character)
        if category == 'Zs' or character in '\t\n\r':
            characters.append(' ')
        elif category not in ('Cc', 'Cf'):
            characters.append(character)
    name = regex_sanitize_name_space_eater.sub(' ', ''.join(characters)).strip()
    return unicodedata.normalize('NFC', name)


def check_developer_name(name):
    """
    Checks that a developer name follows the rules for developer names (see normalize_developer_name).

    :return: None if the name is valid, otherwise a description of the problem
    """
    if not any(unicodedata.category(character)[0] in 'LNPS' for character in name):
        return f'Developer name {name!r} has no visible character'
    normalized = normalize_developer_name(name)
    if normalized != name:
        return f'Developer name {name!r} contains invisible or special space characters, should be {normalized!r}'
    return None


def read_developers(log: Callable[[str], None] = print):
    """
    Read the developers file.

    log: receives the warnings (duplicate developer names), print by default (the maintenance app passes its log)
    """
    grammar_file = c.grammar_listing_file
    developers = parse.read_and_parse(c.developer_file, grammar_file, parse.ListingTransformer)

    # now developers is a list of dictionaries for every entry with some properties

    # check for duplicate names entries
    names = [dev['Name'] for dev in developers]
    duplicate_names = (name for name in names if names.count(name) > 1)
    duplicate_names = set(duplicate_names)  # to avoid duplicates in duplicate_names
    if duplicate_names:
        log(f"Warning: duplicate developer names: {', '.join(duplicate_names)}")

    # check for essential, valid fields
    for dev in developers:
        # check the name
        problem = check_developer_name(dev['Name'])
        if problem:
            raise RuntimeError(problem)
        # check that essential fields are existing
        for field in c.essential_developer_fields:
            if field not in dev:
                raise RuntimeError(f"Essential field \"{field}\" missing in developer {dev['Name']}")
        # check that all fields are valid fields
        for field in dev.keys():
            if field not in c.valid_developer_fields:
                raise RuntimeError(f"Invalid field \"{field}\" in developer {dev['Name']}.")
        # url fields
        for field in c.url_developer_fields:
            if field in dev:
                content = dev[field]
                if any(not (x.startswith('http://') or x.startswith('https://')) for x in content):
                    raise RuntimeError(f"Invalid URL in field \"{field}\" in developer {dev['Name']}.")

    # convert to dictionary
    developers = {x['Name']: x for x in developers}

    return developers


def write_developers(developers):
    """
    Write developers back to file.
    """
    # convert dictionary to list
    developers = list(developers.values())

    # comment
    content = f'{c.generic_comment_string}\n'

    # number of developer
    content += f'# Developer [{len(developers)}]\n\n'

    # sort by name
    developers.sort(key=lambda x: str.casefold(x['Name']))

    # iterate over them
    for dev in developers:
        keys = list(dev.keys())
        # developer name
        content += f"## {dev['Name']} [{len(dev['Games'])}]\n\n"
        keys.remove('Name')

        # all the remaining in alphabetical order, but 'games' first
        keys.remove('Games')
        keys.sort()
        keys = ['Games'] + keys
        for field in keys:
            value = dev[field]
            # lists get special treatment
            if isinstance(value, list):
                # remove duplicates (keeping the order, a set would make the order of values that only differ in
                # case random, because sorting is case-insensitive)
                value = list(dict.fromkeys(value))
                # sort (stable, values that only differ in case keep their order)
                value.sort(key=str.casefold)
                # surround those with a comma with quotation marks
                value = [x if not ',' in x else f'"{x}"' for x in value]
                value = ', '.join(value)
            content += f'- {field}: {value}\n'
        content += '\n'

    # write
    u.write_text(c.developer_file, content)


def read_inspirations():
    """
    Reads the info list about the games originals/inspirations from inspirations.md using the Lark parser grammar
    in grammars/listing.lark
    """
    # read inspirations

    # read and parse inspirations
    grammar_file = c.grammar_listing_file
    inspirations = parse.read_and_parse(c.inspirations_file, grammar_file, parse.ListingTransformer)

    # now inspirations is a list of dictionaries for every entry with some properties

    # check for duplicate names entries
    names = [inspiration['Name'] for inspiration in inspirations]
    duplicate_names = (name for name in names if names.count(name) > 1)
    duplicate_names = set(duplicate_names)  # to avoid duplicates in duplicate_names
    if duplicate_names:
        raise RuntimeError(f"Duplicate inspiration names: {', '.join(duplicate_names)}")

    # check for essential, valid fields
    for inspiration in inspirations:
        # check that essential fields are existing
        for field in c.essential_inspiration_fields:
            if field not in inspiration:
                raise RuntimeError(f"Essential field \"{field}\" missing in inspiration {inspiration['Name']}")
        # check that all fields are valid fields
        for field in inspiration.keys():
            if field not in c.valid_inspiration_fields:
                raise RuntimeError(f"Invalid field \"{field}\" in inspiration {inspiration['Name']}.")
        # url fields
        for field in c.url_inspiration_fields:
            if field in inspiration:
                content = inspiration[field]
                if any(not (x.startswith('http://') or x.startswith('https://')) for x in content):
                    raise RuntimeError(f"Invalid URL in field \"{field}\" in inspiration {inspiration['Name']}.")

    # convert to dictionary
    inspirations = {x['Name']: x for x in inspirations}

    return inspirations


def is_included_inspiration(inspiration, entry_titles):
    """
    Return whether an inspiration is itself an open source game included as an entry.

    This is the case if an entry has exactly the name of the inspiration and is not one of the entries inspired by it
    (an entry that is inspired by an inspiration of the same name is typically the open source release or a remake of
    the original game, then the inspiration itself is not included).

    Args:
        inspiration: Inspiration with the fields "Name" and "Inspired entries".
        entry_titles: Titles of all entries (a set or a mapping with the titles as keys, for fast lookup).
    """
    name = inspiration['Name']
    return name in entry_titles and name not in inspiration['Inspired entries']


def write_inspirations(inspirations):
    """
    Given an internal dictionary of inspirations, write it into the inspirations file
    """
    # convert dictionary to list
    inspirations = list(inspirations.values())

    # comment
    content = f'{c.generic_comment_string}\n'

    # updated number of inspirations
    content += f'# Inspirations [{len(inspirations)}]\n\n'

    # sort by name
    inspirations.sort(key=lambda x: str.casefold(x['Name']))

    # iterate over them
    for inspiration in inspirations:
        keys = list(inspiration.keys())
        # inspiration name
        content += f"## {inspiration['Name']} [{len(inspiration['Inspired entries'])}]\n\n"
        keys.remove('Name')

        # all the remaining in alphabetical order, but "inspired entries" first
        keys.remove('Inspired entries')
        keys.sort()
        keys = ['Inspired entries'] + keys
        for field in keys:
            value = inspiration[field]
            # lists get special treatment
            if isinstance(value, list):
                value.sort(key=str.casefold)  # sorted alphabetically
                value = [x if not ',' in x else f'"{x}"' for x in value]  # surround those with a comma with quotation marks
                value = ', '.join(value)
            content += f'- {field}: {value}\n'
        content += '\n'

    # write
    u.write_text(c.inspirations_file, content)


@cache
def _entry_parser():
    """
    Returns the parser (with transformer) for the entries grammar. It is created only once and then reused, because
    creating it is much more expensive than parsing a single entry.
    """
    grammar = u.read_text(c.grammar_entries_file)
    return parse.create(grammar, parse.EntryTransformer)


def read_entries(log: Callable[[str], None] = print):
    """
    Parses all entries and assembles interesting infos about them.

    All entries are read, the problems of the malformed ones are passed to log (print by default, the maintenance app
    passes its log) and afterwards the last exception is raised.
    """

    # setup parser and transformer
    parse_entry = _entry_parser()

    # a database of all important infos about the entries
    entries = []

    # iterate over all entries
    exception_happened = None
    for file, _, content in entry_iterator():

        if not content.endswith('\n'):
            content += '\n'

        # parse and transform entry content
        try:
            entry = parse_entry(content)
            entry = [('File', file),] + entry # add file information to the beginning
            entry = _check_and_process_entry(entry)
        except Exception as e:
            log(f'{file} - {e}')
            exception_happened = e # just store last one
            continue

        # add to list
        entries.append(entry)
    if exception_happened:
        log('error(s) while reading entries')
        raise exception_happened

    return entries


def read_entry(file):
    """
    Reads a single entry
    :param file: the entry file (can be a pathlib.Path or a filename)
    :return: the entry
    """

    if not isinstance(file, pathlib.Path):
        file = c.entries_path / file

    # setup parser and transformer
    parse_entry = _entry_parser()

    # read entry file
    content = u.read_text(file)
    if not content.endswith('\n'):
        content += '\n'

    # parse and transform entry content
    try:
        entry = parse_entry(content)
        entry = [('File', file),] + entry  # add file information to the beginning
        entry = _check_and_process_entry(entry)
    except Exception as e:
        print(f'{file} - {e}')
        raise RuntimeError(e)

    return entry


def _check_and_process_entry(entry):
    """
    Checks an entry in the parsed form (list of (field, value) tuples, including the file) and converts it to a
    dictionary. Used during reading of entries and, via check_entry_content, before writing of entries.
    Raises a RuntimeError with all found problems if the entry is not valid.
    """
    message = ''

    # check that all fields are valid fields and are existing in that order
    index = 0
    for e in entry:
        field = e[0]
        while index < len(c.valid_fields) and field != c.valid_fields[index]:
            index += 1
        if index == len(c.valid_fields):  # must be valid fields and must be in the right order
            message += f'Field "{field}" either misspelled or in wrong order\n'

    # order is fine we can convert now to dictionary
    d = {}
    for field, value in entry:
        if field in d:
            message += f'Field "{field}" appears twice\n'
        d[field] = value
    entry = d

    # check for essential fields
    for field in c.essential_fields:
        if field not in entry:
            message += f'Essential property "{field}" missing\n'

    # now the same treatment for building
    building = entry['Building']
    d = {}
    for field, value in building:
        if field in d:
            message += f'Field "{field}" appears twice\n'
        d[field] = value
    building = d

    # check valid fields in building TODO should also check order
    for field in building.keys():
        if field not in c.valid_building_fields:
            message += f'Building field "{field}" invalid\n'
    entry['Building'] = building

    # check canonical file name
    file = entry['File']
    canonical_filename = canonical_name(entry['Title']) + '.md'
    # we also allow -X with X =2..9 as possible extension (because of duplicate canonical file names)
    if canonical_filename != file.name and canonical_filename != file.name[:-5] + '.md':
        message += f'File name should be {canonical_filename}\n'

    # check that fields without comments have no comments (i.e. are no Values)
    for field in c.fields_without_comments:
        if field in entry:
            content = entry[field]
            if any(isinstance(item, parse.Value) for item in content):
                message += f'field without comments {field} has comment\n'

    # state must contain either beta or mature but not both
    state = entry['State']
    for t in state:
        if t != 'beta' and t != 'mature' and not t.startswith('inactive since '):
            message += f'Unknown state "{t}"'
    if ('beta' in state) == ('mature' in state):  # both or none
        message += 'State must be one of <"beta", "mature">'

    # check urls (may be in angle brackets, markers like "@archive" may follow after a space)
    for field in c.url_fields:
        values = entry.get(field, [])
        for value in values:
            url = value.split(' ')[0]
            if url.startswith('<') and url.endswith('>'):
                url = url[1:-1]
            if not is_url(url):
                message += f'URL "{value}" in field "{field}" is not a valid URL\n'

    # github/gitlab repositories should end on .git and should start with https
    for repo in entry.get('Code repository', []):
        if any(repo.startswith(x) for x in ('@', '?')):
            continue
        repo = repo.split(' ')[0].strip()
        if any((x in repo for x in ('github', 'gitlab', 'git.tuxfamily', 'git.savannah'))):
                if not repo.startswith('https://'):
                    message += f'Repo "{repo}" should start with https://'
                if not repo.endswith('.git'):
                    message += f'Repo "{repo}" should end on .git.'

    # check that all platform tags are valid tags and are existing in that order
    if 'Platform' in entry:
        index = 0
        for platform in entry['Platform']:
            while index < len(c.valid_platforms) and platform != c.valid_platforms[index]:
                index += 1
            if index == len(c.valid_platforms):  # must be valid platforms and must be in that order
                message += f'Platform tag "{platform}" either misspelled or in wrong order'

    # there must be at least one keyword
    if not entry['Keyword']:
        message += 'Need at least one keyword'

    # check for existence of at least one recommended keywords
    keywords = entry['Keyword']
    if not any(keyword in keywords for keyword in c.recommended_keywords):
        message += 'Entry contains no recommended keywords'

    # obsolete keywords are not allowed anymore
    obsolete = [keyword for keyword in keywords if keyword in c.obsolete_keywords]
    if obsolete:
        message += f'Obsolete keyword(s) {", ".join(obsolete)}, use "{c.remake_or_clone_keyword}" instead'

    # developer names must not contain invisible or special space characters
    for developer in entry.get('Developer', []):
        problem = check_developer_name(developer)
        if problem:
            message += problem + '\n'

    # languages should be known
    languages = entry['Code language']
    for language in languages:
        if language not in c.known_languages:
            message += f'Language "{language}" is not a known code language. Misspelled or new?'

    # licenses should be known
    licenses = entry['Code license']
    for license in licenses:
        if license not in c.known_licenses:
            message += f'License "{license}" is not a known license. Misspelled or new?'

    if message:
        raise RuntimeError(message)

    return entry


def is_inactive(entry):
    """
    Convenience function returning the "inactive" state from an entry.
    """
    return any(x.startswith('inactive since ') for x in entry['State'])


def extract_inactive_year(entry):
    """
    Convenience function: If inactive, returns the year of inactivity, otherwise returns None.
    """
    phrase = 'inactive since '
    inactive_year = [x[len(phrase):] for x in entry['State'] if x.startswith(phrase)]
    assert len(inactive_year) <= 1
    if inactive_year:
        return int(inactive_year[0])
    else:
        return None


def write_entries(entries, check: str | None = 'raise'):
    """
    Write all entries to disk.
    :param check: how the entries are checked before writing, see write_entry
    """

    # iterate over all entries
    for entry in entries:
        write_entry(entry, check=check)


def check_entry_content(content, file):
    """
    Checks the content of an entry file exactly as reading the entry would do it (parsing with the entries grammar
    followed by the logical checks). This finds entries that could be written, but not read again.
    :param content: the text content of the entry file
    :param file: the entry file (pathlib.Path or file name), relative to the entries folder or absolute
    :return: None, raises a RuntimeError naming the file if the content is not valid
    """
    entry_path = c.entries_path / file
    if not content.endswith('\n'):
        content += '\n'
    try:
        entry = _entry_parser()(content)
        entry = [('File', entry_path),] + entry  # add file information to the beginning
        _check_and_process_entry(entry)
    except Exception as e:
        raise RuntimeError(f'{entry_path.name} - {e}') from e


def write_entry(entry, overwrite=True, check: str | None = 'raise'):
    """
    Writes a single entry to disk.
    :param entry: the entry as dictionary
    :param overwrite: if False, an already existing entry file is not overwritten (raises a RuntimeError instead)
    :param check: how the content is checked before writing (as if read again, see check_entry_content):
        'raise' raises a RuntimeError and does not write the file if the check fails, 'warn' prints the problems but
        writes the file anyway (for intentionally incomplete entries, e.g. from imports), None does not check at all
    """
    if check not in ('raise', 'warn', None):
        raise ValueError(f'Unknown check mode "{check}", must be "raise", "warn" or None.')

    # get path
    entry_path = c.entries_path / entry['File']
    if not overwrite and os.path.isfile(entry_path):
        raise RuntimeError(f'File {entry_path} already existing and do not want to overwrite it.')

    # create output content
    content = create_entry_content(entry)

    # check content before writing
    if check:
        try:
            check_entry_content(content, entry['File'])
        except RuntimeError as e:
            if check == 'raise':
                raise
            print(f'warning: {e}')

    # write entry
    u.write_text(entry_path, content)


def render_value(value):
    """
    Converts parse.Value to string (for output).
    Puts the value in quotes "" (as an escape) if it contains a comma or a parenthesis.
    (Some game titles have that for example)
    If there is a comment, adds it in parentheses.
    """
    if isinstance(value, parse.Value):
        comment = value.comment
    else:
        comment = None
    if any(x in value for x in (',', ' (')):
        value = f'"{value}"'
    if comment:
        value = f'{value} ({comment})'
    return value


def create_entry_content(entry):
    """
    Creates the entry content from an internal representation as dictionary with fields to a text file representation
    that can be stored in the md files. It should be compatible with the grammar and reading a file and re-creating the
    content should not change the content. Importantly, the comments of the values have to be added here.
    """

    # title
    content = f"# {entry['Title']}\n\n"

    # we automatically sort some fields (not "Code language", there the order is chosen by the author, main language first)
    sort_fun = lambda x: str.casefold(x)
    for field in ('Media', 'Inspiration', 'Developer', 'Build system'):
        if field in entry:
            values = entry[field]
            entry[field] = sorted(values, key=sort_fun)
    # we also sort keywords, but first the recommended ones and then other ones
    keywords = entry['Keyword']
    a = [x for x in keywords if x in c.recommended_keywords]
    b = [x for x in keywords if x not in c.recommended_keywords]
    entry['Keyword'] = sorted(a, key=sort_fun) + sorted(b, key=sort_fun)

    # now all properties are in the recommended order
    for field in c.valid_properties:
        if field in entry:
            e = entry[field]
            e = [render_value(x) for x in e]
            e = list(dict.fromkeys(e))  # this removes duplicates while keeping the sorting order
            content += f"- {field}: {', '.join(e)}\n"
    content += '\n'

    # if there is a note, insert it
    if 'Note' in entry:
        content += entry['Note'].strip() + '\n\n'

    # building header
    content += '## Building\n'

    # building properties if present
    has_properties = False
    for field in c.valid_building_properties:
        if field in entry['Building']:
            if not has_properties:
                has_properties = True
                content += '\n'
            e = entry['Building'][field]
            e = [render_value(x) for x in e]
            e = list(dict.fromkeys(e))  # this removes duplicates while keeping the sorting order
            content += f"- {field}: {', '.join(e)}\n"

    # if there is a note, insert it
    if 'Note' in entry['Building']:
        content += '\n'
        content += entry['Building']['Note']

    return content


def is_url(text):
    """
    Tests if a string is a single, plausible URL.

    The string must start with one of the valid URL prefixes (constants.valid_url_prefixes), must not contain
    whitespace or any of <>" and must have a host consisting of letters, digits, dots, hyphens and underscores.
    This is a plausibility check, not a full validation according to the URL specification.
    """
    if not text.startswith(c.valid_url_prefixes):
        return False
    if any(character.isspace() or character in '<>"' for character in text):
        return False
    try:
        host = urlsplit(text).hostname
    except ValueError:
        return False
    return host is not None and regex_url_host.fullmatch(host) is not None


def extract_urls(text):
    """
    Finds all URLs in a text (e.g. the content of an entry, a field value or a comment).

    A URL starts with one of the valid URL prefixes and runs until whitespace or any of <>", so bare URLs, URLs in
    angle brackets and markdown links are found. Trailing punctuation is removed and so is a closing parenthesis
    without a matching opening parenthesis inside the URL (URLs in parentheses or markdown links), while URLs that
    contain balanced parentheses (e.g. Wikipedia) stay complete. Candidates that are not plausible URLs (is_url) are
    dropped.

    Returns the URLs in the order of appearance, including duplicates.
    """
    urls = []
    for match in regex_url_candidate.finditer(text):
        url = match.group(0)
        while url:
            if url[-1] in url_trailing_characters:
                url = url[:-1]
            elif url[-1] == ')' and url.count(')') > url.count('('):
                url = url[:-1]
            else:
                break
        if is_url(url):
            urls.append(url)
    return urls


def all_urls(entries):
    """
    Gets the URLs of all entries as a dictionary (key = URL, value = list of entry file names with this URL).

    Only the URL fields (constants.url_fields) including the comments of their values are considered. URLs that
    appear only in the notes, the building section or other fields are deliberately left out, because they are not
    necessarily part of the entry (e.g. a port that might deserve its own entry). The external link check instead
    looks at the whole content.

    The values themselves are taken as they are (the parser already delimits them exactly, so a trailing "." of a
    Wikipedia title is kept), apart from markers after a space (e.g. "https://example.org/repo.git @archive"). URLs
    in their comments are found with extract_urls.
    """
    urls = {}
    for entry in entries:
        file = entry['File']
        for field in c.url_fields:
            for value in entry.get(field, []):
                first_word = value.split(' ')[0]
                found = [first_word] if is_url(first_word) else []
                if isinstance(value, parse.Value) and value.comment:
                    found.extend(extract_urls(value.comment))
                for url in found:
                    files = urls.setdefault(url, [])
                    if file not in files:
                        files.append(file)
    return urls


def url_identity(url):
    """
    Gets the key that decides whether two URLs are variants of the same address.

    The scheme, a leading "www." and common endings like a trailing "/" are removed (see utils.strip_url) and the
    result is case folded, so "http://www.example.org/" and "https://Example.org" have the same identity.
    """
    return u.strip_url(url).casefold()


def find_duplicate_urls(urls):
    """
    Finds groups of URLs in a list that are variants of the same address (same url_identity).

    Returns a list of groups (each a list of at least two URLs in their original order), ordered by the first
    occurrence of each group. URLs without a variant are not included.
    """
    groups = {}
    for url in urls:
        groups.setdefault(url_identity(url), []).append(url)
    return [group for group in groups.values() if len(group) > 1]


def get_git_repo(repo):
    """
    Tests if a repo URL is a git repo, then returns the repo url.
    If there is none, return None.
    """

    # everything that starts with 'git://'
    if repo.startswith('git://'):
        return repo

    # generic (https://*.git) or (http://*.git) ending on git
    if (repo.startswith('https://') or repo.startswith('http://')) and repo.endswith('.git'):
        return repo

    # for all others we just check if they start with the typical urls of git services
    services = ['https://git.tuxfamily.org/', 'http://git.pond.sub.org/', 'https://gitorious.org/',
                'https://git.code.sf.net/p/']
    if any(repo.startswith(service) for service in services):
        return repo

    # the rest is not recognized as a git url
    return None


def get_svn_repo(repo):
    """
    Tests if a repo URL is a svn repo, then returns the repo url.
    If there is none, return None.
    """

    # we can just go for known providers of svn
    services = ('svn://', 'https://svn.code.sf.net/p/', 'http://svn.savannah.gnu.org/svn/', 'https://svn.icculus.org/', 'http://svn.icculus.org/', 'http://svn.uktrainsim.com/svn/', 'https://rpg.hamsterrepublic.com/source/wip')
    if any(repo.startswith(service) for service in services):
        return repo

    # not svn
    return None


def get_hg_repo(repo):
    """
    Tests if a repo URL is a hg repo, then returns the repo url.
    If there is none, return None.
    """
    if repo.startswith('https://bitbucket.org/') and not repo.endswith('.git'):
        return repo

    if repo.startswith('http://hg.'):
        return repo

    # not hg
    return None


def read_screenshots_overview():
    """
    Reads the screenshot readme file.
    """
    # read screenshots readme and parse
    overview = {}
    text = u.read_text(c.screenshots_file)
    for entry in text.split('\n# ')[1:]:  # skip first paragraph
        lines = entry.split('\n')  # split into lines
        name = lines[0]
        if name not in overview:
            overview[name] = {}
        lines = [line for line in lines[1:] if line]  # include only non-empty lines
        # for every screenshot
        for line in lines:
            values = line.split(' ')  # split into values
            values = [value for value in values if value]
            id = int(values[0])  # id (must be there)
            width = int(values[1])  # width can be 0, will be updated
            height = int(values[2])  # height can be 0, will be updated
            if len(values) > 3:  # optional an url
                url = values[3]
            else:
                url = None
            overview[name][id] = [width, height, url]
    return overview


def write_screenshots_overview(overview):
    """
    Writes the screenshot readme file.
    """
    # get preamble
    text = u.read_text(c.screenshots_file)
    text = text.split('\n# ')[0] + '\n'

    # write out each entry sorted by name
    for name in sorted(overview.keys()):
        a = overview[name]
        t = f'# {name}\n\n'
        # write out each line sorted by id
        for id in sorted(a.keys()):
            ai = a[id]
            if ai[-1] is None:
                ai = ai[:-1]
            t += ' '.join([f'{id:02d}'] + [str(x) for x in ai]) + '\n'
        t += '\n'
        text += t

    u.write_text(c.screenshots_file, text)