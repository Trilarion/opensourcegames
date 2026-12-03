"""
Synchronization with osgameclones (https://osgameclones.com, the YAML files of its repository).

Plain functions used by the maintenance action "osgameclones: compare and create new entries" (see
osgl.maintenance.sync). The core is synchronize, which works on our entries and the osgameclones entries read from a
local clone of the osgameclones repository (key osgameclones-folder of local-config.ini, see osgc_games_path). It
- removes the ignored osgameclones entries (osgc_ignored_entries) and our rejected entries (is_rejected),
- renames osgameclones entries to our names (osgc_name_aliases) and converts their values to our conventions
  (licenses, languages, platforms, originals, see the mappings below),
- matches the osgameclones entries with ours, by name and otherwise by URL (repository or home, see url_key), so
  games with different names are found too (they should get a name alias),
- reports the differences of the fields for matched entries, without the differences configured as noise (see the
  comparison configuration below),
- optionally downloads missing screenshots for matched entries,
- ranks the osgameclones entries we do not have as candidates for new entries (see priority and the priority
  configuration below; entries without repository and, depending on the options, without open source license,
  AI-flagged ones or official source releases are excluded) and creates new (incomplete) entries for the highest
  ranked ones, which are completed manually,
- lists our entries with an inspiration that osgameclones does not have.
The report is written to code/osgameclones_report.txt for manual review, nothing is sent to osgameclones.

The fields of osgameclones are defined in schema/games.yaml of the osgameclones repository (field names and allowed
values change from time to time, the structure section at the end of the report shows the current ones). Last checked
2026-12: added, ai, content, development, feed, frameworks, images, info, langs, licenses, multiplayer, name,
originals, platforms, repo, status, type, updated, url, video.

Mapping osgameclones -> ours

name -> Title (osgc_name_aliases)
originals -> Inspiration (osgc_originals_aliases, our year suffixes like "(1980)" are ignored when comparing)
type -> Keyword (osgc_type_keywords)
repo -> Code repository
url -> Home
development -> State (halted -> inactive)
status -> State (playable -> mature, otherwise beta)
platforms -> Platform (osgc_platforms_map, only the platforms we know)
multiplayer -> Keyword (multiplayer ...)
langs -> Code language (osgc_languages_map)
frameworks -> Code dependency (framework_aliases)
licenses -> Code license / Assets license (osgc_licenses_map)
content -> Keyword (content ...)
info -> Note
ai -> only reported
images -> screenshots (optional download)
added, updated, feed, video: not used
"""

import pathlib
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from io import BytesIO
from typing import Any

import requests
from PIL import Image
from ruamel.yaml import YAML

from osgl import constants as c, utils as u, osg, rejected

# mapping from their names to our names (means that likely the names should change on osgameclones)
osgc_name_aliases: dict[str, str] = {'4DTris': '4D-TRIS', 'fheroes2': 'Free Heroes 2',
                     'Duke3d_win32': 'Duke3d_w32', 'GNOME Atomix': 'Atomix', 'Head over Heels 2': 'Head over Heels',
                     'mewl': 'M.E.W.L.', 'LinWarrior': 'Linwarrior 3D', 'Mice Men Remix': 'Mice Men: Remix',
                     'OpenApoc': 'Open Apocalypse', 'open-cube': 'Open Cube',
                     'Heart of the Alien Redux': 'Heart of the Alien',
                     'opengl_test_drive_clone': 'OpenGL Test Drive Remake', 'Dune 2 - The Maker': 'Dune II - The Maker',
                     'Play Freeciv!': 'Freeciv-web', 'ProjectX': 'Forsaken', 'Lyon': 'Roton',
                     'Mafia II: Toolkit': 'Mafia: Toolkit',
                     'Siege of Avalon Open Source': 'Siege of Avalon : Open Source', 'ss13remake': 'SS13 Remake',
                     'shadowgrounds': 'Shadowgrounds', 'RxWars': 'Prescription Wars', 'REDRIVER2': 'REDriver2',
                     'Super Mario Bros And Level Editor in C#': 'Mario Objects', 'Unitystation': 'unitystation',
                     'tetris': 'Just another Tetris™ clone', 'twin-e': 'TwinEngine',
                     'super-methane-brothers-gx': 'Super Methane Brothers for Wii and GameCube',
                     'CrossUO: Ultima Online': 'CrossUO', 'OpMon': 'OPMon', '3DGE': 'EDGE', 'ironseed_fpc': 'Ironseed',
                     '2048-python': '2048 Python', 'Free Heroes 2 - Enhanced': 'Free Heroes 2',
                     'KKnD': 'OpenKrush', 'bab-be-u': 'BAB BE U', 'urde': 'Metaforce', 'BananiaJS': 'Banania', 'CCOSS': 'Cortex Command - open source',
                     'Dune 2 - The Maker - Java version': 'Dune II - The Maker', 'Doom': 'DOOM', 'Eat the Whistle': 'Eat The Whistle',
                     'Fish Fillets NG': 'Fish Fillets - Next Generation',
                     'OpenMF': 'MafiaUnity', 'OpenRW "Open ReWrite"': 'OpenRW', 'OpenArena (gladiator management game)': 'OpenArena',
                     'Nodes of Yesnod remake': 'Nodes-of-Yesod', 'Serious-Sam-Android': 'Serious Sam Android', 'UnCiv': 'Unciv',
                     'LBA1 Classic (Community)': 'Little Big Adventure 1 - Engine source code', 'LBA2 Classic (Community)': 'Little Big Adventure 2 - Engine source code',
                     'OpenE2140': 'Earth 2140 on OpenRA', 'opene2140': 'OpenE2140', 'Warcraft 2000: Nuclear Epidemic': 'Warcraft 2000 Nuclear Epidemic',
                     'Abuse (Xenoveritas)': 'Abuse', 'aoe': 'Age of Empires Free Software Remake', 'Brány Skeldalu': 'The Gates of Skeldal',
                     'pacman (Rust)': 'Pacman (Rust)', 'Ozymandias': 'Akhenaten', 'Reflection Keen': 'ReflectionHLE',
                     'tetris - Just another Tetris™ clone': 'Just another Tetris™ clone', 'Sonic 3: Angel Island Revistied': 'Sonic 3: Angel Island Revisited',
                     '1010! Klooni': 'Klooni 1010!'}

