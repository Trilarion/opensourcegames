"""
Tests for the osgameclones synchronization helpers (osgl.sync.osgameclones_synchronization). No network access and
no osgameclones data needed.
"""

import datetime
import pathlib
from collections import Counter

import pytest

from osgl import osg
from osgl.sync import osgameclones_synchronization as osgc

REJECTED = [
    {'Title': 'Some Game', 'URLs': ['https://some-game.org/'], 'Description': 'No license information'},
    {'Title': 'Other Game', 'URLs': ['https://github.com/other/game'], 'Description': 'Pre-alpha'},
    {'Title': 'No Url Game', 'URLs': [''], 'Description': 'No website address'},
]


def test_is_rejected_by_url_with_different_name():
    """
    A shared URL rejects the entry even if the name differs (URLs are compared stripped and case-insensitive).
    """
    entry = {'name': 'Some Game Remake', 'url': 'http://www.Some-Game.org'}
    assert osgc.is_rejected(entry, REJECTED) == (True, None)


def test_is_rejected_by_repo_url():
    """
    The repository URL counts as well, a trailing .git is ignored.
    """
    entry = {'name': 'Renamed', 'url': 'https://renamed.org', 'repo': ['https://github.com/other/game.git']}
    assert osgc.is_rejected(entry, REJECTED) == (True, None)


def test_is_rejected_by_name_without_contradicting_urls():
    """
    A name match rejects the entry if one side has no URLs.
    """
    assert osgc.is_rejected({'name': 'Some Game'}, REJECTED) == (True, None)
    entry = {'name': 'No Url Game', 'url': 'https://no-url-game.org'}
    assert osgc.is_rejected(entry, REJECTED) == (True, None)


def test_is_rejected_name_only_match_warns():
    """
    A name match with URLs on both sides but none in common keeps the entry and returns a warning.
    """
    entry = {'name': 'Some Game', 'repo': 'https://github.com/someone/else'}
    is_rejected, warning = osgc.is_rejected(entry, REJECTED)
    assert not is_rejected
    assert 'Some Game' in warning and 'github.com/someone/else' in warning


def test_is_rejected_unrelated_entry():
    """
    An entry without shared name or URL is kept without a warning.
    """
    entry = {'name': 'New Game', 'url': 'https://new-game.org'}
    assert osgc.is_rejected(entry, REJECTED) == (False, None)


def make_our_entry(**fields) -> dict:
    """
    Creates a minimal entry of ours (with the essential fields), additional or replaced fields as keyword arguments
    (spaces in field names written as underscores).
    """
    entry = {'File': pathlib.Path('entries/game.md'), 'Title': 'Game', 'Home': ['https://game.org'],
             'State': ['beta'], 'Keyword': ['remake or clone'], 'Code language': ['C'], 'Code license': ['GPL-3.0']}
    entry.update({name.replace('_', ' '): value for name, value in fields.items()})
    return entry


def normalized(**fields) -> dict:
    """
    Creates a normalized osgameclones entry (see normalize_osgc_entries) with the name "Game".
    """
    entry = {'name': 'Game'}
    entry.update(fields)
    osgc.normalize_osgc_entries([entry])
    return entry


@pytest.mark.parametrize('url, key', [
    ('https://www.Example.org/game/', 'example.org/game'),
    ('https://github.com/User/Repo.git', 'github.com/user/repo'),
    ('https://github.com/shultays/bloodworks/.git', 'github.com/shultays/bloodworks'),
    ('https://github.com/x-hax/sa_tools/wiki', 'github.com/x-hax/sa_tools'),
    ('https://gitlab.com/group/sub/repo/-/tree/main', 'gitlab.com/group/sub/repo'),
    ('https://toom.sourceforge.net/home/', 'sourceforge.net/projects/toom'),
    ('https://sourceforge.net/projects/toom/files/', 'sourceforge.net/projects/toom'),
    ('https://git.code.sf.net/p/toom/code', 'sourceforge.net/projects/toom'),
    ('https://user.github.io/game/', 'github.com/user/game'),
    ('https://example.org/page#section', 'example.org/page'),
    ('', ''),
])
def test_url_key(url, key):
    """
    Different spellings of the URL of a project give the same key.
    """
    assert osgc.url_key(url) == key


