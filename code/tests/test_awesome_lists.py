"""
Tests for the synchronization with awesome lists (osgl.sync.awesome_lists) and the shared helpers for new entries
(osgl.sync.new_entries). No network access: small samples in the formats of the real lists, fake details of the
repositories and fake services.
"""

import datetime

import pytest

from osgl import osg, parse
from osgl.sync import awesome_lists as al, new_entries as ne

TODAY = datetime.date(2026, 12, 1)

GENERIC = al.AwesomeList('generic', 'https://example.org/raw.md', 'https://example.org',
                         minimal_heading_level=2, exclude_headings=('contents', 'frameworks/engines/libraries'),
                         ignored_titles=('Ignored Game',))

GENERIC_TEXT = """# Awesome Games [![Awesome](https://awesome.re/badge.svg)](https://awesome.re)

- [Another List](https://github.com/someone/another-list) - Links below the title are not read.

## Contents
- [Action](#action)

## Action
- [Space Game](https://github.com/a/space-game) - A space shooter.
* [Dash Game](https://gitlab.com/b/dash-game/-/tree/main) – Uses another dash
  and continues on the next line.
- [Ignored Game](https://github.com/c/ignored) - Ignored by its title.
  - [Nested Game](https://github.com/d/nested) - A variant.

### Browser-Based
- [Web Game](https://e.github.io/web-game/) - Played in the browser. :flower_playing_cards:

## Frameworks/Engines/Libraries
- [Engine](https://github.com/f/engine) - Not a game.

```
- [Code](https://github.com/g/code) - Inside a code block.
```
"""

BOBEFF = al.AwesomeList('bobeff', 'https://example.org/raw.md', 'https://example.org', minimal_heading_level=2)

BOBEFF_TEXT = """# Open source games

## City-Building games

- **[Unknown Horizons](https://unknown-horizons.org)** - A 2D realtime strategy simulation.

  - **Original:** [[source]](https://github.com/unknown-horizons/unknown-horizons) **Engine: [FIFE](https://www.fifengine.net/)** [[source]](https://github.com/fifengine/fifengine)

  - **Godot port:** [[source]](https://github.com/unknown-horizons/godot-port)

- **[Yorg](https://ya2.itch.io/yorg)** - A racing game. [[source]](https://github.com/cflavio/yorg) **Engine: [LibGDX](https://libgdx.com)** [[source]](https://github.com/libgdx/libgdx)

### *[Aliens Versus Predator](https://en.wikipedia.org/wiki/Aliens_Versus_Predator_(1999_video_game)) game source ports*

- **NakedAVP** - A port using [SDL3](https://libsdl.org/) ([[source]](https://github.com/libsdl-org/SDL)). [[source]](https://github.com/atsb/NakedAVP)

- **[Doom](https://en.wikipedia.org/wiki/Doom_(1993_video_game))** - [[source]](https://github.com/id-Software/DOOM)
"""

CALINOU = al.AwesomeList('calinou', 'https://example.org/raw.md', 'https://example.org', minimal_heading_level=2,
                         include_headings=('games',), headings_are_languages=True, licenses_in_description=True)

CALINOU_TEXT = """# Awesome Gamedev #

## Engines ##

* [Some Engine][1] - Not a game.

## Games ##

### C ###

* [2048-cli][2] - A CLI version of 2048. [Expat][11] (code), no significant assets.
* [Curse of War][3] - A fast-paced strategy game. [GNU GPLv3][23] or later
  (code and assets).

### ECMAScript ###

* [BrowserQuest][4] - An MMORPG. [MPLv2][166] (code), [CC-BY-SA-3.0][127] (assets), [FALv1.3][5] (fonts).

[1]: https://github.com/x/engine
[2]: https://github.com/Tiehuis/2048-cli
[3]: https://github.com/a-nikolaev/curseofwar
[4]: https://github.com/mozilla/BrowserQuest
[5]: https://example.org/fal
[11]: https://directory.fsf.org/wiki/License:Expat
[23]: https://www.gnu.org/licenses/gpl.html
[127]: https://creativecommons.org/licenses/by-sa/3.0/
[166]: https://www.mozilla.org/MPL/2.0/
"""