# ignored osgc entries by name (for various reasons like unclear license etc.), in addition to our rejected entries
osgc_ignored_entries: list[str] = ["A Mouse's Vengeance", 'achtungkurve.com', 'AdaDoom3', 'Agendaroids', 'Alien 8', 'Ard-Reil',
                        'Balloon Fight', 'bladerunner (Engine within SCUMMVM)', 'Block Shooter', 'Bomb Mania Reloaded',
                        'boulder-dash', 'Cannon Fodder', 'Contra_remake', 'CosmicArk-Advanced', 'datastorm',
                        'Deuteros X', 'Minesweeper (DouglasMeyer)', 'Minesweeper (Vue.js)',
                        'div-columns', 'div-pacman2600', 'div-pitfall', 'div-spaceinvaders2600', 'FreedroidClassic',
                        'FreeRails 2', 'Glest Advanced Engine', 'HeadOverHeels', 'Jumping Jack 2: Worryingly Familiar',
                        'Jumping Jack: Further Adventures', 'LixD', 'Meridian 59 German Server 112',
                        'Meridian 59 Server 105', 'OpenGeneral', 'OpenKKnD', 'Tile World 2', 'BattleCity', '1JETPACK.EXE',
                        'D3es', 'Doom Classic for iOS', 'Prince of Persia (JS) - princejs.com', 'PseuWoW', 'Raptor (JS)',
                        'Shining Force 2 Reverse Engineer (SF2RE)', 'Super Methane Brothers (homebrew edition)',
                        'Amnesia: The Dark Descent (rework)', 'pacman (harto)']

# mapping of their licenses to ours: a tuple of our licenses that are regarded as equal (a license also matches our
# versioned variants, e.g. "CC-BY-SA" matches "CC-BY-SA-4.0"), licenses not in here are compared as they are
osgc_licenses_map: dict[str, tuple[str, ...]] = {
    'AFL3': ('AFL-3.0',), 'AGPL3': ('AGPL-3.0',), 'Apache': ('Apache-2.0',),
    'Artistic': ('Artistic License-1.0', 'Artistic License-2.0'), 'BSD': ('2-clause BSD', '3-clause BSD', '4-clause BSD'),
    'BSD2': ('2-clause BSD',), 'BSD4': ('4-clause BSD',), 'BSL': ('BSL-1.0',), 'GPL1': ('GPL-1.0',), 'GPL2': ('GPL-2.0',),
    'GPL3': ('GPL-3.0',), 'JRL': ('Java Research License',), 'LGPL2': ('LGPL-2.0', 'LGPL-2.1'), 'LGPL3': ('LGPL-3.0',),
    'MPL': ('MPL-1.1', 'MPL-2.0'), 'NGPL': ('NetHack General Public License',), 'OFL': ('OFL-1.1',),
    'PD': ('Public domain',), 'Zlib': ('zlib',)}

# mapping of their programming languages to ours (languages not in here are compared as they are)
osgc_languages_map: dict[str, str] = {
    'AMOS BASIC': 'Basic', 'BASIC': 'Basic', 'BlitzBasic': 'Basic', 'Common Lisp': 'Lisp', 'Delphi': 'Pascal',
    'ETP-Basic': 'Basic', 'Game Maker Language': 'GameMaker Language', 'QuickBASIC': 'Basic',
    'Visual Basic .NET': 'Visual Basic', 'VBA': 'Visual Basic'}

# mapping of their platforms to ours (other platforms, e.g. consoles or DOS, have no counterpart with us)
osgc_platforms_map: dict[str, str] = {platform: platform for platform in c.valid_platforms}

# names of originals/inspirations that are regarded as equal (their name -> our name), applied to both sides when
# comparing (our names are not always consistent either) and to their originals for new entries
osgc_originals_aliases: dict[str, str] = {
    '1010': '1010!', 'Anno series': 'Anno (series)', 'Areena 5': 'Arena 5', 'Battle Zone': 'Battlezone (1980)',
    'Caesar III': 'Caesar 3', 'Diabolika 2': "Diabolika 2: The Devil's Last Stand",
    'Eye of the Beholder II': 'Eye of the Beholder II: The Legend of Darkmoon', 'M.U.G.E.N': 'Mugen',
    'Marathon 2': 'Marathon 2: Durandal', 'Quake 2': 'Quake II', 'Quake 3': 'Quake III Arena',
    'Robbo': 'The Adventures of Robbo', 'Seven Kingdoms': 'Seven Kingdoms: Ancient Adversaries',
    'Shobon no Action': 'Shobon Action', 'Ultima IV': 'Ultima IV: Quest of the Avatar',
    'Ultima Underworld': 'Ultima Underworld 1', 'Ultima VI': 'Ultima VI: The False Prophet'}

# our keywords for their types (types not in here give no keyword)
osgc_type_keywords: dict[str, tuple[str, ...]] = {
    'remake': (c.remake_or_clone_keyword,), 'clone': (c.remake_or_clone_keyword,), 'tool': ('tool',),
    'similar': (), 'official': ()}

# aliases of frameworks/code dependencies (case-folded), applied to their and our values before comparing (versions
# of a framework are regarded as the same, they are often not distinguished on one of the sides)
framework_aliases: dict[str, str] = {
    'allegro4': 'allegro', 'allegro5': 'allegro', 'irrlicht engine': 'irrlicht', 'sdl-2': 'sdl', 'sdl2': 'sdl',
    'sdl3': 'sdl', 'sfml2': 'sfml'}

# prefixes of our own mirror repositories, they are not expected on osgameclones (stripped URLs, see url_key)
our_mirror_prefixes: tuple[str, ...] = ('codeberg.org/osgames/', 'gitlab.com/osgames/')

# the content values of osgameclones (our content keywords can combine several values with "+" and use other values
# like "original required", which are not compared)
osgc_content_values: tuple[str, ...] = ('commercial', 'free', 'open', 'swappable')

# conversion of osgc status to our state (None means no status given, N/A is used for tools; our state must be beta
# or mature)
osgc_status_map: dict[str | None, str] = {None: 'beta', 'N/A': 'beta', 'playable': 'mature', 'semi-playable': 'beta',
                                          'unplayable': 'beta'}


# Comparison configuration: which differences are noise and not reported. Only differences that are reported are
# counted in the summary of the report, so the summary shows which values could be added here.

# values that are not compared at all (after the mappings above, frameworks and multiplayer case-folded), on both sides
ignored_values: dict[str, set[str]] = {
    # generic licenses without information to compare (As-is: source available without a license)
    'licenses': {'As-is', 'Custom', 'Multiple'},
    # markup and data formats and web frameworks, we do not list them as code languages
    'code language': {'CSS', 'HTML', 'SCSS', 'SQL', 'TOML', 'Vue'},
    # low level graphics/system APIs, we usually do not list them as code dependency
    'frameworks': {'.net', 'directx', 'glew', 'glut', 'openal', 'opengl', 'opengl es', 'vulkan', 'webgl'},
    # we do not distinguish competitive multiplayer, massive and only exist with us
    'multiplayer': {'competitive', 'massive', 'only'},
    # platforms not known to us
    'platforms': set(),
}

# reported directions of the differences per compared field: 'osgc' reports values only osgameclones has while we have
# other values (could be added to our entry), 'missing' values osgameclones has while we have none at all (missing
# information with us), 'us' reports values only we have (could be wrong with us or missing on osgameclones)
reported_directions: dict[str, set[str]] = {
    'code language': {'osgc'},  # we often list secondary languages, osgameclones only the main ones
    'licenses': {'osgc', 'missing', 'us'},
    'frameworks': {'osgc'},  # many of our entries have no code dependencies (yet)
    'platforms': {'osgc'},  # many of our entries have no platforms (yet)
    'repo': {'osgc', 'missing', 'us'},
    'home': {'osgc'},  # which home page is the main one is a matter of taste
    'originals': {'osgc', 'missing', 'us'},
    'multiplayer': {'osgc', 'missing', 'us'},
    'content': {'osgc', 'missing', 'us'},
    'type': {'osgc', 'missing'},  # we have many more keywords
}

