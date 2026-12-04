"""
Tests for the maintenance app without the GUI: the data model (osgl.maintenance.database), the task and the plain
functions of the developers and screenshots maintenance.
"""

import pytest

from osgl import osg, utils as u
from osgl.maintenance import database, developers, entries, inspirations, screenshots, sync
from osgl.maintenance.task import (Task, Action, Option, ENTRIES, DEVELOPERS, INSPIRATIONS, SCREENSHOTS, DATASETS,
                                   GROUPS, GROUP_SYNC)


class Recorder:
    """
    Collects the log lines of a task for the assertions.
    """

    def __init__(self) -> None:
        """
        Starts without lines.
        """
        self.lines = []

    def __call__(self, text: str) -> None:
        """
        Stores a line.
        """
        self.lines.append(text)


@pytest.fixture
def sample_entry(raw_sample_entry):
    """
    Returns the sample entry (see conftest.SAMPLE_ENTRY) as it is after reading (a dict).
    """
    return osg._check_and_process_entry(raw_sample_entry)


def make_entry(title: str, developers_=(), inspirations_=()) -> dict:
    """
    Returns a minimal entry with only the fields needed to update the listings.
    """
    entry = {'Title': title}
    if developers_:
        entry['Developer'] = list(developers_)
    if inspirations_:
        entry['Inspiration'] = list(inspirations_)
    return entry


def test_task_log_and_cancel():
    """
    A task passes its lines to the log function and reports its cancel flag through cancel_requested.
    """
    recorder = Recorder()
    task = Task(recorder)
    task.log('hello')
    assert recorder.lines == ['hello']
    assert not task.cancel_requested()
    task.wants_cancel = True
    assert task.cancel_requested()


def test_task_progress():
    """
    A task passes the first and the last progress report on, the ones in between only if at least PROGRESS_INTERVAL
    has passed since the last one passed on. Without a progress function the progress is ignored.
    """
    reports = []
    now = [0.0]
    task = Task(Recorder(), lambda done, total: reports.append((done, total)), clock=lambda: now[0])
    task.progress(0, 10)
    task.progress(1, 10)  # too early
    now[0] += 0.1
    task.progress(2, 10)
    task.progress(10, 10)  # the last one always
    assert reports == [(0, 10), (2, 10), (10, 10)]
    Task(Recorder()).progress(1, 2)


def test_update_developers_from_entries():
    """
    The games of the developers are rebuilt from the entries, unknown developers are added, orphans are kept.
    """
    developer_list = {'Jane': {'Name': 'Jane', 'Games': ['Old Game']}, 'Orphan': {'Name': 'Orphan', 'Games': []}}
    entries = [make_entry('A', ['Jane', 'Joe']), make_entry('B', ['Jane'])]
    changed, added = database.update_developers_from_entries(developer_list, entries)
    assert changed
    assert added == ['Joe']
    assert developer_list['Jane']['Games'] == ['A', 'B']
    assert developer_list['Joe'] == {'Name': 'Joe', 'Games': ['A']}
    assert developer_list['Orphan']['Games'] == []
    # a second update changes nothing
    assert database.update_developers_from_entries(developer_list, entries) == (False, [])


def test_update_inspirations_from_entries():
    """
    The inspired entries of the inspirations are rebuilt from the entries, unknown inspirations are added.
    """
    inspiration_list = {'Pong': {'Name': 'Pong', 'Inspired entries': ['B', 'A']}}
    entries = [make_entry('A', inspirations_=['Pong']), make_entry('B', inspirations_=['Pong', 'Tetris'])]
    changed, added = database.update_inspirations_from_entries(inspiration_list, entries)
    assert changed  # Tetris added
    assert added == ['Tetris']
    assert sorted(inspiration_list['Pong']['Inspired entries']) == ['A', 'B']
    # same entries in another order are no change
    inspiration_list['Pong']['Inspired entries'] = ['B', 'A']
    assert database.update_inspirations_from_entries(inspiration_list, entries) == (False, [])