def test_url_keys_skip_mirrors():
    """
    Our own mirror repositories can be dropped, empty URLs are always dropped.
    """
    urls = ['https://codeberg.org/osgames/game.git', 'https://github.com/a/game', ' ']
    assert osgc.url_keys(urls) == {'codeberg.org/osgames/game', 'github.com/a/game'}
    assert osgc.url_keys(urls, skip_mirrors=True) == {'github.com/a/game'}


def test_is_rejected_sourceforge_variants():
    """
    The project page of a SourceForge project matches its homepage on sourceforge.net.
    """
    rejected_entries = [{'Title': '2ooM', 'URLs': ['https://toom.sourceforge.net/home/'], 'Description': ''}]
    entry = {'name': '2ooM', 'repo': 'https://sourceforge.net/projects/toom'}
    assert osgc.is_rejected(entry, rejected_entries) == (True, None)


def test_read_osgc_entries(tmp_path):
    """
    The entries of all YAML files in the folder are read and concatenated, other files are ignored.
    """
    (tmp_path / 'a.yaml').write_text('- name: A\n  type: remake\n', encoding='utf-8')
    (tmp_path / 'b.yaml').write_text('- name: B\n- name: C\n', encoding='utf-8')
    (tmp_path / 'README.md').write_text('not a game', encoding='utf-8')
    assert [x['name'] for x in osgc.read_osgc_entries(tmp_path)] == ['A', 'B', 'C']


def test_report_osgc_structure():
    """
    Reports untypical GitHub URLs, the fields and the value statistics, also for values that are no strings.
    """
    entries = [{'name': 'A', 'repo': 'https://github.com/a/a.git', 'type': 'remake', 'added': datetime.date(2020, 1, 1),
                'ai': False},
               {'name': 'B', 'repo': ['https://github.com/b/b'], 'type': ['clone', 'remake']}]
    lines = osgc.report_osgc_structure(entries)
    assert '  A : https://github.com/a/a.git' in lines
    assert 'Fields: added, ai, name, repo, type' in lines
    assert 'Fields every entry has: name, repo, type' in lines
    assert 'type: clone(1), remake(2)' in lines
    assert 'ai: False(1)' in lines
    assert not any(line.startswith('added:') for line in lines)  # mostly distinct values, skipped


def test_filter_osgc_entries():
    """
    Ignored and rejected entries are removed, ignored names that do not exist anymore and name-only matches of
    rejected entries are reported.
    """
    entries = [{'name': 'Ignored'}, {'name': 'Renamed', 'url': 'https://some-game.org'},
               {'name': 'Some Game', 'url': 'https://different.org'}, {'name': 'Kept'}]
    remaining, messages = osgc.filter_osgc_entries(entries, ['Ignored', 'Gone'], REJECTED)
    assert [x['name'] for x in remaining] == ['Some Game', 'Kept']
    assert any('Gone' in message and 'un-ignore' in message for message in messages)
    assert any(message.startswith('warning: Some Game') for message in messages)


def test_normalize_osgc_entries():
    """
    Names are replaced by our names, languages and platforms are converted, list fields are lists, content values are
    prefixed, licenses are kept.
    """
    entries = [{'name': 'fheroes2', 'licenses': 'GPL3', 'content': 'free', 'langs': ['Delphi', 'C'],
                'platforms': ['Linux', 'DOS', 'Windows'], 'repo': 'https://github.com/a/b'}]
    messages = osgc.normalize_osgc_entries(entries)
    assert entries[0] == {'name': 'Free Heroes 2', 'licenses': ['GPL3'], 'content': ['content free'],
                          'langs': ['Pascal', 'C'], 'platforms': ['Linux', 'Windows'],
                          'repo': ['https://github.com/a/b']}
    assert len(messages) == 1 and 'un-rename' in messages[0] and 'fheroes2' not in messages[0]


