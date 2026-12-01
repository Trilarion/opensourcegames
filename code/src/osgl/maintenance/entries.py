"""
Maintenance actions for the entries: checks of the entry files (template leftovers, inconsistencies, external and
Wikipedia links) and the cleanup of the backlog and the rejected list.

All actions are plain functions action(database, task), see osgl.maintenance.task, and are listed in ACTIONS for
the maintenance app (osgl.maintenance.app). The actions that generate files from the entries (README and TOCs,
statistics, repository list, website) are in osgl.maintenance.outputs.
"""

# TODO add search which checks within an entry for similar dev names
# TODO add wikipedia (media search) for popular games at least
# TODO google search (for homepages or media entries) for popular games at least
# TODO search for xxx.sourceforge.net or io but not sourceforge.net/xxx in homepages as convenience
# TODO consistency check: report those with java as language but build system not gradle

import re

from osgl import osg, utils, links, constants as c
from osgl.external import wikipedia
from osgl.maintenance.database import Database
from osgl.maintenance.task import Task, Action, ENTRIES, GROUP_ENTRIES, GROUP_ONLINE


def sort_text_file(file, name: str, task: Task) -> None:
    """
    Reads a text file, splits in lines, removes duplicate lines, sorts them (case-insensitive) and writes it back.

    name: what the file contains, used in the log message
    """
    text = utils.read_text(file)
    text = text.split('\n')
    text = sorted(list(set(text)), key=str.casefold)
    task.log(f'{name} contains {len(text)} items')
    text = '\n'.join(text)
    utils.write_text(file, text)


def find_template_leftovers(template: str, content: str) -> list[str]:
    """
    Finds the lines of the template (except empty lines and headings) that were left in the content of an entry.

    Template lines with a placeholder (e.g. "- Home: {URL}") are searched anywhere in the content, they only occur
    if the template text was kept. Template lines without a placeholder (e.g. "Notes", where the note goes) are only
    found as a whole line, otherwise any entry mentioning the word (e.g. "Mathematical Notes") would be reported.

    template: the text of the template
    content: the text of the entry file
    Returns the template lines found in the content.
    """
    content_lines = {line.strip() for line in content.splitlines()}
    found = []
    for line in template.splitlines():
        line = line.strip()
        if not line or line.startswith('##'):
            continue
        if '{' in line:
            if line in content:
                found.append(line)
        elif line in content_lines:
            found.append(line)
    return found


def check_template_leftovers(database: Database, task: Task) -> None:
    """
    Very simple checks for template leftovers (see find_template_leftovers, might still result in false positives).
    Should be run only occasionally.

    Reads the entry files on disk (not the loaded entries), so unsaved changes are not seen.
    """
    template = utils.read_text(c.template_file)

    # iterate over all entries
    for _, entry_path, content in osg.entry_iterator():
        for line in find_template_leftovers(template, content):
            task.log(f'{entry_path}: found {line}')
    task.log('checked for template leftovers')


def _entry_label(entry) -> str:
    """
    Returns something meaningful to identify entries. Used in the inconsistency check.
    """
    if isinstance(entry, str):
        return entry
    return entry.get('Title', entry.get('File', ''))


def _add_inconsistency_section(report_lines: list[str], title: str, entries) -> None:
    """
    Adds a section (title, count and the sorted labels of the entries or texts) to the lines of the inconsistency
    report.
    """
    labels = sorted(set(_entry_label(entry) for entry in entries), key=str.casefold)
    report_lines.append(f'## {title}')
    report_lines.append(f'Count: {len(labels)}')
    if len(labels) > 0:
        report_lines.append(', '.join(labels))
    report_lines.append('')  # two empty lines
    report_lines.append('')


def _is_open_assets_license(license) -> bool:
    """
    Definition of open (free to share, no price tag) assets license
    """
    if not isinstance(license, str):
        return False
    license = license.lower()  # normalize license
    if license in ('', '?', 'none', 'n/a'):
        return False
    if 'public domain' in license or 'cc0' in license:
        return True
    if 'proprietary' in license or 'custom' in license or 'commercial' in license:
        return False
    if 'creative commons' in license or license.startswith('cc') or license.startswith('cc-'):
        return 'nc' not in license and 'nd' not in license
    return True