# reported state checks (mismatches between their status/development and our state), see compare_entries
# ('halted but not inactive' is not reported, their halted is set manually and often outdated, our inactive state is
# checked with the repository statistics of the maintenance app)
reported_state_checks: set[str] = {'not playable but mature', 'active but inactive', 'complete but not mature', 'ai'}

# known differences of single entries that are accepted and not reported anymore (our title -> compared fields)
ignored_differences: dict[str, set[str]] = {}


# Priority of the osgameclones entries we do not have as new entries (see priority): the score of an entry is the sum
# of the weights of its properties, the highest ranked ones are created as new entries.

# licenses that are no open source license (source available without license, custom licenses), entries with only
# these are excluded from the new entries (option of the action)
unlicensed_licenses: set[str] = {'As-is', 'Custom'}

# weights of the properties of a candidate for a new entry
priority_weights: dict[str, int] = {
    'repository on GitHub/GitLab/Codeberg': 3, 'repository on SourceForge': 2, 'repository elsewhere': 1,
    'playable': 3, 'semi-playable': 1,
    'active': 2, 'sporadic or complete': 1, 'halted': -1,
    'remake or clone': 2, 'official': 1,
    'only non-commercial licenses': -2,
    'home': 1, 'platforms': 1, 'frameworks': 1, 'screenshots': 1, 'description': 1, 'multiplayer': 1, 'content': 1,
    'known original': 1,  # an original that already inspired one of our entries (fits our inspirations)
    'common original': -2,  # an original that already inspired many of our entries (2048, Tetris, ...)
}

# number of our entries with the same original from which an original counts as common
common_original_threshold: int = 3


def unique_field_contents(entries: list[dict], field: str) -> list[str]:
    """
    Collects the distinct values of a field over all entries (used for reporting which values osgameclones uses).

    :param entries: the entries as dictionaries, entries without the field are skipped
    :param field: the field name, its content can be a single value or a list of values
    :return: the distinct values (as strings), sorted case-insensitively
    """
    unique_content = set()
    for entry in entries:
        if field in entry:
            unique_content.update(str(x) for x in _as_list(entry[field]))
    return sorted(unique_content, key=str.casefold)


def osgc_type_to_keywords(game_type: str | list[str] | None) -> list[str]:
    """
    Converts the osgc type (a single string or a list of strings) to our keywords (see osgc_type_keywords). Unknown
    types are kept as they are.

    :param game_type: the osgc type, a string, a list of strings or None
    :return: list of keywords without duplicates
    """
    keywords = []
    for value in _as_list(game_type):
        for keyword in osgc_type_keywords.get(value, (value,)):
            if keyword not in keywords:
                keywords.append(keyword)
    return keywords


def file_name(entry: dict) -> str:
    """
    Returns the file name of our entry (the field 'File' is the path of the entry file).
    """
    return pathlib.Path(entry['File']).name


def _as_list(value: Any) -> list:
    """
    Returns a field value of osgameclones as list: None gives an empty list, a list is copied, any other single value
    (usually a string, but for example also a date) is wrapped in a list.
    """
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    return [value]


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


def osgc_urls(osgc_entry: dict) -> list[str]:
    """
    Returns all URLs of an osgameclones entry (fields 'url' and 'repo').
    """
    return _as_list(osgc_entry.get('url')) + _as_list(osgc_entry.get('repo'))


def is_rejected(osgc_entry: dict, rejected_entries: list[dict[str, str | list[str]]]) -> tuple[bool, str | None]:
    """
    Tests if an osgameclones entry is one of our rejected entries.

    An entry is rejected if one of its URLs (fields 'url' and 'repo') is also a URL of a rejected entry (compared as
    keys, see url_key). An entry with the same name as a rejected entry is rejected too, unless both have URLs and
    none of them is shared; then the names are likely the same by accident and the entry is kept, with a warning that
    should be checked manually.

    :param osgc_entry: the osgameclones entry as dictionary (with 'name' and optionally 'url' and 'repo')
    :param rejected_entries: the rejected entries as read by rejected.read_rejected_file (with 'Title' and 'URLs')
    :return: tuple (is rejected, warning or None)
    """
    osgc_name = osgc_entry['name']
    osgc_keys = url_keys(osgc_urls(osgc_entry))
    name_matches = []
    for rejected_entry in rejected_entries:
        rejected_keys = url_keys(rejected_entry['URLs'])
        if osgc_keys & rejected_keys:
            return True, None
        if rejected_entry['Title'] == osgc_name:
            name_matches.append(rejected_keys)
    if not name_matches:
        return False, None
    # same name, rejected if the URLs do not contradict this (one side has no URLs)
    if not osgc_keys or any(not rejected_keys for rejected_keys in name_matches):
        return True, None
    warning = (f'{osgc_name} has the name of a rejected entry, but no URL in common '
               f'({", ".join(sorted(osgc_keys))}), kept, please check')
    return False, warning


def read_osgc_entries(osgc_path: pathlib.Path) -> list[dict]:
    """
    Reads all osgameclones entries from the YAML files of the osgameclones games folder.

    :param osgc_path: the games folder of a local clone of the osgameclones repository
    :return: the osgameclones entries as dictionaries (as read from the YAML files)
    """
    osgc_entries = []
    yaml = YAML(typ='safe', pure=True)
    for file in sorted(osgc_path.glob('*.yaml')):
        with open(file, 'r', encoding='utf-8') as stream:
            try:
                content = yaml.load(stream)
            except Exception as exc:
                raise RuntimeError(f'Cannot read osgameclones file {file}') from exc
        osgc_entries.extend(content or [])
    return osgc_entries


def report_osgc_structure(osgc_entries: list[dict]) -> list[str]:
    """
    Describes the structure of the (unfiltered) osgameclones entries: GitHub repositories with untypical URLs (ending
    with / or .git), the used field names and the values of the fields with few distinct values (with occurrences).

    :param osgc_entries: the osgameclones entries
    :return: the lines of the description
    """
    lines = []

    # git repos with untypical structure
    untypical = [f"{osgc_entry['name']} : {repo}" for osgc_entry in osgc_entries
                 for repo in _as_list(osgc_entry.get('repo')) if 'github' in repo and repo.endswith(('/', '.git'))]
    if untypical:
        lines.append('GitHub repositories with untypical URL (ending with / or .git):')
        lines.extend(f'  {x}' for x in untypical)

    # which fields do they have, which ones are mandatory
    osgc_fields = sorted({field for osgc_entry in osgc_entries for field in osgc_entry.keys()})
    lines.append(f"Fields: {', '.join(osgc_fields)}")
    mandatory_fields = [field for field in osgc_fields if all(field in osgc_entry for osgc_entry in osgc_entries)]
    lines.append(f"Fields every entry has: {', '.join(mandatory_fields)}")

    # values with occurrences (not for fields with mostly distinct values)
    for field in osgc_fields:
        if field in ('video', 'feed', 'url', 'repo', 'info', 'added', 'updated', 'images', 'name', 'originals'):
            continue
        flat_content = [str(x) for osgc_entry in osgc_entries if field in osgc_entry
                        for x in _as_list(osgc_entry[field])]
        statistics = u.unique_elements_and_occurrences(flat_content)
        statistics.sort(key=str.casefold)
        lines.append(f"{field}: {', '.join(statistics)}")
    return lines


