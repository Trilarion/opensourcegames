"""
Tests for the synchronization with LibreGameWiki (osgl.sync.libregamewiki). No network access: small wikitext samples
in the format of the real pages and a fake API.
"""

import pytest

from osgl import parse
from osgl.sync import libregamewiki as lgw

WIKITEXT = """{{Gameinfo
|title          = Space Game
|image          = File:Space.png
|genres         = [[:Category:Real-time strategy games|RTS]], [[:Category:Historical games|Historical]]
|developer      = [[Some Studio]]
|code license   = [[GNU General Public License|GPLv2]]<ref name="lic">[https://example.org/COPYING License]</ref>
|media license  = [[Creative Commons Attribution-ShareAlike|CC BY-SA]] 3.0
|engine         = [[Pyrogenesis]]
|release date   = February 18{{th}}, 2026
|release date iso = 2026-02-18
|languages      = [[:Category:C++ games|C++]], [[:Category:JavaScript games|JS]], HTML
|library        = [[Simple DirectMedia Layer|SDL2]]<br/>[[OpenAL]]
|platforms      = {{Windows}}, {{Linux}} {{Mac}}, {{Haiku}}, Amiga 500
|link homepage  = https://space-game.org/
|link scmweb    = https://github.com/space/space-game
|scm            = git clone https://github.com/space/space-game.git --branch dev
|link chatweb   =
}}
'''Space Game''' is a game. {{Gameinfo|title=Not this one}}
"""


def make_page(title: str, wikitext: str = WIKITEXT, categories=('Games',), redirects=()) -> dict:
    """
    A downloaded page as returned by download_pages.
    """
    return {'pageid': 1, 'title': title, 'wikitext': wikitext, 'categories': list(categories),
            'redirects': list(redirects)}


def make_entry(title: str, homes=(), repos=(), **fields) -> dict:
    """
    One of our entries with the essential fields.
    """
    entry = {'Title': title, 'File': lgw.osg.canonical_name(title) + '.md', 'Home': list(homes) or ['https://x.org'],
             'State': ['beta'], 'Keyword': ['strategy'], 'Code repository': list(repos), 'Code language': ['C++'],
             'Code license': ['GPL-2.0']}
    entry.update(fields)
    return entry


def test_find_template_and_parameters():
    """
    The first use of the infobox is found with nested templates and links, parameters without value are dropped and
    "|" inside links does not split.
    """
    content = lgw.find_template(WIKITEXT, 'gameinfo')
    assert content.startswith('Gameinfo')
    assert 'Not this one' not in content
    parameters = lgw.template_parameters(content)
    assert parameters['title'] == 'Space Game'
    assert parameters['genres'].startswith('[[:Category:Real-time strategy games|RTS]]')
    assert 'link chatweb' not in parameters
    assert lgw.find_template('no infobox here', 'Gameinfo') is None
    # an unclosed template does not fail
    assert lgw.template_parameters(lgw.find_template('{{Gameinfo|title=A', 'Gameinfo')) == {'title': 'A'}


def test_clean_value():
    """
    References, comments, templates and markup are removed, links become their text or the category name.
    """
    assert lgw.clean_value('[[GNU General Public License|GPLv2]]<ref name="x">[https://a.org A]</ref>') == 'GPLv2'
    assert lgw.clean_value('[[GPL]] v3<ref name=y/> <!-- comment -->') == 'GPL v3'
    assert lgw.clean_value('February 18{{th}}, 2026') == 'February 18, 2026'
    assert lgw.clean_value('A<br>B') == 'A, B'
    assert lgw.clean_value("'''Bold''' [https://a.org text]") == 'Bold text'
    assert lgw.clean_value('[[:Category:C++ games|CPP]]') == 'CPP'
    assert lgw.clean_value('[[:Category:C++ games|CPP]]', prefer_category=True) == 'C++'
    assert lgw.clean_value('[[:Category:Lua games]]') == 'Lua'


def test_scm_url():
    """
    The repository of a checkout command or a URL, downloads of archives are no repositories.
    """
    assert lgw.scm_url('git clone https://github.com/a/b.git --branch dev') == 'https://github.com/a/b.git'
    assert lgw.scm_url('svn checkout svn://svn.code.sf.net/p/x/code/trunk') == 'svn://svn.code.sf.net/p/x/code/trunk'
    assert lgw.scm_url('hg clone https://hg.example.org/x') == 'https://hg.example.org/x'
    assert lgw.scm_url('https://sourceforge.net/projects/x/files/x/0.1/x.tar.gz') == ''
    assert lgw.scm_url('https://example.org/x-1.0.zip') == ''
    assert lgw.scm_url('') == ''


