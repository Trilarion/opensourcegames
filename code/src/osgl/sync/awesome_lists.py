"""
Synchronization with awesome lists and similar curated lists of open source games on GitHub (see LISTS).

Plain functions used by the maintenance action "Awesome lists: compare and create new entries" (see
osgl.maintenance.sync). One list is synchronized at a time:
- download (download_list) and parse it (parse_list): markdown lists with items like "- [title](url) - description"
  or "- **[title](home)** - description [[source]](repository)", with reference style links and items over several
  lines, the headings above an item are kept (they give keywords, platforms or languages); or YAML (awesome-ttygames),
- compare the items with our entries and our rejected entries by name and URL (compare), the remaining items are the
  candidates for new entries,
- retrieve details of the repositories of the candidates from GitHub, GitLab and Codeberg (retrieve_details):
  license, languages, topics, homepage, description, fork, archived, last activity, stars,
- exclude candidates without repository, with a repository that does not exist (anymore) or is a fork, rank the others
  by how complete and valid they likely are (see priority) and create new entries for the highest ranked ones
  (create_new_entries), as complete as possible: home, media, inspiration, state, platform, keywords, repository with
  statistics notes, languages, license, dependencies, assets license (if the list has it) and the description.
Candidates without a machine-readable open source license (no license file, or one the service does not recognize)
are not excluded, because the license is sometimes only stated in the readme or the source files; they are ranked
lower, get the code license "?" and are listed separately in the report to be checked manually. All new entries are
incomplete in some way and must be reviewed manually before the entries are loaded again.

The report is written to code/awesome_lists_report.txt. Nothing is sent to the lists.

The configuration of the lists (which sections contain games, keywords for all items, ...) is in LISTS, the mappings
of headings, topics, licenses and languages to our values follow below. The report lists the values that are not
mapped yet (maintenance section), so the mappings can be extended.

Lists that were looked at and not included (2026-12): love2d-community/awesome-love2d and bytecauldron/awesome-gamemaker
(no games sections, only libraries, tools and resources), yrgo/awesome-educational-games and
michelpereira/awesome-games-of-coding (mostly not open source), Kavex/GameDev-Resources (no games).
"""

import datetime
import re
import urllib.parse
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import requests
from ruamel.yaml import YAML

from osgl import constants as c, parse
from osgl.external import github, gitlab, codeberg
from osgl.sync import new_entries as ne, repositories

TIMEOUT = 30  # seconds for the download of a list
USER_AGENT = 'Mozilla/5.0 (compatible; open source games list synchronization)'
GITHUB_PREFIX = 'https://github.com/'
GITLAB_PREFIX = 'https://gitlab.com/'
CODEBERG_PREFIX = 'https://codeberg.org/'
MINIMAL_INSPIRATION_LENGTH = 4  # shorter inspiration names are not searched in descriptions (too many false hits)


@dataclass(frozen=True)
class AwesomeList:
    """
    Description of a list of games.

    key: name of the list (GitHub owner/name), shown in the maintenance app
    url: URL of the raw text of the list
    page: URL of the list for humans (in the report)
    list_format: 'markdown' or 'yaml' (awesome-ttygames: name, url, info, wikipedia per game)
    minimal_heading_level: only items below a heading of at least this level are read and only these headings are
        used (2: the title of the list is no category and the items directly below it, e.g. links to other lists,
        are not read)
    include_headings: if not empty, only items below one of these headings are read (normalized, see
        normalize_heading)
    exclude_headings: items below one of these headings are not read (normalized, see normalize_heading)
    ignored_titles: items with these titles are not read (no games, collections, ...)
    keywords: keywords for all items of the list
    dependencies: code dependencies for all items of the list
    headings_are_languages: the headings name the code language of the items below (see HEADING_LANGUAGES)
    licenses_in_description: the descriptions name the code and assets licenses as links (see DESCRIPTION_LICENSES)
    free_assets_marker: items with this text do not need commercial assets, all others do (keywords "content
        commercial" and "original required")
    inspirations_in_description: search the names of our inspirations in the descriptions (lists of remakes)
    """
    key: str
    url: str
    page: str
    list_format: str = 'markdown'
    minimal_heading_level: int = 1
    include_headings: tuple[str, ...] = ()
    exclude_headings: tuple[str, ...] = ()
    ignored_titles: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    headings_are_languages: bool = False
    licenses_in_description: bool = False
    free_assets_marker: str = ''
    inspirations_in_description: bool = False


def _github_list(repo: str, file: str = 'README.md', **kwargs) -> AwesomeList:
    """
    Returns the description of a list in a GitHub repository (raw file of the default branch).
    """
    return AwesomeList(repo, f'https://raw.githubusercontent.com/{repo}/HEAD/{file}', f'https://github.com/{repo}',
                       **kwargs)


# the lists, the first one is the default in the maintenance app
LISTS: tuple[AwesomeList, ...] = (
    _github_list('bobeff/open-source-games', minimal_heading_level=2,
                 exclude_headings=('table of contents', 'other lists')),
    _github_list('radek-sprta/awesome-game-remakes', minimal_heading_level=2, exclude_headings=('contents',),
                 keywords=(c.remake_or_clone_keyword,), free_assets_marker=':flower_playing_cards:',
                 inspirations_in_description=True),
    _github_list('leereilly/games',  # archived since 2025
                 exclude_headings=('table of contents', 'chat bots', 'frameworks/engines/libraries',
                                   'maps/hacks/plugins/utilities/all of the things™', 'license'),
                 ignored_titles=('ID Software', 'Warsow')),
    _github_list('michelpereira/awesome-open-source-games', minimal_heading_level=2,
                 exclude_headings=('contents', 'major companies', 'chat bots', 'frameworks/engines/libraries',
                                   'maps/hacks/plugins/utilities/all of the things™', 'contributing'),
                 ignored_titles=('ID Software',)),
    _github_list('godotengine/awesome-godot', minimal_heading_level=2, include_headings=('games',),
                 dependencies=('Godot',)),
    _github_list('ligurio/awesome-ttygames', 'games.yaml', list_format='yaml', inspirations_in_description=True),
    _github_list('Calinou/awesome-gamedev', minimal_heading_level=2, include_headings=('games',),
                 headings_are_languages=True, licenses_in_description=True, inspirations_in_description=True,
                 ignored_titles=('Haskell Games', "2014's ABA Games")),
)

# keywords for the headings of the lists (normalized, see normalize_heading)
HEADING_KEYWORDS: dict[str, tuple[str, ...]] = {
    'action': ('action',), 'action games': ('action',), 'adventure': ('adventure',), 'adventure games': ('adventure',),
    'arcade': ('arcade',), 'boardgame': ('board',), 'business and tycoon games': ('simulation',),
    'city-building games': ('simulation', 'strategy'), 'clicker': ('arcade',),
    'first-person games': ('action', 'first-person'), 'fps': ('action', 'first-person', 'shooter'),
    'geography': ('educational',), 'mmorpg': ('role playing', 'multiplayer online + massive'),
    'massively multiplayer online role-playing games': ('role playing', 'multiplayer online + massive'),
    'online': ('multiplayer online',), 'platform': ('platform',), 'platformer': ('platform',),
    'platformers': ('platform',), 'point and click': ('adventure', 'point & click'), 'programming': ('programming',),
    'puzzle': ('puzzle',), 'puzzle games': ('puzzle',), 'racing': ('racing',), 'racing games': ('racing',),
    'real-time strategies': ('strategy', 'real-time'), 'rhythm': ('music',), 'roguelikes': ('role playing', 'roguelike'),
    'role-playing games': ('role playing',), 'rpg': ('role playing',), 'sandbox': ('sandbox',),
    'sandbox games': ('sandbox',), "shoot 'em up games": ('action', 'shooter'), 'simulation': ('simulation',),
    'simulator': ('simulation',), 'sport games': ('sports',), 'strategy': ('strategy',),
    'third-person games': ('action',), 'tower defence games': ('strategy', 'tower defense'),
    'turn-based strategies': ('strategy', 'turn-based'), '2d': ('2D',), '3d': ('3D',),
    'source ports and re-implementations': (c.remake_or_clone_keyword,),
    'aliens versus predator game source ports': ('action', 'first-person', 'shooter'),
    'blizzard entertainment games re-implementations': (c.remake_or_clone_keyword,),
    'diablo re-implementations': ('role playing', c.remake_or_clone_keyword),
    'westwood studios and ea games from command & conquer series': ('strategy', 'real-time'),
}
# headings that give no keywords (not reported as unknown)
HEADINGS_WITHOUT_KEYWORDS: set[str] = {
    'browser-based', 'native', 'mobile games', 'android', 'ios', 'others', 'other', 'just the source', 'games',
    'godot 2', 'godot 3', 'godot 4', 'godot version unknown', 'xr', 'puzzle/card/board', 'build engine based games',
    'id software games',
    'c', 'c++', 'c#', 'coffeescript', 'dart', 'ecmascript', 'java', 'other/multiple', 'python'}
