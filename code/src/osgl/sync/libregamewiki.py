"""
Synchronization with LibreGameWiki (https://libregamewiki.org, a MediaWiki about free/libre games).

Plain functions used by the maintenance action "LibreGameWiki: compare" (see osgl.maintenance.sync). The games are
the pages that use the infobox template {{Gameinfo}}; they are read through the MediaWiki API (wikitext, categories
and redirects, see list_game_pages and download_pages) and cached in code/lgw-import/pages.json. The core is
synchronize, which
- parses the infobox of every page (own small wikitext parser, see find_template, template_parameters and
  clean_value) and converts the values to our conventions (licenses, languages, platforms, see the mappings below),
- removes the ignored pages (LGW_IGNORED) and our rejected entries,
- matches the pages with our entries, first by name (page title with LGW_NAME_ALIASES, infobox title, redirects to the
  page), then by URL and by name key, a URL or name key match only counts if it is unique and our entry is not
  already matched by name with another page (otherwise it is reported as ambiguous or as sibling project),
- reports the differences of the fields of matched entries without the differences configured as noise (see the
  comparison configuration below) and the pages of matched entries that our entries do not link yet,
- lists the pages we do not have as candidates for new entries, excluded ones with the reason (see
  exclusion_reason), and possible matches by similar names.
The report is written to code/libregamewiki_report.txt for manual review. No entries are created yet.

Mapping LibreGameWiki infobox -> ours

title (or page title) -> Title (LGW_NAME_ALIASES)
link homepage -> Home
scm (checkout command), link scmweb -> Code repository
code license(s) -> Code license (our_license, unversioned GPL and LGPL become GPL-? and LGPL-?)
media license(s) -> Assets license (our_license)
language(s) -> Code language (our_languages)
platform(s) -> Platform (PLATFORMS_MAP)
engine(s), library/libraries -> Code dependency
developer(s) -> Developer
release date iso -> State (only compared with our inactive year)
genre(s), categories -> Keyword (not used yet)
link project, link tracker, link forum, ...: project is used for matching only
"""

import datetime
import json
import re
import urllib.parse
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import requests

from osgl import constants as c, utils as u, osg
from osgl.sync import new_entries as ne, repositories

API_URL = 'https://libregamewiki.org/api.php'
PAGE_URL = 'https://libregamewiki.org/'
INFOBOX = 'Gameinfo'
USER_AGENT = 'Mozilla/5.0 (compatible; open source games list synchronization)'
TIMEOUT = 60  # seconds for an API request
BATCH_SIZE = 50  # pages per API request (the maximum of the API for normal users)
SOURCE = 'lgw'  # name of the source in the differences (see new_entries.directed_differences)

# mapping from their names (page titles) to our names (means that likely the names should change on LGW)
LGW_NAME_ALIASES: dict[str, str] = {
    'Eat the Whistle': 'Eat The Whistle', 'Scorched 3D': 'Scorched3D',
    'Blob Wars Episode 1 : Metal Blob Solid': 'Blobwars: Metal Blob Solid', 'Adventure': 'Colossal Cave Adventure',
    'Liquid War 6': 'Liquid War', 'Gusanos': 'GUSANOS', 'Corewars': 'Core War', 'FLARE': 'Flare',
    'Vitetris': 'vitetris', 'Powder Toy': 'The Powder Toy', 'Asylum': 'SDL Asylum', 'Atanks': 'Atomic Tanks',
    'HeXon': 'heXon', 'Unnethack': 'UnNetHack', 'Nova Pinball': 'NOVA PINBALL', 'Jump n Bump': "Jump'n'Bump",
    "Jump 'n Bump": "Jump'n'Bump", 'Blades of Exile': 'Classic Blades of Exile', 'Colobot': 'Colobot: Gold Edition',
    'Dead Justice': 'Cat Mother Dead Justice', 'FreeDink': 'GNU FreeDink', 'FRaBs': 'fRaBs',
    'Harmonist': 'Harmonist: Dayoriah Clan Infiltration', 'Iris2 3D Client - for Ultima Online': 'Iris2',
    'Java Classic Role Playing Game': 'jClassicRPG', 'Osgg': 'OldSkool Gravity Game', 'PyRacerz': 'pyRacerz',
    'Starfighter': 'Project: Starfighter', 'TORCS': 'TORCS, The Open Racing Car Simulator', 'Vertigo (game)': 'Vertigo',
    'XInvaders3D': 'XInvaders 3D', 'LambdaRogue': 'LambdaRogue: The Book of Stars', 'Maniadrive': 'ManiaDrive',
    'Story of Seasons': "Greentwip's Harvest Moon", 'TinyTris': 'Tiny Tris', 'Which Way Is Up': 'Which Way Is Up?',
    'CannonSmash': 'Cannon Smash', 'UFO:Alien Invasion': 'UFO: Alien Invasion'}

# ignored LGW pages by page title, with the reason, in addition to our rejected entries and the excluded categories
_LEGACY = 'ignored (legacy list)'
LGW_IGNORED: dict[str, str] = {name: _LEGACY for name in (
    'Hetris', '8 Kingdoms', 'Antigravitaattori', 'Arena of Honour', 'Arkhart', 'Ascent of Justice', 'Balazar III',
    'Balder3D', 'Barbie Seahorse Adventures', 'Barrage', 'Gnome Batalla Naval', 'Blocks', 'Brickshooter', 'Bweakfwu',
    'Cheese Boys', 'Clippers', 'Codewars', 'CRAFT: The Vicious Vikings', 'DQM', 'EmMines', 'Eskimo-run', 'Farlands',
    'Feuerkraft', 'Fight or Perish', 'Flatland', 'Forest patrol', 'Flare: Empyrean Campaign', 'Free Reign',
    'GalaxyMage', 'Gloss', 'GRUB Invaders', 'Howitzer Skirmish', 'Imperium: Sticks', 'Interstate Outlaws',
    'GNOME Games', 'KDE Games', 'LegacyClone', 'Memonix', 'Ninjapix', 'Neverputt', 'Militia Defense', 'Sudoku86',
    'Look Around the Corner', 'GPSFish', 'Terminal Overload release history', 'Scions of Darkness', 'Sedtris',
    'SilChess', 'SSTPong', 'Tesseract Trainer', 'TunnelWars', 'The Fortress', 'Tunnel')}

# pages in these categories are no candidates for new entries (they are still matched and compared)
EXCLUDED_CATEGORIES: dict[str, str] = {
    'Articles flagged for deletion': 'flagged for deletion on LGW',
    'Articles flagged for deletion review': 'flagged for deletion review on LGW',
    'Asset replacements': 'asset replacement, not a game',
    'Games with unknown source code license': 'unknown source code license on LGW'}
