"""
Synchronization with osgameclones (https://osgameclones.com, the YAML files of its repository).

Legacy script (run as module, see AGENTS.md, the settings are the parameters of main()). Reads our entries and the osgameclones data from a local clone of the
osgameclones repository (expected next to this repository as 11_osgameclones.git) and then
- removes the ignored osgameclones entries (osgc_ignored_entries) and our rejected entries (is_rejected),
- renames osgameclones entries to our names (osgc_name_aliases) and converts their licenses (osgc_licenses_map),
- prints the differences of the fields for entries contained in both (matched by name),
- optionally downloads missing screenshots for entries contained in both,
- creates new (incomplete) entries for osgameclones entries that we do not have (at most
  maximal_newly_created_entries per run, completed manually afterwards),
- prints our entries with an inspiration that osgameclones does not have.
The results are printed and reviewed manually, nothing is sent to osgameclones.

The fields of osgameclones are defined in schema/games.yaml of the osgameclones repository (field names and allowed
values change from time to time, the field statistics printed by this script show the current ones). Last checked
2026-12: added, content, development, feed, frameworks, images, info, langs, licenses, multiplayer, name, originals,
repo, status, type, updated, url, video (in the schema also: ai, platforms). Mandatory: name, originals, type, status,
langs, licenses, updated (and platforms).

Mapping osgameclones -> ours

name -> Title
originals -> Inspiration
type -> Keyword (remake, clone -> "remake or clone")
repo -> Code repository
url -> Home
development -> State (halted -> inactive)
status -> State (playable -> mature, semi-playable/unplayable -> beta, N/A or none -> ?)
multiplayer -> Keyword (multiplayer ...)
langs -> Code language
frameworks -> Code dependency
licenses -> Code license / Assets license (converted with osgc_licenses_map)
content -> Keyword (content ...)
info -> Note
images -> screenshots (optional download)
added, updated, feed, video: not used
"""

import pathlib
from collections.abc import Iterable
from typing import Any

from ruamel.yaml import YAML
import requests
from io import BytesIO
from PIL import Image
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

# conversion of their license names to ours (licenses not in here are kept as they are)
osgc_licenses_map: dict[str, str] = {'GPL2': 'GPL-2.0', 'GPL3': 'GPL-3.0', 'AGPL3': 'AGPL-3.0', 'LGPL3': 'LGPL-3.0',
                     'LGPL2': 'LGPL-2.0 or 2.1?', 'MPL': 'MPL-2.0', 'Apache': 'Apache-2.0',
                     'Artistic': 'Artistic License', 'Zlib': 'zlib', 'PD': 'Public domain', 'AFL3': 'AFL-3.0',
                     'BSD2': '2-clause BSD', 'BSD4': '4-clause BSD', 'BSL': 'BSL-1.0', 'JRL': 'Java Research License',
                     'NGPL': 'NetHack General Public License'}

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


def unique_field_contents(entries: list[dict], field: str) -> list[str]:
    """
    Collects the distinct values of a field over all entries (used for printing which values osgameclones uses).

    :param entries: the entries as dictionaries, entries without the field are skipped
    :param field: the field name, its content can be a single string or a list of strings
    :return: the distinct values, sorted case-insensitively
    """
    unique_content = set()
    for entry in entries:
        if field in entry:
            field_content = entry[field]
            if type(field_content) is list:
                unique_content.update(field_content)
            else:
                unique_content.add(field_content)
    unique_content = sorted(list(unique_content), key=str.casefold)
    return unique_content


def compare_sets(a: Iterable[str], b: Iterable[str], name: str, limit: str | None = None) -> str:
    """
    Compares the values of a field in osgameclones (a) and with us (b) and describes the differences in both
    directions.

    :param a: the values in osgameclones ("them")
    :param b: the values with us ("us")
    :param name: name of the compared field(s), prefix of each output line
    :param limit: None reports both directions, 'notus' only values that we have and they don't (" : them : "),
        'notthem' only values that they have and we don't (" : us : ")
    :return: one line per reported direction, empty if there is no reported difference
    """
    p = ''
    if not isinstance(a, set):
        a = set(a)
    if not isinstance(b, set):
        b = set(b)
    d = sorted(list(a - b))
    if d and limit != 'notus':
        p += f" {name} : us :  {', '.join(d)}\n"
    d = sorted(list(b - a))
    if d and limit != 'notthem':
        p += f" {name} : them : {', '.join(d)}\n"
    return p