# platforms for the headings of the lists (normalized, see normalize_heading)
HEADING_PLATFORMS: dict[str, str] = {'browser-based': 'Web', 'android': 'Android', 'ios': 'iOS'}
# code languages for the headings of the lists with headings_are_languages (normalized, missing: no language)
HEADING_LANGUAGES: dict[str, str] = {'c': 'C', 'c++': 'C++', 'c#': 'C#', 'coffeescript': 'CoffeeScript',
                                     'dart': 'Dart', 'ecmascript': 'JavaScript', 'java': 'Java', 'python': 'Python'}

# keywords, code dependencies and platforms for the topics of the repositories (GitHub, GitLab, Codeberg)
TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    'action': ('action',), 'adventure': ('adventure',), 'adventure-game': ('adventure',), 'arcade': ('arcade',),
    'arcade-game': ('arcade',), 'board-game': ('board',), 'boardgame': ('board',), 'card-game': ('cards',),
    'cardgame': ('cards',), 'chess': ('board', 'chess'), 'city-builder': ('simulation', 'strategy'),
    'educational': ('educational',), 'educational-game': ('educational',), 'fps': ('action', 'first-person', 'shooter'),
    'first-person-shooter': ('action', 'first-person', 'shooter'), 'interactive-fiction': ('adventure', 'text-based'),
    'mmorpg': ('role playing', 'multiplayer online + massive'), 'multiplayer': ('multiplayer',),
    'music-game': ('music',), 'platformer': ('platform',), 'platformer-game': ('platform',), 'puzzle': ('puzzle',),
    'puzzle-game': ('puzzle',), 'racing': ('racing',), 'racing-game': ('racing',), 'remake': (c.remake_or_clone_keyword,),
    'clone': (c.remake_or_clone_keyword,), 'reimplementation': (c.remake_or_clone_keyword,),
    'rhythm-game': ('music',), 'roguelike': ('role playing', 'roguelike'), 'rpg': ('role playing',),
    'rpg-game': ('role playing',), 'rts': ('strategy', 'real-time'), 'real-time-strategy': ('strategy', 'real-time'),
    'breakout': ('arcade',), 'sandbox': ('sandbox',),
    'shmup': ('action', 'shooter'), 'shooter': ('action', 'shooter'), 'simulation': ('simulation',),
    'simulation-game': ('simulation',), 'space': ('space',), 'sports': ('sports',), 'strategy': ('strategy',),
    'strategy-game': ('strategy',), 'text-adventure': ('adventure', 'text-based'), 'tower-defense': ('strategy', 'tower defense'),
    'turn-based': ('turn-based',), 'turn-based-strategy': ('strategy', 'turn-based'),
    'visual-novel': ('visual novel',), 'voxel': ('voxel',), '2d': ('2D',), '2d-game': ('2D',), '3d': ('3D',),
    '3d-game': ('3D',)}
TOPIC_DEPENDENCIES: dict[str, str] = {
    'allegro': 'Allegro', 'bevy': 'Bevy', 'godot': 'Godot', 'godot-engine': 'Godot', 'godot-game-engine': 'Godot',
    'godot3': 'Godot',
    'godot4': 'Godot', 'godotengine': 'Godot', 'libgdx': 'libGDX', 'love2d': 'LÖVE', 'love2d-game': 'LÖVE',
    'monogame': 'MonoGame', 'ncurses': 'ncurses', 'phaser': 'Phaser', 'phaser3': 'Phaser', 'pixijs': 'PixiJS',
    'pygame': 'pygame', 'raylib': 'raylib', 'sdl': 'SDL', 'sdl2': 'SDL2', 'sfml': 'SFML', 'threejs': 'Three.js',
    'three-js': 'Three.js', 'unity': 'Unity', 'unity3d': 'Unity'}
# our names of the code dependencies named in the lists ("**Engine: LibGDX**"), names not in here are taken as they are
DEPENDENCY_ALIASES: dict[str, str] = {'LibGDX': 'libGDX', 'Spring': 'Spring RTS engine'}
TOPIC_PLATFORMS: dict[str, str] = {
    'android': 'Android', 'android-game': 'Android', 'browser-game': 'Web', 'f-droid': 'Android', 'html5-game': 'Web',
    'ios': 'iOS', 'linux': 'Linux', 'macos': 'macOS', 'web': 'Web', 'web-game': 'Web', 'windows': 'Windows'}
# topics that give nothing and are not reported as unmapped
IGNORED_TOPICS: set[str] = {
    'c', 'cpp', 'csharp', 'flatpak', 'foss', 'free-software', 'game', 'game-development', 'game-engine', 'gamedev',
    'games', 'gdscript', 'gplv3', 'hacktoberfest', 'indie-game', 'itchio', 'java', 'javascript', 'lua', 'open-source',
    'opensource', 'python', 'rust', 'typescript', 'video-game', 'videogame'}
# languages of the services that are not used for new entries (shaders, GAP is GDScript detected wrongly by GitHub)
IGNORED_LANGUAGES: set[str] = {'GAP', 'GDShader', 'GLSL', 'HLSL'}
# hosts of links that are no home of a game (chats, social media, videos)
IGNORED_HOME_HOSTS: tuple[str, ...] = ('discord.gg', 'discord.com', 'reddit.com', 'twitter.com', 'x.com',
                                       'youtube.com', 'youtu.be')

# our licenses for the license identifiers of the services (SPDX, GitLab keys in upper case), identifiers that are
# not in here are taken if they are one of our known licenses
SERVICE_LICENSES: dict[str, str] = {
    '0BSD': 'Public domain', 'AFL-3.0': 'AFL-3.0', 'AGPL-3.0': 'AGPL-3.0', 'AGPL-3.0-ONLY': 'AGPL-3.0',
    'AGPL-3.0-OR-LATER': 'AGPL-3.0', 'APACHE-2.0': 'Apache-2.0', 'ARTISTIC-1.0': 'Artistic License-1.0',
    'ARTISTIC-2.0': 'Artistic License-2.0', 'BSD-2-CLAUSE': '2-clause BSD', 'BSD-3-CLAUSE': '3-clause BSD',
    'BSD-3-CLAUSE-CLEAR': '3-clause BSD', 'BSD-4-CLAUSE': '4-clause BSD', 'BSL-1.0': 'BSL-1.0', 'CC0-1.0': 'CC0',
    'CC-BY-SA-3.0': 'CC-BY-SA-3.0', 'CC-BY-SA-4.0': 'CC-BY-SA-4.0', 'CC-BY-NC-SA-4.0': 'CC-BY-NC-SA-4.0',
    'CC-BY-NC-SA-3.0': 'CC-BY-NC-SA-3.0', 'CC-BY-NC-ND-4.0': 'CC-BY-NC-ND-4.0', 'EPL-2.0': 'EPL-2.0',
    'GPL-2.0': 'GPL-2.0', 'GPL-2.0-ONLY': 'GPL-2.0', 'GPL-2.0-OR-LATER': 'GPL-2.0', 'GPL-3.0': 'GPL-3.0',
    'GPL-3.0-ONLY': 'GPL-3.0', 'GPL-3.0-OR-LATER': 'GPL-3.0', 'ISC': 'ISC', 'LGPL-2.0': 'LGPL-2.0',
    'LGPL-2.1': 'LGPL-2.1', 'LGPL-2.1-ONLY': 'LGPL-2.1', 'LGPL-2.1-OR-LATER': 'LGPL-2.1', 'LGPL-3.0': 'LGPL-3.0',
    'LGPL-3.0-ONLY': 'LGPL-3.0', 'LGPL-3.0-OR-LATER': 'LGPL-3.0', 'MIT': 'MIT', 'MIT-0': 'MIT', 'MPL-1.1': 'MPL-1.1',
    'MPL-2.0': 'MPL-2.0', 'MS-PL': 'MS-PL', 'MS-RL': 'MS-RL', 'UNLICENSE': 'Unlicense', 'WTFPL': 'WTFPL',
    'ZLIB': 'zlib'}