# game jam and competition entries, candidates only with the option include_game_jams
GAME_JAM_CATEGORIES: tuple[str, ...] = ('LibreJam entries', 'Games made for competitions')
# games for the Luanti engine, candidates only with the option include_luanti
LUANTI_CATEGORY = 'Luanti games'

# parameters of the infobox with the same meaning (singular and plural): name used here -> names in the infobox
INFOBOX_PARAMETERS: dict[str, tuple[str, ...]] = {
    'code license': ('code license', 'code licenses'), 'media license': ('media license', 'media licenses'),
    'language': ('language', 'languages'), 'platform': ('platform', 'platforms'), 'engine': ('engine', 'engines'),
    'library': ('library', 'libraries'), 'developer': ('developer', 'developers'), 'genre': ('genre', 'genres')}

# licenses with a spelling that the rules of our_license do not cover (case-folded, after clean_value) -> ours
LICENSES_MAP: dict[str, str] = {
    'expat': 'MIT', 'expat license': 'MIT', 'mit/expat': 'MIT', 'x11': 'MIT', 'pd': 'Public domain',
    'cc zero': 'CC0', 'boost': 'BSL-1.0', 'boost software license': 'BSL-1.0',
    'nethack general public license': 'NetHack General Public License', 'ngpl': 'NetHack General Public License',
    'free art license': 'FAL', 'fal': 'FAL', 'ofl': 'OFL', 'sil open font license': 'OFL', 'gfdl': 'GFDL',
    'no media': 'no media', '(no media)': 'no media', 'no media?': 'no media'}

# license values that carry no information and are ignored (case-folded)
IGNORED_LICENSES: set[str] = {'various', 'unknown', '?', 'none', 'n/a', 'see below'}

# platforms (case-folded, templates by their name) -> ours (see c.valid_platforms)
PLATFORMS_MAP: dict[str, str] = {
    'linux': 'Linux', 'gnu/linux': 'Linux', 'windows': 'Windows', 'microsoft windows': 'Windows', 'win': 'Windows',
    'mac': 'macOS', 'macos': 'macOS', 'mac os x': 'macOS', 'os x': 'macOS', 'osx': 'macOS', 'android': 'Android',
    'ios': 'iOS', 'web': 'Web', 'browser': 'Web', 'browser game': 'Web', 'html5': 'Web'}
# platforms without counterpart with us (case-folded), not reported as unmapped
IGNORED_PLATFORMS: set[str] = {
    'dos', 'freebsd', 'openbsd', 'netbsd', 'bsd', 'haiku', 'unix', 'posix', 'os/2', 'symbian', 'gp2x', 'gcw-zero',
    'atari', 'amiga', 'steam', 'sdl', 'mingw', 'emacs', 'java applet', 'pandora', 'maemo', 'solaris', 'beos',
    'raspberry pi', 'wii', 'psp', 'nintendo ds', 'dreamcast'}

# languages of LGW -> ours (applied before repositories.LANGUAGE_ALIASES)
LANGUAGE_ALIASES: dict[str, str] = {
    'Gambas': 'Basic', 'Gambas 3.x': 'Basic', 'Free Pascal': 'Pascal', 'FreePascal': 'Pascal', 'Delphi': 'Pascal',
    'Python 3': 'Python', 'Python 2': 'Python', 'lua': 'Lua', 'LUA': 'Lua', 'C99': 'C', 'ECMAScript': 'JavaScript',
    'Javascript': 'JavaScript', 'BlitzBasic': 'Basic', 'FreeBASIC': 'Basic', 'Common Lisp': 'Lisp'}
# languages that are no programming languages for us (markup, data formats, natural languages), not reported
IGNORED_LANGUAGES: set[str] = {'HTML', 'HTML5', 'XML', 'CSS', 'English', 'WML', 'GLSL', 'JSON', 'YAML', 'SQL'}

# aliases of code dependencies (case-folded) for comparing, versions of a dependency are regarded as the same
DEPENDENCY_ALIASES: dict[str, str] = {
    'sdl2': 'sdl', 'sdl 2': 'sdl', 'sdl1': 'sdl', 'sdl 1.2': 'sdl', 'simple directmedia layer': 'sdl', 'qt4': 'qt',
    'qt5': 'qt', 'qt6': 'qt', 'qt 4': 'qt', 'qt 5': 'qt', 'allegro 4': 'allegro', 'allegro 5': 'allegro',
    'allegro4': 'allegro', 'allegro5': 'allegro', 'love': 'löve', 'love2d': 'löve', 'irrlicht engine': 'irrlicht',
    'godot engine': 'godot', 'gtk+': 'gtk', 'gtk2': 'gtk', 'gtk3': 'gtk', 'sfml2': 'sfml', 'luanti': 'minetest'}


# Comparison configuration: which differences are noise and not reported. Only differences that are reported are
# counted in the summary of the report, so the summary shows which values could be added here.

# values that are not compared at all (after the conversions above, dependencies case-folded with aliases)
IGNORED_VALUES: dict[str, set[str]] = {
    'code license': {'Custom', '?'},
    'assets license': {'Custom', '?'},
    # low level graphics/system APIs, we usually do not list them as code dependency
    'code dependency': {'opengl', 'openal', 'glut', 'glew', 'directx', 'vulkan', 'boost', 'zlib', 'libpng'},
}

# reported directions of the differences per compared field (see new_entries.directed_differences): 'lgw' reports
# values only LGW has while we have other values, 'missing' values LGW has while we have none, 'us' values only we
# have
REPORTED_DIRECTIONS: dict[str, set[str]] = {
    'code license': {SOURCE, 'missing', 'us'},
    'assets license': {SOURCE, 'missing'},  # our assets licenses are often more detailed
    'code language': {SOURCE},  # we often list secondary languages
    'platform': {SOURCE, 'missing'},  # LGW often lists only some platforms
    'code dependency': {SOURCE, 'missing'},  # we list dependencies selectively
    'home': {SOURCE},  # which home page is the main one is a matter of taste
    'repo': {SOURCE, 'missing', 'us'},
    'developer': {'missing'},  # the names follow different conventions
}

# known differences of single entries that are accepted and not reported anymore (our title -> compared fields)
IGNORED_DIFFERENCES: dict[str, set[str]] = {}

# minimal similarity of names for possible matches (see similar_names)
SIMILARITY_THRESHOLD = 0.8
# minimal length of a name key that is the beginning of another name key for a possible match
MINIMAL_PREFIX_LENGTH = 5