def _has_open_assets_license(entry) -> bool:
    """
    Certain definition of open asset license.
    """
    licenses = entry.get('Assets license', [])
    if not licenses:
        return False
    return all(_is_open_assets_license(license) for license in licenses)


def _has_content_open_keyword(entry) -> bool:
    """
    Is content open (might also be differently written)
    """
    return any('content open' in keyword.lower() for keyword in entry.get('Keyword', []))


def _has_commercial_content_keyword(entry) -> bool:
    """
    Is content commercial (might also be differently written)
    """
    return any('content commercial' in keyword.lower() for keyword in entry.get('Keyword', []))


def _is_popular_code_repository(repo) -> bool:
    """
    Popular code repository. Maybe move to constants.py
    """
    if not isinstance(repo, str):
        return False
    lowered = repo.lower()
    return any(host in lowered for host in ('bitbucket', 'codeberg', 'git.code.sf', 'gnu.org', 'nongnu.org', 'github', 'gitlab', 'gnome', 'kde'))


def create_inconsistency_report(entries: list) -> str:
    """
    Some inconsistency checks of the entries (similar keywords, unknown dependencies, languages and licenses, missing
    platforms and repositories, keywords that do not fit the licenses, ...).

    Returns the text of the report, one section per check.
    """
    report_lines = []

    # Similar but unequal keywords
    keywords = []
    for entry in entries:
        keywords.extend(entry['Keyword'])

    keywords = [x if not x.startswith('multiplayer') else 'multiplayer' for x in keywords]
    keywords = [x if not x.startswith('content') else 'content' for x in keywords]

    unique_keywords = list(set(keywords))
    unique_keywords_counts = [keywords.count(l) for l in unique_keywords]
    similar_keyword_entries = []
    for index, name in enumerate(unique_keywords):
        for other_index in range(index + 1, len(unique_keywords)):
            other_name = unique_keywords[other_index]
            if osg.name_similarity(name, other_name) > 0.8:
                similar_keyword_entries.append(f'{name} ({unique_keywords_counts[index]}) - {other_name} ({unique_keywords_counts[other_index]})')
    _add_inconsistency_section(report_lines, 'Inconsistency: Similar but unequal keywords', similar_keyword_entries)

    # valid code dependencies are all entries and a list of external (not included) general libraries
    valid_dependencies = [entry['Title'] for entry in entries] + list(c.general_code_dependencies_without_entry.keys())

    referenced_dependencies = {}
    for entry in entries:
        deps = entry.get('Code dependency', [])
        for dependency in deps:
            if dependency in referenced_dependencies:
                referenced_dependencies[dependency] += 1
            else:
                referenced_dependencies[dependency] = 1

    referenced_dependencies = [(k, v) for k, v in referenced_dependencies.items() if k not in valid_dependencies and k not in c.ignored_code_dependencies]
    referenced_dependencies.sort(key=lambda x: x[1], reverse=True)
    dependency_entries = [f'{dep} ({count})' for dep, count in referenced_dependencies]
    _add_inconsistency_section(report_lines, 'Inconsistency: Code dependencies not included as entry', dependency_entries)

    # Has Play field but not Web as Platform
    play_platform_entries = []
    for entry in entries:
        if 'Play' in entry:
            if 'Platform' not in entry:
                play_platform_entries.append(f'{entry["Title"]} (missing Platform)')
            elif 'Web' not in entry['Platform']:
                play_platform_entries.append(f'{entry["Title"]} (missing Web platform)')
    _add_inconsistency_section(report_lines, 'Inconsistency: Has Play field but not Web as Platform', play_platform_entries)

    # Java/Type/CoffeeScript/PHP as language but not Web in Platform
    web_language_entries = []
    ignored = ('0_ad.md', 'aussenposten.md', 'between.md', 'caesaria.md', 'cavepacker.md', 'citybound.md', 'gorillas.md', 'ika.md', 'inexor.md', 'maniadrive.md', 'oolite.md', 'freevikings.md', 'rolisteam.md', 'rpgboss.md', 'ruby-warrior.md', 'snelps.md', 'tenes_empanadas_graciela.md', 'thrive.md')
    for entry in entries:
        name = entry['File'].name
        if name in ignored:
            continue
        if any(language in entry['Code language'] for language in ('JavaScript', 'TypeScript', 'PHP', 'CoffeeScript')) and ('Platform' not in entry or 'Web' not in entry['Platform']):
            web_language_entries.append(entry['Title'])
    _add_inconsistency_section(report_lines, 'Inconsistency: Java/Type/CoffeeScript/PHP as language but not Web in Platform', web_language_entries)

    # "Space" as part of the name but not "space" as keyword
    space_keyword_entries = []
    ignored = ('burgerspace.md', 'boardspacenet.md', 'crystal_space_3d_sdk.md', 'poland_can_into_space.md', 'our_personal_space.md', 'space_harrier_clone.md', 'spacecadetpinball.md')
    for entry in entries:
        name = entry['File'].name
        if name in ignored:
            continue
        title = entry['Title']
        if 'space' in title.lower() and 'space' not in entry['Keyword']:
            space_keyword_entries.append(entry['Title'])
    _add_inconsistency_section(report_lines, 'Inconsistency: "Space" as part of the name but not "space" as keyword', space_keyword_entries)

    # Starts with j[A-Z] but not java as code language
    java_title_entries = []
    for entry in entries:
        title = entry['Title']
        if len(title) > 1 and title[0] == 'j' and title[1] == title[1].upper() and 'Java' not in entry['Code language']:
            java_title_entries.append(entry['Title'])
    _add_inconsistency_section(report_lines, 'Inconsistency: Starts with j[A-Z] but not java as code language', java_title_entries)

    # Inconsistency: Duplicate keyword
    duplicate_keyword_entries = []
    for entry in entries:
        keywords = entry['Keyword']
        duplicates = [keyword for keyword in keywords if keywords.count(keyword) > 1]
        if duplicates:
            duplicate_keyword_entries.append(f'{entry["Title"]} ({", ".join(duplicates)})')
    _add_inconsistency_section(report_lines, 'Inconsistency: Duplicate keyword', duplicate_keyword_entries)

    # entries without platform field
    missing_platform_entries = [entry['Title'] for entry in entries if 'Platform' not in entry]
    _add_inconsistency_section(report_lines, 'Inconsistency: entries without platform field', missing_platform_entries)

    # entries without code repository
    missing_repo_entries = [entry['Title'] for entry in entries if 'Code repository' not in entry]
    _add_inconsistency_section(report_lines, 'Inconsistency: entries without code repository', missing_repo_entries)

    # no popular first code repository service
    unpopular_repo_entries = []
    for entry in entries:
        repos = entry.get('Code repository', [])
        if repos and not _is_popular_code_repository(str(repos[0])):
            unpopular_repo_entries.append(entry['Title'])
    _add_inconsistency_section(report_lines, 'Inconsistency: no popular first code repository service', unpopular_repo_entries)

    # unknown code languages
    unknown_lang_entries = []
    for entry in entries:
        if 'Code language' in entry:
            for lang in entry['Code language']:
                if lang not in c.known_languages:
                    unknown_lang_entries.append(f"{entry['Title']} ({lang})")
    _add_inconsistency_section(report_lines, 'Inconsistency: unknown code languages', unknown_lang_entries)

    # unknown code licenses
    unknown_license_entries = []
    for entry in entries:
        if 'Code license' in entry:
            for lic in entry['Code license']:
                if lic not in c.known_licenses:
                    unknown_license_entries.append(f"{entry['Title']} ({lic})")
    _add_inconsistency_section(report_lines, 'Inconsistency: unknown code licenses', unknown_license_entries)

    # duplicate/unsorted developers
    developer_entries = []
    for entry in entries:
        if 'Developer' in entry:
            devs = entry['Developer']
            duplicates = [dev for dev in devs if devs.count(dev) > 1]
            sorted_devs = sorted(devs, key=str.casefold)
            if duplicates or devs != sorted_devs:
                issues = []
                if duplicates:
                    issues.append(f'duplicate developers: {set(duplicates)}')
                if devs != sorted_devs:
                    issues.append('developers not sorted alphabetically')
                developer_entries.append(f'{entry["Title"]} ({"; ".join(issues)})')
    _add_inconsistency_section(report_lines, 'Inconsistency: duplicate/unsorted developers', developer_entries)

    # free assets license but not content open
    free_assets_no_content_open_entries = []
    for entry in entries:
        if _has_open_assets_license(entry) and not _has_content_open_keyword(entry):
            free_assets_no_content_open_entries.append(entry['Title'])
    _add_inconsistency_section(report_lines, 'Inconsistency: free assets license but not content open', free_assets_no_content_open_entries)

    # content commercial keyword but not commercial assets license
    commercial_content_no_commercial_assets_entries = []
    for entry in entries:
        if _has_commercial_content_keyword(entry) and not _has_open_assets_license(entry):
            commercial_content_no_commercial_assets_entries.append(entry['Title'])
    _add_inconsistency_section(report_lines, 'Inconsistency: content commercial keyword but not commercial assets license', commercial_content_no_commercial_assets_entries)

    # entry without screenshot
    screenshot_entries = []
    if c.screenshots_file.exists():
        screenshot_names = {line[2:].strip() for line in utils.read_text(c.screenshots_file).splitlines() if line.startswith('# ')}
        for entry in entries:
            file_name = entry['File'].name
            if file_name.endswith('.md'):
                file_name = file_name[:-3]
            if file_name not in screenshot_names:
                screenshot_entries.append(entry['Title'])
    _add_inconsistency_section(report_lines, 'Inconsistency: entry without screenshot', screenshot_entries)

    return '\n'.join(report_lines).rstrip() + '\n'


