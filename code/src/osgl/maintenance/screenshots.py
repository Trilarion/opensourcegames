"""
Maintenance action for the screenshots: compares the screenshot files (entries/screenshots/*.jpg) with the
screenshots overview (entries/screenshots/README.md) and updates the widths and heights in the overview.

entries/screenshots/rejected.txt contains the screenshots we do not want to show (because they do not feature content,
but rather logos only)

The comparison is a plain function (update_overview_sizes), the action check_screenshots(database, task) reads the
files and reports, see osgl.maintenance.task. It is listed in ACTIONS for the maintenance app
(osgl.maintenance.app). The overview is only changed in memory, it is written when saving.
"""

from PIL import Image

from osgl import constants as c
from osgl.maintenance.database import Database
from osgl.maintenance.task import Task, Action, SCREENSHOTS, GROUP_SCREENSHOTS

HEIGHT = 128  # expected height of every screenshot (in pixels)


def read_screenshot_sizes(task: Task) -> dict[str, dict[int, list[int]]]:
    """
    Reads the width and height of all screenshot files (name_xx.jpg, with xx the id of the screenshot of the entry
    with file name "name") and reports screenshots with a height other than HEIGHT.

    Returns a dict mapping the name to a dict mapping the id to [width, height].
    """
    files = {}
    for file in c.screenshots_path.iterdir():
        # only work on jpg files
        if file.is_dir() or not file.suffix == '.jpg':
            continue
        # read with pillow and get width and height
        with Image.open(file) as im:
            size = [im.width, im.height]
            if size[1] != HEIGHT:
                task.log(f'Screenshot with unexpected height: {file} {size[1]}')
        # parse file name (name_xx.jpg)
        name = file.name[:-7]
        id = int(file.name[-6:-4])
        files.setdefault(name, {})[id] = size
    return files


def update_overview_sizes(overview: dict, files: dict) -> tuple[bool, list[str]]:
    """
    Compares the screenshots overview with the screenshot files and updates width and height of every screenshot in
    the overview from its file.

    overview: the screenshots overview (as returned by osg.read_screenshots_overview), changed in place
    files: the sizes of the screenshot files (as returned by read_screenshot_sizes)
    Returns a tuple of whether any size changed and the problems as text lines (names or screenshots only in one of
    both).
    """
    problems = []

    # same keys
    in_files_only = set(files.keys()) - set(overview.keys())
    in_overview_only = set(overview.keys()) - set(files.keys())
    if in_files_only:
        problems.append(f'Names in screenshot files but not in overview: {sorted(in_files_only)}')
    if in_overview_only:
        problems.append(f'Names in overview but not in screenshot files: {sorted(in_overview_only)}')

    # update width and height
    changed = False
    for name, screenshots in overview.items():  # iterate over overview items
        file_sizes = files.get(name, {})  # get corresponding file information
        for id, screenshot in screenshots.items():  # iterate over overview screenshots
            if id not in file_sizes:
                problems.append(f'Screenshot {id:02d} of {name} in overview but no file')
                continue
            width, height = file_sizes[id]
            if screenshot[0] != width or screenshot[1] != height:
                screenshot[0] = width
                screenshot[1] = height
                changed = True
    return changed, problems


def check_screenshots(database: Database, task: Task) -> None:
    """
    Checks the screenshot files (heights, files without overview entry and vice versa) and updates the widths and
    heights in the screenshots overview (in memory, save to keep the changes).
    """
    files = read_screenshot_sizes(task)
    task.log(f'Entries with screenshots {len(database.screenshots)}')
    changed, problems = update_overview_sizes(database.screenshots, files)
    for problem in problems:
        task.log(problem)
    if changed:
        database.mark_changed(SCREENSHOTS)
    task.log(f"screenshots checked (sizes {'updated, save to keep the changes' if changed else 'unchanged'})")


# the actions for the maintenance app
ACTIONS = [
    Action('Check screenshots and update sizes', GROUP_SCREENSHOTS, check_screenshots, needs=(SCREENSHOTS,),
           modifies=(SCREENSHOTS,)),
]