def test_prepare_entry_writes(repository_copy, sample_entry):
    """
    Only entries whose content differs from the file on disk are returned, invalid entries prevent all writes.
    """
    writes = database.prepare_entry_writes([sample_entry])
    assert len(writes) == 1
    path, content = writes[0]
    assert path == repository_copy / 'entries' / 'sample_game.md'
    u.write_text(path, content)
    assert database.prepare_entry_writes([sample_entry]) == []

    # an entry that could not be read again (no keyword) is reported and nothing is written
    sample_entry['Keyword'] = []
    recorder = Recorder()
    assert database.prepare_entry_writes([sample_entry], recorder) is None
    assert any('sample_game.md' in line for line in recorder.lines)


def test_prepare_entry_writes_cancel(repository_copy, sample_entry):
    """
    A cancelled preparation returns None (nothing should be written).
    """
    assert database.prepare_entry_writes([sample_entry], wants_cancel=lambda: True) is None


def test_database_save(repository_copy, sample_entry):
    """
    Saving updates the listings from the entries, writes only the selected changed datasets and keeps the others
    marked as changed.
    """
    data = database.Database()
    data.entries = [sample_entry]
    data.developers = osg.read_developers()
    data.inspirations = osg.read_inspirations()
    data.mark_changed(ENTRIES)
    recorder = Recorder()

    # save only the entries and the developers, the inspirations stay unsaved
    data.save(Task(recorder), {ENTRIES, DEVELOPERS}, update_listings=True)
    assert (repository_copy / 'entries' / 'sample_game.md').is_file()
    assert data.changed == {INSPIRATIONS}
    developer_list = osg.read_developers()
    assert developer_list['Jane Doe']['Games'] == ['Sample Game']
    assert 'Sample Game' not in osg.read_inspirations()['Master of Orion']['Inspired entries']

    # now the inspirations
    data.save(Task(recorder), {INSPIRATIONS}, update_listings=False)
    assert data.changed == set()
    assert osg.read_inspirations()['Master of Orion']['Inspired entries'] == ['Sample Game']


def test_database_load_independent(repository_copy, monkeypatch):
    """
    A dataset that cannot be loaded stays unloaded, the others are loaded anyway.
    """
    def broken():
        """
        Fails like a malformed listing.
        """
        raise RuntimeError('broken')

    monkeypatch.setattr(osg, 'read_inspirations', broken)
    data = database.Database()
    data.mark_changed(ENTRIES)
    recorder = Recorder()
    data.load(Task(recorder))
    assert data.entries == []  # the entries folder of the copy is empty
    assert data.developers
    assert not data.is_loaded(INSPIRATIONS)
    assert 'inspirations could not be loaded: broken' in recorder.lines
    assert data.changed == set()


def test_find_missing_developers_in_entries():
    """
    Games of developers that do not exist or do not list the developer are reported.
    """
    developer_list = {'Jane': {'Name': 'Jane', 'Games': ['A', 'B', 'C']}}
    entries_by_title = {'A': make_entry('A', ['Jane']), 'B': make_entry('B', ['Joe'])}
    problems = developers.find_missing_developers_in_entries(developer_list, entries_by_title)
    assert problems == ['Entry "B" listed in developer "Jane" but not listed in that entry',
                        'Entry "C" listed as game of developer "Jane" but this entry does not exist']


def test_find_missing_inspirations_in_entries():
    """
    Inspired entries that do not exist or do not list the inspiration are reported.
    """
    inspiration_list = {'Pong': {'Name': 'Pong', 'Inspired entries': ['A', 'B']}}
    entries_by_title = {'A': make_entry('A', inspirations_=['Pong']), 'B': make_entry('B')}
    problems = inspirations.find_missing_inspirations_in_entries(inspiration_list, entries_by_title)
    assert problems == ['Entry "B" listed in inspiration "Pong" but not listed in this entry']