def create_many_to_one_mapping(map: dict[tuple, Any]) -> dict:
    """
    Expands a mapping from tuples of keys to a value into a mapping from each single key to that value.
    Example: {('a', 'b'): 1} gives {'a': 1, 'b': 1}.

    :param map: mapping from tuples of keys to values
    :return: mapping from every single key to its value
    """
    result = {}
    for k, v in map.items():
        for key in k:
            result[key] = v
    return result


# conversion of osgc status to our state (None means no status given, N/A is used for tools)
osgc_status_map: dict[str | None, str] = create_many_to_one_mapping(
    {(None, 'N/A'): '?', ('playable',): 'mature', ('semi-playable', 'unplayable'): 'beta'})


def osgc_type_to_keywords(game_type: str | list[str] | None) -> list[str]:
    """
    Converts the osgc type (a single string or a list of strings) to our keywords. The osgc types 'remake' and 'clone'
    both map to our single keyword for remakes and clones, other types are kept as they are.

    :param game_type: the osgc type, a string, a list of strings or None
    :return: list of keywords without duplicates
    """
    if game_type is None:
        return []
    if isinstance(game_type, str):
        game_type = [game_type]
    keywords = []
    for value in game_type:
        keyword = c.remake_or_clone_keyword if value in c.obsolete_keywords else value
        if keyword not in keywords:
            keywords.append(keyword)
    return keywords


def _comparable_urls(urls: str | list[str] | None) -> set[str]:
    """
    Converts URLs (a single string, a list of strings or None) to a set of stripped, case-folded URLs that can be
    compared with each other. Empty URLs are dropped.
    """
    if urls is None:
        return set()
    if isinstance(urls, str):
        urls = [urls]
    return {u.strip_url(url.strip()).casefold() for url in urls if url.strip()}


def is_rejected(osgc_entry: dict, rejected_entries: list[dict[str, str | list[str]]]) -> tuple[bool, str | None]:
    """
    Tests if an osgameclones entry is one of our rejected entries.

    An entry is rejected if one of its URLs (fields 'url' and 'repo') is also a URL of a rejected entry. An entry with
    the same name as a rejected entry is rejected too, unless both have URLs and none of them is shared; then the
    names are likely the same by accident and the entry is kept, with a warning that should be checked manually.

    :param osgc_entry: the osgameclones entry as dictionary (with 'name' and optionally 'url' and 'repo')
    :param rejected_entries: the rejected entries as read by rejected.read_rejected_file (with 'Title' and 'URLs')
    :return: tuple (is rejected, warning or None)
    """
    osgc_name = osgc_entry['name']
    osgc_urls = _comparable_urls(osgc_entry.get('url')) | _comparable_urls(osgc_entry.get('repo'))
    name_matches = []
    for rejected_entry in rejected_entries:
        rejected_urls = _comparable_urls(rejected_entry['URLs'])
        if osgc_urls & rejected_urls:
            return True, None
        if rejected_entry['Title'] == osgc_name:
            name_matches.append(rejected_urls)
    if not name_matches:
        return False, None
    # same name, rejected if the URLs do not contradict this (one side has no URLs)
    if not osgc_urls or any(not rejected_urls for rejected_urls in name_matches):
        return True, None
    warning = (f'{osgc_name} has the name of a rejected entry, but no URL in common '
               f'({", ".join(sorted(osgc_urls))}), kept, please check')
    return False, warning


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