YAML_LIST = al.AwesomeList('yaml', 'https://example.org/games.yaml', 'https://example.org', list_format='yaml')

YAML_TEXT = """---
- name: "2048"
  url: https://github.com/mevdschee/2048.c
  info: is a clone of 2048 game.
  wikipedia: https://en.wikipedia.org/wiki/2048_(video_game)

- name: bj
  info: a black-jack card game.

- name: moon-buggy
  url: https://www.seehuhn.de/pages/moon-buggy
  info: |
    is a game where you drive
    across the moon.
"""


def items_by_title(items: list[al.Item]) -> dict[str, al.Item]:
    """
    Returns the items by title.
    """
    return {item.title: item for item in items}


def test_parse_markdown_generic():
    """
    Items with both dash variants and continuation lines are read with their headings; the items below the title,
    the table of contents, excluded headings, ignored titles and code blocks are not.
    """
    items, unparsed = al.parse_markdown(GENERIC_TEXT, GENERIC)
    by_title = items_by_title(items)
    assert list(by_title) == ['Space Game', 'Dash Game', 'Nested Game', 'Web Game']
    assert unparsed == []
    assert by_title['Space Game'].links == ['https://github.com/a/space-game']
    assert by_title['Space Game'].description == 'A space shooter.'
    assert by_title['Space Game'].headings == ('action',)
    assert by_title['Dash Game'].description == 'Uses another dash and continues on the next line.'
    assert by_title['Web Game'].headings == ('action', 'browser-based')
    assert by_title['Web Game'].description == 'Played in the browser.'


def test_parse_markdown_bold_titles_sources_and_engines():
    """
    Bold titles with home link and separate source links: the source of a mentioned library (in parentheses) and the
    engine with its source are not the game's; variants ("Original:") give their source to the parent; Wikipedia
    links of headings and titles are kept.
    """
    items, _ = al.parse_markdown(BOBEFF_TEXT, BOBEFF)
    by_title = items_by_title(items)
    assert list(by_title) == ['Unknown Horizons', 'Yorg', 'NakedAVP', 'Doom']
    assert by_title['Unknown Horizons'].sources == ['https://github.com/unknown-horizons/unknown-horizons']
    assert by_title['Unknown Horizons'].dependencies == ['FIFE']
    assert by_title['Yorg'].links == ['https://ya2.itch.io/yorg']
    assert by_title['Yorg'].sources == ['https://github.com/cflavio/yorg']
    assert by_title['Yorg'].dependencies == ['libGDX']
    assert by_title['NakedAVP'].sources == ['https://github.com/atsb/NakedAVP']
    assert by_title['NakedAVP'].wikipedia == ['https://en.wikipedia.org/wiki/Aliens_Versus_Predator_(1999_video_game)']
    assert by_title['NakedAVP'].headings == ('city-building games', 'aliens versus predator game source ports')
    assert by_title['Doom'].links == []
    assert by_title['Doom'].wikipedia[0] == 'https://en.wikipedia.org/wiki/Doom_(1993_video_game)'


def test_parse_markdown_reference_links_languages_and_licenses():
    """
    Reference style links are resolved, only the included headings are read, the headings give the language and the
    licenses in the description apply to code and/or assets (unknown ones are kept for the report).
    """
    items, _ = al.parse_markdown(CALINOU_TEXT, CALINOU)
    by_title = items_by_title(items)
    assert list(by_title) == ['2048-cli', 'Curse of War', 'BrowserQuest']
    cli = by_title['2048-cli']
    assert cli.links == ['https://github.com/Tiehuis/2048-cli']
    assert cli.languages == ['C'] and cli.code_licenses == ['MIT'] and cli.assets_licenses == []
    assert cli.description == 'A CLI version of 2048.'
    curse = by_title['Curse of War']
    assert curse.code_licenses == ['GPL-3.0'] and curse.assets_licenses == ['GPL-3.0']
    quest = by_title['BrowserQuest']
    assert quest.languages == ['JavaScript']
    assert quest.code_licenses == ['MPL-2.0'] and quest.assets_licenses == ['CC-BY-SA-3.0']
    assert quest.unknown_licenses == ['FALv1.3']