def filter_osgc_entries(osgc_entries: list[dict], ignored_names: list[str],
                        rejected_entries: list[dict[str, str | list[str]]]) -> tuple[list[dict], list[str]]:
    """
    Removes the ignored osgameclones entries (by name) and our rejected entries (see is_rejected).

    :param osgc_entries: the osgameclones entries
    :param ignored_names: names of osgameclones entries to ignore
    :param rejected_entries: our rejected entries as read by rejected.read_rejected_file
    :return: tuple (remaining entries, messages: ignored names that do not exist anymore in osgameclones and
        warnings of is_rejected)
    """
    messages = []
    osgc_names = {osgc_entry['name'] for osgc_entry in osgc_entries}
    obsolete_names = sorted(set(ignored_names) - osgc_names, key=str.casefold)
    if obsolete_names:
        messages.append(f"Can un-ignore (not contained anymore in osgc with this name): {', '.join(obsolete_names)}")
    remaining_entries = []
    for osgc_entry in osgc_entries:
        if osgc_entry['name'] in ignored_names:
            continue
        rejected_entry, warning = is_rejected(osgc_entry, rejected_entries)
        if warning:
            messages.append(f'warning: {warning}')
        if not rejected_entry:
            remaining_entries.append(osgc_entry)
    return remaining_entries, messages


def normalize_osgc_entries(osgc_entries: list[dict]) -> list[str]:
    """
    Converts the osgameclones entries in place to our conventions, so these differences are not reported as
    deviations later: renames them to our names (osgc_name_aliases), converts languages (osgc_languages_map),
    platforms (osgc_platforms_map, unknown platforms are dropped), makes all
    list fields lists and prefixes the content values with "content ". Licenses are kept, they are compared with
    osgc_licenses_map.

    :param osgc_entries: the osgameclones entries, changed in place
    :return: messages (aliases that are not used anymore)
    """
    messages = []
    osgc_names = {osgc_entry['name'] for osgc_entry in osgc_entries}
    obsolete_aliases = sorted(set(osgc_name_aliases.keys()) - osgc_names, key=str.casefold)
    if obsolete_aliases:
        messages.append(f"Can un-rename (not contained anymore in osgc with this name): {', '.join(obsolete_aliases)}")
    for osgc_entry in osgc_entries:
        osgc_entry['name'] = osgc_name_aliases.get(osgc_entry['name'], osgc_entry['name'])
        for field in ('licenses', 'frameworks', 'multiplayer', 'url', 'repo', 'images'):
            if field in osgc_entry:
                osgc_entry[field] = _as_list(osgc_entry[field])
        if 'langs' in osgc_entry:
            osgc_entry['langs'] = [osgc_languages_map.get(x, x) for x in _as_list(osgc_entry['langs'])]
        if 'originals' in osgc_entry:
            osgc_entry['originals'] = _as_list(osgc_entry['originals'])
        if 'platforms' in osgc_entry:
            osgc_entry['platforms'] = [osgc_platforms_map[x] for x in _as_list(osgc_entry['platforms'])
                                       if x in osgc_platforms_map]
        if 'content' in osgc_entry:
            osgc_entry['content'] = ['content ' + x for x in _as_list(osgc_entry['content'])]
    return messages


def download_screenshots(osgc_entry: dict, our_file: str, screenshots: dict) -> None:
    """
    Downloads the screenshots of an osgameclones entry (only the first three images) that we do not have yet, fills
    our screenshots of the entry up to three, saves them as scaled JPG files in the screenshots folder and adds them
    to the screenshots overview (which is not written here).

    :param osgc_entry: the osgameclones entry (with optional field 'images')
    :param our_file: the file name of our entry without ".md"
    :param screenshots: the screenshots overview as read by osg.read_screenshots_overview, changed in place
    """
    their_images = _as_list(osgc_entry.get('images'))[:3]
    our_screenshots = screenshots.get(our_file, {})
    our_urls = [x[2].lstrip('!') for x in our_screenshots.values()]
    their_images = [x for x in their_images if x not in our_urls]
    their_images = their_images[:3 - len(our_urls)]  # only fill up to 3
    for image_url in their_images:
        try:
            response = requests.get(image_url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; WOW64)'},
                                    timeout=5, allow_redirects=True)
        except Exception:
            # SSLError or other
            continue
        image_url = response.url  # just in case it got redirected
        if response.status_code != requests.codes.ok:
            continue
        try:
            image = Image.open(BytesIO(response.content))
        except Exception:
            # PIL.UnidentifiedImageError
            continue
        if image.mode != 'RGB':
            image = image.convert('RGB')
        width = image.width
        height = image.height
        target_height = 128
        target_width = int(width / height * target_height)
        image_resized = image.resize((target_width, target_height), resample=Image.LANCZOS)
        index = len(our_screenshots) + 1
        if image_url.startswith(('https://camo.githubusercontent', 'https://web.archive.org',
                                 'https://user-content.gitlab', 'https://user-images.githubusercontent')) \
                or width <= 320:
            image_url = '!' + image_url
        our_screenshots[index] = [target_width, target_height, image_url]
        image_resized.save(c.screenshots_path / f'{our_file}_{index:02d}.jpg')
    if our_screenshots:
        screenshots[our_file] = our_screenshots


def _license_matches(osgc_license: str, our_license: str) -> bool:
    """
    Tests if one of their licenses corresponds to one of our licenses (see osgc_licenses_map). A license also matches
    our versioned variants of it (e.g. "CC-BY-SA" matches "CC-BY-SA-4.0").
    """
    for candidate in osgc_licenses_map.get(osgc_license, (osgc_license,)):
        if our_license == candidate:
            return True
        if our_license.startswith(candidate + '-') and our_license[len(candidate) + 1:][:1].isdigit():
            return True
    return False


def _original_key(name: str) -> str:
    """
    Returns the key of an original/inspiration name for comparing: the alias applied (osgc_originals_aliases), a
    trailing year in parentheses that distinguishes inspirations with the same name removed (e.g. "Battlezone (1980)")
    and case-folded.
    """
    name = osgc_originals_aliases.get(name, name)
    return re.sub(r'\s*\(\d{4}\)$', '', name).casefold()