def test_find_homepage_problems():
    """
    Malformed homepages and homepages in several variants are found per developer.
    """
    developer_list = {'Jane': {'Name': 'Jane', 'Home': ['https://jane.org', 'http://jane.org/', 'jane.org']}}
    malformed, duplicates = developers.find_homepage_problems(developer_list)
    assert malformed == [('Jane', 'jane.org')]
    assert len(duplicates) == 1 and duplicates[0][0] == 'Jane'


def test_remove_orphans():
    """
    Developers without games are removed and the developers are marked as changed.
    """
    data = database.Database()
    data.developers = {'Jane': {'Name': 'Jane', 'Games': ['A']}, 'Orphan': {'Name': 'Orphan', 'Games': []}}
    developers.remove_orphans(data, Task(Recorder()))
    assert list(data.developers) == ['Jane']
    assert data.changed == {DEVELOPERS}


def test_update_overview_sizes():
    """
    Widths and heights are taken from the files, names and screenshots only on one side are reported.
    """
    overview = {'game': {1: [0, 0, None], 2: [10, 128, 'https://example.org']}, 'gone': {1: [5, 5, None]}}
    files = {'game': {1: [200, 128], 2: [10, 128]}, 'new': {1: [1, 1]}}
    changed, problems = screenshots.update_overview_sizes(overview, files)
    assert changed
    assert overview['game'] == {1: [200, 128, None], 2: [10, 128, 'https://example.org']}
    assert problems == ["Names in screenshot files but not in overview: ['new']",
                        "Names in overview but not in screenshot files: ['gone']",
                        'Screenshot 01 of gone in overview but no file']
    assert screenshots.update_overview_sizes(overview, files)[0] is False



def test_find_template_leftovers():
    """
    Placeholder lines of the template are found anywhere, lines without placeholder only as whole lines.
    """
    template = '# {NAME}\n\n- Home: {URL}\n\nNotes\n\n## Building\n'
    assert entries.find_template_leftovers(template, '# Game\n\n- Home: https://a.org\n\nSee [Mathematical Notes](x).\n') == []
    assert entries.find_template_leftovers(template, '# Game\n\n- Home: {URL}\n\nNotes\n') == ['- Home: {URL}', 'Notes']


def test_sync_actions_registered():
    """
    The actions of the external sources are in their own group, use known datasets and have a description.
    """
    assert GROUP_SYNC in GROUPS
    assert len(sync.ACTIONS) == 10
    for action in sync.ACTIONS:
        assert action.group == GROUP_SYNC
        assert set(action.needs + action.modifies + action.needs_saved) <= set(DATASETS)
        assert action.description
        # the defaults of the options are the defaults of the keyword arguments of the function
        defaults = action.function.__defaults__ or ()
        names = action.function.__code__.co_varnames[2:2 + len(defaults)]
        assert {key: value for key, value in action.default_options().items()} == dict(zip(names, defaults))


def test_read_token(tmp_path, monkeypatch):
    """
    Tokens are read from private.properties (JSON or Java properties), a missing file or key gives None.
    """
    properties = tmp_path / 'private.properties'
    monkeypatch.setattr(sync.c, 'private_properties_file', properties)
    assert sync.read_token(sync.GITHUB_TOKEN) is None
    u.write_text(properties, '{"github-token": "abc"}')
    assert sync.read_token(sync.GITHUB_TOKEN) == 'abc'
    assert sync.read_token(sync.GITLAB_TOKEN) is None
    u.write_text(properties, '# tokens\n\ngithub-token = def\ngitlab-token=ghi\n')
    assert sync.read_token(sync.GITHUB_TOKEN) == 'def'
    assert sync.read_token(sync.GITLAB_TOKEN) == 'ghi'


def test_action_options():
    """
    The default values of the options of an action, an action without options has none.
    """
    action = Action('A', GROUP_SYNC, lambda database, task, number=3, flag=False: None,
                    options=(Option('number', 'Number', 3), Option('flag', 'Flag', False)))
    assert action.default_options() == {'number': 3, 'flag': False}
    assert Action('B', GROUP_SYNC, lambda database, task: None).default_options() == {}