def test_parse_markdown_free_assets_marker():
    """
    With a marker for free assets, items without it need commercial assets.
    """
    awesome_list = al.AwesomeList('remakes', '', '', free_assets_marker=':flower_playing_cards:')
    items, _ = al.parse_markdown('## Action\n- [A](https://github.com/a/a) - Free. :flower_playing_cards:\n'
                                 '- [B](https://github.com/b/b) - Commercial.\n', awesome_list)
    assert [item.free_assets for item in items] == [True, False]
    assert items[0].description == 'Free.'


def test_parse_yaml():
    """
    YAML lists: games without URL are reported, "is ..." is removed from the descriptions.
    """
    items, unparsed = al.parse_list(YAML_TEXT, YAML_LIST)
    assert [item.title for item in items] == ['2048', 'moon-buggy']
    assert unparsed == ['bj']
    assert items[0].description == 'A clone of 2048 game.'
    assert items[0].wikipedia == ['https://en.wikipedia.org/wiki/2048_(video_game)']
    assert items[1].description == 'A game where you drive across the moon.'


def test_lists_configuration():
    """
    The keys of the lists are unique, list_by_key finds them and fails for unknown ones.
    """
    keys = [awesome_list.key for awesome_list in al.LISTS]
    assert len(keys) == len(set(keys))
    assert al.list_by_key(keys[1]).key == keys[1]
    with pytest.raises(RuntimeError):
        al.list_by_key('unknown/list')


@pytest.mark.parametrize('url, expected', [
    ('https://github.com/a/b', 'https://github.com/a/b.git'),
    ('https://github.com/a/b/tree/main/src', 'https://github.com/a/b.git'),
    ('https://github.com/a/b.git', 'https://github.com/a/b.git'),
    ('https://github.com/orgs/a', None),
    ('https://github.com/a', None),
    ('https://gitlab.com/group/sub/game/-/tree/main', 'https://gitlab.com/group/sub/game.git'),
    ('https://codeberg.org/a/b/src/branch/main', 'https://codeberg.org/a/b.git'),
    ('https://bitbucket.org/a/b/src', 'https://bitbucket.org/a/b'),
    ('svn://svn.example.org/game', 'svn://svn.example.org/game'),
    ('https://git.example.org/game', 'https://git.example.org/game'),
    ('https://example.org/game', None),
])
def test_repository_url(url, expected):
    """
    Repository URLs are recognized and brought to our convention.
    """
    assert al.repository_url(url) == expected


def test_pages_repository():
    """
    GitHub Pages URLs give the GitHub repository.
    """
    assert al.pages_repository('https://user.github.io/game/') == 'https://github.com/user/game.git'
    assert al.pages_repository('https://user.github.io') == 'https://github.com/user/user.github.io.git'
    assert al.pages_repository('https://example.org/game') is None


def test_normalize_heading_and_sentence():
    """
    Headings without links, images and emphasis, descriptions as sentences.
    """
    assert al.normalize_heading('Awesome Games [![Awesome](https://awesome.re/badge.svg)](https://awesome.re)') \
        == 'awesome games'
    assert al.normalize_heading('*[id Software](https://en.wikipedia.org/wiki/Id_Software) Games*') \
        == 'id software games'
    assert al.normalize_heading('Table of Contents.') == 'table of contents'
    assert al.sentence('- a game') == 'A game.'
    assert al.sentence('A game!') == 'A game!'
    assert al.sentence('') == ''


INSPIRATIONS = {'Doom': {'Name': 'Doom', 'Media': ['https://en.wikipedia.org/wiki/Doom_(1993_video_game)']},
                'Aliens Versus Predator': {'Name': 'Aliens Versus Predator', 'Media': []},
                'Snake': {'Name': 'Snake', 'Media': []},
                'Go': {'Name': 'Go', 'Media': []}}


def test_inspiration_index():
    """
    Inspirations are found by their Wikipedia link, by the title of the article and in texts (whole words, not too
    short names).
    """
    index = al.InspirationIndex(INSPIRATIONS, [{'Inspiration': ['Tetris']}])
    assert index.resolve('https://en.wikipedia.org/wiki/Doom_(1993_video_game)') == 'Doom'
    assert index.resolve('https://en.wikipedia.org/wiki/Aliens_Versus_Predator_(1999_video_game)') \
        == 'Aliens Versus Predator'
    assert index.resolve('https://en.wikipedia.org/wiki/Id_Software') is None
    assert index.find_in_text('A Tetris and Snake clone, Go home, Snakes.') == ['Tetris', 'Snake']