# license identifiers of the services for a license file that the service does not recognize
UNRECOGNIZED_LICENSES: set[str] = {'NOASSERTION', 'OTHER'}
# our licenses for the license names in the descriptions of the lists with licenses_in_description (link texts)
DESCRIPTION_LICENSES: dict[str, str] = {
    '2-clause BSD': '2-clause BSD', '3-clause BSD': '3-clause BSD', 'Apache2.0': 'Apache-2.0', 'CC0': 'CC0',
    'CC-BY-SA-3.0': 'CC-BY-SA-3.0', 'CC-BY-SA-4.0': 'CC-BY-SA-4.0', 'Expat': 'MIT', 'GNU AGPLv3': 'AGPL-3.0',
    'GNU GPLv2': 'GPL-2.0', 'GNU GPLv3': 'GPL-3.0', 'GNU LGPLv2': 'LGPL-2.0', 'GNU LGPLv2.1': 'LGPL-2.1', 'GNU LGPLv3': 'LGPL-3.0', 'ISC': 'ISC',
    'MIT': 'MIT', 'MPLv2': 'MPL-2.0', 'zlib': 'zlib'}
# our licenses that are no open source licenses (an entry with only these is not regarded as open source)
NOT_OPEN_LICENSES: set[str] = {'Custom', 'None', 'Proprietary', '?'}

# the priority of the candidates for new entries (see priority): the score of a candidate is the sum of the weights
# of its properties, the highest ranked ones are created as new entries
PRIORITY_WEIGHTS: dict[str, int] = {
    'open source license': 3, 'no machine-readable license': -3, 'only non-commercial license': -2,
    'repository on GitHub/GitLab/Codeberg': 2, 'repository elsewhere': 1,
    'active': 2, 'archived': -1,
    'more than 100 stars': 2, 'more than 10 stars': 1,
    'home': 1, 'description': 1, 'inspiration': 1, 'language': 1, 'keywords': 1,
}


@dataclass
class Item:
    """
    A game of a list as read from the list.

    title: the name of the game
    links: the links of the title (home or repository)
    sources: links to the source code given separately (e.g. "[[source]](url)")
    description: the description (plain text)
    headings: the headings above the item (normalized, see normalize_heading), outermost first
    wikipedia: links to Wikipedia in the item and its headings (the game itself or its inspirations)
    code_licenses, assets_licenses: our licenses named in the list (lists with licenses_in_description)
    unknown_licenses: license names of the list that are not mapped (DESCRIPTION_LICENSES)
    languages: code languages named in the list (lists with headings_are_languages)
    dependencies: code dependencies named in the list (e.g. "**Engine: Godot**")
    free_assets: whether the game needs no commercial assets (lists with free_assets_marker, otherwise None)
    """
    title: str
    links: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    description: str = ''
    headings: tuple[str, ...] = ()
    wikipedia: list[str] = field(default_factory=list)
    code_licenses: list[str] = field(default_factory=list)
    assets_licenses: list[str] = field(default_factory=list)
    unknown_licenses: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    free_assets: bool | None = None

    def urls(self) -> list[str]:
        """
        Returns all URLs of the item except the Wikipedia links (title links, then source links).
        """
        return list(dict.fromkeys(self.links + self.sources))


# link "[text](url)", the text may contain one level of brackets ("[[source]]", images), the URL one level of
# parentheses (Wikipedia URLs like ".../Doom_(1993_video_game)")
_LINK = re.compile(r'(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(((?:[^()\s]|\([^()\s]*\))+)\)')
_IMAGE = re.compile(r'!\[[^\]]*\]\([^)\s]*\)')
_REFERENCE_LINK = re.compile(r'\[((?:[^\[\]]|\[[^\]]*\])*)\]\[([^\]]+)\]')
_REFERENCE_DEFINITION = re.compile(r'^\s*\[([^\]]+)\]:\s*(\S+)\s*$')
_HEADING = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')
_ITEM = re.compile(r'^(\s*)[-*+]\s+(.*)$')
_EMOJI = re.compile(r':[a-z0-9_+-]+:')


def normalize_heading(text: str) -> str:
    """
    Normalizes a heading for comparing: links replaced by their text (without "[source]" links), emphasis and a
    trailing dot removed, case-folded.
    """
    text = _IMAGE.sub('', text)
    text = _LINK.sub(lambda match: '' if match.group(2) == '[source]' else match.group(2), text)
    text = text.replace('*', '').replace('_', ' ').strip().rstrip('.').strip()
    return re.sub(r'\s+', ' ', text).casefold()


def is_wikipedia(url: str) -> bool:
    """
    Whether a URL points to Wikipedia.
    """
    return urllib.parse.urlsplit(url).netloc.casefold().endswith('wikipedia.org')


def _plain_text(text: str) -> str:
    """
    Converts markdown text to plain text: images and "[source]" links removed, links replaced by their text, emoji
    codes and emphasis removed, white space collapsed.
    """
    text = re.sub(r'\(\s*\[\[source\]\]\([^)]*\)\s*\)', '', text)
    text = _IMAGE.sub('', text)
    text = _LINK.sub(lambda match: '' if match.group(1) or match.group(2) == '[source]' else match.group(2), text)
    text = _EMOJI.sub('', text)
    text = text.replace('**', '').replace('*', '').replace('`', '')
    return re.sub(r'\s+', ' ', text).strip()


def sentence(text: str) -> str:
    """
    Makes a description a sentence: stripped, first letter upper case, ends with a dot (or another punctuation
    mark). An empty text stays empty.
    """
    text = text.strip().strip('-–— ').strip()
    if not text:
        return ''
    text = text[0].upper() + text[1:]
    if text[-1] not in '.!?':
        text += '.'
    return text


def _licenses_from_description(text: str) -> tuple[list[str], list[str], list[str], int]:
    """
    Finds the licenses named as links in a description (lists with licenses_in_description), e.g. "[Expat](url)
    (code), [CC-BY-SA-3.0](url) (assets)". A license applies to the code, the assets or both depending on the text
    after it ("(code)", "(assets)", "(code and assets)", code if nothing is said).

    :return: tuple (code licenses, assets licenses, unknown license names, position of the first license link or -1)
    """
    links = [match for match in _LINK.finditer(text) if not match.group(1) and match.group(2) != '[source]'
             and not is_wikipedia(match.group(3))]
    license_links = [match for match in links if match.group(2) in DESCRIPTION_LICENSES
                     or re.search(r'licen[sc]e|GPL|BSD|CC-|MPL|Apache', match.group(2))
                     or re.match(r'\s*(or later|only)?\s*\(', text[match.end():])]
    code_licenses = []
    assets_licenses = []
    unknown = []
    for index, match in enumerate(license_links):
        end = license_links[index + 1].start() if index + 1 < len(license_links) else len(text)
        after = text[match.end():end]
        our_license = DESCRIPTION_LICENSES.get(match.group(2))
        if our_license is None:
            unknown.append(match.group(2))
            continue
        for_assets = re.search(r'\(\s*(code and\s+)?assets\s*\)', after) is not None
        for_code = re.search(r'\(\s*code', after) is not None or not for_assets
        if for_code and our_license not in code_licenses:
            code_licenses.append(our_license)
        if for_assets and our_license not in assets_licenses:
            assets_licenses.append(our_license)
    first = license_links[0].start() if license_links else -1
    return code_licenses, assets_licenses, unknown, first


