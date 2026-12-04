"""
Tests for the GitLab import (osgl.sync.gitlab_import) and the GitLab wrapper (osgl.external.gitlab) with a fake client.
No network access.
"""

from types import SimpleNamespace

import pytest
from gitlab.exceptions import GitlabGetError

from osgl.external import gitlab
from osgl.sync import gitlab_import


def make_project(path: str, archived=False, last_activity='2025-03-04T05:06:07.000Z') -> SimpleNamespace:
    """
    Returns a fake GitLab project.
    """
    return SimpleNamespace(path_with_namespace=path, web_url=f'https://gitlab.com/{path}', archived=archived,
                           created_at='2015-06-07T08:09:10.000Z', last_activity_at=last_activity, star_count=4,
                           forks_count=1, languages=lambda: {'C++': 80.5, 'CMake': 15.0, 'Shell': 4.5})


class FakeProjects:
    """
    The projects manager of a fake GitLab client: knows some projects, 404 for all others.
    """

    def __init__(self, known: dict[str, SimpleNamespace]) -> None:
        """
        known: projects by the requested path
        """
        self.known = known
        self.requested = []

    def get(self, name: str) -> SimpleNamespace:
        """
        Returns a known project or raises like python-gitlab for a missing one.
        """
        self.requested.append(name)
        if name not in self.known:
            raise GitlabGetError('404 Project Not Found', response_code=404)
        return self.known[name]


@pytest.fixture
def fake_projects(monkeypatch):
    """
    Replaces the GitLab client by a fake one knowing a/a and group/sub/old (moved to group/sub/new).
    """
    projects = FakeProjects({'a/a': make_project('a/a', archived=True),
                             'group/sub/old': make_project('group/sub/new', last_activity=None)})
    monkeypatch.setattr(gitlab, 'client', lambda token=None: SimpleNamespace(projects=projects))
    return projects


def test_retrieve_repos_statistics(fake_projects):
    """
    Known projects give statistics (languages with at least 5 percent, largest first), missing ones None.
    """
    reports = []
    result = gitlab.retrieve_repos_statistics(['a/a', 'x/missing', 'group/sub/old'],
                                              progress=lambda done, total: reports.append((done, total)))
    assert reports == [(1, 3), (2, 3), (3, 3)]  # missing projects count as well
    assert result['x/missing'] is None
    statistics = result['a/a']
    assert statistics['archived'] and statistics['created'].year == 2015 and statistics['stars'] == 4
    assert statistics['last activity'].year == 2025
    assert statistics['languages'] == ['C++', 'CMake']
    assert result['group/sub/old']['name'] == 'group/sub/new'
    assert result['group/sub/old']['last activity'] is None


def test_retrieve_repos_details(monkeypatch):
    """
    With details the project is requested with its license, the result has description, license (key in upper case),
    topics and fork.
    """
    project = make_project('a/a')
    project.description = 'A game'
    project.topics = ['rpg']
    project.license = {'key': 'gpl-3.0', 'name': 'GNU General Public License v3.0 only'}
    project.forked_from_project = {'id': 1}
    requested = []

    def get(name, **kwargs):
        """
        Returns the project and records the arguments.
        """
        requested.append(kwargs)
        return project

    monkeypatch.setattr(gitlab, 'client', lambda token=None: SimpleNamespace(projects=SimpleNamespace(get=get)))
    details = gitlab.retrieve_repos_statistics(['a/a'], details=True)['a/a']
    assert requested == [{'license': True}]
    assert details['license'] == 'GPL-3.0' and details['homepage'] == '' and details['description'] == 'A game'
    assert details['topics'] == ['rpg'] and details['fork'] is True and details['languages'] == ['C++', 'CMake']


def test_retrieve_repos_statistics_cancel(fake_projects):
    """
    Cancelling stops before the next project and returns None.
    """
    assert gitlab.retrieve_repos_statistics(['a/a'], wants_cancel=lambda: True) is None
    assert fake_projects.requested == []


def test_other_errors_are_raised(monkeypatch):
    """
    Errors other than not found are raised.
    """
    def get(name):
        """
        Fails like an internal server error.
        """
        raise GitlabGetError('500', response_code=500)

    monkeypatch.setattr(gitlab, 'client', lambda token=None: SimpleNamespace(projects=SimpleNamespace(get=get)))
    with pytest.raises(GitlabGetError):
        gitlab.retrieve_repos_statistics(['a/a'])


def test_retrieve_statistics_by_url(fake_projects):
    """
    The import works with URLs: URLs that are no repositories are not queried, subgroups are kept.
    """
    urls = ['https://gitlab.com/a/a.git', 'https://gitlab.com/group', 'https://gitlab.com/group/sub/old.git']
    result = gitlab_import.retrieve_statistics(urls)
    assert set(result) == {'https://gitlab.com/a/a.git', 'https://gitlab.com/group/sub/old.git'}
    assert fake_projects.requested == ['a/a', 'group/sub/old']


def test_list_unstarred_repos(monkeypatch):
    """
    Starred projects are compared case-insensitively with the selected repositories of the entries.
    """
    monkeypatch.setattr(gitlab, 'get_starred_repos', lambda token: {'A/A'})
    entries = [{'Code repository': ['https://gitlab.com/a/a.git']}, {'Code repository': ['https://gitlab.com/b/b.git']}]
    assert gitlab_import.list_unstarred_repos(entries, 'token') == ['https://gitlab.com/b/b.git']