def test_compare_entries_without_differences():
    """
    Matching fields give no differences: URLs normalized and found among repositories, frameworks with aliases,
    license families, our year suffix of inspirations, competitive multiplayer ignored on both sides, combined content
    keywords, our own mirror repository.
    """
    osgc_entry = normalized(langs=['C'], licenses=['GPL3', 'BSD', 'As-is'], frameworks=['SDL2', 'OpenGL'],
                            url='https://github.com/a/game', repo='https://github.com/a/game',
                            type='remake', status='semi-playable', development='active', originals=['Battlezone'],
                            multiplayer=['Online', 'Competitive'], content='commercial', platforms=['Linux', 'DOS'])
    our_entry = make_our_entry(Home=['https://game.org'], Code_dependency=['SDL'],
                               Code_repository=['https://codeberg.org/osgames/game.git', 'https://github.com/a/game.git'],
                               Code_license=['GPL-3.0', '3-clause BSD'], Inspiration=['Battlezone (1980)'],
                               Keyword=['remake or clone', 'multiplayer competitive + online',
                                        'content commercial + original required'],
                               Platform=['Linux'])
    assert osgc.compare_entries(osgc_entry, our_entry) == []


def test_compare_entries_with_differences():
    """
    Differences in language, licenses, status, originals, multiplayer and repository are reported in the configured
    directions.
    """
    osgc_entry = normalized(langs=['C', 'Lua'], licenses=['MIT'], status='unplayable', originals=['Original'],
                            multiplayer=['Online', 'LAN'], repo='https://github.com/b/other')
    our_entry = make_our_entry(Code_language=['C', 'Python'], State=['mature'], Inspiration=['Other original'],
                               Keyword=['remake or clone', 'multiplayer online'],
                               Code_repository=['https://github.com/a/game.git'])
    differences = osgc.compare_entries(osgc_entry, our_entry)
    assert ('code language', 'only osgc', ['Lua']) in differences
    assert not any(x[0] == 'code language' and x[1] == 'only us' for x in differences)  # not a reported direction
    assert ('licenses', 'only osgc', ['MIT']) in differences
    assert ('licenses', 'only us', ['GPL-3.0']) in differences
    assert ('state', 'mismatch', ['osgc unplayable, us mature']) in differences
    assert ('originals', 'only osgc', ['Original']) in differences
    assert ('originals', 'only us', ['Other original']) in differences
    assert ('multiplayer', 'only osgc', ['lan']) in differences
    assert ('repo', 'only osgc', ['https://github.com/b/other']) in differences
    assert ('repo', 'only us', ['https://github.com/a/game.git']) in differences


def test_compare_entries_missing_with_us():
    """
    Values that osgameclones has while we have none at all are reported as missing with us.
    """
    osgc_entry = normalized(multiplayer=['Online'], licenses=['GPL2'], content='open')
    our_entry = make_our_entry(Code_license=['?'])
    differences = osgc.compare_entries(osgc_entry, our_entry)
    assert ('multiplayer', 'missing with us', ['online']) in differences
    assert ('licenses', 'missing with us', ['GPL2']) in differences
    assert ('content', 'missing with us', ['content open']) in differences


def test_compare_entries_state_checks():
    """
    Our inactive state is read from the State field, halted is not reported (not configured), ai is reported.
    """
    differences = osgc.compare_entries(normalized(development='active', ai=True),
                                       make_our_entry(State=['beta', 'inactive since 2015']))
    assert differences == [('state', 'mismatch', ['osgc active, us inactive']),
                           ('ai', 'mismatch', ['osgc: contains LLM-generated content'])]
    assert osgc.compare_entries(normalized(development='halted'), make_our_entry()) == []


def test_compare_entries_ignored_differences(monkeypatch):
    """
    Accepted differences of single entries are not reported.
    """
    monkeypatch.setitem(osgc.ignored_differences, 'Game', {'code language'})
    assert osgc.compare_entries(normalized(langs=['Lua']), make_our_entry()) == []