@pytest.mark.parametrize('text, expected', [
    ('GPL', 'GPL-?'), ('GNU GPL', 'GPL-?'), ('GNU General Public License', 'GPL-?'), ('GPLv2', 'GPL-2.0'),
    ('GPLv2+', 'GPL-2.0'), ('GPL v2 or later', 'GPL-2.0'), ('GNU General Public License v3', 'GPL-3.0'),
    ('GPL version 2.0', 'GPL-2.0'), ('GPL 3.0', 'GPL-3.0'), ('GPLv1', None), ('LGPL', 'LGPL-?'),
    ('LGPLv2.1', 'LGPL-2.1'), ('GNU LGPL v3', 'LGPL-3.0'), ('AGPLv3+', 'AGPL-3.0'), ('AGPL', 'AGPL-3.0'),
    ('GNU Affero General Public License v2', None), ('MIT License', 'MIT'), ('Expat license', 'MIT'),
    ('Modified BSD License', '3-clause BSD'), ('2-clause BSD', '2-clause BSD'), ('Original BSD License', '4-clause BSD'),
    ('BSD', 'BSD'), ('zlib/libpng license', 'zlib'), ('Apache 2.0', 'Apache-2.0'), ('public domain', 'Public domain'),
    ('PD', 'Public domain'), ('CC0', 'CC0'), ('CC BY-SA 3.0', 'CC-BY-SA-3.0'), ('CC-BY-SA', 'CC-BY-SA'),
    ('CC BY 4.0', 'CC-BY-4.0'), ('Creative Commons Attribution-ShareAlike 3.0 Unported License', 'CC-BY-SA-3.0'),
    ('CC BY-NC-SA 4.0', 'CC-BY-NC-SA-4.0'), ('ISC', 'ISC'), ('WTFPL', 'WTFPL'), ('no media', 'no media'),
    ('Nethack General Public License', 'NetHack General Public License'), ('MPL 2.0', 'MPL-2.0'),
    ('Poetic License', None), ('various', None), ('', None)])
def test_our_license(text, expected):
    """
    Licenses of LGW in our spelling, unversioned GPL and LGPL become GPL-? and LGPL-?.
    """
    assert lgw.our_license(text) == expected


def test_license_matches():
    """
    Unversioned licenses match their versioned variants in both directions, different versions do not match.
    """
    assert lgw.license_matches('GPL-?', 'GPL-3.0')
    assert not lgw.license_matches('GPL-?', 'LGPL-2.1')
    assert lgw.license_matches('CC-BY-SA', 'CC-BY-SA-4.0')
    assert lgw.license_matches('CC-BY-SA-3.0', 'CC-BY-SA')
    assert lgw.license_matches('BSD', '3-clause BSD')
    assert not lgw.license_matches('GPL-2.0', 'GPL-3.0')
    assert not lgw.license_matches('CC-BY', 'CC-BY-SA-3.0')


def test_our_languages_and_platforms():
    """
    Languages and platforms in our spelling, ignored ones dropped, unknown ones returned separately.
    """
    assert lgw.our_languages(['C++', 'lua', 'Gambas 3.x', 'HTML', 'Free Pascal (game)', 'Brainfuck']) == \
        (['C++', 'Lua', 'Basic', 'Pascal'], ['Brainfuck'])
    assert lgw.platform_items('{{Linux}} {{Windows}}, GNU/Linux, Mac OS X, {{DOS}}, Browser game, Wonderswan') == \
        (['Windows', 'Linux', 'macOS', 'Web'], ['Wonderswan'])
    assert lgw.platform_items('<!-- nothing known -->') == ([], [])