def make_entry(title: str, home: str, repo: str) -> dict:
    """
    Returns one of our entries with title, home and repository.
    """
    return {'Title': title, 'File': f'{osg.canonical_name(title)}.md', 'Home': [home], 'Code repository': [repo]}


OUR_ENTRIES = [make_entry('Known Game', 'https://known.org', 'https://github.com/k/known.git'),
               make_entry('Other Name', 'https://other.org', 'https://github.com/o/renamed.git')]
REJECTED = [{'Title': 'Bad Game', 'URLs': ['https://github.com/bad/game'], 'Description': 'No license'}]


def make_items() -> list[al.Item]:
    """
    Returns items: known by name, known by URL, rejected by URL, a duplicate and new ones.
    """
    return [al.Item('Known Game', ['https://github.com/someone/else']),
            al.Item('Renamed Game', ['https://github.com/o/renamed']),
            al.Item('Rejected Game', ['https://github.com/bad/game']),
            al.Item('New Game', ['https://new-game.org'], ['https://github.com/n/new-game'], 'A new game.',
                    ('action',), ['https://en.wikipedia.org/wiki/Doom_(1993_video_game)']),
            al.Item('New Game Copy', ['https://github.com/n/new-game']),
            al.Item('Unlicensed Game', ['https://github.com/u/unlicensed'], description='Has no license file.'),
            al.Item('Fork Game', ['https://github.com/f/fork']),
            al.Item('Missing Game', ['https://github.com/m/missing']),
            al.Item('Home Only', ['https://home-only.org']),
            al.Item('Moved Game', ['https://github.com/old/known'])]


def make_details(name: str, license_id: str | None = 'GPL-3.0-or-later', **kwargs) -> dict:
    """
    Returns details of a repository as the services return them.
    """
    details = {'name': name, 'url': f'https://github.com/{name}', 'archived': False,
               'created': datetime.datetime(2020, 1, 1), 'last activity': datetime.datetime(2026, 6, 1),
               'stars': 150, 'forks': 3, 'languages': ['C++', 'CMake', 'GDShader'], 'description': 'From GitHub',
               'homepage': '', 'license': license_id, 'topics': ['roguelike', 'sdl2', 'linux', 'game'],
               'fork': False}
    details.update(kwargs)
    return details


DETAILS = {'https://github.com/n/new-game.git': make_details('n/new-game', homepage='https://new-game.org/'),
           'https://github.com/u/unlicensed.git': make_details('u/unlicensed', 'NOASSERTION', archived=True,
                                                               **{'last activity': datetime.datetime(2019, 5, 1)}),
           'https://github.com/f/fork.git': make_details('f/fork', fork=True),
           'https://github.com/m/missing.git': None,
           'https://github.com/old/known.git': make_details('k/known')}


def test_compare():
    """
    Items are matched with our entries by name and URL, rejected by URL, duplicates used once, the rest are candidates.
    """
    comparison = al.compare(make_items(), [], GENERIC, OUR_ENTRIES, INSPIRATIONS, REJECTED)
    assert [(item.title, how) for item, _, how in comparison.matched] == [('Known Game', 'name'),
                                                                          ('Renamed Game', 'url')]
    assert [item.title for item in comparison.rejected] == ['Rejected Game']
    assert [item.title for item in comparison.duplicates] == ['New Game Copy']
    candidates = {candidate.item.title: candidate for candidate in comparison.candidates}
    assert list(candidates) == ['New Game', 'Unlicensed Game', 'Fork Game', 'Missing Game', 'Home Only', 'Moved Game']
    assert candidates['New Game'].repos == ['https://github.com/n/new-game.git']
    assert candidates['New Game'].homes == ['https://new-game.org']
    assert candidates['New Game'].inspirations == ['Doom']
    assert comparison.repos_to_query() == sorted(DETAILS)