def test_compare_entries_multiplayer_keywords():
    """
    More than one multiplayer keyword is an error naming the file.
    """
    with pytest.raises(RuntimeError, match='game.md'):
        osgc.compare_entries(normalized(multiplayer=['Online']),
                             make_our_entry(Keyword=['multiplayer online', 'multiplayer local']))


def test_create_entry():
    """
    A new entry gets all fields that osgameclones provides, converted to our conventions.
    """
    osgc_entry = normalized(name='New Game', url='https://new.org', originals=['Quake 3'], status='playable',
                            development='halted', langs=['JavaScript', 'HTML'], type='remake',
                            multiplayer=['Online', 'LAN'], content='free',
                            repo=['https://github.com/a/new/', 'https://new.org/svn'], licenses=['GPL3', 'BSD'],
                            frameworks=['Phaser'], platforms=['Web', 'Linux', 'DOS'], info='Some info')
    entry = osgc.create_entry(osgc_entry, 'new_game.md')
    assert entry == {'Title': 'New Game', 'File': 'new_game.md', 'Home': ['https://new.org'],
                     'Inspiration': ['Quake III Arena'], 'State': ['mature', 'inactive since XX'],
                     'Code language': ['JavaScript'], 'Platform': ['Linux', 'Web'],
                     'Keyword': ['remake or clone', 'multiplayer online + lan', 'content free'],
                     'Code repository': ['https://github.com/a/new.git', 'https://new.org/svn'],
                     'Code license': ['GPL-3.0', 'BSD'], 'Code dependency': ['Phaser'], 'Note': 'Some info',
                     'Building': {}}


def test_create_entry_minimal():
    """
    A minimal osgameclones entry still gives all fields needed for writing, the home is the repository.
    """
    entry = osgc.create_entry(normalized(repo='https://github.com/a/minimal', status='N/A', type='tool'),
                              'minimal.md')
    assert entry['Home'] == ['https://github.com/a/minimal']
    assert entry['State'] == ['beta']
    assert entry['Keyword'] == ['tool']
    assert entry['Code repository'] == ['https://github.com/a/minimal.git']
    assert entry['Code language'] == [] and entry['Code license'] == ['?']
    assert entry['Building'] == {}


def test_match_entries():
    """
    Entries are matched by name, otherwise by a unique URL (not our mirrors), ambiguous URLs are reported.
    """
    by_name = make_our_entry(Title='Same Name', File=pathlib.Path('entries/same_name.md'))
    by_url = make_our_entry(Title='Our Name', File=pathlib.Path('entries/our_name.md'),
                            Code_repository=['https://codeberg.org/osgames/mirror.git', 'https://github.com/a/b.git'])
    shared_1 = make_our_entry(Title='One', File=pathlib.Path('entries/one.md'), Home=['https://shared.org/games'])
    shared_2 = make_our_entry(Title='Two', File=pathlib.Path('entries/two.md'), Home=['https://shared.org/games'])
    osgc_entries = [{'name': 'Same Name'}, {'name': 'Their Name', 'repo': ['https://github.com/A/B']},
                    {'name': 'Mirror', 'repo': ['https://codeberg.org/osgames/mirror']},
                    {'name': 'Shared', 'url': ['https://shared.org/games/']}]
    matches, unmatched, ambiguous = osgc.match_entries(osgc_entries, [by_name, by_url, shared_1, shared_2])
    assert [(x['name'], y['Title'], how) for x, y, how in matches] == [('Same Name', 'Same Name', 'name'),
                                                                     ('Their Name', 'Our Name', 'url')]
    assert [x['name'] for x in unmatched] == ['Mirror']
    assert [(x['name'], [y['Title'] for y in ys]) for x, ys in ambiguous] == [('Shared', ['One', 'Two'])]


def test_entries_missing_in_osgc():
    """
    Only our entries with inspiration, not tools or libraries and not matched are returned.
    """
    missing = make_our_entry(Title='Missing', File=pathlib.Path('entries/missing.md'), Inspiration=['Original'])
    included = make_our_entry(Title='Included', File=pathlib.Path('entries/included.md'), Inspiration=['Original'])
    no_inspiration = make_our_entry(Title='No inspiration', File=pathlib.Path('entries/no.md'))
    tool = make_our_entry(Title='Tool', File=pathlib.Path('entries/tool.md'), Inspiration=['Original'],
                          Keyword=['tool'])
    our_entries = [missing, included, no_inspiration, tool]
    assert osgc.entries_missing_in_osgc(our_entries, {'included.md'}) == [missing]