def test_parse_page():
    """
    The infobox values of a page converted to our conventions.
    """
    game = lgw.parse_page(make_page('Space Game', categories=('Games', 'GPL games'), redirects=('Spacegame',)))
    assert game.has_infobox
    assert game.url == 'https://libregamewiki.org/Space_Game'
    assert game.infobox_title == ''  # equal to the page title
    assert game.names() == ['Space Game', 'Spacegame']
    assert game.homepage == 'https://space-game.org/'
    assert game.scm == 'https://github.com/space/space-game.git'
    assert game.scm_web == 'https://github.com/space/space-game'
    assert game.repos() == ['https://github.com/space/space-game.git']  # the same repository only once
    assert game.code_licenses == ['GPL-2.0']
    assert game.media_licenses == ['CC-BY-SA-3.0']
    assert game.languages == ['C++', 'JavaScript']
    assert game.platforms == ['Windows', 'Linux', 'macOS']
    assert game.unmapped == {'platform': ['Amiga 500']}
    assert game.engines == ['Pyrogenesis']
    assert game.libraries == ['SDL2', 'OpenAL']
    assert game.developers == ['Some Studio']
    assert game.genres == ['Real-time strategy', 'Historical']
    assert game.release_date == '2026-02-18'

    assert not lgw.parse_page(make_page('Empty', 'no infobox')).has_infobox
    aliased = lgw.parse_page(make_page('Atanks', '{{Gameinfo|title=Atomic tanks}}'))
    assert aliased.name == 'Atomic Tanks' and aliased.infobox_title == 'Atomic tanks'


def test_exclusion_reason():
    """
    Excluded categories, game jam entries and Luanti games (with their options) and games without URL.
    """
    game = lgw.parse_page(make_page('Space Game'))
    assert lgw.exclusion_reason(game) is None
    game.categories = ['Articles flagged for deletion']
    assert lgw.exclusion_reason(game) == 'flagged for deletion on LGW'
    game.categories = ['LibreJam entries']
    assert lgw.exclusion_reason(game).startswith('game jam')
    assert lgw.exclusion_reason(game, include_game_jams=True) is None
    game.categories = ['Luanti games']
    assert lgw.exclusion_reason(game) == 'game for Luanti'
    assert lgw.exclusion_reason(game, include_luanti=True) is None
    game.categories = ['Commercial games']  # open source releases of commercial games stay candidates
    assert lgw.exclusion_reason(game) is None
    no_url = lgw.parse_page(make_page('No URL', '{{Gameinfo|code license=GPL}}'))
    assert lgw.exclusion_reason(no_url) == 'no homepage and no repository'


def test_match_games():
    """
    Matches by name (title, alias, infobox title, redirect), by unique URL and by name key; ambiguous URLs and URLs of
    entries matched by name with another page (siblings) are no matches.
    """
    ours = [make_entry('Space Game'), make_entry('Atomic Tanks'), make_entry('Other Title'),
            make_entry('Redirected'), make_entry('By URL', homes=['https://by-url.org/game']),
            make_entry('Shared A', homes=['https://github.com/team/shared']),
            make_entry('Shared B', repos=['https://github.com/team/shared.git']),
            make_entry('The Key-Game!')]
    pages = [make_page('Space Game'), make_page('Atanks', '{{Gameinfo}}'),
             make_page('Other', '{{Gameinfo|title=Other Title}}'), make_page('Redirect', '{{Gameinfo}}',
                                                                              redirects=('Redirected',)),
             make_page('URL Game', '{{Gameinfo|link homepage=http://www.by-url.org/game/}}'),
             make_page('Ambiguous', '{{Gameinfo|link scmweb=https://github.com/team/shared}}'),
             make_page('Key Game', '{{Gameinfo}}'), make_page('Unknown', '{{Gameinfo}}')]
    games = [lgw.parse_page(page) for page in pages]
    matching = lgw.match_games(games, ours)
    matched = {game.title: (our_entry['Title'], how) for game, our_entry, how in matching.matches}
    assert matched == {'Space Game': ('Space Game', 'title'), 'Atanks': ('Atomic Tanks', 'alias'),
                       'Other': ('Other Title', 'infobox title'), 'Redirect': ('Redirected', 'redirect'),
                       'URL Game': ('By URL', 'url'), 'Key Game': ('The Key-Game!', 'name key')}
    assert [(game.title, len(found)) for game, found in matching.ambiguous] == [('Ambiguous', 2)]
    assert not matching.siblings
    assert [game.title for game in matching.unmatched] == ['Unknown']


def test_match_sibling():
    """
    A unique URL of an entry that is matched by name with another page is a sibling, not a match.
    """
    ours = [make_entry('Freedroid RPG', repos=['https://github.com/freedroid/freedroid.git'])]
    games = [lgw.parse_page(make_page('Freedroid RPG', '{{Gameinfo}}')),
             lgw.parse_page(make_page('Freedroid', '{{Gameinfo|link scmweb=https://github.com/freedroid/freedroid}}'))]
    matching = lgw.match_games(games, ours)
    assert [(game.title, how) for game, _, how in matching.matches] == [('Freedroid RPG', 'title')]
    assert [(game.title, our_entry['Title']) for game, our_entry in matching.siblings] == \
        [('Freedroid', 'Freedroid RPG')]