def _set_difference(field: str, osgc_values: Iterable[str], our_values: Iterable[str],
                    key=lambda x: x) -> list[tuple[str, str, list[str]]]:
    """
    Compares the values of a field on both sides by a key function, ignoring the values in ignored_values, and
    returns the differences in the reported directions (see reported_directions).

    :return: list of (field, kind, values), kind is 'only osgc', 'missing with us' or 'only us'
    """
    ignored = ignored_values.get(field, set())
    osgc_values = [x for x in osgc_values if x not in ignored]
    our_values = [x for x in our_values if x not in ignored]
    osgc_keys = {key(x) for x in osgc_values}
    our_keys = {key(x) for x in our_values}
    only_osgc = sorted({x for x in osgc_values if key(x) not in our_keys}, key=str.casefold)
    only_us = sorted({x for x in our_values if key(x) not in osgc_keys}, key=str.casefold)
    return _directed_differences(field, only_osgc, only_us, bool(our_values))


def _directed_differences(field: str, only_osgc: list[str], only_us: list[str], we_have_values: bool) \
        -> list[tuple[str, str, list[str]]]:
    """
    Returns the differences of a field in the reported directions (see reported_directions). Values only osgameclones
    has are 'missing with us' if we have no values at all for this field.

    :return: list of (field, kind, values), kind is 'only osgc', 'missing with us' or 'only us'
    """
    directions = reported_directions.get(field, {'osgc', 'missing', 'us'})
    differences = []
    if only_osgc:
        if we_have_values and 'osgc' in directions:
            differences.append((field, 'only osgc', only_osgc))
        elif not we_have_values and 'missing' in directions:
            differences.append((field, 'missing with us', only_osgc))
    if only_us and 'us' in directions:
        differences.append((field, 'only us', only_us))
    return differences


def our_multiplayer_modes(keywords: list[str]) -> list[str]:
    """
    Extracts the multiplayer modes (case-folded) from our keywords ("multiplayer online + LAN" gives online and lan).

    :raises RuntimeError: if there is more than one multiplayer keyword
    """
    multiplayer = [x for x in keywords if x.startswith('multiplayer ')]
    if len(multiplayer) > 1:
        raise RuntimeError(f'More than one multiplayer keyword {multiplayer}')
    if not multiplayer:
        return []
    return [x.strip().casefold() for x in multiplayer[0][len('multiplayer '):].split('+') if x.strip()]


def compare_entries(osgc_entry: dict, our_entry: dict) -> list[tuple[str, str, list[str]]]:
    """
    Compares a (normalized) osgameclones entry with the matching entry of ours, field by field: languages, licenses,
    frameworks, platforms, repositories, home, originals, multiplayer, content, type and the state. Differences
    configured as noise (ignored_values, reported_directions, reported_state_checks, ignored_differences) are not
    returned.

    :param osgc_entry: the osgameclones entry (normalized, see normalize_osgc_entries)
    :param our_entry: our entry
    :return: list of differences (field, kind, values), kind is 'only osgc', 'only us' or 'mismatch'
    """
    differences = []
    our_keywords = our_entry['Keyword']  # essential field

    # code language
    if 'langs' in osgc_entry:
        differences += _set_difference('code language', osgc_entry['langs'], our_entry['Code language'],
                                       key=str.casefold)

    # licenses, theirs are compared with our code and assets licenses, ours only with the code licenses
    if 'licenses' in osgc_entry:
        ignored = ignored_values.get('licenses', set())
        osgc_licenses = [x for x in osgc_entry['licenses'] if x not in ignored]
        our_code_licenses = [x for x in our_entry['Code license'] if x not in ignored]  # essential field
        our_licenses = our_code_licenses + list(our_entry.get('Assets license', []))
        only_osgc = sorted(x for x in osgc_licenses if not any(_license_matches(x, y) for y in our_licenses))
        only_us = sorted(y for y in our_code_licenses if not any(_license_matches(x, y) for x in osgc_licenses))
        if not osgc_licenses:
            only_us = []  # nothing to compare with
        # an unknown license with us is missing information
        we_have_values = any(x not in ('?', 'unspecified') for x in our_licenses)
        differences += _directed_differences('licenses', only_osgc, only_us, we_have_values)

    # frameworks and our code dependencies (case-folded, with aliases)
    if 'frameworks' in osgc_entry:
        def framework_key(x):
            x = x.casefold()
            return framework_aliases.get(x, x)
        osgc_frameworks = [framework_key(x) for x in osgc_entry['frameworks']]
        our_frameworks = [framework_key(x) for x in our_entry.get('Code dependency', [])]
        differences += _set_difference('frameworks', osgc_frameworks, our_frameworks)

    # platforms (only the ones we know)
    if osgc_entry.get('platforms'):
        differences += _set_difference('platforms', osgc_entry['platforms'], our_entry.get('Platform', []))

    # repositories: their repositories should be among our repositories, downloads or homes; our main repository (the
    # first one that is not our own mirror) should be among their repositories or urls (URLs compared as keys)
    our_repos = [x for x in our_entry.get('Code repository', []) if x.strip()
                 and not url_key(x).startswith(our_mirror_prefixes)]
    our_keys = url_keys(our_repos + list(our_entry.get('Download', [])) + list(our_entry['Home']))
    osgc_repos = _as_list(osgc_entry.get('repo'))
    osgc_homes = _as_list(osgc_entry.get('url'))
    osgc_keys = url_keys(osgc_repos + osgc_homes)
    if osgc_repos:
        only_osgc = [x for x in osgc_repos if url_key(x) not in our_keys]
        only_us = [x for x in our_repos[:1] if url_key(x) not in osgc_keys]
        differences += _directed_differences('repo', only_osgc, only_us, bool(our_repos))

    # home: their url should be among our homes, repositories or downloads; our first home among their urls
    if osgc_homes:
        only_osgc = [x for x in osgc_homes if url_key(x) not in our_keys]
        only_us = [x for x in list(our_entry['Home'])[:1] if url_key(x) not in osgc_keys]
        differences += _directed_differences('home', only_osgc, only_us, True)

    # originals and our inspirations (our year suffixes are ignored)
    if 'originals' in osgc_entry:
        differences += _set_difference('originals', osgc_entry['originals'], our_entry.get('Inspiration', []),
                                       key=_original_key)

    # multiplayer and our multiplayer keyword
    if 'multiplayer' in osgc_entry:
        try:
            our_multiplayer = our_multiplayer_modes(our_keywords)
        except RuntimeError as e:
            raise RuntimeError(f'{file_name(our_entry)}: {e}') from e
        differences += _set_difference('multiplayer', [x.casefold() for x in osgc_entry['multiplayer']],
                                       our_multiplayer)

    # content and our content keywords (split into their values, values unknown to osgameclones are not compared)
    if 'content' in osgc_entry:
        our_content = ['content ' + value.strip() for x in our_keywords if x.startswith('content ')
                       for value in x[len('content '):].split('+')]
        our_content = [x for x in our_content if x[len('content '):] in osgc_content_values]
        differences += _set_difference('content', osgc_entry['content'], our_content)

    # type and our keywords (only types with keywords)
    if 'type' in osgc_entry:
        type_keywords = osgc_type_to_keywords(osgc_entry['type'])
        if type_keywords:
            differences += [(field, kind, values) for field, kind, values in
                            _set_difference('type', type_keywords, our_keywords) if kind != 'only us']

    # state checks
    our_state = our_entry['State']  # essential field
    our_inactive = osg.is_inactive(our_entry)
    osgc_status = osgc_entry.get('status')
    osgc_development = osgc_entry.get('development')
    checks = []
    if osgc_status in ('semi-playable', 'unplayable') and 'mature' in our_state:
        checks.append(('not playable but mature', f'osgc {osgc_status}, us mature'))
    if osgc_development == 'halted' and not our_inactive:
        checks.append(('halted but not inactive', 'osgc halted, us not inactive'))
    if osgc_development in ('very active', 'active') and our_inactive:
        checks.append(('active but inactive', f'osgc {osgc_development}, us inactive'))
    if osgc_development == 'complete' and 'mature' not in our_state:
        checks.append(('complete but not mature', 'osgc complete, us not mature'))
    if osgc_entry.get('ai') is True:
        checks.append(('ai', 'osgc: contains LLM-generated content'))
    differences += [('state' if check != 'ai' else 'ai', 'mismatch', [text]) for check, text in checks
                    if check in reported_state_checks]

    # accepted differences of this entry
    ignored_fields = ignored_differences.get(our_entry['Title'], set())
    return [difference for difference in differences if difference[0] not in ignored_fields]