def check_inconsistencies(database: Database, task: Task) -> None:
    """
    Some inconsistency checks of the loaded entries (see create_inconsistency_report).
    Writes a report to code/inconsistencies.txt.
    """
    report_text = create_inconsistency_report(database.entries)
    utils.write_text(c.inconsistencies_file, report_text)
    task.log(f'inconsistency report written to {c.inconsistencies_file}')


def clean_rejected(database: Database, task: Task) -> None:
    """
    Only sorts the rejected games list file (code/rejected.txt) removing duplicates.
    """
    # sort rejected games list file
    sort_text_file(c.rejected_file, 'rejected games list', task)


def clean_backlog(database: Database, task: Task) -> None:
    """
    Goes through the backlog (code/backlog.txt), removes the URLs that are now in an entry (or in the rejected list),
    then sorts and removes duplicates.
    """
    # get urls from entries
    included_urls = osg.all_urls(database.entries)
    included_urls = list(included_urls.keys())  # only need the URLs here

    # get urls from rejected file
    text = utils.read_text(c.rejected_file)
    regex = re.compile(r"\((http.*?)\)", re.MULTILINE)
    matches = regex.findall(text)
    rejected_urls = []
    for match in matches:
        urls = match.split(',')
        urls = [x.strip() for x in urls]
        rejected_urls.extend(urls)
    included_urls.extend(rejected_urls)

    # those that only have a web archive version, also get the original version
    more_urls = []
    for url in included_urls:
        if url.startswith('https://web.archive.org/web'):
            # print(url) # sometimes the http is missing in archive links (would need proper parsing)
            url = url[url.index('http', 5):]
            more_urls.append(url)
    included_urls.extend(more_urls)

    # now we strip the urls
    stripped_urls = [utils.strip_url(x) for x in included_urls]
    stripped_urls = set(stripped_urls)  # removes duplicates for performance

    # read backlog and get urls from there
    text = utils.read_text(c.backlog_file)
    text = text.split('\n')

    # remove those that are in stripped_game_urls
    text = [x for x in text if utils.strip_url(x) not in stripped_urls]

    # remove duplicates and sort
    text = sorted(list(set(text)), key=str.casefold)
    task.log(f'backlog contains {len(text)} items')

    # join and save again
    text = '\n'.join(text)
    utils.write_text(c.backlog_file, text)

    task.log('backlog cleaned')