def test_create_new_entries():
    """
    Candidates found again by the details (moved repository) are dropped, those without repository, not found or
    forks are excluded, the others ranked (licensed first) and created as entries as complete as possible.
    """
    comparison = al.compare(make_items(), [], GENERIC, OUR_ENTRIES, INSPIRATIONS, REJECTED)
    result = al.create_new_entries(comparison, DETAILS, {'new_game.md'}, new_entries=5, today=TODAY)
    assert [x.entry['Title'] for x in result.new_entries] == ['New Game', 'Unlicensed Game']
    assert [x.licensed for x in result.new_entries] == [True, False]

    entry = result.new_entries[0].entry
    assert entry['File'] == 'new_game-2.md'
    assert entry['Home'] == ['https://new-game.org']  # the homepage of the details is the same
    assert entry['Inspiration'] == ['Doom']
    assert entry['State'] == ['beta']
    assert entry['Keyword'] == ['action', 'role playing', 'roguelike']
    assert entry['Code repository'] == ['https://github.com/n/new-game.git']
    assert entry['Code repository'][0].comment == '@created 2020, @stars 150, @forks 3'
    assert entry['Code language'] == ['C++']
    assert entry['Code license'] == ['GPL-3.0']
    assert entry['Code dependency'] == ['SDL2']
    assert entry['Platform'] == ['Linux']
    assert entry['Note'] == 'A new game.'
    osg.check_entry_content(osg.create_entry_content(entry), entry['File'])

    unlicensed = result.new_entries[1].entry
    assert unlicensed['Code license'] == ['?']
    assert unlicensed['State'] == ['beta', 'inactive since 2019']
    assert unlicensed['Code repository'][0].comment.startswith('@archived')

    report = result.report
    assert "'Moved Game' is known_game.md (by the current repository or homepage)" in report
    assert 'Fork Game (https://github.com/f/fork.git): repository is a fork' in report
    assert 'Missing Game (https://github.com/m/missing.git): repository not found' in report
    assert 'Home Only (https://home-only.org): no repository' in report
    assert 'Rejected Game' in report and 'New Game Copy' in report
    assert '## New entries without machine-readable open source license' in report
    assert 'unlicensed_game.md (Unlicensed Game' in report


def test_create_new_entries_limit_and_without_details():
    """
    At most the given number of entries is created; without details the entries have unknown language and license.
    """
    comparison = al.compare(make_items(), [], GENERIC, OUR_ENTRIES, INSPIRATIONS, REJECTED)
    result = al.create_new_entries(comparison, {}, set(), new_entries=1, today=TODAY)
    assert len(result.new_entries) == 1
    entry = result.new_entries[0].entry
    assert entry['Code language'] == ['?'] and entry['Code license'] == ['?']
    assert not result.new_entries[0].licensed


def test_create_entry_details():
    """
    The moved repository is used, the homepage added, keywords of the list and commercial assets, Web platform for
    JavaScript only, multiplayer only once.
    """
    remakes = al.AwesomeList('remakes', '', '', keywords=('remake or clone',), dependencies=('Godot',))
    item = al.Item('Remake', ['https://github.com/a/old'], description='', headings=('mmorpg',), free_assets=False)
    candidate = al.Candidate(item, ['https://github.com/a/old.git'], [])
    candidate.details = make_details('a/new', 'MIT', homepage='https://remake.org', languages=['JavaScript'],
                                     topics=['multiplayer'], description='a remake')
    new_entry = al.create_entry(candidate, remakes, 'remake.md', TODAY)
    entry = new_entry.entry
    assert entry['Code repository'] == ['https://github.com/a/new.git']
    assert 'repository moved from https://github.com/a/old.git' in new_entry.remarks
    assert entry['Home'] == ['https://remake.org']
    assert entry['Keyword'] == ['remake or clone', 'role playing', 'multiplayer online + massive',
                                'content commercial', 'original required']
    assert entry['Platform'] == ['Web']
    assert entry['Code dependency'] == ['Godot']
    assert entry['Note'] == 'A remake.'