def format_differences(differences: list[tuple[str, str, list[str]]]) -> list[str]:
    """
    Formats the differences of an entry (see compare_entries) as report lines.
    """
    return [f'  {field} : {kind} : {", ".join(values)}' for field, kind, values in differences]


def _repo_with_git(repo: str) -> str:
    """
    Returns a repository URL in our convention: GitHub, GitLab and Codeberg repositories end with .git.
    """
    repo = repo.strip().rstrip('/')
    if re.match(r'https://(github\.com|gitlab\.com|codeberg\.org)/[^/]+/[^/]+$', repo) and not repo.endswith('.git'):
        repo += '.git'
    return repo


def create_entry(osgc_entry: dict, filename: str) -> dict:
    """
    Creates our entry from a (normalized) osgameclones entry that we do not have. The entry is incomplete (for
    example the inactive year is "XX" and essential fields may be empty) and is completed manually after writing.

    :param osgc_entry: the osgameclones entry (normalized, see normalize_osgc_entries)
    :param filename: the file name of the new entry (with ".md")
    :return: the entry as dictionary, ready for osg.write_entry
    """
    entry = {'Title': osgc_entry['name'], 'File': filename}
    repos = [_repo_with_git(x) for x in _as_list(osgc_entry.get('repo'))]

    # home (mandatory on our side), the repository if there is no other url
    homes = _as_list(osgc_entry.get('url'))
    if not homes:
        homes = [x[:-4] if x.endswith('.git') else x for x in repos[:1]]
    entry['Home'] = homes

    # inspiration
    if 'originals' in osgc_entry:
        entry['Inspiration'] = [osgc_originals_aliases.get(x, x) for x in _as_list(osgc_entry['originals'])]

    # state
    state = [osgc_status_map.get(osgc_entry.get('status', None), 'beta')]
    if osgc_entry.get('development', None) == 'halted':
        state.append('inactive since XX')
    entry['State'] = state

    # code language (mandatory on our side)
    languages = [x for x in _as_list(osgc_entry.get('langs')) if x not in ignored_values.get('code language', set())]
    entry['Code language'] = languages

    # platform (in our order), 'Web' if not given and the only language is JavaScript or TypeScript
    platforms = [x for x in c.valid_platforms if x in _as_list(osgc_entry.get('platforms'))]
    if not platforms and len(languages) == 1 and languages[0] in ('JavaScript', 'TypeScript'):
        platforms = ['Web']
    if platforms:
        entry['Platform'] = platforms

    # keywords (mandatory on our side and needed for writing, an empty list is completed manually)
    keywords = osgc_type_to_keywords(osgc_entry.get('type', None))
    if 'multiplayer' in osgc_entry:
        keywords.append(f"multiplayer {' + '.join(x.casefold() for x in _as_list(osgc_entry['multiplayer']))}")
    if 'content' in osgc_entry:
        keywords.extend(_as_list(osgc_entry['content']))
    entry['Keyword'] = keywords

    # code repository (mandatory on our side)
    entry['Code repository'] = repos

    # code license (mandatory on our side), converted if unambiguous
    licenses = []
    for osgc_license in _as_list(osgc_entry.get('licenses')):
        candidates = osgc_licenses_map.get(osgc_license, (osgc_license,))
        licenses.append(candidates[0] if len(candidates) == 1 else osgc_license)
    entry['Code license'] = licenses or ['?']

    # code dependencies
    if 'frameworks' in osgc_entry:
        entry['Code dependency'] = _as_list(osgc_entry['frameworks'])

    # info as note
    if 'info' in osgc_entry:
        entry['Note'] = osgc_entry['info']

    # empty building
    entry['Building'] = {}
    return entry


def match_entries(osgc_entries: list[dict], our_entries: list[dict]) \
        -> tuple[list[tuple[dict, dict, str]], list[dict], list[tuple[dict, list[dict]]]]:
    """
    Matches the (normalized) osgameclones entries with our entries: first by name, then by URL (keys of their
    url/repo and our home/code repository, see url_key, without our mirrors). A URL match counts only if it is
    unique (exactly one of our entries).

    :return: tuple (matches as (osgc entry, our entry, 'name' or 'url'), unmatched osgameclones entries,
        ambiguous URL matches as (osgc entry, our entries))
    """
    our_entries_by_title = {}
    our_entries_by_key = {}
    for our_entry in our_entries:
        our_entries_by_title.setdefault(our_entry['Title'], []).append(our_entry)
        keys = url_keys(list(our_entry['Home']) + list(our_entry.get('Code repository', [])), skip_mirrors=True)
        for key in keys:
            if '/' in key:  # only keys with a path, a host alone is too generic
                our_entries_by_key.setdefault(key, []).append(our_entry)

    matches = []
    unmatched = []
    ambiguous = []
    for osgc_entry in osgc_entries:
        by_name = our_entries_by_title.get(osgc_entry['name'], [])
        if by_name:
            matches += [(osgc_entry, our_entry, 'name') for our_entry in by_name]
            continue
        candidates = {}
        for key in url_keys(osgc_urls(osgc_entry)):
            for our_entry in our_entries_by_key.get(key, []):
                candidates[file_name(our_entry)] = our_entry
        if len(candidates) == 1:
            matches.append((osgc_entry, next(iter(candidates.values())), 'url'))
        elif candidates:
            ambiguous.append((osgc_entry, list(candidates.values())))
        else:
            unmatched.append(osgc_entry)
    return matches, unmatched, ambiguous