def parse_item(text: str, awesome_list: AwesomeList, headings: tuple[str, ...],
               heading_wikipedia: list[str]) -> Item | None:
    """
    Parses the text of an item of a markdown list (without the bullet, continuation lines joined): the title is the
    first link or the first bold text (which may contain a link), the rest is the description with source links and
    Wikipedia links.

    :param headings: the normalized headings above the item
    :param heading_wikipedia: Wikipedia links in the headings above the item
    :return: the item or None if the text has no title
    """
    text = text.strip()
    if text.startswith('**'):
        end = text.find('**', 2)
        if end < 0:
            return None
        title_text, rest = text[2:end], text[end + 2:]
    else:
        match = _LINK.match(text)
        if not match or match.group(1):
            return None
        title_text, rest = match.group(0), text[match.end():]
    title_links = [match.group(3) for match in _LINK.finditer(title_text) if not match.group(1)]
    title = _plain_text(title_text).strip(' *_')
    if not title or title_links and all(link.startswith('#') for link in title_links):
        return None  # table of contents

    item = Item(title, headings=headings)
    for link in title_links:
        (item.wikipedia if is_wikipedia(link) else item.links).append(link)
    rest = re.sub(r'^[\s)\-–—:]+', '', rest)

    # bold parts after the description name the engine and other dependencies with their own source links
    # ("**Engine: [Godot](url)** [[source]](url)"), they are not part of the game
    extras = ''
    if '**' in rest:
        rest, extras = rest[:rest.index('**')], rest[rest.index('**'):]
    for match in re.finditer(r'\*\*(?:Engine|UI):?\s*(.*?)\*\*', extras):
        name = _plain_text(match.group(1)).strip()
        if name:
            item.dependencies.append(DEPENDENCY_ALIASES.get(name, name))

    # source links, without those in parentheses (sources of a library that is mentioned in the description)
    rest = re.sub(r'\(\s*\[\[source\]\]\([^)]*\)\s*\)', '', rest)
    item.sources = [match.group(3) for match in _LINK.finditer(rest) if match.group(2) == '[source]']
    item.wikipedia += [match.group(3) for match in _LINK.finditer(rest) if not match.group(1)
                       and is_wikipedia(match.group(3))] + heading_wikipedia

    if awesome_list.free_assets_marker:
        item.free_assets = awesome_list.free_assets_marker in rest
    if awesome_list.licenses_in_description:
        item.code_licenses, item.assets_licenses, item.unknown_licenses, first = _licenses_from_description(rest)
        if first >= 0:
            rest = rest[:first]
    if awesome_list.headings_are_languages:
        item.languages = [HEADING_LANGUAGES[heading] for heading in headings if heading in HEADING_LANGUAGES][-1:]
    item.description = sentence(_plain_text(rest))
    return item


def parse_markdown(text: str, awesome_list: AwesomeList) -> tuple[list[Item], list[str]]:
    """
    Parses a markdown list: items ("-", "*" or "+" bullets, also indented) below headings, with inline or reference
    style links; continuation lines (indented, no bullet) belong to the item above. Items of excluded headings (see
    AwesomeList) are skipped. An indented item inherits the Wikipedia links of its parent item.

    :return: tuple (items, lines of items that could not be parsed)
    """
    lines = text.replace('\r\n', '\n').split('\n')

    # reference style links
    references = {}
    for line in lines:
        match = _REFERENCE_DEFINITION.match(line)
        if match:
            references[match.group(1).casefold()] = match.group(2)

    def resolve(match: re.Match) -> str:
        """
        Replaces a reference style link by an inline link (unknown references are kept).
        """
        url = references.get(match.group(2).casefold())
        return f'[{match.group(1)}]({url})' if url else match.group(0)

    # join the items with their continuation lines, keep the headings
    blocks = []  # (kind, level or indentation, text)
    in_code = False
    for line in lines:
        if line.strip().startswith('```'):
            in_code = not in_code
            continue
        if in_code or _REFERENCE_DEFINITION.match(line):
            continue
        heading = _HEADING.match(line)
        item = _ITEM.match(line)
        if heading:
            blocks.append(('heading', len(heading.group(1)), heading.group(2)))
        elif item:
            blocks.append(('item', len(item.group(1).expandtabs(4)), item.group(2)))
        elif line.strip() and line[0] in ' \t' and blocks and blocks[-1][0] == 'item':
            kind, indentation, item_text = blocks[-1]
            blocks[-1] = (kind, indentation, f'{item_text} {line.strip()}')

    items = []
    unparsed = []
    stack: list[tuple[int, str]] = []  # headings (level, text)
    parents: list[tuple[int, Item]] = []  # items of the current nesting (indentation, item)
    for kind, level, block_text in blocks:
        if kind == 'heading':
            stack = [(heading_level, heading) for heading_level, heading in stack if heading_level < level]
            stack.append((level, block_text))
            parents = []
            continue
        headings = tuple(normalize_heading(heading) for heading_level, heading in stack
                         if heading_level >= awesome_list.minimal_heading_level)
        if awesome_list.include_headings and not set(headings) & set(awesome_list.include_headings):
            continue
        if set(headings) & set(awesome_list.exclude_headings):
            continue
        block_text = _REFERENCE_LINK.sub(resolve, block_text)
        heading_wikipedia = [match.group(3) for _, heading in stack for match in _LINK.finditer(heading)
                             if is_wikipedia(match.group(3))]
        if not stack or stack[-1][0] < awesome_list.minimal_heading_level:
            continue
        parents = [(indentation, parent) for indentation, parent in parents if indentation < level]
        if parents:
            heading_wikipedia += parents[-1][1].wikipedia
        item = parse_item(block_text, awesome_list, headings, heading_wikipedia)
        if item is None:
            if not block_text.lstrip().startswith('[') or '](#' not in block_text:  # not table of contents
                unparsed.append(block_text)
            continue
        if item.title.endswith(':'):
            # a variant of the parent item ("**Original:** [[source]](url)"), the first one gives the sources
            if parents and not parents[-1][1].sources:
                parents[-1][1].sources = item.sources
                parents[-1][1].dependencies += item.dependencies
            continue
        parents.append((level, item))
        if item.title not in awesome_list.ignored_titles:
            items.append(item)
    return items, unparsed


def parse_yaml(text: str, awesome_list: AwesomeList) -> tuple[list[Item], list[str]]:
    """
    Parses a YAML list of games with the fields name, url, info and wikipedia (awesome-ttygames). The descriptions
    start with "is ..." (to be read after the name), which is removed.

    :return: tuple (items, names of games without URL)
    """
    games = YAML(typ='safe').load(text) or []
    items = []
    unparsed = []
    for game in games:
        name = str(game.get('name', '')).strip()
        if not name or name in awesome_list.ignored_titles:
            continue
        if not game.get('url'):
            unparsed.append(name)
            continue
        info = re.sub(r'^(is|are)\s+', '', ' '.join(str(game.get('info') or '').split()))
        item = Item(name, links=[str(game['url']).strip()], description=sentence(info))
        if game.get('wikipedia'):
            item.wikipedia.append(str(game['wikipedia']).strip())
        items.append(item)
    return items, unparsed


