"""
Detects the submodules in the Git repositories via "git show HEAD:.gitmodules" and adds them to the list of
repositories to be checked out. Works on bare repositories.
"""

import json
import re
import pathlib
import urllib.parse
import os

from osgl import constants as c, utils as u, archive as a

regex_submodules = re.compile(r"url = (\S*)", re.MULTILINE)

# replacements of URL prefixes of GitHub repositories (all are transformed to https://github.com)
github_prefixes = (('git://github.com', 'https://github.com'), ('git@github.com:', 'https://github.com/'),
                   ('git+ssh://git@github.com', 'https://github.com'))


def parse_gitmodules(repo: str, content: str) -> list[str]:
    """
    Returns the URLs of the submodules in the content of a .gitmodules file. Relative URLs (starting with ".") are
    resolved against the URL of the repository the file belongs to.
    """
    matches = regex_submodules.findall(content)
    # like git, treat the URL of the repository as a folder: "../name.git" is a sibling repository
    return [urllib.parse.urljoin(repo.rstrip('/') + '/', x) if x.startswith('.') else x for x in matches]


def normalize_submodules(submodules: list[str], known: list[str]) -> list[str]:
    """
    Normalizes the URLs of the submodules (GitHub URLs all as https://github.com/.../name.git), removes duplicates and
    the URLs that are already in the known repositories and returns the rest sorted.
    """
    # transform git://github.com to https://github.com
    for old, new in github_prefixes:
        submodules = [new + x[len(old):] if x.startswith(old) else x for x in submodules]

    # let all github repos end on ".git" and remove any trailing / on github.com before
    submodules = [x[:-1] if 'github.com' in x and x.endswith('/') else x for x in submodules]
    submodules = [x + '.git' if 'github.com' in x and not x.endswith('.git') else x for x in submodules]

    # eliminate those which are duplicates and those which are in archives already
    return sorted(set(submodules) - set(known))


def find_submodules(archive_folder: pathlib.Path, repos: list[str]) -> list[str]:
    """
    Reads the .gitmodules of HEAD of the archived bare repositories (folders in archive_folder/git, see
    archive.git_folder_name) of the repositories and returns the URLs of all their submodules. Repositories that are
    not archived yet are skipped (a warning is printed), as are repositories without .gitmodules.

    Changes the current directory.
    """
    submodules = []
    for repo in repos:
        print(f'process {repo}')
        git_folder = a.git_folder_name(repo)
        folder = archive_folder / 'git' / git_folder
        if not folder.is_dir():
            print(f'Warning: folder {git_folder} does not exist')
            continue
        os.chdir(folder)
        try:
            content = u.subprocess_run(['git', 'show', 'HEAD:.gitmodules'], False)
        except RuntimeError:
            continue
        submodules.extend(parse_gitmodules(repo, content))
    return submodules


if __name__ == '__main__':

    # get the archive folder
    archive_folder = pathlib.Path(c.get_config('archive-folder'))
    assert archive_folder.is_dir()

    # read archives.json
    archives = json.loads(u.read_text(c.archives_file))

    # TODO single dots are not yet resolved correctly, for example in https://github.com/henkboom/pax-britannica.git
    submodules = normalize_submodules(find_submodules(archive_folder, archives['git']), archives['git'])

    # store them
    print(f'found {len(submodules)} submodules')
    u.write_text(c.archives_submodules_file, json.dumps(submodules, indent=1))