def test_similar_names():
    """
    Possible matches by similarity and by a name key that begins the other one.
    """
    ours = [make_entry('Blobwars: Metal Blob Solid'), make_entry('LambdaRogue: The Book of Stars'),
            make_entry('Completely Different')]
    games = [lgw.parse_page(make_page('Blob Wars Episode 1 : Metal Blob Solid', '{{Gameinfo}}')),
             lgw.parse_page(make_page('LambdaRogue', '{{Gameinfo}}')),
             lgw.parse_page(make_page('Nothing Alike', '{{Gameinfo}}'))]
    possible = lgw.similar_names(games, ours)
    assert [(game.title, our_entry['Title']) for game, our_entry, _ in possible] == [
        ('Blob Wars Episode 1 : Metal Blob Solid', 'Blobwars: Metal Blob Solid'),
        ('LambdaRogue', 'LambdaRogue: The Book of Stars')]


def test_compare_entries():
    """
    Differences in the reported directions, unversioned licenses match versioned ones, a release after our inactive
    year is a mismatch.
    """
    game = lgw.parse_page(make_page('Space Game'))
    game.code_licenses = ['GPL-?']
    our_entry = make_entry('Space Game', homes=['https://space-game.org'],
                           repos=[parse.Value('https://github.com/space/space-game.git', '@stars 3'),
                                  'https://codeberg.org/osgames/space-game.git'],
                           State=['beta', 'inactive since 2020'], Platform=['Linux'],
                           **{'Code license': ['GPL-3.0'], 'Code language': ['C++', 'Python'],
                              'Code dependency': ['SDL']})
    differences = lgw.compare_entries(game, our_entry)
    assert ('platform', 'only lgw', ['macOS', 'Windows']) in differences
    assert ('code language', 'only lgw', ['JavaScript']) in differences
    assert ('code dependency', 'only lgw', ['pyrogenesis']) in differences  # sdl2 is sdl, openal is ignored
    assert ('assets license', 'missing with us', ['CC-BY-SA-3.0']) in differences
    assert ('state', 'mismatch', ['LGW release 2026-02-18, us inactive since 2020']) in differences
    assert ('developer', 'missing with us', ['Some Studio']) in differences
    fields = {difference[0] for difference in differences}
    assert 'code license' not in fields  # GPL-? matches GPL-3.0
    assert 'home' not in fields and 'repo' not in fields

    our_entry['Code license'] = ['MIT']
    our_entry['Code repository'] = ['https://gitlab.com/other/space-game.git']
    differences = lgw.compare_entries(game, our_entry)
    assert ('code license', 'only lgw', ['GPL-?']) in differences
    assert ('code license', 'only us', ['MIT']) in differences
    assert ('repo', 'only lgw', ['https://github.com/space/space-game.git']) in differences
    assert ('repo', 'only us', ['https://gitlab.com/other/space-game.git']) in differences

    lgw.IGNORED_DIFFERENCES['Space Game'] = {'code license'}
    try:
        assert 'code license' not in {x[0] for x in lgw.compare_entries(game, our_entry)}
    finally:
        del lgw.IGNORED_DIFFERENCES['Space Game']


class FakeApi:
    """
    A fake MediaWiki API with three game pages, answering in parts (continuations) like the real one.
    """

    def __init__(self) -> None:
        """
        Records the requests.
        """
        self.requests = []

    def __call__(self, params: dict) -> dict:
        """
        Answers a request.
        """
        self.requests.append(params)
        if params.get('list') == 'embeddedin':
            if 'eicontinue' not in params:
                return {'query': {'embeddedin': [{'pageid': 1, 'ns': 0, 'title': 'A'},
                                                 {'pageid': 2, 'ns': 0, 'title': 'B'}]},
                        'continue': {'eicontinue': 'x', 'continue': '-||'}}
            return {'query': {'embeddedin': [{'pageid': 3, 'ns': 0, 'title': 'C'}]}}
        ids = params['pageids'].split('|')
        revision = {'revid': 7, 'timestamp': '2026-01-01T00:00:00Z', 'slots': {'main': {'content': '{{Gameinfo}}'}}}
        if 'clcontinue' not in params:
            pages = [{'pageid': int(x), 'title': chr(64 + int(x)), 'revisions': [revision],
                      'categories': [{'ns': 14, 'title': 'Category:Games'}]} for x in ids]
            return {'query': {'pages': pages}, 'continue': {'clcontinue': 'y', 'continue': '||'}}
        pages = [{'pageid': int(x), 'title': chr(64 + int(x)), 'categories': [{'ns': 14, 'title': 'Category:More'}],
                  'redirects': [{'pageid': 9, 'ns': 0, 'title': chr(64 + int(x)) + ' (old)'}]} for x in ids[:1]]
        return {'query': {'pages': pages}}


