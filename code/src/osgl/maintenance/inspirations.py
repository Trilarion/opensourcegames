"""
Maintenance of inspirations.md and synchronization with the inspirations in the entries.
"""

# TODO search fandom
# TODO which inspirations have wikipedia entries with open source games category but aren't included
# TODO if update included entries are included, update entries with media too
# TODO series always with lowercase

import re
import time
from urllib.parse import unquote
from osgl import osg, ui, links
from osgl.external import wikipedia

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


class InspirationMaintainer:
    """
    Maintains inspiration information and validates consistency with entries.
    """

    def __init__(self):
        self.inspirations = None
        self.entries = None
        self.wikipedia_results = None  # results of the last online check of the Wikipedia links

    def read_inspirations(self):
        """
        Read stored inspirations.
        """
        self.inspirations = osg.read_inspirations()
        print(f'{len(self.inspirations)} inspirations read')

    def write_inspirations(self):
        """
        Write inspirations to file.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        osg.write_inspirations(self.inspirations)
        print('inspirations written')

    def check_for_duplicates(self):
        """
        Check for inspiration names that sound similar (using a name similarity measure).
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        start_time = time.process_time()
        inspiration_names = list(self.inspirations.keys())
        for index, name in enumerate(inspiration_names):
            for other_name in inspiration_names[index + 1:]:
                if any((name.startswith(x) and other_name.startswith(x) for x in valid_duplicates)):
                    continue
                if osg.name_similarity(str.casefold(name), str.casefold(other_name)) > 0.9:
                    print(f' {name} - {other_name} is similar')
        print(f'duplicates checked took {time.process_time() - start_time:.1f}s')

    def check_for_ambiguous_names(self):
        """
        Report inspirations whose Wikipedia link disambiguates the game by a release year that is not part of the name
        (see find_year_mismatches). Either add the year to the name or correct the link.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        mismatches = find_year_mismatches(self.inspirations)
        for name, url, year in mismatches:
            print(f' {name}: year {year} not in name ({url})')
        print(f'ambiguous names checked ({len(mismatches)} found)')

    def check_for_orphans(self):
        """
        Check for inspirations without inspired entries.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        for inspiration in self.inspirations.values():
            if not inspiration['Inspired entries']:
                print(f" {inspiration['Name']} has no inspired entries")
        print('orphans checked')

    def check_for_missing_inspirations_in_entries(self):
        """
        Checks that all entries listed in the inspirations also list that inspiration as inspiration.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        if not self.entries:
            print('entries not yet loaded')
            return
        # loop over all inspirations
        for inspiration in self.inspirations.values():
            inspiration_name = inspiration['Name']
            # loop over all entry names stored in that inspiration
            for entry_name in inspiration['Inspired entries']:
                # get all these entries
                x = [x for x in self.entries if x['Title'] == entry_name]
                assert len(x) <= 1, f'{len(x)} entries found for inspiration "{inspiration_name}" with listed inspired entry "{entry_name}", expect exactly one.'
                if not x:
                    print(f'Entry "{entry_name}" listed in inspiration "{inspiration_name}" but this entry does not exist')
                else:
                    entry = x[0]
                    if 'Inspiration' not in entry or inspiration_name not in entry['Inspiration']:
                        print(f'Entry "{entry_name}" listed in inspiration "{inspiration_name}" but not listed in this entry')
        print('missed inspirations in entries checked')

    def check_media(self):
        """
        Report malformed media links and media links listed in several variants for each inspiration (see
        find_media_problems). Works offline, the URLs are not requested.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        malformed, duplicates = find_media_problems(self.inspirations)
        for name, url in malformed:
            print(f' {name}: malformed media link {url}')
        for name, group in duplicates:
            print(f" {name}: duplicate media links {', '.join(group)}")
        print(f'media links checked ({len(malformed)} malformed, {len(duplicates)} duplicates)')

    def check_media_online(self):
        """
        Request all media links of the inspirations and report those with non OK HTTP responses, redirects or
        exceptions. Uses the same request and report logic as the external link check of the entries (osgl.links).
        Takes a while, does only need to be run from time to time.

        Note: Wikipedia serves renamed articles (redirect pages) and disambiguation pages with status 200, so only
        missing articles are found for Wikipedia links.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        links.check_urls(links.collect_urls(self.inspirations.values(), 'Media'), 'inspiration media links')

    def check_wikipedia_links_online(self):
        """
        Check the Wikipedia media links of the inspirations with the Wikipedia API and report missing articles,
        invalid titles, disambiguation pages, redirects (renamed or merged articles) and redirects to sections.
        The results are kept for fix_wikipedia_redirects.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        urls = links.collect_urls(self.inspirations.values(), 'Media')
        self.wikipedia_results = wikipedia.report(urls)
        print('Wikipedia links checked')

    def fix_wikipedia_redirects(self):
        """
        Replace the Wikipedia media links that are plain redirects by the URL of the redirect target, using the
        results of the last online check of the Wikipedia links. Write the inspirations afterwards to keep the changes.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        if self.wikipedia_results is None:
            print('Wikipedia links not yet checked online')
            return
        fixed = fix_wikipedia_redirects(self.inspirations, self.wikipedia_results)
        for name, url, new_url in fixed:
            print(f' {name}: {url} -> {new_url}')
        self.wikipedia_results = None  # the links changed, check again before the next fix
        print(f'{len(fixed)} Wikipedia redirects fixed (write inspirations to keep the changes)')

    def check_for_wikipedia_links(self):
        """
        Check the inspirations that haven't yet have a Wikipedia link in their Media field by searching for them on Wikipedia.

        Inspirations that are themselves included as entries are skipped, their entries contain the media links.
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        if not self.entries:
            print('entries not yet loaded')
            return
        entry_titles = {entry['Title'] for entry in self.entries}
        for inspiration in self.inspirations.values():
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
                print(f'{name} : {url}')
        print('finished checking for Wikipedia links')

    def update_inspired_entries(self):
        """
        Rebuild inspiration-to-entries mapping from entry file definitions (single source of truth).
        """
        if not self.inspirations:
            print('inspirations not yet loaded')
            return
        if not self.entries:
            print('entries not yet loaded')
            return
        # loop over all inspirations and delete inspired entries
        for inspiration in self.inspirations.values():
            inspiration['Inspired entries'] = []
        # loop over all entries and add to inspirations of entry
        for entry in self.entries:
            entry_name = entry['Title']
            for inspiration in entry.get('Inspiration', []):
                if inspiration in self.inspirations:
                    self.inspirations[inspiration]['Inspired entries'].append(entry_name)
                else:
                    self.inspirations[inspiration] = {'Name': inspiration, 'Inspired entries': [entry_name]}
        print('inspired entries updated')

    def read_entries(self):
        """
        Load entries from the entries markdown files.
        """
        self.entries = osg.read_entries()
        print(f'{len(self.entries)} entries read')


def main():
    """
    Starts the interactive maintenance UI for the inspirations list.
    """

    m = InspirationMaintainer()

    actions = {
        'Read inspirations': m.read_inspirations,
        'Write inspirations': m.write_inspirations,
        'Check for duplicates': m.check_for_duplicates,
        'Check for ambiguous names': m.check_for_ambiguous_names,
        'Check for orphans': m.check_for_orphans,
        'Check for inspirations not listed': m.check_for_missing_inspirations_in_entries,
        'Check for wikipedia links': m.check_for_wikipedia_links,
        'Check media links': m.check_media,
        'Check media links online': m.check_media_online,
        'Check Wikipedia links online': m.check_wikipedia_links_online,
        'Fix Wikipedia redirects': m.fix_wikipedia_redirects,
        'Update inspirations from entries': m.update_inspired_entries,
        'Read entries': m.read_entries
    }

    ui.run_simple_button_app('Maintenance inspirations', actions)


if __name__ == "__main__":
    main()