def test_priority():
    """
    A licensed, active, popular candidate with complete information scores higher than an unlicensed one.
    """
    licensed = al.Candidate(al.Item('A', description='A game.', headings=('action',)), ['https://github.com/a/a.git'],
                            ['https://a.org'], details=make_details('a/a'))
    unlicensed = al.Candidate(al.Item('B'), ['https://github.com/b/b.git'], [],
                              details=make_details('b/b', None, stars=5))
    score, reasons = al.priority(licensed, GENERIC, TODAY)
    assert 'open source license (+3)' in reasons and 'active (+2)' in reasons and 'more than 100 stars (+2)' in reasons
    assert score > al.priority(unlicensed, GENERIC, TODAY)[0]
    assert 'no machine-readable license (-3)' in al.priority(unlicensed, GENERIC, TODAY)[1]


def test_our_license_and_languages():
    """
    License identifiers of the services and languages are converted to ours.
    """
    assert al.our_license('GPL-2.0-or-later') == 'GPL-2.0'
    assert al.our_license('bsd-3-clause') == '3-clause BSD'
    assert al.our_license('zlib') == 'zlib'
    assert al.our_license('NOASSERTION') is None
    assert al.our_languages(['Game Maker Language', 'HTML', 'GAP', 'Nim']) == (['GameMaker Language'], ['Nim'])
    assert al.is_open_license(['MIT']) and not al.is_open_license(['CC-BY-NC-SA-4.0']) \
        and not al.is_open_license(['?'])


def test_retrieve_details(monkeypatch):
    """
    The repositories are queried per service with details, GitHub only with a token, the results are by URL.
    """
    calls = []

    def fake_retrieve(module_name):
        """
        Returns a fake retrieve_repos_statistics of a service that records its calls.
        """
        def retrieve(names, token, wants_cancel=None, progress=None, details=False):
            """
            Returns details for all names.
            """
            calls.append((module_name, names, token, details))
            return {name: {'name': name} for name in names}
        return retrieve

    monkeypatch.setattr(al.github, 'retrieve_repos_statistics', fake_retrieve('github'))
    monkeypatch.setattr(al.gitlab, 'retrieve_repos_statistics', fake_retrieve('gitlab'))
    monkeypatch.setattr(al.codeberg, 'retrieve_repos_statistics', fake_retrieve('codeberg'))
    repos = ['https://github.com/a/a.git', 'https://gitlab.com/g/s/b.git', 'https://codeberg.org/c/c.git',
             'https://bitbucket.org/d/d']
    log = []
    result = al.retrieve_details(repos, None, log=log.append)
    assert [call[0] for call in calls] == ['gitlab', 'codeberg']
    assert all(call[3] for call in calls)
    assert 'GitHub repositories not queried' in log[0]
    assert result == {'https://gitlab.com/g/s/b.git': {'name': 'g/s/b'}, 'https://codeberg.org/c/c.git': {'name': 'c/c'}}
    calls.clear()
    result = al.retrieve_details(repos, 'token', log=log.append)
    assert calls[0] == ('github', ['a/a'], 'token', True)
    assert result['https://github.com/a/a.git'] == {'name': 'a/a'}


def test_entry_index_and_is_rejected():
    """
    Our entries are found by name or URL key; rejected entries by URL, or by name without contradicting URLs.
    """
    index = ne.EntryIndex(OUR_ENTRIES)
    assert index.find('Known Game', [])[1] == 'name'
    found, how = index.find('X', ['http://www.github.com/O/Renamed/'])
    assert how == 'url' and [x['Title'] for x in found] == ['Other Name']
    assert index.find('X', ['https://github.com/x/y']) == ([], 'url')
    assert ne.is_rejected('Something', ['https://github.com/bad/game.git'], REJECTED) == (True, None)
    assert ne.is_rejected('Bad Game', [], REJECTED) == (True, None)
    rejected, warning = ne.is_rejected('Bad Game', ['https://github.com/good/game'], REJECTED)
    assert not rejected and 'Bad Game' in warning


def test_value_comment_is_rendered():
    """
    The statistics notes of the repository are written as its comment.
    """
    entry = {'Title': 'A', 'File': 'a.md', 'Home': ['https://a.org'], 'State': ['beta'], 'Keyword': ['action'],
             'Code repository': [parse.Value('https://github.com/a/a.git', '@created 2020')],
             'Code language': ['C'], 'Code license': ['MIT'], 'Building': {}}
    assert '- Code repository: https://github.com/a/a.git (@created 2020)' in osg.create_entry_content(entry)