def read_osgc_entries(osgc_path: pathlib.Path) -> list[dict]:
    """
    Reads all osgameclones entries from the YAML files of the osgameclones games folder.

    :param osgc_path: the games folder of a local clone of the osgameclones repository
    :return: the osgameclones entries as dictionaries (as read from the YAML files)
    """
    osgc_entries = []
    yaml = YAML(typ='safe', pure=True)
    for file in sorted(osgc_path.iterdir()):
        with open(file, 'r', encoding='utf-8') as stream:
            try:
                content = yaml.load(stream)
            except Exception as exc:
                raise RuntimeError(f'Cannot read osgameclones file {file}') from exc
        osgc_entries.extend(content)
    return osgc_entries


def report_osgc_structure(osgc_entries: list[dict]) -> str:
    """
    Describes the structure of the (unfiltered) osgameclones entries: GitHub repositories with untypical URLs (ending
    with / or .git), the used field names and the values of the fields with few distinct values (with occurrences).

    :param osgc_entries: the osgameclones entries
    :return: the description for printing
    """
    report = ''

    # git repos with untypical structure
    untypical_structure = ''
    for osgc_entry in osgc_entries:
        for repo in _as_list(osgc_entry.get('repo')):
            if 'github' in repo and repo.endswith(('/', '.git')):
                untypical_structure += f" {osgc_entry['name']} : {repo}\n"
    if untypical_structure:
        report += f'Git repos in osgc with untypical URL\n{untypical_structure}'

    # which fields do they have
    osgc_fields = set()
    for osgc_entry in osgc_entries:
        osgc_fields.update(osgc_entry.keys())
    osgc_fields = sorted(osgc_fields)
    report += f"Unique osgc-fields\n {', '.join(osgc_fields)}\n"

    # values with occurrences (not for fields with mostly distinct values)
    for field in osgc_fields:
        if field in ('video', 'feed', 'url', 'repo', 'info', 'added', 'updated', 'images', 'name', 'originals'):
            continue
        flat_content = []
        for osgc_entry in osgc_entries:
            if field in osgc_entry:
                flat_content.extend(_as_list(osgc_entry[field]))
        statistics = u.unique_elements_and_occurrences(flat_content)
        statistics.sort(key=str.casefold)
        report += f"{field}: {', '.join(statistics)}\n"
    return report


