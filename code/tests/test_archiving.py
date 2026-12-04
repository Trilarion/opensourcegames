"""
Tests for the local repository archive (osgl.archiving): cloning and updating with real, local git repositories (and
hg and svn if installed), detection of submodules and the commit statistics. Nothing is requested from the network.
"""

import json
import os
import pathlib
import shutil
import stat
import subprocess

import pytest

from osgl import constants as c, utils as u
from osgl.archiving import update as archiving, detect_submodules, git_statistics

needs_git = pytest.mark.skipif(shutil.which('git') is None, reason='git is not installed')
needs_hg = pytest.mark.skipif(shutil.which('hg') is None, reason='hg is not installed')
needs_svn = pytest.mark.skipif(shutil.which('svn') is None or shutil.which('svnadmin') is None,
                               reason='svn is not installed')

GIT_IDENTITY = ['-c', 'user.name=Tester', '-c', 'user.email=tester@example.org', '-c', 'commit.gpgsign=false']


def run(*command, cwd=None) -> str:
    """
    Runs a command (fails the test if it fails) and returns its output.
    """
    return subprocess.run(command, cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_git_source(folder: pathlib.Path, files: dict[str, str] | None = None) -> pathlib.Path:
    """
    Creates a git repository with one commit containing the files (default: one file) and returns the folder.
    """
    folder.mkdir(parents=True)
    run('git', 'init', '-q', '-b', 'main', cwd=folder)
    for name, text in (files or {'readme.txt': 'first'}).items():
        (folder / name).write_text(text, encoding='utf-8')
    run('git', 'add', '.', cwd=folder)
    run('git', *GIT_IDENTITY, 'commit', '-q', '-m', 'first', cwd=folder)
    return folder


def add_commit(folder: pathlib.Path, name: str = 'second.txt') -> None:
    """
    Adds a commit with a new file to a git repository.
    """
    (folder / name).write_text('more', encoding='utf-8')
    run('git', 'add', '.', cwd=folder)
    run('git', *GIT_IDENTITY, 'commit', '-q', '-m', name, cwd=folder)


def commit_count(folder: pathlib.Path) -> int:
    """
    Returns the number of commits of a git repository (also a bare one).
    """
    return int(run('git', '-C', str(folder), 'rev-list', '--all', '--count').strip())


@pytest.fixture(autouse=True)
def keep_working_directory(monkeypatch, tmp_path):
    """
    The archiving functions change the current directory, restore it after every test.
    """
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def local_names(monkeypatch):
    """
    Lets the git folder names be derived from local paths (the real ones need http(s) URLs).
    """
    monkeypatch.setitem(archiving.folder_name, 'git', lambda url: pathlib.Path(url).name)


@pytest.fixture
def no_waiting(monkeypatch):
    """
    Removes the waiting times between the retries.
    """
    monkeypatch.setattr(archiving.time, 'sleep', lambda seconds: None)


# --- names and error classification

@pytest.mark.parametrize('function, url, expected', [
    (archiving.svn_folder_name, 'https://svn.code.sf.net/p/game/code', 'sourceforge.game.code'),
    (archiving.svn_folder_name, 'svn://svn.example.org/game', 'svn.example.org.game'),
    (archiving.hg_folder_name, 'https://bitbucket.org/user/game', 'bitbucket.user.game'),
    (archiving.hg_folder_name, 'https://hg.code.sf.net/p/game/code', 'sourceforge.game.code'),
    (archiving.hg_folder_name, 'http://hg.example.org/game', 'example.org.game'),
    (archiving.folder_name['git'], 'https://github.com/a/b.git', 'github.a.b.git')])
def test_folder_names(function, url, expected):
    """
    The folder names are derived from the URLs with the short forms of the known services.
    """
    assert function(url) == expected


def test_folder_name_of_unknown_scheme():
    """
    A URL without a known scheme is an error.
    """
    with pytest.raises(RuntimeError, match='malformed url'):
        archiving.svn_folder_name('ftp://example.org/game')


@pytest.mark.parametrize('message, expected', [
    ('fatal: unable to access: Could not resolve host: github.com', True),
    ('error: RPC failed; curl 56', True),
    ('fatal: the remote end hung up unexpectedly', True),
    ('fatal: unable to access: The requested URL returned error: 503', True),
    ('fatal: unable to access: SSL connect error', True),
    ('remote: Repository not found.', False),
    ('The requested URL returned error: 404', False),
    ('The requested URL returned error: 403 timed out', False),  # permanent patterns win
    ('something completely different', False)])
def test_is_transient_error(message, expected):
    """
    Network problems are transient, missing repositories and unknown errors are not.
    """
    assert archiving.is_transient_error(RuntimeError(message)) is expected


def test_timeout_is_not_transient():
    """
    An overall timeout is not retried, even if its text looks transient.
    """
    assert not archiving.is_transient_error(u.SubprocessTimeoutError('timed out after 7200 s'))


# --- retries

def test_run_with_retries_succeeds_after_transient_errors(monkeypatch, no_waiting):
    """
    A transient error is retried (with cleanup after each failure) until the operation works.
    """
    attempts, cleanups, waits = [], [], []
    monkeypatch.setattr(archiving.time, 'sleep', waits.append)

    def operation():
        """
        Fails twice.
        """
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError('connection reset by peer')

    archiving.run_with_retries(operation, cleanup=lambda: cleanups.append(1))
    assert len(attempts) == 3 and len(cleanups) == 2 and waits == list(archiving.RETRY_DELAYS)


def test_run_with_retries_gives_up(no_waiting):
    """
    After the last retry the error is raised, a permanent error is raised at once.
    """
    attempts = []

    def transient():
        """
        Always fails with a transient error.
        """
        attempts.append(1)
        raise RuntimeError('connection reset')

    with pytest.raises(RuntimeError, match='connection reset'):
        archiving.run_with_retries(transient)
    assert len(attempts) == len(archiving.RETRY_DELAYS) + 1

    attempts.clear()

    def permanent():
        """
        Fails with a permanent error.
        """
        attempts.append(1)
        raise RuntimeError('repository not found')

    with pytest.raises(RuntimeError, match='not found'):
        archiving.run_with_retries(permanent)
    assert len(attempts) == 1


def test_remove_folder_with_readonly_files(tmp_path):
    """
    A folder with read-only files (as in git repositories) is removed, a missing folder is ignored.
    """
    folder = tmp_path / 'readonly'
    (folder / 'sub').mkdir(parents=True)
    file = folder / 'sub' / 'object'
    file.write_text('x', encoding='utf-8')
    os.chmod(file, stat.S_IREAD)
    archiving.remove_folder(folder)
    assert not folder.exists()
    archiving.remove_folder(folder)


# --- git

@needs_git
def test_git_clone_and_update(tmp_path):
    """
    A clone is a bare mirror repository, an update fetches new commits.
    """
    source = make_git_source(tmp_path / 'source')
    mirror = tmp_path / 'mirror'
    archiving.git_clone(str(source), mirror)
    assert (mirror / 'HEAD').is_file() and not (mirror / '.git').exists()
    assert commit_count(mirror) == 1
    add_commit(source)
    archiving.git_update(mirror)
    assert commit_count(mirror) == 2
    assert pathlib.Path.cwd() == mirror  # the update works inside of the repository


@needs_git
def test_git_uses_lfs(tmp_path):
    """
    LFS is detected by the .gitattributes of HEAD or by already archived LFS objects, an empty repository has none.
    """
    plain = make_git_source(tmp_path / 'plain')
    lfs = make_git_source(tmp_path / 'lfs', {'.gitattributes': '*.bin filter=lfs diff=lfs merge=lfs -text\n'})
    other = make_git_source(tmp_path / 'other', {'.gitattributes': '* text=auto\n'})
    empty = tmp_path / 'empty'
    run('git', 'init', '-q', '--bare', str(empty))
    assert not archiving.git_uses_lfs(plain)
    assert archiving.git_uses_lfs(lfs)
    assert not archiving.git_uses_lfs(other)
    assert not archiving.git_uses_lfs(empty)
    (plain / 'lfs' / 'objects').mkdir(parents=True)
    assert archiving.git_uses_lfs(plain)


def test_git_lfs_available_cached(monkeypatch):
    """
    The availability of git-lfs is determined once, a failing command means not available.
    """
    archiving.git_lfs_available.cache_clear()
    calls = []

    def failing(command, display=True):
        """
        Fails like a missing git-lfs.
        """
        calls.append(command)
        raise RuntimeError('git: lfs is not a git command')

    monkeypatch.setattr(archiving.u, 'subprocess_run', failing)
    try:
        assert archiving.git_lfs_available() is False
        assert archiving.git_lfs_available() is False
        assert len(calls) == 1
        archiving.git_lfs_available.cache_clear()
        monkeypatch.setattr(archiving.u, 'subprocess_run', lambda command, display=True: 'git-lfs/3')
        assert archiving.git_lfs_available() is True
    finally:
        archiving.git_lfs_available.cache_clear()


def test_git_lfs_fetch_command(monkeypatch, tmp_path):
    """
    All refs are fetched from origin into the bare repository.
    """
    calls = []
    monkeypatch.setattr(archiving.u, 'subprocess_run', lambda command, **kwargs: calls.append(command))
    archiving.git_lfs_fetch(tmp_path)
    assert calls == [['git', '-C', str(tmp_path), 'lfs', 'fetch', '--all', 'origin']]


# --- clone_repository

@needs_git
def test_clone_repository(tmp_path):
    """
    A successful clone ends up in the final folder, a leftover incomplete folder is replaced.
    """
    source = make_git_source(tmp_path / 'source')
    folder = tmp_path / 'archive'
    leftover = tmp_path / ('archive' + archiving.INCOMPLETE_SUFFIX)
    leftover.mkdir()
    (leftover / 'junk').write_text('x', encoding='utf-8')
    archiving.clone_repository('git', str(source), folder)
    assert (folder / 'HEAD').is_file() and not leftover.exists()


@needs_git
def test_clone_repository_failure_leaves_nothing(tmp_path, no_waiting):
    """
    A failing clone neither creates the final folder nor leaves an incomplete one.
    """
    folder = tmp_path / 'archive'
    with pytest.raises(RuntimeError):
        archiving.clone_repository('git', str(tmp_path / 'does_not_exist'), folder)
    assert not folder.exists() and not (tmp_path / ('archive' + archiving.INCOMPLETE_SUFFIX)).exists()


def test_clone_repository_rename_error(monkeypatch, tmp_path):
    """
    If the finished clone cannot be renamed, the incomplete folder is removed and the error is reported.
    """
    def fake_clone(url, folder):
        """
        Creates the clone folder.
        """
        folder.mkdir()

    monkeypatch.setitem(archiving.clone, 'git', fake_clone)
    original = pathlib.Path.rename

    def failing_rename(self, target):
        """
        Fails like a locked folder.
        """
        raise PermissionError('locked')

    monkeypatch.setattr(pathlib.Path, 'rename', failing_rename)
    try:
        with pytest.raises(RuntimeError, match='could not rename'):
            archiving.clone_repository('git', 'url', tmp_path / 'archive')
    finally:
        monkeypatch.setattr(pathlib.Path, 'rename', original)
    assert not (tmp_path / ('archive' + archiving.INCOMPLETE_SUFFIX)).exists()


# --- run_update

@needs_git
def test_run_update(tmp_path, local_names, no_waiting, capsys):
    """
    New repositories are cloned, existing ones updated, repositories that are not listed anymore are moved to the
    unused folder, leftovers of interrupted clones are removed and failures are reported.
    """
    one = make_git_source(tmp_path / 'sources' / 'one')
    two = make_git_source(tmp_path / 'sources' / 'two')
    missing = tmp_path / 'sources' / 'missing'
    archive = tmp_path / 'archive'
    archive.mkdir()
    (archive / 'git').mkdir()
    (archive / 'git' / 'old').mkdir()
    (archive / 'git' / ('half' + archiving.INCOMPLETE_SUFFIX)).mkdir()

    failures = archiving.run_update(archive, 'git', [str(one), str(two), str(missing)])
    assert (archive / 'git' / 'one' / 'HEAD').is_file() and (archive / 'git' / 'two' / 'HEAD').is_file()
    assert (archive / 'git.unused' / 'old').is_dir() and not (archive / 'git' / 'old').exists()
    assert not (archive / 'git' / ('half' + archiving.INCOMPLETE_SUFFIX)).exists()
    assert len(failures) == 1
    assert failures[0]['operation'] == 'clone' and failures[0]['folder'] == 'missing'
    assert failures[0]['type'] == 'git' and failures[0]['url'] == str(missing)

    # second run: updates the existing repositories (also a new commit), clones the repository that appeared
    add_commit(one)
    make_git_source(missing)
    failures = archiving.run_update(archive, 'git', [str(one), str(two), str(missing)])
    assert failures == []
    assert commit_count(archive / 'git' / 'one') == 2
    assert (archive / 'git' / 'missing' / 'HEAD').is_file()
    assert pathlib.Path.cwd() == archive / 'git'

    # a repository that disappeared from the source fails to update
    shutil.rmtree(two, onexc=u.handleRemoveReadonly)
    failures = archiving.run_update(archive, 'git', [str(one), str(two)], type_folder='other')
    assert [(failure['operation'], failure['folder']) for failure in failures] == [('clone', 'two')]
    assert failures[0]['type'] == 'other'
    failures = archiving.run_update(archive, 'git', [str(one), str(two)])
    assert [(failure['operation'], failure['folder']) for failure in failures] == [('update', 'two')]
    assert 'error occurred while updating' in capsys.readouterr().out


@needs_git
def test_run_update_with_lfs_failure(tmp_path, local_names, monkeypatch, no_waiting):
    """
    Git LFS objects are fetched for the repositories that use LFS, a failure is reported without affecting the rest.
    """
    source = make_git_source(tmp_path / 'sources' / 'one')
    fetched = []

    def failing_fetch(folder):
        """
        Fails permanently.
        """
        fetched.append(folder.name)
        raise RuntimeError('batch response: not found')

    monkeypatch.setattr(archiving, 'git_lfs_available', lambda: True)
    monkeypatch.setattr(archiving, 'git_uses_lfs', lambda folder: True)
    monkeypatch.setattr(archiving, 'git_lfs_fetch', failing_fetch)
    archive = tmp_path / 'archive'
    archive.mkdir()
    failures = archiving.run_update(archive, 'git', [str(source)])
    assert fetched == ['one']
    assert [(failure['operation'], failure['folder']) for failure in failures] == [('lfs fetch', 'one')]


def test_run_lfs_fetch_without_git_lfs(monkeypatch, tmp_path, capsys):
    """
    Without git-lfs nothing is fetched, repositories that do not exist or do not use LFS are skipped.
    """
    monkeypatch.setattr(archiving, 'git_lfs_available', lambda: False)
    assert archiving.run_lfs_fetch([tmp_path], ['url'], 'git') == []
    assert 'git-lfs is not installed' in capsys.readouterr().out
    monkeypatch.setattr(archiving, 'git_lfs_available', lambda: True)
    monkeypatch.setattr(archiving, 'git_uses_lfs', lambda folder: False)
    monkeypatch.setattr(archiving, 'git_lfs_fetch', lambda folder: pytest.fail('must not be called'))
    assert archiving.run_lfs_fetch([tmp_path, tmp_path / 'missing'], ['a', 'b'], 'git') == []


def test_clone_and_update_operations_by_type(monkeypatch, tmp_path):
    """
    Every supported type has a folder name, a clone and an update operation, the commands are non-interactive.
    """
    assert set(archiving.supported_types) == {'git', 'svn', 'hg'}
    assert set(archiving.clone) == set(archiving.update) == set(archiving.folder_name) == set(archiving.supported_types)
    calls = []
    monkeypatch.setattr(archiving.u, 'subprocess_run', lambda command, **kwargs: calls.append(command))
    archiving.svn_clone('svn://x', tmp_path / 'a')
    archiving.svn_update(tmp_path)
    archiving.hg_clone('http://hg.x', tmp_path / 'b')
    archiving.hg_update(tmp_path)
    assert [command[:2] for command in calls] == [['svn', 'checkout'], ['svn', 'update'], ['hg', 'clone'],
                                                  ['hg', 'pull']]
    assert all('--non-interactive' in command or '--noninteractive' in command for command in calls)


@needs_hg
def test_hg_clone_and_update(tmp_path):
    """
    A hg repository is cloned with its history and updated with new changesets.
    """
    source = tmp_path / 'hgsource'
    source.mkdir()
    run('hg', 'init', cwd=source)
    (source / 'a.txt').write_text('a', encoding='utf-8')
    run('hg', 'add', 'a.txt', cwd=source)
    run('hg', 'commit', '-u', 'tester', '-m', 'first', cwd=source)
    clone = tmp_path / 'hgclone'
    archiving.hg_clone(str(source), clone)
    assert (clone / 'a.txt').is_file()
    (source / 'b.txt').write_text('b', encoding='utf-8')
    run('hg', 'add', 'b.txt', cwd=source)
    run('hg', 'commit', '-u', 'tester', '-m', 'second', cwd=source)
    archiving.hg_update(clone)
    assert (clone / 'b.txt').is_file()


@needs_svn
def test_svn_clone_and_update(tmp_path):
    """
    A svn repository is checked out and updated.
    """
    repository = tmp_path / 'svnrepo'
    run('svnadmin', 'create', str(repository))
    url = repository.as_uri()
    work = tmp_path / 'work'
    run('svn', 'checkout', '--non-interactive', url, str(work))
    (work / 'a.txt').write_text('a', encoding='utf-8')
    run('svn', 'add', 'a.txt', cwd=work)
    run('svn', 'commit', '-m', 'first', cwd=work)
    checkout = tmp_path / 'svncheckout'
    archiving.svn_clone(url, checkout)
    assert (checkout / 'a.txt').is_file()
    (work / 'b.txt').write_text('b', encoding='utf-8')
    run('svn', 'add', 'b.txt', cwd=work)
    run('svn', 'commit', '-m', 'second', cwd=work)
    archiving.svn_update(checkout)
    assert (checkout / 'b.txt').is_file()


# --- info, failures, main

def test_run_info_and_print_failures(tmp_path, local_names, capsys):
    """
    The sizes of the archived folders are collected (-1 for missing ones) and the failures summarized.
    """
    folder = tmp_path / 'git' / 'one'
    folder.mkdir(parents=True)
    (folder / 'file').write_text('12345', encoding='utf-8')
    info = archiving.run_info(tmp_path, 'git', ['/x/one', '/x/two'])
    assert info == [[5, pathlib.Path('git/one')], [-1, pathlib.Path('git/two')]]
    capsys.readouterr()
    archiving.print_failures([{'operation': 'clone', 'type': 'git', 'url': 'u', 'error': 'a\nb\nlast line\n'},
                              {'operation': 'update', 'type': 'hg', 'url': 'v', 'error': ''}])
    out = capsys.readouterr().out
    assert '2 failed operations' in out and 'clone git u: last line' in out and 'update hg v: ' in out


@needs_git
def test_main(tmp_path, local_names, monkeypatch, no_waiting):
    """
    The complete update clones the listed repositories (and the submodules), skips unknown types and writes the
    failures and the infos of the repositories sorted by size.
    """
    one = make_git_source(tmp_path / 'sources' / 'one', {'big.txt': 'x' * 5000})
    two = make_git_source(tmp_path / 'sources' / 'two')
    gone = tmp_path / 'sources' / 'gone'
    archive = tmp_path / 'archive'
    archive.mkdir()
    archives_file = tmp_path / 'archives.json'
    submodules_file = tmp_path / 'archives.git-submodules.json'
    archives_file.write_text(json.dumps({'git': [str(one), str(gone)], 'cvs': ['x'], 'svn': []}), encoding='utf-8')
    submodules_file.write_text(json.dumps([str(two)]), encoding='utf-8')
    monkeypatch.setattr(c, 'archives_file', archives_file)
    monkeypatch.setattr(c, 'archives_submodules_file', submodules_file)
    monkeypatch.setattr(c, 'get_config', lambda key: str(archive))
    archiving.main()
    assert (archive / 'git-submodules' / 'two' / 'HEAD').is_file()
    assert (archive / 'git' / 'one' / 'HEAD').is_file()
    failures = json.loads((archive / 'failures.json').read_text(encoding='utf-8'))
    assert [(failure['operation'], failure['folder']) for failure in failures] == [('clone', 'gone')]
    infos = json.loads((archive / 'infos.json').read_text(encoding='utf-8'))
    assert [info[1] for info in infos] == [str(pathlib.Path('git/one')), str(pathlib.Path('git/gone'))]
    assert infos[0][0] > 0 and infos[1][0] == -1


# --- submodules and statistics

def test_parse_gitmodules():
    """
    The URLs of the submodules are found, also in a file without any.
    """
    content = '[submodule "a"]\n\tpath = a\n\turl = https://example.org/a.git\n'
    assert detect_submodules.parse_gitmodules('https://github.com/user/game.git', content) == [
        'https://example.org/a.git']
    assert detect_submodules.parse_gitmodules('https://github.com/user/game.git', '') == []


def test_parse_gitmodules_relative_url():
    """
    A relative submodule URL is resolved like git does: the repository URL is a folder, "../" leads to a sibling.
    """
    content = '[submodule "b"]\n\tpath = b\n\turl = ../b.git\n'
    assert detect_submodules.parse_gitmodules('https://github.com/user/game.git', content) == [
        'https://github.com/user/b.git']
    content = '[submodule "c"]\n\turl = ./c.git\n[submodule "d"]\n\turl = ../../d.git\n'
    assert detect_submodules.parse_gitmodules('https://github.com/user/game.git/', content) == [
        'https://github.com/user/game.git/c.git', 'https://github.com/d.git']


def test_normalize_submodules():
    """
    GitHub URLs are written as https URLs ending on .git, duplicates and known repositories are removed.
    """
    submodules = ['git://github.com/a/one', 'git@github.com:a/two.git', 'git+ssh://git@github.com/a/three/',
                  'https://github.com/a/one.git', 'https://example.org/other', 'https://github.com/a/known.git']
    assert detect_submodules.normalize_submodules(submodules, ['https://github.com/a/known.git']) == [
        'https://example.org/other', 'https://github.com/a/one.git', 'https://github.com/a/three.git',
        'https://github.com/a/two.git']


@needs_git
def test_find_submodules(tmp_path, capsys):
    """
    The submodules are read from HEAD of the archived bare repositories, repositories without .gitmodules or without
    archive are skipped.
    """
    archive = tmp_path / 'archive'
    with_modules = make_git_source(tmp_path / 's1', {'.gitmodules': '[submodule "x"]\n\turl = https://example.org/lib.git\n'})
    without = make_git_source(tmp_path / 's2')
    (archive / 'git').mkdir(parents=True)
    run('git', 'clone', '-q', '--mirror', str(with_modules), str(archive / 'git' / 'github.user.game.git'))
    run('git', 'clone', '-q', '--mirror', str(without), str(archive / 'git' / 'github.user.plain.git'))
    repos = ['https://github.com/user/game.git', 'https://github.com/user/plain.git',
             'https://github.com/user/notarchived.git']
    assert detect_submodules.find_submodules(archive, repos) == ['https://example.org/lib.git']
    assert 'Warning: folder github.user.notarchived.git does not exist' in capsys.readouterr().out


def test_parse_commit_log():
    """
    The number of commits and the distinct authors are taken from the lines of the log.
    """
    log = 'Ann, 100, Ann, 100\nBob, 200, Ann, 200\nAnn, 300, Ann, 300\n'
    assert git_statistics.parse_commit_log(log) == (3, {'Ann', 'Bob'})
    assert git_statistics.parse_commit_log('') == (0, set())