def test_summarize_differences():
    """
    The summary counts entries per field and kind (most frequent first) and lists the most frequent values.
    """
    differences = [('frameworks', 'only osgc', ['sdl']), ('frameworks', 'only osgc', ['sdl', 'qt']),
                   ('home', 'only osgc', ['https://a.org'])]
    assert osgc.summarize_differences(differences) == ['frameworks : only osgc : 2 entries', '    sdl (2), qt (1)',
                                                       'home : only osgc : 1 entries', '    https://a.org (1)']


def test_osgc_games_path(tmp_path, monkeypatch):
    """
    The games folder is found in the folder of the local config key, a missing folder is an error.
    """
    monkeypatch.setattr(osgc.c, 'get_config', lambda key: str(tmp_path) if key == 'osgameclones-folder' else None)
    with pytest.raises(RuntimeError, match='No games folder'):
        osgc.osgc_games_path()
    (tmp_path / 'games').mkdir()
    assert osgc.osgc_games_path() == tmp_path / 'games'


def test_exclusion_reason():
    """
    Entries without repository are always excluded, the others depending on the options.
    """
    entry = {'name': 'A', 'repo': ['https://github.com/a/a'], 'licenses': ['MIT']}
    assert osgc.exclusion_reason(entry) is None
    assert osgc.exclusion_reason({'name': 'A', 'licenses': ['MIT']}) == 'no repository'
    for licenses in (['As-is'], ['Custom'], ['As-is', 'Custom'], []):
        unlicensed = dict(entry, licenses=licenses)
        assert osgc.exclusion_reason(unlicensed) == 'no open source license'
        assert osgc.exclusion_reason(unlicensed, exclude_unlicensed=False) is None
    ai = dict(entry, ai=True)
    assert osgc.exclusion_reason(ai) is None
    assert osgc.exclusion_reason(ai, exclude_ai=True) == 'contains LLM-generated content'
    official = dict(entry, type='official')
    assert osgc.exclusion_reason(official) is None
    assert osgc.exclusion_reason(official, include_official=False) == 'official source release'


def test_priority():
    """
    The score is the sum of the weights of the properties, with the reasons.
    """
    complete = normalized(repo='https://github.com/a/a', status='playable', development='active', type='remake',
                          licenses=['GPL3'], url='https://a.org', platforms=['Linux'], frameworks=['SDL2'],
                          images=['https://a.org/1.png'], info='A game', multiplayer=['Online'], content='open',
                          originals=['Pong'])
    score, reasons = osgc.priority(complete, Counter({'pong': 1}))
    assert score == 3 + 3 + 2 + 2 + 7 + 1
    assert reasons[0] == 'repository on GitHub/GitLab/Codeberg (+3)'
    assert 'known original (+1)' in reasons
    score, reasons = osgc.priority(complete, Counter({'pong': 5}))
    assert score == 3 + 3 + 2 + 2 + 7 + 1 - 2
    assert 'common original (-2)' in reasons

    poor = normalized(repo='https://example.org/code', status='unplayable', development='halted', type='similar',
                      licenses=['CC-BY-NC-SA'])
    assert osgc.priority(poor, Counter()) == (1 - 1 - 2, ['repository elsewhere (+1)', 'halted (-1)',
                                                          'only non-commercial licenses (-2)'])


