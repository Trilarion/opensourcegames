"""
Takes all gits that we have in the list and checks the master branch out, then collects some statistics:
- number of distinct committers
- list of commit dates
- number of commits
- language detection and lines of code counting on final state

uses git log --format="%an, %at, %cn, %ct" --all ti get commits, committers and times (as unix time stamp)

STATUS: in development
"""

import json
import os

from osgl import constants as c, utils as u


def parse_commit_log(log: str) -> tuple[int, set[str]]:
    """
    Evaluates the output of git log --format="%an, %at, %cn, %ct" (one line per commit, the last line is empty).

    Returns the number of commits and the set of the distinct names of the authors.
    """
    commits = [line.split(', ') for line in log.split('\n')[:-1]]
    return len(commits), {commit[0] for commit in commits}


if __name__ == "__main__":

    # paths
    archives_path = c.git_repositories_file
    temp_path = c.code_path / 'temp'

    # get git archives
    text = u.read_text(archives_path)
    archives = json.loads(text)
    print(f'process {len(archives)} git archives')

    # loop over them
    for count, archive in enumerate(archives, 1):

        # printer iteration info
        print(f'{count}/{len(archives)} - {archive}')

        # recreate temp folder
        u.recreate_directory(temp_path)
        os.chdir(temp_path)

        # clone git in temp folder
        u.subprocess_run(["git", "clone", "--mirror", archive, temp_path])

        # get commits, etc. info
        number_commits, committers = parse_commit_log(u.subprocess_run(["git", "log", '--format="%an, %at, %cn, %ct"']))

        print(f' commits: {number_commits}, committers {len(committers)}')