def entries_missing_in_osgc(our_entries: list[dict], matched_files: set[str]) -> list[dict]:
    """
    Finds our entries that could be added to osgameclones: entries with an inspiration that are not a tool, library,
    framework or game engine, and that are not matched with an osgameclones entry (by name or URL).

    :param our_entries: our entries
    :param matched_files: the files of our entries that are matched with an osgameclones entry
    :return: our entries missing in osgameclones, in the order of our_entries
    """
    excluded_keywords = ('tool', 'library', 'framework', 'game engine')
    return [our_entry for our_entry in our_entries
            if 'Inspiration' in our_entry and file_name(our_entry) not in matched_files
            and not any(keyword in excluded_keywords for keyword in our_entry['Keyword'])]


def summarize_differences(all_differences: list[tuple[str, str, list[str]]], top: int = 15) -> list[str]:
    """
    Summarizes the differences of all entries: number per field and kind and the most frequent values (candidates
    for the mappings or the comparison configuration if they are noise).

    :param all_differences: the differences of all entries (see compare_entries)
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


def osgc_games_path() -> pathlib.Path:
    """
    Returns the games folder of the local clone of the osgameclones repository (key osgameclones-folder of the local
    config file, see constants.get_config).

    :raises RuntimeError: if the key is missing or the folder does not exist
    """
    folder = pathlib.Path(c.get_config('osgameclones-folder'))
    games = folder / 'games'
    if not games.is_dir():
        raise RuntimeError(f'No games folder in "{folder}" (key osgameclones-folder of {c.local_config_file}), '
                           f'expected a clone of the osgameclones repository')
    return games


def exclusion_reason(osgc_entry: dict, exclude_unlicensed: bool = True, exclude_ai: bool = False,
                     include_official: bool = True) -> str | None:
    """
    Tests if an osgameclones entry that we do not have is excluded from the candidates for new entries. An entry
    without a repository is always excluded (the code repository is mandatory with us), the others depending on the
    options.

    :param exclude_unlicensed: exclude entries with only unlicensed_licenses (or no license)
    :param exclude_ai: exclude entries that contain LLM-generated content (field ai)
    :param include_official: include official source releases of commercial games (type official)
    :return: None if the entry is a candidate, otherwise the reason why not
    """
    if not _as_list(osgc_entry.get('repo')):
        return 'no repository'
    if exclude_unlicensed and not [x for x in _as_list(osgc_entry.get('licenses')) if x not in unlicensed_licenses]:
        return 'no open source license'
    if exclude_ai and osgc_entry.get('ai') is True:
        return 'contains LLM-generated content'
    if not include_official and osgc_entry.get('type') == 'official':
        return 'official source release'
    return None


def inspiration_counts(our_entries: list[dict]) -> Counter:
    """
    Counts our entries per inspiration (by the comparison key of the names, see _original_key).
    """
    return Counter(_original_key(name) for entry in our_entries for name in entry.get('Inspiration', []))


def priority(osgc_entry: dict, our_inspiration_counts: Counter) -> tuple[int, list[str]]:
    """
    Rates how likely an (unmatched, normalized) osgameclones entry is a valid and useful new entry for us, with the
    weights of priority_weights: repository host, status, development, type, licenses, completeness of the metadata
    and its originals (known to us, but not already inspiring many of our entries).

    :param osgc_entry: the osgameclones entry (normalized, see normalize_osgc_entries)
    :param our_inspiration_counts: number of our entries per inspiration, see inspiration_counts
    :return: tuple (score, the reasons as "name (+weight)")
    """
    reasons = []

    hosts = {url_key(x).split('/')[0] for x in _as_list(osgc_entry.get('repo'))}
    if hosts & {'github.com', 'gitlab.com', 'codeberg.org'}:
        reasons.append('repository on GitHub/GitLab/Codeberg')
    elif 'sourceforge.net' in hosts:
        reasons.append('repository on SourceForge')
    elif hosts:
        reasons.append('repository elsewhere')

    reasons.append({'playable': 'playable', 'semi-playable': 'semi-playable'}.get(osgc_entry.get('status'), ''))
    reasons.append({'very active': 'active', 'active': 'active', 'sporadic': 'sporadic or complete',
                    'complete': 'sporadic or complete', 'halted': 'halted'}.get(osgc_entry.get('development'), ''))
    reasons.append({'remake': 'remake or clone', 'clone': 'remake or clone',
                    'official': 'official'}.get(osgc_entry.get('type'), ''))

    licenses = [x for x in _as_list(osgc_entry.get('licenses')) if x not in unlicensed_licenses]
    if licenses and all(x.startswith('CC-BY-NC') for x in licenses):
        reasons.append('only non-commercial licenses')

    for field, reason in (('url', 'home'), ('platforms', 'platforms'), ('frameworks', 'frameworks'),
                          ('images', 'screenshots'), ('info', 'description'), ('multiplayer', 'multiplayer'),
                          ('content', 'content')):
        if osgc_entry.get(field):
            reasons.append(reason)

    counts = [our_inspiration_counts.get(_original_key(x), 0) for x in _as_list(osgc_entry.get('originals'))]
    if any(counts):
        reasons.append('known original')
    if counts and max(counts) >= common_original_threshold:
        reasons.append('common original')

    reasons = [x for x in reasons if x and priority_weights.get(x, 0)]
    score = sum(priority_weights[x] for x in reasons)
    return score, [f'{x} ({priority_weights[x]:+d})' for x in reasons]


def rank_candidates(osgc_entries: list[dict], our_entries: list[dict], exclude_unlicensed: bool = True,
                    exclude_ai: bool = False, include_official: bool = True) \
        -> tuple[list[tuple[int, list[str], dict]], list[tuple[str, dict]]]:
    """
    Sorts the (unmatched, normalized) osgameclones entries by their priority as new entries (see priority), highest
    score first, then the most recently updated ones in osgameclones, then by name. Excluded entries (see
    exclusion_reason) are returned separately.

    :return: tuple (candidates as (score, reasons, entry), excluded entries as (reason, entry))
    """
    counts = inspiration_counts(our_entries)
    candidates = []
    excluded = []
    for osgc_entry in osgc_entries:
        reason = exclusion_reason(osgc_entry, exclude_unlicensed, exclude_ai, include_official)
        if reason:
            excluded.append((reason, osgc_entry))
        else:
            score, reasons = priority(osgc_entry, counts)
            candidates.append((score, reasons, osgc_entry))
    candidates.sort(key=lambda x: x[2]['name'].casefold())
    candidates.sort(key=lambda x: (x[0], str(x[2].get('updated', ''))), reverse=True)
    excluded.sort(key=lambda x: (x[0], x[1]['name'].casefold()))
    return candidates, excluded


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


@dataclass
class SyncResult:
    """
    The result of synchronize.

    report: the text of the report
    new_entries: the new entries to write (see write_new_entry), the highest ranked candidates
    screenshots_changed: whether screenshots were downloaded (the screenshots overview changed)
    summary: the first lines of the report (numbers), for the log
    """
    report: str
    new_entries: list[dict]
    screenshots_changed: bool
    summary: list[str]


def synchronize(our_entries: list[dict], rejected_entries: list[dict], osgc_entries: list[dict],
                existing_files: set[str], new_entries: int = 20, exclude_unlicensed: bool = True,
                exclude_ai: bool = False, include_official: bool = True, screenshots: dict | None = None,
                wants_cancel: Callable[[], bool] = lambda: False,
                progress: Callable[[int, int], None] = lambda done, total: None) -> SyncResult:
    """
    Synchronizes our entries with the osgameclones entries (see module docstring): filters and normalizes them,
    matches them with ours, compares the matched ones, ranks the others as candidates for new entries and creates the
    new entries for the highest ranked ones. Optionally downloads missing screenshots for matched entries. Writes no
    files except the downloaded screenshot images.

    :param our_entries: our entries
    :param rejected_entries: our rejected entries (see rejected.read_rejected_file)
    :param osgc_entries: the osgameclones entries (see read_osgc_entries), changed in place (normalized)
    :param existing_files: file names of the existing entry files (new entries get other names)
    :param new_entries: number of new entries to create
    :param exclude_unlicensed, exclude_ai, include_official: see exclusion_reason
    :param screenshots: the screenshots overview, if given missing screenshots of matched entries are downloaded and
        added to it (changed in place)
    :param wants_cancel: checked during the screenshot downloads, which stop early if it returns True
    :param progress: receives the progress of the screenshot downloads (done, total)
    :return: the result
    """
    structure = report_osgc_structure(osgc_entries)
    number_osgc_entries = len(osgc_entries)

    # eliminate the ignored and rejected entries, then convert to our conventions
    maintenance = []
    already_rejected = sorted(set(osgc_ignored_entries).intersection(x['Title'] for x in rejected_entries))
    if already_rejected:
        maintenance.append(f"Can un-ignore (already rejected by us): {', '.join(already_rejected)}")
    osgc_entries, messages = filter_osgc_entries(osgc_entries, osgc_ignored_entries, rejected_entries)
    maintenance += messages
    maintenance += normalize_osgc_entries(osgc_entries)

    # match them
    matches, unmatched, ambiguous = match_entries(osgc_entries, our_entries)
    for osgc_entry, our_entry, how in matches:
        if how == 'url':
            maintenance.append(f"Same URL, different name (add to osgc_name_aliases?): '{osgc_entry['name']}': "
                               f"'{our_entry['Title']}' ({file_name(our_entry)})")
    for osgc_entry, candidates in ambiguous:
        maintenance.append(f"URL shared with several of our entries: {osgc_entry['name']} - "
                           f"{', '.join(file_name(x) for x in candidates)}")

    # compare matched entries
    compared = []
    all_differences = []
    number_with_differences = 0
    for osgc_entry, our_entry, how in matches:
        differences = compare_entries(osgc_entry, our_entry)
        all_differences += differences
        if differences:
            number_with_differences += 1
            compared.append(f"{our_entry['Title']} ({file_name(our_entry)}"
                            f"{', osgc: ' + osgc_entry['name'] if how == 'url' else ''})")
            compared += format_differences(differences)

    # download missing screenshots of matched entries
    screenshots_changed = False
    if screenshots is not None:
        with_images = [(osgc_entry, our_entry) for osgc_entry, our_entry, _ in matches if osgc_entry.get('images')]
        for index, (osgc_entry, our_entry) in enumerate(with_images):
            if wants_cancel():
                break
            before = len(screenshots.get(file_name(our_entry)[:-3], {}))
            download_screenshots(osgc_entry, file_name(our_entry)[:-3], screenshots)
            screenshots_changed |= len(screenshots.get(file_name(our_entry)[:-3], {})) != before
            progress(index + 1, len(with_images))

    # rank the unmatched ones and create new entries for the highest ranked ones
    candidates, excluded = rank_candidates(unmatched, our_entries, exclude_unlicensed, exclude_ai, include_official)
    created = []
    created_lines = []
    existing_files = set(existing_files)
    for score, _, osgc_entry in candidates:
        if len(created) >= new_entries:
            break
        filename = new_entry_file_name(osgc_entry['name'], existing_files)
        if filename is None:
            continue
        existing_files.add(filename)
        created.append(create_entry(osgc_entry, filename))
        created_lines.append(f"{filename} ({osgc_entry['name']}, score {score})")
    candidate_lines = [f"{score:3d}  {osgc_entry['name']} ({', '.join(osgc_urls(osgc_entry))}): {', '.join(reasons)}"
                       for score, reasons, osgc_entry in candidates]
    excluded_lines = [f"{osgc_entry['name']} ({', '.join(osgc_urls(osgc_entry))}): {reason}"
                      for reason, osgc_entry in excluded]

    # our entries that could be added to them
    matched_files = {file_name(our_entry) for _, our_entry, _ in matches}
    missing = [f"{x['Title']} (https://github.com/Trilarion/opensourcegames/blob/master/entries/{file_name(x)})"
               for x in entries_missing_in_osgc(our_entries, matched_files)]

    # report
    by_url = sum(1 for _, _, how in matches if how == 'url')
    summary = [f'{len(our_entries)} entries with us, {len(rejected_entries)} rejected entries with us',
               f'{number_osgc_entries} entries in osgameclones, {len(osgc_entries)} after removing ignored and '
               f'rejected ones',
               f'{len(matches)} matches ({len(matches) - by_url} by name, {by_url} by URL), {len(ambiguous)} '
               f'ambiguous, {len(unmatched)} only in osgameclones ({len(candidates)} candidates for new entries, '
               f'{len(excluded)} excluded), {len(missing)} of ours could be added to osgameclones',
               f'{number_with_differences} matched entries with differences, {len(created)} new entries']
    options = (f'Options: new entries {new_entries}, exclude unlicensed {exclude_unlicensed}, exclude AI-flagged '
               f'{exclude_ai}, include official source releases {include_official}, download screenshots '
               f'{screenshots is not None}')
    report = ['osgameclones synchronization report', '', options, ''] + summary
    sections = [('Summary of the differences (number of entries, most frequent values)',
                 summarize_differences(all_differences)),
                ('Maintenance of the configuration', maintenance),
                ('Differences of matched entries', compared),
                ('New entries (incomplete, complete them manually)', created_lines),
                ('Candidates for new entries (score: reasons, highest first)', candidate_lines),
                ('Excluded from the candidates for new entries', excluded_lines),
                ('Our entries that could be added to osgameclones', missing),
                ('Structure of the osgameclones data', structure)]
    for title, lines in sections:
        report += ['', f'## {title} ({len(lines)} lines)' if lines else f'## {title} (none)', '']
        report += lines
    return SyncResult('\n'.join(report) + '\n', created, screenshots_changed, summary)