def test_rank_candidates():
    """
    Candidates are sorted by score, then by the update date (newest first), then by name; excluded ones are
    returned with their reason.
    """
    def candidate(name, status, updated):
        return normalized(name=name, repo='https://github.com/a/' + name, licenses=['MIT'], status=status,
                          updated=datetime.date(*updated))
    entries = [candidate('b', 'playable', (2025, 1, 1)), candidate('a', 'playable', (2025, 1, 1)),
               candidate('c', 'playable', (2026, 1, 1)), candidate('d', 'unplayable', (2026, 1, 1)),
               normalized(name='e', licenses=['MIT'])]
    candidates, excluded = osgc.rank_candidates(entries, [])
    assert [x[2]['name'] for x in candidates] == ['c', 'a', 'b', 'd']
    assert [(reason, x['name']) for reason, x in excluded] == [('no repository', 'e')]


def test_new_entry_file_name():
    """
    The canonical file name, with -2 to -9 if it already exists.
    """
    assert osgc.new_entry_file_name('New Game', set()) == 'new_game.md'
    assert osgc.new_entry_file_name('New Game', {'new_game.md', 'new_game-2.md'}) == 'new_game-3.md'
    taken = {'new_game.md'} | {f'new_game-{number}.md' for number in range(2, 10)}
    assert osgc.new_entry_file_name('New Game', taken) is None


def test_new_entry_file_name_passes_check():
    """
    The names with suffix are accepted by the entry check (canonical file name).
    """
    entry = osgc.create_entry(normalized(name='New Game', repo='https://github.com/a/new', type='remake',
                                         licenses=['MIT'], langs=['C'], url='https://new.org'), 'new_game-2.md')
    entry['Keyword'].append('arcade')
    osg.check_entry_content(osg.create_entry_content(entry), 'new_game-2.md')


def test_write_new_entry(repository_copy):
    """
    New entries are written even if they are incomplete, the problems are returned (without the file name).
    """
    entry = osgc.create_entry(normalized(name='New Game', repo='https://github.com/a/new', type='remake',
                                         licenses=['MIT'], langs=['C']), 'new_game.md')
    problems = osgc.write_new_entry(entry)
    assert problems.startswith('Entry contains no recommended keywords')
    assert (repository_copy / 'entries' / 'new_game.md').read_text(encoding='utf-8').startswith('# New Game\n')
    entry['Keyword'].append('arcade')
    assert osgc.write_new_entry(entry) is None


def test_synchronize():
    """
    The whole synchronization on a few entries: matches, differences, ranking and new entries.
    """
    our_entries = [make_our_entry(Title='Known', File=pathlib.Path('entries/known.md'), Inspiration=['Pong'],
                                  Code_repository=['https://github.com/a/known.git'])]
    osgc_entries = [{'name': 'Known Game', 'repo': 'https://github.com/a/known', 'langs': ['C', 'Lua'],
                     'licenses': ['GPL3'], 'type': 'remake', 'originals': ['Pong']},
                    {'name': 'Better', 'repo': 'https://github.com/b/better', 'licenses': ['MIT'], 'type': 'remake',
                     'status': 'playable', 'originals': ['Pong']},
                    {'name': 'Good', 'repo': 'https://github.com/b/good', 'licenses': ['MIT'], 'type': 'remake',
                     'originals': ['Pong']},
                    {'name': 'Unlicensed', 'repo': 'https://github.com/b/unlicensed', 'licenses': ['As-is'],
                     'type': 'remake', 'originals': ['Pong']}]
    result = osgc.synchronize(our_entries, [], osgc_entries, {'good.md'}, new_entries=1)
    assert [entry['File'] for entry in result.new_entries] == ['better.md']
    assert not result.screenshots_changed
    assert result.summary[2].startswith('1 matches (0 by name, 1 by URL), 0 ambiguous, 3 only in osgameclones '
                                        '(2 candidates for new entries, 1 excluded)')
    report = result.report
    assert "Same URL, different name (add to osgc_name_aliases?): 'Known Game': 'Known' (known.md)" in report
    assert '  code language : only osgc : Lua' in report
    assert 'better.md (Better, score 9)' in report
    assert ('  6  Good (https://github.com/b/good): repository on GitHub/GitLab/Codeberg (+3), remake or clone (+2), '
            'known original (+1)') in report
    assert 'Unlicensed (https://github.com/b/unlicensed): no open source license' in report
    assert result.report.index('## New entries') < result.report.index('## Candidates for new entries')