def parse_list(text: str, awesome_list: AwesomeList) -> tuple[list[Item], list[str]]:
    """
    Parses a list in its format (see AwesomeList.list_format).

    :return: tuple (items, unparsed parts for the report)
    """
    if awesome_list.list_format == 'yaml':
        return parse_yaml(text, awesome_list)
    return parse_markdown(text, awesome_list)


def download_list(awesome_list: AwesomeList) -> str:
    """
    Downloads the raw text of a list.

    :raises RuntimeError: if the download fails
    """
    try:
        response = requests.get(awesome_list.url, headers={'User-Agent': USER_AGENT}, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise RuntimeError(f'Cannot download {awesome_list.url}: {e}') from e
    if response.status_code != requests.codes.ok:
        raise RuntimeError(f'Cannot download {awesome_list.url}: HTTP status {response.status_code}')
    return response.text


def list_by_key(key: str) -> AwesomeList:
    """
    Returns the list with the key (see LISTS).

    :raises RuntimeError: for an unknown key
    """
    for awesome_list in LISTS:
        if awesome_list.key == key:
            return awesome_list
    raise RuntimeError(f'Unknown list {key}')


def repository_url(url: str) -> str | None:
    """
    Returns the repository URL in our convention (see new_entries.repo_with_git) if the URL points to a repository
    or into one (e.g. a file on GitHub), otherwise None. Recognized are GitHub, GitLab, Codeberg, Bitbucket,
    Framagit, NotABug, Gitee and SourceHut and URLs with the schemes git and svn or the hosts git.*, svn.* and hg.*.
    """
    url = url.strip()
    parts_of_url = urllib.parse.urlsplit(url)
    host = parts_of_url.netloc.casefold().removeprefix('www.')
    parts = [part for part in parts_of_url.path.split('/') if part]
    if host in ('github.com', 'bitbucket.org', 'notabug.org', 'gitee.com', 'git.sr.ht'):
        if len(parts) < 2 or parts[0] in ('orgs', 'topics', 'sponsors', 'marketplace', 'collections', 'features'):
            return None
        return ne.repo_with_git(f'https://{host}/{parts[0]}/{parts[1].removesuffix(".git")}')
    if host in ('gitlab.com', 'codeberg.org', 'framagit.org'):
        if '-' in parts:
            parts = parts[:parts.index('-')]
        if host == 'codeberg.org':
            parts = parts[:2]
        if len(parts) < 2:
            return None
        parts[-1] = parts[-1].removesuffix('.git')
        url = f"https://{host}/{'/'.join(parts)}"
        return url + '.git' if host != 'framagit.org' else url  # also GitLab subgroups end with .git
    if parts_of_url.scheme in ('git', 'svn') or host.startswith(('git.', 'svn.', 'hg.')) \
            or parts_of_url.path.endswith('.git'):
        return url
    return None


def pages_repository(url: str) -> str | None:
    """
    Returns the GitHub repository of a GitHub Pages URL ("https://user.github.io/repo/" gives
    "https://github.com/user/repo.git", "https://user.github.io" gives "https://github.com/user/user.github.io.git"),
    otherwise None. The repository is a guess and must be confirmed (see retrieve_details).
    """
    parts_of_url = urllib.parse.urlsplit(url.strip())
    host = parts_of_url.netloc.casefold()
    if not host.endswith('.github.io') or host.count('.') != 2:
        return None
    user = host[:-len('.github.io')]
    parts = [part for part in parts_of_url.path.split('/') if part]
    return f'https://github.com/{user}/{parts[0] if parts else host}.git'


def _wikipedia_title(url: str) -> str:
    """
    Returns the title of a Wikipedia article from its URL (underscores as spaces, without the disambiguation in
    parentheses, e.g. "Doom" for ".../Doom_(1993_video_game)").
    """
    title = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit('/', 1)[-1]).replace('_', ' ')
    return re.sub(r'\s*\([^)]*\)$', '', title).strip()


def _wikipedia_key(url: str) -> str:
    """
    Returns a key of a Wikipedia URL for comparing (language and article, case-folded, without the mobile host).
    """
    parts = urllib.parse.urlsplit(url.strip())
    host = parts.netloc.casefold().replace('.m.wikipedia', '.wikipedia')
    return f"{host}/{urllib.parse.unquote(parts.path).replace(' ', '_').casefold().rstrip('/')}"


def name_key(name: str) -> str:
    """
    Returns a key of a name of a game for comparing: case-folded, without a trailing year in parentheses, a leading
    "The" and all characters except letters and digits.
    """
    name = re.sub(r'\s*\(\d{4}\)$', '', name.strip()).casefold()
    name = re.sub(r'^the\s+', '', name)
    return re.sub(r'\W+', '', name)


class InspirationIndex:
    """
    Our inspirations by the keys of their Wikipedia links (field "Media" of inspirations.md) and of their names (see
    name_key), to find the inspirations of the items (see resolve and find_in_text).
    """

    def __init__(self, inspirations: dict[str, dict], our_entries: list[dict]) -> None:
        """
        :param inspirations: our inspirations by name (see osg.read_inspirations), may be empty
        :param our_entries: our entries, their inspirations count as known too
        """
        names = set(inspirations) | {str(name) for entry in our_entries for name in entry.get('Inspiration', [])}
        self.by_name = {name_key(name): name for name in sorted(names)}
        self.by_wikipedia = {}
        for name, inspiration in inspirations.items():
            for media in inspiration.get('Media', []):
                if is_wikipedia(str(media)):
                    self.by_wikipedia[_wikipedia_key(str(media))] = name
        searched = sorted((name for name in names if len(name) >= MINIMAL_INSPIRATION_LENGTH), key=len, reverse=True)
        self._pattern = re.compile(r'(?<!\w)(' + '|'.join(re.escape(name) for name in searched) + r')(?!\w)') \
            if searched else None

    def resolve(self, wikipedia_url: str) -> str | None:
        """
        Returns the name of our inspiration with this Wikipedia link (or the title of the article as name), or None.
        """
        name = self.by_wikipedia.get(_wikipedia_key(wikipedia_url))
        return name or self.by_name.get(name_key(_wikipedia_title(wikipedia_url)))

    def find_in_text(self, text: str) -> list[str]:
        """
        Returns the names of our inspirations that occur in a text (whole words, case-sensitive, only names with at
        least MINIMAL_INSPIRATION_LENGTH characters).
        """
        if self._pattern is None:
            return []
        return list(dict.fromkeys(self._pattern.findall(text)))


@dataclass
class Candidate:
    """
    An item of a list that we do not have, a candidate for a new entry.

    item: the item
    repos: the repositories (see repository_url), the first one is the main repository
    homes: the home pages (all other URLs except Wikipedia)
    guessed_repo: the main repository is derived from a GitHub Pages URL (see pages_repository)
    inspirations: our inspirations found for the item
    guessed_inspirations: inspirations found in the description (lists with inspirations_in_description)
    media: Wikipedia links of the game itself
    unresolved_wikipedia: Wikipedia links that are neither the game itself nor one of our inspirations
    details: the details of the main repository (see retrieve_details), None if not retrieved or not found
    """
    item: Item
    repos: list[str]
    homes: list[str]
    guessed_repo: bool = False
    inspirations: list[str] = field(default_factory=list)
    guessed_inspirations: list[str] = field(default_factory=list)
    media: list[str] = field(default_factory=list)
    unresolved_wikipedia: list[str] = field(default_factory=list)
    details: dict | None = None

    def urls(self) -> list[str]:
        """
        Returns all URLs of the candidate (homes and repositories, the current repository and homepage of the details).
        """
        urls = self.homes + self.repos
        if self.details:
            urls += [self.details['url']] + ([self.details['homepage']] if self.details['homepage'] else [])
        return urls