def test_download(monkeypatch):
    """
    Listing and downloading follow the continuations and merge the parts of the pages; cancel stops the download.
    """
    api = FakeApi()
    pages = lgw.list_game_pages(api)
    assert [x['title'] for x in pages] == ['A', 'B', 'C']
    monkeypatch.setattr(lgw, 'BATCH_SIZE', 2)
    progress = []
    downloaded = lgw.download_pages(pages, api, progress=lambda done, total: progress.append((done, total)))
    assert sorted(downloaded) == ['A', 'B', 'C']
    assert downloaded['A']['categories'] == ['Games', 'More']
    assert downloaded['A']['redirects'] == ['A (old)']
    assert downloaded['B']['categories'] == ['Games'] and downloaded['B']['wikitext'] == '{{Gameinfo}}'
    assert progress == [(2, 3), (3, 3)]
    assert lgw.download_pages(pages, api, wants_cancel=lambda: True) is None


def test_cache(tmp_path, monkeypatch):
    """
    The downloaded pages are written to the cache and read back with the date.
    """
    monkeypatch.setattr(lgw.c, 'lgw_cache_file', tmp_path / 'lgw' / 'pages.json')
    assert lgw.read_cache() is None
    lgw.write_cache({'Ä': {'title': 'Ä'}}, lgw.datetime.date(2026, 12, 1))
    assert lgw.read_cache() == ('2026-12-01', {'Ä': {'title': 'Ä'}})


def test_synchronize():
    """
    The report has all sections with the matched, ignored, rejected, excluded and candidate games.
    """
    ours = [make_entry('Space Game', homes=['https://space-game.org']),
            make_entry('Linked', Media=['https://libregamewiki.org/Linked']),
            make_entry('Blobwars: Metal Blob Solid')]
    rejected_entries = [{'Title': 'Bad Game', 'URLs': ['https://bad.org']}]
    pages = {page['title']: page for page in [
        make_page('Space Game'), make_page('Linked', '{{Gameinfo}}'),
        make_page('Hetris', '{{Gameinfo}}'),
        make_page('Bad Game', '{{Gameinfo|link homepage=https://bad.org}}'),
        make_page('Jam Game', '{{Gameinfo|link homepage=https://jam.org}}', categories=('LibreJam entries',)),
        make_page('New Game', '{{Gameinfo|link homepage=https://new.org|code license=GPL|language=Python}}'),
        make_page('Blob Wars Episode 1 : Metal Blob Solid', '{{Gameinfo|link homepage=https://blob.org}}'),
        make_page('Broken', 'no infobox')]}
    result = lgw.synchronize(ours, rejected_entries, pages, '2026-12-01')
    report = result.report
    assert '8 games in LGW (downloaded 2026-12-01), 1 ignored, 1 rejected by us, 1 without infobox' in report
    assert '3 matches (2 by title, 1 by alias)' in report
    assert 'space_game.md: https://libregamewiki.org/Space_Game' in report
    assert 'linked.md:' not in report
    assert 'New Game (https://libregamewiki.org/New_Game): https://new.org\n    code license GPL-?; Python' in report
    assert 'game jam or competition entry (LibreJam entries)' in report
    assert 'Hetris: ignored (legacy list)' in report
    assert 'Bad Game (https://libregamewiki.org/Bad_Game)' in report
    assert 'Infobox not found or not parsed: Broken' in report
    assert 'Blob Wars Episode 1 : Metal Blob Solid (https://libregamewiki.org/Blob_Wars_Episode_1_:_Metal_Blob_Solid)'\
           ' - Blobwars: Metal Blob Solid' not in report  # matched by the alias
    assert 'Can un-alias (no such page anymore):' in report
    assert result.summary[0] == '3 entries with us, 1 rejected entries with us'

    with_jams = lgw.synchronize(ours, rejected_entries, pages, include_game_jams=True).report
    assert 'Jam Game (https://libregamewiki.org/Jam_Game): https://jam.org\n    code license ?' in with_jams