@dataclass
class Game:
    """
    A game of LGW: a page with the infobox, its values converted to our conventions (see parse_page).

    title: the page title
    name: the name compared with our titles (page title with LGW_NAME_ALIASES applied)
    url: the URL of the page
    has_infobox: whether the infobox was found and parsed
    infobox_title, redirects: other names of the game (title in the infobox, pages that redirect to the page)
    categories: the categories of the page (without "Category:")
    homepage, scm, scm_web, project: URLs of the infobox (empty if not given), scm is taken from the checkout command
    code_licenses, media_licenses, languages, platforms: values converted to ours
    engines, libraries, developers, genres: values of the infobox (cleaned)
    release_date: date of the latest release (ISO, "release date iso"), empty if not given
    unmapped: field -> values that could not be converted to ours (for the report)
    """
    title: str
    name: str
    url: str
    has_infobox: bool = True
    infobox_title: str = ''
    redirects: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    homepage: str = ''
    scm: str = ''
    scm_web: str = ''
    project: str = ''
    code_licenses: list[str] = field(default_factory=list)
    media_licenses: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    platforms: list[str] = field(default_factory=list)
    engines: list[str] = field(default_factory=list)
    libraries: list[str] = field(default_factory=list)
    developers: list[str] = field(default_factory=list)
    genres: list[str] = field(default_factory=list)
    release_date: str = ''
    unmapped: dict[str, list[str]] = field(default_factory=dict)

    def names(self) -> list[str]:
        """
        All names of the game without duplicates: the name, the infobox title, the page title and the redirects.
        """
        names = [self.name, self.infobox_title, self.title] + self.redirects
        return list(dict.fromkeys(x for x in names if x))

    def urls(self) -> list[str]:
        """
        The URLs of the game for matching: homepage, repositories and project page.
        """
        return [x for x in (self.homepage, self.scm, self.scm_web, self.project) if x]

    def repos(self) -> list[str]:
        """
        The repositories of the game (checkout URL and web view), the same repository only once (see url_key).
        """
        repos = {}
        for repo in (self.scm, self.scm_web):
            if repo:
                repos.setdefault(ne.url_key(repo), repo)
        return list(repos.values())


def page_url(title: str) -> str:
    """
    Returns the URL of a page of LGW.
    """
    return PAGE_URL + urllib.parse.quote(title.replace(' ', '_'), safe=":/()'!,*@$;")


# Download