def make_candidate(item: Item, inspiration_index: InspirationIndex, awesome_list: AwesomeList) -> Candidate:
    """
    Sorts the URLs of an item into repositories and home pages and resolves its Wikipedia links into inspirations
    (our known inspirations) and media (the article of the game itself).
    """
    repos = []
    homes = []
    for url in item.urls():
        repo = repository_url(url)
        host = urllib.parse.urlsplit(url).netloc.casefold().removeprefix('www.')
        if repo:
            repos.append(repo)
        elif not url.startswith('#') and not host.endswith(IGNORED_HOME_HOSTS):
            homes.append(url)
    guessed = False
    if not repos:
        guessed_repos = [pages_repository(url) for url in homes]
        repos = [repo for repo in guessed_repos if repo][:1]
        guessed = bool(repos)
    candidate = Candidate(item, list(dict.fromkeys(repos)), list(dict.fromkeys(homes)), guessed)

    for url in dict.fromkeys(item.wikipedia):
        name = inspiration_index.resolve(url)
        if name_key(_wikipedia_title(url)) == name_key(item.title):
            candidate.media.append(url)
        elif name:
            if name not in candidate.inspirations:
                candidate.inspirations.append(name)
        else:
            candidate.unresolved_wikipedia.append(url)
    if awesome_list.inspirations_in_description:
        for name in inspiration_index.find_in_text(item.description):
            if name not in candidate.inspirations and name_key(name) != name_key(item.title):
                candidate.inspirations.append(name)
                candidate.guessed_inspirations.append(name)
    return candidate


@dataclass
class Comparison:
    """
    The result of compare: the items of a list sorted into matched, rejected and candidates for new entries.

    awesome_list: the list
    number_items: number of read items
    unparsed: parts of the list that could not be read
    duplicates: items that are in the list several times (only the first one is used)
    matched: items we have, as (item, our entries, 'name' or 'url')
    rejected: items that are our rejected entries
    warnings: warnings of the rejected check (same name as a rejected entry, but different URLs)
    candidates: items we do not have
    entry_index: our entries (to compare the candidates again with the details of their repositories)
    rejected_entries: our rejected entries (the same)
    """
    awesome_list: AwesomeList
    entry_index: ne.EntryIndex
    rejected_entries: list[dict]
    number_items: int
    unparsed: list[str]
    duplicates: list[Item] = field(default_factory=list)
    matched: list[tuple[Item, list[dict], str]] = field(default_factory=list)
    rejected: list[Item] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)

    def repos_to_query(self) -> list[str]:
        """
        Returns the main repositories of the candidates on GitHub, GitLab and Codeberg (for retrieve_details).
        """
        return sorted({candidate.repos[0] for candidate in self.candidates if candidate.repos
                       and candidate.repos[0].startswith((GITHUB_PREFIX, GITLAB_PREFIX, CODEBERG_PREFIX))})


def compare(items: list[Item], unparsed: list[str], awesome_list: AwesomeList, our_entries: list[dict],
            inspirations: dict[str, dict], rejected_entries: list[dict]) -> Comparison:
    """
    Compares the items of a list with our entries (by name and URL, see new_entries.EntryIndex) and our rejected
    entries (see new_entries.is_rejected). Duplicates in the list (same name or a shared URL) are used only once.

    :param items: the items of the list (see parse_list)
    :param unparsed: the unparsed parts of the list (see parse_list), for the report
    :param inspirations: our inspirations (see osg.read_inspirations), to find the inspirations of the items
    :param rejected_entries: our rejected entries (see rejected.read_rejected_file)
    """
    index = ne.EntryIndex(our_entries)
    inspiration_index = InspirationIndex(inspirations, our_entries)
    comparison = Comparison(awesome_list, index, rejected_entries, len(items), unparsed)
    seen_names = set()
    seen_keys = set()
    for item in items:
        candidate = make_candidate(item, inspiration_index, awesome_list)
        keys = {key for key in ne.url_keys(candidate.urls()) if '/' in key}
        if name_key(item.title) in seen_names or keys & seen_keys:
            comparison.duplicates.append(item)
            continue
        seen_names.add(name_key(item.title))
        seen_keys |= keys
        found, how = index.find(item.title, candidate.urls())
        if found:
            comparison.matched.append((item, found, how))
            continue
        is_rejected, warning = ne.is_rejected(item.title, candidate.urls(), rejected_entries)
        if warning:
            comparison.warnings.append(warning)
        if is_rejected:
            comparison.rejected.append(item)
        else:
            comparison.candidates.append(candidate)
    return comparison


def retrieve_details(repos: list[str], github_token: str | None, gitlab_token: str | None = None,
                     codeberg_token: str | None = None, log: Callable[[str], None] = print,
                     wants_cancel: Callable[[], bool] = lambda: False,
                     progress: Callable[[int, int], None] = lambda done, total: None) -> dict[str, dict | None] | None:
    """
    Retrieves the details of repositories on GitHub (needs a token, GraphQL), GitLab and Codeberg (see
    osgl.external.github.retrieve_repos_statistics and its counterparts, with details=True).

    :param repos: repository URLs (see repository_url), others than on these services are ignored
    :return: the details by repository URL, None for repositories that were not found; repositories of a service
        that was not queried (GitHub without token) are missing; None as a whole if cancelled
    """
    services = ((GITHUB_PREFIX, github, github_token), (GITLAB_PREFIX, gitlab, gitlab_token),
                (CODEBERG_PREFIX, codeberg, codeberg_token))
    result = {}
    for prefix, module, token in services:
        urls = [repo for repo in repos if repo.startswith(prefix)]
        if not urls:
            continue
        if module is github and not token:
            log(f'no GitHub token (github-token in private.properties), {len(urls)} GitHub repositories not queried')
            continue
        names = {url: module.normalize_repo_name(url) for url in urls}
        log(f'retrieving the details of {len(urls)} repositories from {prefix}')
        by_name = module.retrieve_repos_statistics(sorted(set(names.values())), token, wants_cancel,
                                                   progress=progress, details=True)
        if by_name is None:
            return None
        result.update({url: by_name[name] for url, name in names.items()})
    return result


def our_license(identifier: str) -> str | None:
    """
    Returns our license for a license identifier of a service (SPDX or GitLab key, see SERVICE_LICENSES), None if
    there is no counterpart.
    """
    our = SERVICE_LICENSES.get(identifier.upper())
    if our is None and identifier in c.known_licenses:
        our = identifier
    return our


def our_languages(languages: Iterable[str]) -> tuple[list[str], list[str]]:
    """
    Converts the languages of a service to ours (see repositories.LANGUAGE_ALIASES, repositories.IGNORED_LANGUAGES and
    IGNORED_LANGUAGES).

    :return: tuple (our languages, languages that are not known to us)
    """
    ours = []
    unknown = []
    for language in languages:
        if language in repositories.IGNORED_LANGUAGES or language in IGNORED_LANGUAGES:
            continue
        language = repositories.LANGUAGE_ALIASES.get(language, language)
        if language in c.known_languages:
            if language not in ours:
                ours.append(language)
        else:
            unknown.append(language)
    return ours, unknown


def is_open_license(licenses: list[str]) -> bool:
    """
    Whether one of our licenses is an open source license (not in NOT_OPEN_LICENSES and not non-commercial).
    """
    return any(x not in NOT_OPEN_LICENSES and '-NC' not in x for x in licenses)


@dataclass
class NewEntry:
    """
    A new entry created from a candidate (see create_entry).

    entry: the entry, ready for new_entries.write_new_entry
    licensed: whether the code license is an open source license known from the list or the repository
    remarks: what should be checked manually (e.g. unmapped values), for the report
    """
    entry: dict
    licensed: bool
    remarks: list[str]