def collect_external_links() -> dict[str, set]:
    """
    Collects all http(s) links of the entry files on disk (the whole content, including notes and comments) and
    adapts them to URLs that can be requested (e.g. repository URLs to their web pages).

    Returns a dict mapping each URL to the set of entry files it was found in (see osgl.links.check_urls).
    """
    urls = {}
    for entry, _, content in osg.entry_iterator():
        # the whole content (including notes and comments), only http(s) links can be checked
        for url in osg.extract_urls(content):
            if links.is_ignored(url):
                continue

            # ignore bzr.sourceforge, no web address found
            if 'bzr.sourceforge.net/bzrroot/' in url:
                continue

            # add "/" at the end
            if any((url.startswith(x) for x in (
            'https://anongit.freedesktop.org/git', 'https://git.savannah.gnu.org/git/',
            'https://git.savannah.nongnu.org/git/', 'https://git.artsoft.org/'))):
                url += '/'

            if url.startswith('https://bitbucket.org/') and url.endswith('.git'):
                url = url[:-4] + '/commits/'
            if url.startswith('https://svn.code.sf.net/p/'):
                url = 'http' + url[5:] + '/'
            if url.startswith('http://cvs.savannah.nongnu.org:/sources/'):
                url = 'http://cvs.savannah.nongnu.org/viewvc/' + url[40:] + '/'
            if url.startswith('http://cvs.savannah.gnu.org:/sources/'):
                url = 'http://cvs.savannah.gnu.org/viewvc/' + url[37:] + '/'

            # generally ".git" at the end is not working well, except sometimes it actually does
            if url.endswith('.git') and not any((url.startswith(x) for x in (
            'https://repo.or.cz', 'https://git.tuxfamily.org'))):
                url = url[:-4]

            urls.setdefault(url, set()).add(entry)
    return urls