def fetch_json(params: dict[str, str]) -> dict:
    """
    Sends a request to the MediaWiki API of LGW (JSON, format version 2) and returns the answer.

    :raises RuntimeError: if the request fails or the API returns an error
    """
    params = dict(params, format='json', formatversion='2')
    try:
        response = requests.post(API_URL, data=params, headers={'User-Agent': USER_AGENT}, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise RuntimeError(f'Cannot reach {API_URL}: {e}') from e
    if response.status_code != requests.codes.ok:
        raise RuntimeError(f'Request to {API_URL} failed: HTTP status {response.status_code}')
    answer = response.json()
    if 'error' in answer:
        raise RuntimeError(f"Request to {API_URL} failed: {answer['error'].get('info', answer['error'])}")
    return answer


def list_game_pages(fetch: Callable[[dict[str, str]], dict] = fetch_json) -> list[dict]:
    """
    Lists the games of LGW: the articles that use the infobox template (more complete than the category Games).

    :param fetch: sends an API request (see fetch_json, replaceable in tests)
    :return: list of {'pageid': ..., 'title': ...}
    """
    params = {'action': 'query', 'list': 'embeddedin', 'eititle': f'Template:{INFOBOX}', 'einamespace': '0',
              'eilimit': 'max'}
    pages = []
    continuation = {}
    while True:
        answer = fetch(params | continuation)
        pages += [{'pageid': x['pageid'], 'title': x['title']} for x in answer['query']['embeddedin']]
        if 'continue' not in answer:
            return pages
        continuation = answer['continue']


def _merge_pages(pages: dict[int, dict], answer_pages: list[dict]) -> None:
    """
    Merges the pages of an answer of a query with properties into the pages collected so far (a continued query
    returns further parts of the property lists).
    """
    for answer_page in answer_pages:
        page = pages.setdefault(answer_page['pageid'], {'pageid': answer_page['pageid'], 'title': answer_page['title'],
                                                        'categories': [], 'redirects': []})
        for revision in answer_page.get('revisions', []):
            page['revid'] = revision['revid']
            page['timestamp'] = revision['timestamp']
            page['wikitext'] = revision['slots']['main']['content']
        page['categories'] += [x['title'].removeprefix('Category:') for x in answer_page.get('categories', [])]
        page['redirects'] += [x['title'] for x in answer_page.get('redirects', [])]


def download_pages(pages: list[dict], fetch: Callable[[dict[str, str]], dict] = fetch_json,
                   wants_cancel: Callable[[], bool] = lambda: False,
                   progress: Callable[[int, int], None] = lambda done, total: None) -> dict[str, dict] | None:
    """
    Downloads the wikitext, categories and redirects of pages in batches (see BATCH_SIZE), following the
    continuations of the API (the lists of categories and redirects are limited per request).

    :param pages: the pages (see list_game_pages)
    :param fetch: sends an API request (see fetch_json)
    :param wants_cancel: checked before each batch, the download stops if it returns True
    :param progress: receives the progress (done, total pages)
    :return: page title -> {'pageid', 'title', 'revid', 'timestamp', 'wikitext', 'categories', 'redirects'}, None if
        cancelled
    """
    downloaded: dict[int, dict] = {}
    for start in range(0, len(pages), BATCH_SIZE):
        if wants_cancel():
            return None
        batch = pages[start:start + BATCH_SIZE]
        params = {'action': 'query', 'pageids': '|'.join(str(x['pageid']) for x in batch),
                  'prop': 'revisions|categories|redirects', 'rvprop': 'content|ids|timestamp', 'rvslots': 'main',
                  'cllimit': 'max', 'clshow': '!hidden', 'rdlimit': 'max', 'rdnamespace': '0'}
        continuation = {}
        while True:
            answer = fetch(params | continuation)
            _merge_pages(downloaded, answer['query'].get('pages', []))
            if 'continue' not in answer:
                break
            continuation = answer['continue']
        progress(min(start + BATCH_SIZE, len(pages)), len(pages))
    return {page['title']: page for page in downloaded.values()}


def read_cache() -> tuple[str, dict[str, dict]] | None:
    """
    Reads the downloaded pages from the cache (c.lgw_cache_file).

    :return: tuple (date of the download, pages as returned by download_pages), None if there is no cache
    """
    if not c.lgw_cache_file.is_file():
        return None
    cache = json.loads(u.read_text(c.lgw_cache_file))
    return cache['downloaded'], cache['pages']


def write_cache(pages: dict[str, dict], today: datetime.date | None = None) -> None:
    """
    Writes the downloaded pages to the cache (c.lgw_cache_file) with the date of the download.
    """
    today = today or datetime.date.today()
    c.lgw_cache_file.parent.mkdir(parents=True, exist_ok=True)
    u.write_text(c.lgw_cache_file, json.dumps({'downloaded': today.isoformat(), 'pages': pages}, ensure_ascii=False,
                                              indent=1))


# Parsing of the wikitext


def _closing_position(text: str, start: int) -> int | None:
    """
    Returns the position after the end of the template or link that starts at start ("{{" or "[["), counting the
    nesting of templates and links; None if it is not closed.
    """
    depth = 0
    position = start
    while position < len(text):
        two = text[position:position + 2]
        if two in ('{{', '[['):
            depth += 1
            position += 2
        elif two in ('}}', ']]'):
            depth -= 1
            position += 2
            if depth == 0:
                return position
        else:
            position += 1
    return None


def find_template(text: str, name: str) -> str | None:
    """
    Finds the first use of a template in wikitext and returns its content (between "{{" and "}}", starting with the
    name), nested templates and links included.

    :param name: the name of the template (the first letter is case-insensitive, like in MediaWiki)
    :return: the content or None if the template is not used
    """
    pattern = r'\{\{\s*[' + re.escape(name[0].upper() + name[0].lower()) + ']' + re.escape(name[1:]) + r'\s*[|}]'
    match = re.search(pattern, text)
    if not match:
        return None
    end = _closing_position(text, match.start())
    return text[match.start() + 2:] if end is None else text[match.start() + 2:end - 2]


def template_parameters(content: str) -> dict[str, str]:
    """
    Returns the named parameters of the content of a template (see find_template): split at "|" outside of nested
    templates and links, name and value stripped, parameters without value or without name are dropped.

    :return: parameter name (case-folded) -> value (raw wikitext)
    """
    parts = []
    depth = 0
    current = []
    position = 0
    while position < len(content):
        two = content[position:position + 2]
        if two in ('{{', '[['):
            depth += 1
            current.append(two)
            position += 2
        elif two in ('}}', ']]'):
            depth -= 1
            current.append(two)
            position += 2
        elif content[position] == '|' and depth == 0:
            parts.append(''.join(current))
            current = []
            position += 1
        else:
            current.append(content[position])
            position += 1
    parts.append(''.join(current))
    parameters = {}
    for part in parts[1:]:  # the first part is the name of the template
        name, separator, value = part.partition('=')
        name = name.strip().casefold()
        value = value.strip()
        if separator and name and value:
            parameters[name] = value
    return parameters


def _category_name(target: str) -> str | None:
    """
    Returns the name of a category link target without " games" ("Category:C++ games" gives "C++"), None if the
    target is not a category.
    """
    target = target.strip().lstrip(':')
    if not target.casefold().startswith('category:'):
        return None
    name = target[len('category:'):].strip()
    return name[:-len(' games')] if name.casefold().endswith(' games') else name


def clean_value(value: str, prefer_category: bool = False) -> str:
    """
    Converts the wikitext of an infobox value to plain text: references, comments and templates removed (except
    the platform templates, see platform_items), line breaks become commas, links become their text.

    :param prefer_category: if True, a link to a category gives the name of the category instead of the text of the
        link ("[[:Category:C++ games|C++]]" gives "C++" either way, but the category names are normalized)
    """
    value = re.sub(r'<!--.*?(-->|$)', '', value, flags=re.S)
    value = re.sub(r'<ref[^>/]*/>', '', value)
    value = re.sub(r'<ref[^>]*>.*?(</ref>|$)', '', value, flags=re.S)
    value = re.sub(r'<br\s*/?>', ', ', value, flags=re.I)
    value = re.sub(r'<[^>]+>', '', value)

    # remove templates (from the inside)
    while True:
        changed = re.sub(r'\{\{[^{}]*\}\}', '', value)
        if changed == value:
            break
        value = changed

    def link(match: re.Match) -> str:
        """
        Text of an internal link (or the category name).
        """
        target, _, text = match.group(1).partition('|')
        category = _category_name(target)
        if category is not None and (prefer_category or not text):
            return category
        return text or target.lstrip(':')

    value = re.sub(r'\[\[([^\[\]]*)\]\]', link, value)
    value = re.sub(r'\[(?:https?|ftp|svn|git)://[^\s\]]+\s+([^\]]*)\]', r'\1', value)
    value = re.sub(r"'{2,}", '', value)
    value = value.replace('&nbsp;', ' ')
    return re.sub(r'\s+', ' ', value).strip(' ,;')


def split_items(text: str, separators: str = r',|;') -> list[str]:
    """
    Splits a cleaned value into items, stripped, without empty items and duplicates.

    :param separators: regular expression of the separators
    """
    items = [x.strip(' .') for x in re.split(separators, text)]
    return list(dict.fromkeys(x for x in items if x))


def urls_in(value: str) -> list[str]:
    """
    Returns the URLs in the wikitext of a value (also in external links).
    """
    return re.findall(r'(?:https?|svn|git|hg)://[^\s|\]}<>"]+', value)


def scm_url(value: str) -> str:
    """
    Returns the repository URL of the scm value of the infobox, a checkout command ("git clone URL --branch x",
    "svn checkout URL", "hg clone URL") or a URL. Downloads of archives are not repositories.

    :return: the URL, empty if there is none
    """
    for url in urls_in(value):
        url = url.rstrip('.,;')
        if '/files/' in url or url.endswith(('.zip', '.tar.gz', '.tgz', '.tar.bz2', '.tar.xz', '.7z')):
            continue
        return url
    return ''


def our_license(text: str) -> str | None:
    """
    Converts a license of LGW to ours (spelling of c.known_licenses, for assets licenses also the usual spellings of
    our entries like "CC-BY-SA-3.0", "CC-BY", "FAL" or "no media"). Unversioned GPL and LGPL become GPL-? and LGPL-?
    (the version must be chosen manually), "or later" is dropped.

    :return: our license or None if the license is unknown or carries no information (see IGNORED_LICENSES)
    """
    text = re.sub(r'\s+', ' ', text.strip(' "\'.')).strip()
    key = text.casefold()
    if not key or key in IGNORED_LICENSES:
        return None
    if key in LICENSES_MAP:
        return LICENSES_MAP[key]
    key = re.sub(r'\b(licen[sc]e|the|gnu|version|only)\b', ' ', key)
    key = re.sub(r'\s+', ' ', key).strip()
    version_match = re.search(r'v?\s?\.?\s?(\d(?:\.\d)?)', key)
    version = version_match.group(1) if version_match else ''

    # creative commons
    if re.match(r'(cc|creative commons)\b', key):
        if re.search(r'\b(cc0|zero)\b', key) or key in ('cc-0', 'cc 0'):
            return 'CC0'
        parts = ['BY']
        if re.search(r'\bnc\b|noncommercial|non-commercial', key):
            parts.append('NC')
        if re.search(r'\bsa\b|share-?alike', key):
            parts.append('SA')
        if re.search(r'\bnd\b|noderiv', key):
            parts.append('ND')
        if not re.search(r'\bby\b|attribution', key):
            return None
        name = 'CC-' + '-'.join(parts)
        return f'{name}-{version}' if version else name
    if key in ('cc0', 'cc-0', 'cc 0'):
        return 'CC0'

    # (L/A)GPL
    family = None
    if re.search(r'\bagpl|affero', key):
        family = 'AGPL'
    elif re.search(r'\blgpl|lesser general public|library general public', key):
        family = 'LGPL'
    elif re.search(r'\bgpl|general public', key):
        family = 'GPL'
    if family:
        if family == 'AGPL':
            return 'AGPL-3.0' if version in ('', '3', '3.0') else None
        if family == 'LGPL':
            return {'2': 'LGPL-2.0', '2.0': 'LGPL-2.0', '2.1': 'LGPL-2.1', '3': 'LGPL-3.0', '3.0': 'LGPL-3.0'}.get(
                version, 'LGPL-?' if not version else None)
        return {'2': 'GPL-2.0', '2.0': 'GPL-2.0', '3': 'GPL-3.0', '3.0': 'GPL-3.0'}.get(
            version, 'GPL-?' if not version else None)

    # others
    if re.match(r'mit\b', key):
        return 'MIT'
    if 'bsd' in key:
        if re.search(r'modified|3-clause|three-clause|new|revised|3 clause', key):
            return '3-clause BSD'
        if re.search(r'2-clause|two-clause|simplified|freebsd|2 clause', key):
            return '2-clause BSD'
        if re.search(r'original|4-clause|four-clause|4 clause', key):
            return '4-clause BSD'
        return 'BSD'
    if key.startswith('zlib'):
        return 'zlib'
    if key.startswith('apache'):
        return 'Apache-2.0' if version in ('', '2', '2.0') else None
    if key.startswith(('mpl', 'mozilla public')):
        return {'2': 'MPL-2.0', '2.0': 'MPL-2.0', '1.1': 'MPL-1.1'}.get(version)
    if key.startswith('artistic'):
        return 'Artistic License-2.0' if version.startswith('2') else 'Artistic License-1.0'
    if key in ('public domain', 'pd'):
        return 'Public domain'
    for name in ('ISC', 'WTFPL', 'Unlicense'):
        if key in (name.casefold(), 'the ' + name.casefold()):
            return name
    return None


def license_matches(their_license: str, our_license_: str) -> bool:
    """
    Tests if a license of LGW (converted, see our_license) corresponds to one of ours: equal, or one side is less
    specific (an unversioned license like GPL-?, CC-BY-SA or BSD matches the versioned variants).
    """
    if their_license == our_license_:
        return True
    for less, more in ((their_license, our_license_), (our_license_, their_license)):
        base = less.removesuffix('-?')
        if more.startswith(base + '-') and more[len(base) + 1:][:1].isdigit():
            return True
        if less == 'BSD' and more.endswith('-clause BSD'):
            return True
    return False


def our_languages(items: Iterable[str]) -> tuple[list[str], list[str]]:
    """
    Converts languages of LGW to ours (LANGUAGE_ALIASES, repositories.LANGUAGE_ALIASES, c.known_languages, case
    insensitive). Remarks in parentheses ("Haskell (game server)") are dropped.

    :return: tuple (our languages, languages that are not known to us)
    """
    known = {x.casefold(): x for x in c.known_languages}
    ignored = {x.casefold() for x in IGNORED_LANGUAGES}
    ours = []
    unknown = []
    for item in items:
        language = re.sub(r'\([^)]*\)', '', item).strip()
        language = LANGUAGE_ALIASES.get(language, language)
        language = repositories.LANGUAGE_ALIASES.get(language, language)
        if language.casefold() in ignored or not language:
            continue
        if language.casefold() in known:
            if known[language.casefold()] not in ours:
                ours.append(known[language.casefold()])
        else:
            unknown.append(item)
    return ours, unknown


def platform_items(value: str) -> tuple[list[str], list[str]]:
    """
    Converts the platform value of the infobox (templates like {{Linux}} and text) to our platforms.

    :return: tuple (our platforms in our order, platforms that are not known (not in PLATFORMS_MAP or
        IGNORED_PLATFORMS))
    """
    value = re.sub(r'<!--.*?(-->|$)', '', value, flags=re.S)
    names = re.findall(r'\{\{\s*([^{}|]+?)\s*\}\}', value)
    names += split_items(clean_value(value), r',|;|\band\b|\s-\s')
    platforms = set()
    unknown = []
    for name in names:
        key = re.sub(r'\([^)]*\)', '', name).strip().casefold()
        if key in PLATFORMS_MAP:
            platforms.add(PLATFORMS_MAP[key])
        elif key and key not in IGNORED_PLATFORMS:
            unknown.append(name)
    return [x for x in c.valid_platforms if x in platforms], unknown


def _infobox_value(parameters: dict[str, str], name: str) -> str:
    """
    Returns the value of an infobox parameter, its singular and plural names joined (see INFOBOX_PARAMETERS).
    """
    names = INFOBOX_PARAMETERS.get(name, (name,))
    return ', '.join(parameters[x] for x in names if x in parameters)


def parse_page(page: dict) -> Game:
    """
    Parses a downloaded page (see download_pages): the infobox values converted to our conventions.

    :return: the game (has_infobox is False if the infobox is not found)
    """
    title = page['title']
    game = Game(title=title, name=LGW_NAME_ALIASES.get(title, title), url=page_url(title),
                redirects=list(page.get('redirects', [])), categories=list(page.get('categories', [])))
    content = find_template(page.get('wikitext', ''), INFOBOX)
    if content is None:
        game.has_infobox = False
        return game
    parameters = template_parameters(content)
    unmapped = {}

    infobox_title = clean_value(parameters.get('title', ''))
    game.infobox_title = infobox_title if infobox_title != title else ''

    homepages = urls_in(parameters.get('link homepage', ''))
    game.homepage = homepages[0] if homepages else ''
    game.scm = scm_url(parameters.get('scm', '') or parameters.get('link scm', ''))
    scm_webs = urls_in(parameters.get('link scmweb', ''))
    game.scm_web = scm_webs[0] if scm_webs else ''
    projects = urls_in(parameters.get('link project', ''))
    game.project = projects[0] if projects else ''

    # licenses
    for name, attribute in (('code license', 'code_licenses'), ('media license', 'media_licenses')):
        licenses = []
        for item in split_items(clean_value(_infobox_value(parameters, name)), r',|;|\s/\s|\band\b|&|\+(?=\s*[A-Z])'):
            license_ = our_license(item)
            if license_:
                if license_ not in licenses:
                    licenses.append(license_)
            elif item.casefold().strip(' "\'.') not in IGNORED_LICENSES:
                unmapped.setdefault(name, []).append(item)
        setattr(game, attribute, licenses)

    # languages
    items = split_items(clean_value(_infobox_value(parameters, 'language'), prefer_category=True),
                        r',|;|\band\b|/|&')
    game.languages, unknown = our_languages(items)
    if unknown:
        unmapped['language'] = unknown

    # platforms
    game.platforms, unknown = platform_items(_infobox_value(parameters, 'platform'))
    if unknown:
        unmapped['platform'] = unknown

    # dependencies, developers, genres
    game.engines = split_items(clean_value(_infobox_value(parameters, 'engine'), prefer_category=True))
    game.libraries = split_items(clean_value(_infobox_value(parameters, 'library'), prefer_category=True))
    game.developers = split_items(clean_value(_infobox_value(parameters, 'developer')))
    game.genres = split_items(clean_value(_infobox_value(parameters, 'genre'), prefer_category=True))

    release_date = parameters.get('release date iso', '').strip()
    game.release_date = release_date if re.fullmatch(r'\d{4}(-\d{2}(-\d{2})?)?', release_date) else ''
    game.unmapped = unmapped
    return game


# Filtering and matching


def exclusion_reason(game: Game, include_game_jams: bool = False, include_luanti: bool = False) -> str | None:
    """
    Tests if a game we do not have is excluded from the candidates for new entries: by its categories
    (EXCLUDED_CATEGORIES, GAME_JAM_CATEGORIES, LUANTI_CATEGORY) or because it has no URL at all (our home is
    mandatory).

    :return: None if the game is a candidate, otherwise the reason why not
    """
    for category, reason in EXCLUDED_CATEGORIES.items():
        if category in game.categories:
            return reason
    if not include_game_jams:
        for category in GAME_JAM_CATEGORIES:
            if category in game.categories:
                return f'game jam or competition entry ({category})'
    if not include_luanti and LUANTI_CATEGORY in game.categories:
        return 'game for Luanti'
    if not (game.homepage or game.repos()):
        return 'no homepage and no repository'
    return None


@dataclass
class Matching:
    """
    The result of match_games.

    matches: (game, our entry, how), how is 'title', 'alias', 'infobox title', 'redirect', 'url' or 'name key'
    ambiguous: (game, our entries) for games with a URL or name key of several of our entries
    siblings: (game, our entry) for games with a URL of one of our entries that is matched by name with another game
        (likely different games of the same project or developer)
    unmatched: games without a match
    """
    matches: list[tuple[Game, dict, str]] = field(default_factory=list)
    ambiguous: list[tuple[Game, list[dict]]] = field(default_factory=list)
    siblings: list[tuple[Game, dict]] = field(default_factory=list)
    unmatched: list[Game] = field(default_factory=list)


def name_key(name: str) -> str:
    """
    Returns a key of a name of a game for comparing: case-folded, without a trailing parenthesized remark ("Vertigo
    (game)"), a leading "The" and all characters except letters and digits.
    """
    name = re.sub(r'\s*\([^)]*\)$', '', name.strip()).casefold()
    name = re.sub(r'^the\s+', '', name)
    return re.sub(r'\W+', '', name)


def match_games(games: list[Game], our_entries: list[dict]) -> Matching:
    """
    Matches the games with our entries. First all games by name: the name (page title with alias), the infobox
    title, the page title and the redirects to the page. Then the remaining games by URL (see new_entries.url_key)
    and by name key: a match counts only if it is unique and our entry is not already matched by name with another
    game.

    :return: the matching
    """
    index = ne.EntryIndex(our_entries)
    by_name_key: dict[str, list[dict]] = {}
    for our_entry in our_entries:
        by_name_key.setdefault(name_key(our_entry['Title']), []).append(our_entry)
    result = Matching()

    # by name
    remaining = []
    for game in games:
        found = None
        for how, names in (('title' if game.name == game.title else 'alias', [game.name]),
                           ('infobox title', [game.infobox_title]), ('title', [game.title]),
                           ('redirect', game.redirects)):
            for name in names:
                if name and name in index.by_title:
                    found = how, index.by_title[name]
                    break
            if found:
                break
        if found:
            result.matches += [(game, our_entry, found[0]) for our_entry in found[1]]
        else:
            remaining.append(game)
    claimed = {ne.file_name(our_entry) for _, our_entry, _ in result.matches}

    # by URL, then by name key
    for game in remaining:
        found, _ = index.find('\0', game.urls())  # no title equals '\0', so only the URLs are used
        how = 'url'
        if not found:
            found = list({ne.file_name(x): x for name in game.names()
                          for x in by_name_key.get(name_key(name), [])}.values())
            how = 'name key'
        if not found:
            result.unmatched.append(game)
        elif len(found) > 1:
            result.ambiguous.append((game, found))
        elif ne.file_name(found[0]) in claimed:
            result.siblings.append((game, found[0]))
        else:
            result.matches.append((game, found[0], how))
            claimed.add(ne.file_name(found[0]))
    return result


def _similarity(a: str, b: str) -> float:
    """
    Similarity of two names: the larger of the similarities of the case-folded names and of their name keys.
    """
    best = 0.0
    for x, y in ((a.casefold(), b.casefold()), (name_key(a), name_key(b))):
        if not x or not y:
            continue
        matcher = SequenceMatcher(None, x, y)
        if matcher.real_quick_ratio() > best and matcher.quick_ratio() > best:
            best = max(best, matcher.ratio())
    return best


def similar_names(games: list[Game], our_entries: list[dict]) -> list[tuple[Game, dict, str]]:
    """
    Finds possible matches of games with our entries by similar names (see SIMILARITY_THRESHOLD) or a name key that
    is the beginning of the other one ("LambdaRogue" and "LambdaRogue: The Book of Stars", see
    MINIMAL_PREFIX_LENGTH).

    :param games: the games without match
    :param our_entries: our entries without match
    :return: (game, our entry, reason) with the reason as text
    """
    possible = []
    ours = [(x, name_key(x['Title'])) for x in our_entries]
    for game in games:
        for our_entry, our_key in ours:
            for name in game.names():
                key = name_key(name)
                shorter, longer = sorted((key, our_key), key=len)
                if len(shorter) >= MINIMAL_PREFIX_LENGTH and longer.startswith(shorter) and shorter != longer:
                    possible.append((game, our_entry, f'"{name}" begins "{our_entry["Title"]}"'
                                     if key == shorter else f'"{our_entry["Title"]}" begins "{name}"'))
                    break
                similarity = _similarity(name, our_entry['Title'])
                if similarity >= SIMILARITY_THRESHOLD:
                    possible.append((game, our_entry, f'"{name}" similar ({similarity:.2f})'))
                    break
    return possible


# Comparison


def dependency_key(name: str) -> str:
    """
    Returns the key of a code dependency for comparing: case-folded with DEPENDENCY_ALIASES.
    """
    name = name.strip().casefold()
    return DEPENDENCY_ALIASES.get(name, name)


def _inactive_year(our_entry: dict) -> int | None:
    """
    Returns the year of "inactive since YYYY" of our entry, None if the entry is active or the year is unknown.
    """
    for state in our_entry['State']:
        match = re.fullmatch(r'inactive since (\d{4})', state)
        if match:
            return int(match.group(1))
    return None


def _license_differences(name: str, theirs: list[str], ours: list[str]) -> list[ne.Difference]:
    """
    Compares licenses (see license_matches), without the ignored values of the field.
    """
    ignored = IGNORED_VALUES.get(name, set())
    theirs = [x for x in theirs if x not in ignored]
    ours = [str(x) for x in ours if str(x) not in ignored]
    if not theirs:
        return []
    only_theirs = sorted(x for x in theirs if not any(license_matches(x, y) for y in ours))
    only_us = sorted(y for y in ours if not any(license_matches(x, y) for x in theirs))
    return ne.directed_differences(name, only_theirs, only_us, bool(ours), SOURCE, REPORTED_DIRECTIONS)


def compare_entries(game: Game, our_entry: dict) -> list[ne.Difference]:
    """
    Compares a game with the matching entry of ours, field by field: licenses, languages, platforms, code
    dependencies, home, repositories, the state (an LGW release after our inactive year) and the developers.
    Differences configured as noise (IGNORED_VALUES, REPORTED_DIRECTIONS, IGNORED_DIFFERENCES) are not returned.

    :return: list of differences (field, kind, values), kind is 'only lgw', 'missing with us', 'only us' or
        'mismatch'
    """
    differences = []
    differences += _license_differences('code license', game.code_licenses, our_entry['Code license'])
    differences += _license_differences('assets license', game.media_licenses, our_entry.get('Assets license', []))
    if game.languages:
        differences += ne.set_difference('code language', game.languages, our_entry['Code language'], SOURCE,
                                         IGNORED_VALUES, REPORTED_DIRECTIONS, key=str.casefold)
    if game.platforms:
        differences += ne.set_difference('platform', game.platforms, our_entry.get('Platform', []), SOURCE,
                                         IGNORED_VALUES, REPORTED_DIRECTIONS)
    dependencies = [dependency_key(x) for x in game.engines + game.libraries]
    if dependencies:
        differences += ne.set_difference('code dependency', dependencies,
                                         [dependency_key(str(x)) for x in our_entry.get('Code dependency', [])],
                                         SOURCE, IGNORED_VALUES, REPORTED_DIRECTIONS)

    # home and repositories (compared as URL keys, our mirrors are not expected on LGW)
    our_repos = [str(x) for x in our_entry.get('Code repository', []) if str(x).strip()
                 and not ne.url_key(str(x)).startswith(ne.our_mirror_prefixes)]
    our_homes = [str(x) for x in our_entry['Home']]
    our_keys = ne.url_keys(our_repos + [str(x) for x in our_entry.get('Download', [])] + our_homes)
    their_keys = ne.url_keys(game.urls())
    if game.homepage and ne.url_key(game.homepage) not in our_keys:
        differences += ne.directed_differences('home', [game.homepage], [], True, SOURCE, REPORTED_DIRECTIONS)
    their_repos = game.repos()
    if their_repos:
        only_theirs = [x for x in their_repos if ne.url_key(x) not in our_keys]
        if len(only_theirs) < len(their_repos):
            only_theirs = []  # one of their repositories is known, the other one is likely its web view
        only_us = [x for x in our_repos[:1] if ne.url_key(x) not in their_keys]
        differences += ne.directed_differences('repo', only_theirs, only_us, bool(our_repos), SOURCE,
                                               REPORTED_DIRECTIONS)

    # state: a release after our inactive year
    inactive_year = _inactive_year(our_entry)
    if inactive_year and game.release_date and int(game.release_date[:4]) > inactive_year:
        differences.append(('state', 'mismatch', [f'LGW release {game.release_date}, us inactive since '
                                                  f'{inactive_year}']))

    if game.developers and not our_entry.get('Developer'):
        differences += ne.directed_differences('developer', game.developers, [], False, SOURCE, REPORTED_DIRECTIONS)

    ignored_fields = IGNORED_DIFFERENCES.get(our_entry['Title'], set())
    return [difference for difference in differences if difference[0] not in ignored_fields]


# Synchronization and report


@dataclass
class SyncResult:
    """
    The result of synchronize.

    report: the text of the report
    summary: the first lines of the report (numbers), for the log
    """
    report: str
    summary: list[str]


def _game_line(game: Game) -> str:
    """
    A game for the report: name, page and URLs.
    """
    urls = ', '.join(dict.fromkeys(x for x in [game.homepage] + game.repos() if x)) or 'no URL'
    return f'{game.title} ({game.url}): {urls}'


def _candidate_line(game: Game) -> str:
    """
    A candidate for a new entry for the report: name, URLs, licenses, languages and main categories.
    """
    details = [f"code license {', '.join(game.code_licenses) or '?'}"]
    if game.media_licenses:
        details.append(f"assets license {', '.join(game.media_licenses)}")
    if game.languages:
        details.append(', '.join(game.languages))
    if game.release_date:
        details.append(f'release {game.release_date}')
    categories = [x for x in game.categories if x not in ('Games', 'Stubs') and not x.endswith(' license')]
    if categories:
        details.append(f"categories: {', '.join(categories[:8])}")
    return f"{_game_line(game)}\n    {'; '.join(details)}"


def _links_lgw(our_entry: dict) -> bool:
    """
    Whether our entry links a page of LGW in Media.
    """
    return any(str(x).startswith(PAGE_URL) for x in our_entry.get('Media', []))


def synchronize(our_entries: list[dict], rejected_entries: list[dict], pages: dict[str, dict],
                downloaded: str = '', include_game_jams: bool = False, include_luanti: bool = False) -> SyncResult:
    """
    Synchronizes our entries with the games of LGW (see module docstring): parses the pages, removes the ignored and
    rejected ones, matches them with ours, compares the matched ones, lists the candidates for new entries (and the
    excluded ones) and possible matches by similar names. Writes no files.

    :param our_entries: our entries
    :param rejected_entries: our rejected entries (see rejected.read_rejected_file)
    :param pages: the downloaded pages (see download_pages)
    :param downloaded: date of the download (for the report)
    :param include_game_jams, include_luanti: see exclusion_reason
    :return: the result
    """
    games = [parse_page(page) for page in pages.values()]
    games.sort(key=lambda x: x.title.casefold())
    maintenance = []
    titles = {game.title for game in games}

    # configuration that is not needed anymore
    unused_aliases = sorted(set(LGW_NAME_ALIASES) - titles)
    if unused_aliases:
        maintenance.append(f"Can un-alias (no such page anymore): {', '.join(unused_aliases)}")
    unused_ignored = sorted(set(LGW_IGNORED) - titles)
    if unused_ignored:
        maintenance.append(f"Can un-ignore (no such page anymore): {', '.join(unused_ignored)}")
    rejected_titles = {x['Title'] for x in rejected_entries}
    already_rejected = sorted(x for x in LGW_IGNORED if LGW_NAME_ALIASES.get(x, x) in rejected_titles)
    if already_rejected:
        maintenance.append(f"Can un-ignore (already rejected by us): {', '.join(already_rejected)}")
    our_titles = {x['Title'] for x in our_entries}
    known_ignored = sorted(x for x in LGW_IGNORED if LGW_NAME_ALIASES.get(x, x) in our_titles)
    if known_ignored:
        maintenance.append(f"Ignored, but we have an entry with this name: {', '.join(known_ignored)}")
    without_infobox = [game.title for game in games if not game.has_infobox]
    if without_infobox:
        maintenance.append(f"Infobox not found or not parsed: {', '.join(without_infobox)}")

    # remove ignored and rejected games and games without infobox
    ignored_lines = []
    rejected_lines = []
    kept = []
    for game in games:
        if not game.has_infobox:
            continue
        if game.title in LGW_IGNORED:
            reason = exclusion_reason(game, include_game_jams, include_luanti)
            ignored_lines.append(f'{game.title}: {LGW_IGNORED[game.title]}'
                                 + (f' (also excluded automatically: {reason})' if reason else ''))
            continue
        is_rejected, warning = ne.is_rejected(game.name, game.urls(), rejected_entries)
        if warning:
            maintenance.append(warning)
        if is_rejected:
            rejected_lines.append(_game_line(game))
            continue
        kept.append(game)

    # match
    matching = match_games(kept, our_entries)
    for game, our_entry, how in matching.matches:
        if how in ('url', 'name key', 'redirect', 'infobox title'):
            maintenance.append(f"Matched by {how} (add to LGW_NAME_ALIASES?): '{game.title}': '{our_entry['Title']}' "
                               f"({ne.file_name(our_entry)})")
    ambiguous_lines = [f"{_game_line(game)}\n    URL or name of several entries: "
                       f"{', '.join(ne.file_name(x) for x in found)}" for game, found in matching.ambiguous]
    ambiguous_lines += [f"{_game_line(game)}\n    sibling of {our_entry['Title']} ({ne.file_name(our_entry)}), which "
                        f"is matched by name with another page" for game, our_entry in matching.siblings]

    # compare
    compared = []
    all_differences = []
    number_with_differences = 0
    for game, our_entry, how in matching.matches:
        differences = compare_entries(game, our_entry)
        all_differences += differences
        if differences:
            number_with_differences += 1
            matched_by = '' if how == 'title' else f', matched by {how} with {game.title}'
            compared.append(f"{our_entry['Title']} ({ne.file_name(our_entry)}, {game.url}{matched_by})")
            compared += ne.format_differences(differences)

    # links to the pages of LGW that our entries do not have yet
    missing_links = {}
    for game, our_entry, _ in matching.matches:
        if not _links_lgw(our_entry):
            missing_links.setdefault(ne.file_name(our_entry), game.url)
    link_lines = [f'{file}: {url}' for file, url in sorted(missing_links.items())]

    # candidates, excluded and possible matches
    candidates = []
    excluded_lines = []
    for game in matching.unmatched:
        reason = exclusion_reason(game, include_game_jams, include_luanti)
        if reason:
            excluded_lines.append(f'{_game_line(game)}\n    {reason}')
        else:
            candidates.append(game)
    matched_files = {ne.file_name(our_entry) for _, our_entry, _ in matching.matches}
    our_unmatched = [x for x in our_entries if ne.file_name(x) not in matched_files]
    possible = similar_names(matching.unmatched, our_unmatched)
    possible_lines = [f"{game.title} ({game.url}) - {our_entry['Title']} ({ne.file_name(our_entry)}): {reason}"
                      for game, our_entry, reason in possible]

    # values that could not be converted
    unmapped = {}
    for game in kept:
        for name, values in game.unmapped.items():
            unmapped.setdefault(name, Counter()).update(values)
    for name, counter in sorted(unmapped.items()):
        maintenance.append(f"Unmapped {name} values: "
                           + ', '.join(f'{value} ({number})' for value, number in counter.most_common()))

    # report
    by_how = Counter(how for _, _, how in matching.matches)
    summary = [f'{len(our_entries)} entries with us, {len(rejected_entries)} rejected entries with us',
               f'{len(games)} games in LGW (downloaded {downloaded or "now"}), {len(ignored_lines)} ignored, '
               f'{len(rejected_lines)} rejected by us, {len(without_infobox)} without infobox',
               f"{len(matching.matches)} matches ({', '.join(f'{n} by {how}' for how, n in by_how.most_common())}), "
               f'{len(matching.ambiguous)} ambiguous, {len(matching.siblings)} siblings, '
               f'{len(matching.unmatched)} only in LGW ({len(candidates)} candidates for new entries, '
               f'{len(excluded_lines)} excluded), {len(possible_lines)} possible matches by similar names',
               f'{number_with_differences} matched entries with differences, {len(link_lines)} matched entries '
               f'without link to LGW']
    options = f'Options: include game jam entries {include_game_jams}, include Luanti games {include_luanti}'
    report = ['LibreGameWiki synchronization report', '', options, ''] + summary
    sections = [('Summary of the differences (number of entries, most frequent values)',
                 ne.summarize_differences(all_differences)),
                ('Maintenance of the configuration', maintenance),
                ('Ambiguous URL or name matches and sibling projects', ambiguous_lines),
                ('Possible matches by similar names (LGW - us)', possible_lines),
                ('Differences of matched entries', compared),
                ('LGW pages of matched entries that are not in Media yet', link_lines),
                ('Candidates for new entries', [_candidate_line(game) for game in candidates]),
                ('Excluded from the candidates for new entries', excluded_lines),
                ('Ignored LGW pages (LGW_IGNORED)', ignored_lines),
                ('Rejected by us', rejected_lines)]
    for title, lines in sections:
        report += ['', f'## {title} ({len(lines)} lines)' if lines else f'## {title} (none)', '']
        report += lines
    return SyncResult('\n'.join(report) + '\n', summary)