def create_entry(candidate: Candidate, awesome_list: AwesomeList, filename: str,
                 today: datetime.date | None = None) -> NewEntry:
    """
    Creates our entry from a candidate with the information of the list and the details of its repository, as
    complete as possible.

    :param filename: the file name of the new entry (with ".md")
    :param today: the current date (for the inactive state)
    :return: the new entry
    """
    today = today or datetime.date.today()
    item = candidate.item
    details = candidate.details or {}
    remarks = []
    entry = {'Title': item.title, 'File': filename}

    # repositories, the current URL of the main repository if it moved
    repos = list(candidate.repos)
    if details and ne.url_key(details['url']) != ne.url_key(repos[0]):
        remarks.append(f"repository moved from {repos[0]}")
        repos[0] = ne.repo_with_git(details['url'])
    if details:
        repos[0] = parse.Value(repos[0], ', '.join(repositories.statistics_notes(details)))

    # home (mandatory), the repository if there is no other
    homes = list(candidate.homes)
    homepage = details.get('homepage', '')
    if homepage and not ne.url_keys([homepage]) & ne.url_keys(homes + repos):
        homes.append(homepage)
    if not homes:
        homes = [str(repos[0]).removesuffix('.git')]
    entry['Home'] = homes
    if candidate.media:
        entry['Media'] = candidate.media
    if candidate.inspirations:
        entry['Inspiration'] = candidate.inspirations

    # state: inactive if archived or without activity for some years
    state = ['beta']
    last_activity = details.get('last activity')
    if details.get('archived') or (last_activity and (today.year - last_activity.year)
                                   >= repositories.INACTIVE_REPORT_YEARS):
        state.append(f'inactive since {last_activity.year if last_activity else "XX"}')
    entry['State'] = state

    # keywords, dependencies and platforms from the list, the headings and the topics
    topics = [topic.casefold() for topic in details.get('topics', [])]
    keywords = list(awesome_list.keywords)
    for heading in item.headings:
        keywords += HEADING_KEYWORDS.get(heading, ())
    for topic in topics:
        keywords += TOPIC_KEYWORDS.get(topic, ())
    if item.free_assets is False:
        keywords += ['content commercial', 'original required']
    keywords = list(dict.fromkeys(keywords))
    if 'multiplayer' in keywords and any(x.startswith('multiplayer ') for x in keywords):
        keywords.remove('multiplayer')  # a more specific multiplayer keyword is there
    entry['Keyword'] = keywords
    if not set(entry['Keyword']) & set(c.recommended_keywords):
        remarks.append('no genre keyword')

    entry['Code repository'] = repos

    languages, unknown_languages = our_languages(item.languages or details.get('languages', []))
    if unknown_languages:
        remarks.append(f"languages not known to us: {', '.join(unknown_languages)}")
    entry['Code language'] = languages or ['?']

    platforms = {HEADING_PLATFORMS[heading] for heading in item.headings if heading in HEADING_PLATFORMS}
    platforms |= {TOPIC_PLATFORMS[topic] for topic in topics if topic in TOPIC_PLATFORMS}
    if not platforms and languages and set(languages) <= {'JavaScript', 'TypeScript'}:
        platforms = {'Web'}
    if platforms:
        entry['Platform'] = [platform for platform in c.valid_platforms if platform in platforms]

    # code license: from the list, otherwise from the repository
    licenses = list(item.code_licenses)
    if not licenses and details.get('license'):
        identifier = details['license']
        mapped = our_license(identifier)
        if mapped:
            licenses = [mapped]
        elif identifier.upper() not in UNRECOGNIZED_LICENSES:
            remarks.append(f'license {identifier} not mapped')
    licensed = is_open_license(licenses)
    entry['Code license'] = licenses or ['?']

    dependencies = list(awesome_list.dependencies) + item.dependencies
    dependencies += [TOPIC_DEPENDENCIES[topic] for topic in topics if topic in TOPIC_DEPENDENCIES]
    if dependencies:
        entry['Code dependency'] = list(dict.fromkeys(dependencies))
    if item.assets_licenses:
        entry['Assets license'] = item.assets_licenses

    description = item.description or sentence(details.get('description', ''))
    if description:
        entry['Note'] = description
    entry['Building'] = {}

    if candidate.guessed_inspirations:
        remarks.append(f"inspirations found in the description: {', '.join(candidate.guessed_inspirations)}")
    if candidate.unresolved_wikipedia:
        remarks.append(f"Wikipedia links not used: {', '.join(candidate.unresolved_wikipedia)}")
    if candidate.guessed_repo:
        remarks.append('repository derived from the GitHub Pages URL')
    return NewEntry(entry, licensed, remarks)


def exclusion_reason(candidate: Candidate, details_retrieved: bool) -> str | None:
    """
    Tests if a candidate is excluded from the new entries: without repository (mandatory with us), with a
    repository that was not found (if the details were retrieved for it) or that is a fork.

    :param details_retrieved: whether the details were retrieved for the main repository of the candidate
    :return: None if the candidate can become a new entry, otherwise the reason why not
    """
    if not candidate.repos:
        return 'no repository'
    if details_retrieved and candidate.details is None:
        return 'repository derived from the GitHub Pages URL not found' if candidate.guessed_repo \
            else 'repository not found'
    if candidate.details and candidate.details.get('fork'):
        return 'repository is a fork'
    return None


def priority(candidate: Candidate, awesome_list: AwesomeList,
             today: datetime.date | None = None) -> tuple[int, list[str]]:
    """
    Rates how likely a candidate is a valid and complete new entry, with the weights of PRIORITY_WEIGHTS: license,
    repository host, activity, stars and the completeness of the information.

    :param awesome_list: the list of the candidate (its keywords count too)
    :param today: the current date (for the activity)
    :return: tuple (score, the reasons as "name (+weight)")
    """
    today = today or datetime.date.today()
    item = candidate.item
    details = candidate.details or {}
    reasons = []

    licenses = list(item.code_licenses) or ([our_license(details['license']) or '?'] if details.get('license') else [])
    if is_open_license(licenses):
        reasons.append('open source license')
    elif licenses and all('-NC' in x for x in licenses):
        reasons.append('only non-commercial license')
    else:
        reasons.append('no machine-readable license')

    if candidate.repos and candidate.repos[0].startswith((GITHUB_PREFIX, GITLAB_PREFIX, CODEBERG_PREFIX)):
        reasons.append('repository on GitHub/GitLab/Codeberg')
    elif candidate.repos:
        reasons.append('repository elsewhere')

    last_activity = details.get('last activity')
    if details.get('archived'):
        reasons.append('archived')
    elif last_activity and today.year - last_activity.year < repositories.INACTIVE_REPORT_YEARS:
        reasons.append('active')
    stars = details.get('stars', 0)
    if stars > 100:
        reasons.append('more than 100 stars')
    elif stars > 10:
        reasons.append('more than 10 stars')

    if candidate.homes or details.get('homepage'):
        reasons.append('home')
    if item.description or details.get('description'):
        reasons.append('description')
    if candidate.inspirations:
        reasons.append('inspiration')
    if item.languages or details.get('languages'):
        reasons.append('language')
    keywords = list(awesome_list.keywords)
    keywords += [keyword for heading in item.headings for keyword in HEADING_KEYWORDS.get(heading, ())]
    keywords += [keyword for topic in details.get('topics', []) for keyword in TOPIC_KEYWORDS.get(topic.casefold(), ())]
    if set(keywords) & set(c.recommended_keywords):
        reasons.append('keywords')

    reasons = [x for x in reasons if PRIORITY_WEIGHTS.get(x, 0)]
    score = sum(PRIORITY_WEIGHTS[x] for x in reasons)
    return score, [f'{x} ({PRIORITY_WEIGHTS[x]:+d})' for x in reasons]


@dataclass
class SyncResult:
    """
    The result of create_new_entries.

    report: the text of the report
    new_entries: the new entries to write (see new_entries.write_new_entry), the highest ranked candidates
    summary: the first lines of the report (numbers), for the log
    """
    report: str
    new_entries: list[NewEntry]
    summary: list[str]


def _candidate_line(candidate: Candidate) -> str:
    """
    Returns the name and the URLs of a candidate for the report.
    """
    return f"{candidate.item.title} ({', '.join(candidate.homes + candidate.repos)})"