def check_external_links(database: Database, task: Task) -> None:
    """
    Checks all external links it can find in the entry files for validity. Reports those with non OK HTTP responses,
    redirects or exceptions. Does only need to be run from time to time, takes quite long (can be cancelled).

    The request and report logic is shared with the developer homepage check (osgl.links), here the links are only
    collected from the entry files on disk and adapted to URLs that can be requested (see collect_external_links).
    """
    links.check_urls(collect_external_links(), 'external links', task.log, task.cancel_requested, task.progress)


def check_wikipedia_links(database: Database, task: Task) -> None:
    """
    Checks the Wikipedia links in the Media field of the entries with the Wikipedia API and reports missing
    articles, invalid titles, disambiguation pages, redirects (renamed or merged articles) and redirects to
    sections. Only reports, the entries need to be changed by hand. Can be cancelled.
    """
    wikipedia.report(links.collect_urls(database.entries, 'Media', name_field='Title'), task.log,
                     task.cancel_requested, task.progress)
    task.log('Wikipedia links checked')


# the actions for the maintenance app
ACTIONS = [
    Action('Check template leftovers', GROUP_ENTRIES, check_template_leftovers, needs_saved=(ENTRIES,)),
    Action('Check inconsistencies (writes report)', GROUP_ENTRIES, check_inconsistencies, needs=(ENTRIES,)),
    Action('Sort rejected list', GROUP_ENTRIES, clean_rejected,
           confirm='Sort code/rejected.txt and remove duplicate lines?'),
    Action('Clean backlog', GROUP_ENTRIES, clean_backlog, needs=(ENTRIES,),
           confirm='Remove the URLs of the entries and the rejected list from code/backlog.txt and sort it?'),
    Action('Check external links of entries', GROUP_ONLINE, check_external_links, needs_saved=(ENTRIES,)),
    Action('Check Wikipedia links of entries', GROUP_ONLINE, check_wikipedia_links, needs=(ENTRIES,)),
]