def test_choice_option():
    """
    A str option is a selection from its choices, its default must be one of them.
    """
    option = Option('list', 'List', 'b', choices=('a', 'b'))
    assert Action('A', GROUP_SYNC, lambda database, task, list='b': None,
                  options=(option,)).default_options() == {'list': 'b'}
    with pytest.raises(RuntimeError, match='not one of the choices'):
        Option('list', 'List', 'c', choices=('a', 'b'))


def test_synchronize_awesome_list(repository_copy, monkeypatch, sample_entry):
    """
    The awesome list action writes the report and the new entries (without details of the repositories) and reports
    a failed download.
    """
    recorder = Recorder()
    db = database.Database()
    db.entries = [sample_entry]
    db.inspirations = {}

    def failing_download(awesome_list):
        """
        Fails like a download without connection.
        """
        raise RuntimeError('Cannot download')

    monkeypatch.setattr(sync.awesome_lists, 'download_list', failing_download)
    sync.synchronize_awesome_list(db, Task(recorder))
    assert recorder.lines[-1] == 'Cannot download'

    text = ('# Games\n\n## Puzzle games\n\n'
            '- **[New Puzzle](https://new-puzzle.org)** - A puzzle. [[source]](https://github.com/n/new-puzzle)\n'
            '- **[Sample Game](https://example.org/)** - Known. [[source]](https://github.com/example/sample)\n')
    monkeypatch.setattr(sync.awesome_lists, 'download_list', lambda awesome_list: text)
    report_file = repository_copy / 'awesome_lists_report.txt'
    monkeypatch.setattr(sync.c, 'awesome_lists_report_file', report_file)
    recorder.lines.clear()
    sync.synchronize_awesome_list(db, Task(recorder), 'bobeff/open-source-games', 5, retrieve_details=False)
    new_file = repository_copy / 'entries' / 'new_puzzle.md'
    assert new_file.is_file()
    assert '- Keyword: puzzle' in new_file.read_text(encoding='utf-8')
    assert any(line.startswith('new entry new_puzzle.md (no machine-readable open source license')
               for line in recorder.lines)
    report = report_file.read_text(encoding='utf-8')
    assert 'New Puzzle' in report and '1 known to us' in report


def test_synchronize_osgameclones(repository_copy, monkeypatch, sample_entry):
    """
    The osgameclones action writes the report and the new entries (with a small osgameclones folder), and reports a
    missing configuration.
    """
    recorder = Recorder()
    monkeypatch.setattr(sync.osgc.c, 'get_config', lambda key: (_ for _ in ()).throw(RuntimeError('key missing')))
    db = database.Database()
    db.entries = [sample_entry]
    db.screenshots = {}
    sync.synchronize_osgameclones(db, Task(recorder))
    assert recorder.lines == ['key missing']

    games = repository_copy / 'osgameclones' / 'games'
    games.mkdir(parents=True)
    u.write_text(games / 'a.yaml', '- name: New Remake\n  repo: https://github.com/a/new-remake\n  licenses: [MIT]\n'
                                   '  type: remake\n  originals: [Pong]\n  langs: [C]\n')
    monkeypatch.setattr(sync.osgc.c, 'get_config', lambda key: str(repository_copy / 'osgameclones'))
    report_file = repository_copy / 'osgameclones_report.txt'
    monkeypatch.setattr(sync.c, 'osgameclones_report_file', report_file)
    recorder.lines.clear()
    sync.synchronize_osgameclones(db, Task(recorder), new_entries=1)
    assert (repository_copy / 'entries' / 'new_remake.md').is_file()
    assert any(line.startswith('new entry new_remake.md (incomplete: ') for line in recorder.lines)
    assert 'New Remake' in report_file.read_text(encoding='utf-8')
    assert SCREENSHOTS not in db.changed