def create_new_entries(comparison: Comparison, details: dict[str, dict | None], existing_files: set[str],
                       new_entries: int = 20, today: datetime.date | None = None) -> SyncResult:
    """
    Completes the comparison with the details of the repositories of the candidates (moved repositories and
    homepages are compared with our entries and rejected entries again), excludes and ranks the candidates and
    creates new entries for the highest ranked ones. Writes no files.

    :param comparison: the comparison of the list with our entries (see compare)
    :param details: the details of the repositories by URL (see retrieve_details), may be empty
    :param existing_files: file names of the existing entry files (new entries get other names)
    :param new_entries: maximal number of new entries to create
    :param today: the current date (for the activity)
    :return: the result with the report
    """
    awesome_list = comparison.awesome_list
    maintenance = [f'Could not read: {x}' for x in comparison.unparsed]
    maintenance += comparison.warnings

    # unmapped headings and licenses of the list
    headings = Counter(heading for candidate in comparison.candidates for heading in candidate.item.headings
                       if heading not in HEADING_KEYWORDS and heading not in HEADINGS_WITHOUT_KEYWORDS)
    if headings:
        maintenance.append('Headings without keywords (add to HEADING_KEYWORDS or HEADINGS_WITHOUT_KEYWORDS): '
                           + ', '.join(f'{heading} ({number})' for heading, number in headings.most_common()))
    unknown_licenses = Counter(x for candidate in comparison.candidates for x in candidate.item.unknown_licenses)
    if unknown_licenses:
        maintenance.append('License names not mapped (DESCRIPTION_LICENSES): '
                           + ', '.join(f'{name} ({number})' for name, number in unknown_licenses.most_common()))
    other_names = []
    for item, our_entries, how in comparison.matched:
        if how == 'url' and len(our_entries) == 1:
            other_names.append(f"'{item.title}' is '{our_entries[0]['Title']}' ({ne.file_name(our_entries[0])})")
        elif len(our_entries) > 1:
            other_names.append(f"'{item.title}' matches several of our entries: "
                               f"{', '.join(ne.file_name(x) for x in our_entries)}")

    # add the details, compare the moved repositories and homepages again
    rejected_later = []
    candidates = []
    for candidate in comparison.candidates:
        candidate.details = details.get(candidate.repos[0]) if candidate.repos else None
        if candidate.details:
            found, _ = comparison.entry_index.find(candidate.item.title, candidate.urls())
            if found:
                other_names.append(f"'{candidate.item.title}' is {', '.join(ne.file_name(x) for x in found)} (by "
                                   f"the current repository or homepage)")
                continue
            if ne.is_rejected(candidate.item.title, candidate.urls(), comparison.rejected_entries)[0]:
                rejected_later.append(candidate.item)
                continue
        candidates.append(candidate)

    # exclude and rank
    ranked = []
    excluded = []
    for candidate in candidates:
        reason = exclusion_reason(candidate, bool(candidate.repos) and candidate.repos[0] in details)
        if reason:
            excluded.append((reason, candidate))
        else:
            score, reasons = priority(candidate, awesome_list, today)
            ranked.append((score, reasons, candidate))
    ranked.sort(key=lambda x: x[2].item.title.casefold())
    ranked.sort(key=lambda x: (x[0], (x[2].details or {}).get('stars', 0)), reverse=True)
    excluded.sort(key=lambda x: (x[0], x[1].item.title.casefold()))

    # create the new entries
    created = []
    existing_files = set(existing_files)
    for score, _, candidate in ranked:
        if len(created) >= new_entries:
            break
        filename = ne.new_entry_file_name(candidate.item.title, existing_files)
        if filename is None:
            continue
        existing_files.add(filename)
        created.append(create_entry(candidate, awesome_list, filename, today))

    # report
    unknown_languages = Counter(language for _, _, candidate in ranked
                                for language in our_languages((candidate.details or {}).get('languages', []))[1])
    if unknown_languages:
        maintenance.append('Languages not known to us: '
                           + ', '.join(f'{name} ({number})' for name, number in unknown_languages.most_common()))
    unmapped = Counter((candidate.details or {}).get('license') for _, _, candidate in ranked)
    unmapped = Counter({x: n for x, n in unmapped.items() if x and not our_license(x)
                        and x.upper() not in UNRECOGNIZED_LICENSES})
    if unmapped:
        maintenance.append('Repository licenses not mapped (SERVICE_LICENSES): '
                           + ', '.join(f'{name} ({number})' for name, number in unmapped.most_common()))
    topics = Counter(topic.casefold() for _, _, candidate in ranked for topic in (candidate.details or {}).get('topics', [])
                     if topic.casefold() not in TOPIC_KEYWORDS and topic.casefold() not in TOPIC_DEPENDENCIES
                     and topic.casefold() not in TOPIC_PLATFORMS and topic.casefold() not in IGNORED_TOPICS)
    frequent_topics = [(topic, number) for topic, number in topics.most_common(40) if number > 1]
    if frequent_topics:
        maintenance.append('Frequent topics without mapping (TOPIC_KEYWORDS, TOPIC_DEPENDENCIES, TOPIC_PLATFORMS, '
                           'IGNORED_TOPICS): '
                           + ', '.join(f'{topic} ({number})' for topic, number in frequent_topics))

    def new_entry_lines(licensed: bool) -> list[str]:
        """
        Returns the report lines of the created entries with or without open source license.
        """
        lines = []
        for new_entry in created:
            if new_entry.licensed != licensed:
                continue
            entry = new_entry.entry
            lines.append(f"{entry['File']} ({entry['Title']}, {', '.join(str(x) for x in entry['Code repository'])})")
            lines += [f'    {remark}' for remark in new_entry.remarks]
        return lines

    licensed_lines = new_entry_lines(True)
    unlicensed_lines = new_entry_lines(False)
    candidate_lines = [f"{score:3d}  {_candidate_line(candidate)}: {', '.join(reasons)}"
                       for score, reasons, candidate in ranked]
    excluded_lines = [f'{_candidate_line(candidate)}: {reason}' for reason, candidate in excluded]
    rejected_lines = [f"{item.title} ({', '.join(item.urls())})" for item in comparison.rejected + rejected_later]
    duplicate_lines = [f"{item.title} ({', '.join(item.urls())})" for item in comparison.duplicates]

    number_licensed = sum(1 for x in created if x.licensed)
    summary = [f'{comparison.number_items} items in {awesome_list.key}, {len(comparison.duplicates)} duplicates, '
               f'{len(comparison.unparsed)} not readable',
               f'{len(comparison.matched)} known to us, {len(rejected_lines)} rejected by us, '
               f'{len(comparison.candidates)} candidates for new entries ({len(ranked)} ranked, {len(excluded)} '
               f'excluded), details of {sum(1 for x in details.values() if x)} repositories',
               f'{len(created)} new entries ({number_licensed} with open source license, '
               f'{len(created) - number_licensed} without machine-readable license)']
    report = [f'Awesome list synchronization report: {awesome_list.key} ({awesome_list.page})', '',
              f'Options: new entries {new_entries}, details retrieved {bool(details)}', ''] + summary
    sections = [('Maintenance of the configuration', maintenance),
                ('New entries (complete them manually)', licensed_lines),
                ('New entries without machine-readable open source license (check the license manually)',
                 unlicensed_lines),
                ('Candidates for new entries (score: reasons, highest first)', candidate_lines),
                ('Excluded from the candidates for new entries', excluded_lines),
                ('Rejected by us', rejected_lines),
                ('Known to us under another name (by URL)', other_names),
                ('Duplicates in the list', duplicate_lines)]
    for title, lines in sections:
        report += ['', f'## {title} ({len(lines)} lines)' if lines else f'## {title} (none)', '']
        report += lines
    return SyncResult('\n'.join(report) + '\n', created, summary)