def filter_osgc_entries(osgc_entries: list[dict], ignored_names: list[str],
                        rejected_entries: list[dict[str, str | list[str]]]) -> tuple[list[dict], list[str]]:
    """
    Removes the ignored osgameclones entries (by name) and our rejected entries (see is_rejected).

    :param osgc_entries: the osgameclones entries
    :param ignored_names: names of osgameclones entries to ignore
    :param rejected_entries: our rejected entries as read by rejected.read_rejected_file
    :return: tuple (remaining entries, messages to print: ignored names that do not exist anymore in osgameclones and
        warnings of is_rejected)
    """
    messages = []
    osgc_names = {osgc_entry['name'] for osgc_entry in osgc_entries}
    obsolete_names = set(ignored_names) - osgc_names
    if obsolete_names:
        messages.append(f'Can un-ignore {obsolete_names} because not contained anymore in osgc with this name.')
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
    deviations later: renames them to our names (osgc_name_aliases), converts the licenses to our license names
    (osgc_licenses_map, licenses are always a list afterwards) and prefixes the content values with "content ".

    :param osgc_entries: the osgameclones entries, changed in place
    :return: messages to print (aliases that are not used anymore)
    """
    messages = []
    osgc_names = {osgc_entry['name'] for osgc_entry in osgc_entries}
    obsolete_aliases = set(osgc_name_aliases.keys()) - osgc_names
    if obsolete_aliases:
        messages.append(f'Can un-rename {obsolete_aliases} because not contained anymore in osgc with this name.')
    for osgc_entry in osgc_entries:
        osgc_entry['name'] = osgc_name_aliases.get(osgc_entry['name'], osgc_entry['name'])
        if 'licenses' in osgc_entry:
            osgc_entry['licenses'] = [osgc_licenses_map.get(x, x) for x in _as_list(osgc_entry['licenses'])]
        if 'content' in osgc_entry:
            osgc_entry['content'] = ['content ' + x for x in _as_list(osgc_entry['content'])]
    return messages


def report_osgc_fields(osgc_entries: list[dict]) -> str:
    """
    Describes the fields of the (filtered and normalized) osgameclones entries: all used fields, the fields that all
    entries have and the distinct values of some fields.

    :param osgc_entries: the osgameclones entries
    :return: the description for printing
    """
    osgc_fields = set()
    for osgc_entry in osgc_entries:
        osgc_fields.update(osgc_entry.keys())
    report = f'unique osgc-fields: {osgc_fields}\n'

    mandatory_fields = {field for field in osgc_fields if all(field in osgc_entry for osgc_entry in osgc_entries)}
    report += f'mandatory osgc-fields: {mandatory_fields}\n'

    for label, field in (('development', 'development'), ('multiplayer', 'multiplayer'), ('type', 'type'),
                         ('languages', 'langs'), ('licenses', 'licenses'), ('status', 'status'),
                         ('framework', 'frameworks'), ('content', 'content')):
        report += f'osgc-{label}: {unique_field_contents(osgc_entries, field)}\n'
    return report


def similar_names(osgc_names: set[str], our_names: set[str], similarity_threshold: float) -> list[tuple[str, str]]:
    """
    Finds pairs of similar names (osgameclones name, our name), for example names that differ only slightly and could
    be the same game.

    :param similarity_threshold: pairs with a name similarity (osg.name_similarity) above this are returned
    :return: list of (osgameclones name, our name), sorted
    """
    pairs = [(osgc_name, our_name) for osgc_name in osgc_names for our_name in our_names
             if osg.name_similarity(osgc_name, our_name) > similarity_threshold]
    return sorted(pairs)


def download_screenshots(osgc_entry: dict, our_file: str, screenshots: dict) -> None:
    """
    Downloads the screenshots of an osgameclones entry (only the first three images) that we do not have yet, fills
    our screenshots of the entry up to three, saves them as scaled JPG files in the screenshots folder and adds them
    to the screenshots overview (which is not written here).

    :param osgc_entry: the osgameclones entry (with optional field 'images')
    :param our_file: the file name of our entry without ".md"
    :param screenshots: the screenshots overview as read by osg.read_screenshots_overview, changed in place
    """
    their_images = osgc_entry.get('images', [])[:3]
    our_screenshots = screenshots.get(our_file, {})
    our_urls = [x[2] for x in our_screenshots.values()]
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


# replacements of our code dependencies (case-folded) before comparing them with the osgameclones frameworks
our_framework_replacements: dict[str, str] = {'allegro4': 'allegro'}


def compare_entries(osgc_entry: dict, our_entry: dict) -> str:
    """
    Compares a (normalized) osgameclones entry with our entry of the same name, field by field: languages, licenses,
    frameworks, repositories, home, status and development, inspirations, multiplayer, content and type.

    :param osgc_entry: the osgameclones entry (normalized, see normalize_osgc_entries)
    :param our_entry: our entry
    :return: a summary of all differences, one line each (see compare_sets), empty if no differences are found
    """
    p = ''

    # compare their lang with our code language
    if 'langs' in osgc_entry:
        p += compare_sets(_as_list(osgc_entry['langs']), our_entry['Code language'], 'code language')

    # compare their license with our code and assets license
    if 'licenses' in osgc_entry:
        osgc_licenses = osgc_entry['licenses']
        our_code_licenses = our_entry['Code license']  # essential field
        our_assets_licenses = our_entry.get('Assets license', [])
        p += compare_sets(osgc_licenses, our_code_licenses + our_assets_licenses, 'licenses', 'notthem')
        p += compare_sets(osgc_licenses, our_code_licenses, 'licenses', 'notus')

    # compare their framework with our code dependencies (capitalization is ignored)
    if 'frameworks' in osgc_entry:
        osgc_frameworks = [x.casefold() for x in _as_list(osgc_entry['frameworks'])]
        our_frameworks = [x.casefold() for x in our_entry.get('Code dependency', [])]
        our_frameworks = [our_framework_replacements.get(x, x) for x in our_frameworks]
        p += compare_sets(osgc_frameworks, our_frameworks, 'framework/dependencies')

    # compare their repo with our code repository and download
    if 'repo' in osgc_entry:
        osgc_repos = [u.strip_url(url) for url in _as_list(osgc_entry['repo'])]
        osgc_repos = [x for x in osgc_repos if
                      not x.startswith('sourceforge.net/projects/')]  # we don't need the general sites there
        our_repos = [u.strip_url(url) for url in our_entry.get('Code repository', [])]
        our_repos = [x for x in our_repos if
                     not x.startswith('gitlab.com/osgames/')]  # we do not yet spread our own deeds (but we will some day)
        our_repos = [x for x in our_repos if
                     'cvs.sourceforge.net' not in x and 'svn.code.sf.net/p/' not in x]  # no cvs or svn anymore
        our_downloads = [u.strip_url(url) for url in our_entry.get('Download', [])]
        p += compare_sets(osgc_repos, our_repos + our_downloads, 'repo',
                          'notthem')  # if their repos are not in our downloads or repos
        p += compare_sets(osgc_repos, our_repos[:1], 'repo', 'notus')  # if our main repo is not in their repo

    # compare their url to our home (stripped urls)
    if 'url' in osgc_entry:
        osgc_urls = [u.strip_url(url) for url in _as_list(osgc_entry['url'])]
        our_urls = [u.strip_url(url) for url in our_entry['Home']]
        p += compare_sets(osgc_urls, our_urls, 'url/home', 'notthem')  # if their urls are not in our urls
        p += compare_sets(osgc_urls, our_urls[:1], 'url/home', 'notus')  # if our first url is not in their urls

    # compare their status with our state (playable can be beta/mature with us, but not playable must be beta)
    our_status = our_entry['State']  # essential field
    if 'status' in osgc_entry:
        osgc_status = osgc_entry['status']
        if osgc_status != 'playable' and 'mature' in our_status:
            p += f' status : mismatch : them {osgc_status}, us mature\n'

    # compare their development with our state
    if 'development' in osgc_entry:
        osgc_development = osgc_entry['development']
        our_inactive = osg.is_inactive(our_entry)
        if osgc_development == 'halted' and not our_inactive:
            p += ' development : mismatch : them halted - us not inactive\n'
        if osgc_development in ['very active', 'active'] and our_inactive:
            p += f' development : mismatch : them {osgc_development}, us inactive\n'
        if osgc_development == 'complete' and 'mature' not in our_status:
            p += ' development : mismatch : them complete, us not mature\n'

    our_keywords = our_entry['Keyword']  # essential field

    # compare their originals to our inspirations
    # (names with ',' are kept as they are, they are quoted in our entries, see osg.render_value)
    if 'originals' in osgc_entry:
        p += compare_sets(_as_list(osgc_entry['originals']), our_entry.get('Inspiration', []), 'originals')

    # compare their multiplayer with our keywords (multiplayer) (only lowercase comparison)
    if 'multiplayer' in osgc_entry:
        osgc_multiplayer = [x.casefold() for x in _as_list(osgc_entry['multiplayer'])]
        osgc_multiplayer = [x for x in osgc_multiplayer if x not in ['competitive']]  # ignored
        our_multiplayer = [x for x in our_keywords if x.startswith('multiplayer ')]
        if len(our_multiplayer) > 1:
            raise RuntimeError(f"{our_entry['File']}: more than one multiplayer keyword {our_multiplayer}")
        if our_multiplayer:
            our_multiplayer = [x.strip().casefold() for x in our_multiplayer[0][len('multiplayer '):].split('+')]
        p += compare_sets(osgc_multiplayer, our_multiplayer, 'multiplayer')

    # compare content with keywords (only to us because we have more than them)
    if 'content' in osgc_entry:
        p += compare_sets(_as_list(osgc_entry['content']), our_keywords, 'content/keywords', 'notthem')

    # compare their type to our keywords (only to us because we have more than them)
    if 'type' in osgc_entry:
        p += compare_sets(osgc_type_to_keywords(osgc_entry['type']), our_keywords, 'type/keywords', 'notthem')

    return p


def create_entry(osgc_entry: dict, filename: str) -> dict:
    """
    Creates our entry from a (normalized) osgameclones entry that we do not have. The entry is incomplete (for
    example the inactive year is "XX" and essential fields may be empty) and is completed manually after writing.

    :param osgc_entry: the osgameclones entry (normalized, see normalize_osgc_entries)
    :param filename: the file name of the new entry (with ".md")
    :return: the entry as dictionary, ready for osg.write_entry
    """
    entry = {'Title': osgc_entry['name'], 'File': filename}

    # home
    if 'url' in osgc_entry:
        entry['Home'] = _as_list(osgc_entry['url'])

    # inspiration
    if 'originals' in osgc_entry:
        entry['Inspiration'] = _as_list(osgc_entry['originals'])

    # state
    state = [osgc_status_map[osgc_entry.get('status', None)]]
    if osgc_entry.get('development', None) == 'halted':
        state.append('inactive since XX')
    entry['State'] = state

    # code language (mandatory on our side), platform 'Web' if the only language is JavaScript or TypeScript
    languages = _as_list(osgc_entry.get('langs'))
    entry['Code language'] = languages
    if len(languages) == 1 and languages[0] in ('JavaScript', 'TypeScript'):
        entry['Platform'] = ['Web']

    # keywords (mandatory on our side and needed for writing, an empty list is completed manually)
    keywords = osgc_type_to_keywords(osgc_entry.get('type', None))
    if 'multiplayer' in osgc_entry:
        keywords.append(f"multiplayer {' + '.join(_as_list(osgc_entry['multiplayer']))}")
    if 'content' in osgc_entry:
        keywords.extend(_as_list(osgc_entry['content']))
    entry['Keyword'] = keywords

    # code repository (mandatory on our side), we have them with .git on github/gitlab
    entry['Code repository'] = [repo + '.git' if repo.startswith('https://git') and not repo.endswith('.git')
                                else repo for repo in _as_list(osgc_entry.get('repo'))]

    # code license (mandatory on our side)
    entry['Code license'] = _as_list(osgc_entry.get('licenses')) or ['unspecified']

    # code dependencies
    if 'frameworks' in osgc_entry:
        entry['Code dependency'] = _as_list(osgc_entry['frameworks'])

    # info as note
    if 'info' in osgc_entry:
        entry['Note'] = osgc_entry['info']

    # empty building
    entry['Building'] = {}
    return entry


def entries_missing_in_osgc(our_entries: list[dict], osgc_names: set[str]) -> list[dict]:
    """
    Finds our entries that could be added to osgameclones: entries with an inspiration that are not a tool, library,
    framework or game engine, and that osgameclones does not have (by name).

    :param our_entries: our entries
    :param osgc_names: the names of the (normalized) osgameclones entries
    :return: our entries missing in osgameclones, in the order of our_entries
    """
    excluded_keywords = ('tool', 'library', 'framework', 'game engine')
    return [our_entry for our_entry in our_entries
            if 'Inspiration' in our_entry and our_entry['Title'] not in osgc_names
            and not any(keyword in excluded_keywords for keyword in our_entry['Keyword'])]


def main(similarity_threshold: float = 0.8, maximal_newly_created_entries: int = 20, check_similar_names: bool = False,
         download_missing_screenshots: bool = False, osgc_path: pathlib.Path | None = None) -> None:
    """
    Runs the synchronization with osgameclones (see module docstring) and prints the results.

    :param similarity_threshold: name similarity above which names are reported as similar (if check_similar_names)
    :param maximal_newly_created_entries: at most this many new entries are created (and written) per run
    :param check_similar_names: print similar names of osgameclones entries and our entries (slow)
    :param download_missing_screenshots: download up to three screenshots from osgameclones for common entries
    :param osgc_path: the games folder of a local clone of osgameclones, default: 11_osgameclones.git/games next to
        this repository (specific for the local constellation of the maintainer)
    """
    if osgc_path is None:
        osgc_path = c.root_path.parent / '11_osgameclones.git' / 'games'

    # read our database
    our_entries = osg.read_entries()
    print(f'{len(our_entries)} entries with us')

    # read our list of rejected entries
    our_rejected_entries = rejected.read_rejected_file()
    print(f'{len(our_rejected_entries)} ignored entries with us')
    already_rejected = set(osgc_ignored_entries).intersection(entry['Title'] for entry in our_rejected_entries)
    if already_rejected:
        print(f'Specific ignored entries {already_rejected} can be unignored, because already rejected by us.')

    # read screenshots
    screenshots = osg.read_screenshots_overview()

    # read osgameclones data
    osgc_entries = read_osgc_entries(osgc_path)
    print(f'{len(osgc_entries)} entries in osgameclones')
    print(report_osgc_structure(osgc_entries), end='')

    # eliminate the ignored and rejected entries, then convert to our conventions
    osgc_entries, messages = filter_osgc_entries(osgc_entries, osgc_ignored_entries, our_rejected_entries)
    messages += normalize_osgc_entries(osgc_entries)
    for message in messages:
        print(message)
    print(report_osgc_fields(osgc_entries), end='')

    # just the names
    osgc_names = {x['name'] for x in osgc_entries}
    our_names = {x['Title'] for x in our_entries}
    common_names = osgc_names & our_names
    print(f'{len(common_names)} both, {len(osgc_names - common_names)} only osgameclones, '
          f'{len(our_names - common_names)} only us')
    if check_similar_names:
        print('look for similar names (theirs - ours)')
        for osgc_name, our_name in similar_names(osgc_names - common_names, our_names - common_names,
                                                 similarity_threshold):
            print(f' {osgc_name} - {our_name}')

    # our entries by title (titles are not necessarily unique)
    our_entries_by_title = {}
    for our_entry in our_entries:
        our_entries_by_title.setdefault(our_entry['Title'], []).append(our_entry)

    newly_created_entries = 0
    for osgc_entry in osgc_entries:
        osgc_name = osgc_entry['name']
        matching_entries = our_entries_by_title.get(osgc_name, [])

        # entries in both: download screenshots and compare
        for our_entry in matching_entries:
            if download_missing_screenshots:
                download_screenshots(osgc_entry, our_entry['File'][:-3], screenshots)
            differences = compare_entries(osgc_entry, our_entry)
            if differences:
                print(f'{osgc_name}\n{differences}')

        # a new entry, that we have never seen, create an incomplete entry of our own (completed manually)
        if not matching_entries:
            if newly_created_entries >= maximal_newly_created_entries:
                continue
            print(f'create new entry for {osgc_name}')
            filename = osg.canonical_name(osgc_name) + '.md'
            if (c.entries_path / filename).is_file():
                print(f'warning: file {filename} already existing, save under slightly different name')
                filename = filename[:-3] + '-duplicate.md'
                if (c.entries_path / filename).is_file():
                    continue  # just for safety reasons
            entry = create_entry(osgc_entry, filename)
            print(entry)
            osg.write_entry(entry, False, check='warn')  # new entries are incomplete and completed manually
            newly_created_entries += 1

    # save updated screenshots if they could have changed
    if download_missing_screenshots:
        osg.write_screenshots_overview(screenshots)

    # our entries that could be added to them
    print('entries that could be added to them:')
    for our_entry in entries_missing_in_osgc(our_entries, osgc_names):
        print(f"- [{our_entry['Title']}](https://github.com/Trilarion/opensourcegames/blob/master/entries/"
              f"{our_entry['File']})")


if __name__ == "__main__":
    main()
