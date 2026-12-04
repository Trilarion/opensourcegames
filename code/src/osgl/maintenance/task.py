"""
Building blocks shared by all maintenance actions: the Task (log output and cancel flag of a running action), the
Action (description of an action for the maintenance app) and the Option (an option of an action, chosen in its start
dialog).

An action is a plain function action(database, task) that works on the loaded data (see database.Database) and
reports through task.log instead of print. Long running actions check task.wants_cancel regularly and stop early if
it is set, and report their progress with task.progress(done, total) (the progress bar of the app). The functions do
not depend on Qt, they can also be called from tests or scripts with a Task that prints.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass

# names of the datasets of the database (see database.Database), used in Action.needs, Action.modifies and
# Action.needs_saved
ENTRIES = 'entries'
DEVELOPERS = 'developers'
INSPIRATIONS = 'inspirations'
SCREENSHOTS = 'screenshots'
DATASETS = (ENTRIES, DEVELOPERS, INSPIRATIONS, SCREENSHOTS)

# groups of the actions in the maintenance app (in this order)
GROUP_ENTRIES = 'Entries'
GROUP_DEVELOPERS = 'Developers'
GROUP_INSPIRATIONS = 'Inspirations'
GROUP_SCREENSHOTS = 'Screenshots'
GROUP_ONLINE = 'Online checks (take long)'
GROUP_SYNC = 'External sources'
GROUP_GENERATE = 'Generate files'
GROUPS = (GROUP_ENTRIES, GROUP_DEVELOPERS, GROUP_INSPIRATIONS, GROUP_SCREENSHOTS, GROUP_ONLINE, GROUP_SYNC,
          GROUP_GENERATE)


# minimal time in seconds between two progress reports passed on by Task.progress (at most 20 per second)
PROGRESS_INTERVAL = 0.05


def _ignore_progress(done: int, total: int) -> None:
    """
    Default progress function of a Task outside of the app: ignores the progress.
    """


class Task:
    """
    A running action: where its output and its progress go to and whether it should stop early.

    The maintenance app creates a Task for every action with a log function that sends the text to the log window and
    a progress function that updates the progress bar (both Qt signals, so they can be called from the worker thread)
    and sets wants_cancel from the GUI thread when Cancel is pressed. Setting and reading a bool attribute is atomic
    in Python, so no lock is needed.

    Outside of the app (tests, scripts) Task() simply prints and ignores the progress.
    """

    def __init__(self, log: Callable[[str], None] = print,
                 progress: Callable[[int, int], None] = _ignore_progress,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """
        Creates a task that is not cancelled.

        log: receives every line of output of the action
        progress: receives the progress as (done, total), see Task.progress
        clock: the time in seconds used to limit the number of progress reports (replaceable in tests)
        """
        self._log = log
        self._progress = progress
        self._clock = clock
        self._last_progress_time: float | None = None
        self.wants_cancel = False

    def log(self, text: str) -> None:
        """
        Outputs a line of text (in the app: appends it to the log window).
        """
        self._log(text)

    def cancel_requested(self) -> bool:
        """
        Returns the cancel flag. Meant to be passed as callback (wants_cancel=task.cancel_requested) to the library
        functions that check it regularly (osgl.links.check_urls, osgl.external.wikipedia.report).
        """
        return self.wants_cancel

    def progress(self, done: int, total: int) -> None:
        """
        Reports the progress of the action: done of total steps (in the app: updates the progress bar). Can be called
        for every step, it passes on at most one report per PROGRESS_INTERVAL, but always the first and the last
        (done >= total) one, so that the bar does not flood the GUI and still ends full. Meant to be passed as
        callback (progress=task.progress) to the library functions that report their progress.
        """
        now = self._clock()
        if (done < total and self._last_progress_time is not None
                and now - self._last_progress_time < PROGRESS_INTERVAL):
            return
        self._last_progress_time = now
        self._progress(done, total)


@dataclass(frozen=True)
class Option:
    """
    An option of an action, chosen in the start dialog of the action (see Action.options).

    key: name of the keyword argument the value is passed as to the action function
    label: text in the dialog
    default: the default value, a bool (checkbox), an int (number field) or a str (selection from choices)
    tooltip: explanation in the dialog
    minimum, maximum: the range of an int option
    choices: the values to select from for a str option (the default must be one of them)
    """
    key: str
    label: str
    default: bool | int | str
    tooltip: str = ''
    minimum: int = 0
    maximum: int = 10000
    choices: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """
        Checks that a str option has choices and that its default is one of them.
        """
        if isinstance(self.default, str) and self.default not in self.choices:
            raise RuntimeError(f'Option {self.key}: the default "{self.default}" is not one of the choices')


@dataclass(frozen=True)
class Action:
    """
    Description of a maintenance action for the maintenance app.

    name: label of the button
    group: one of GROUPS, the actions are shown grouped
    function: the action itself, called as function(database, task) in the worker thread, with the values of the
        options as additional keyword arguments (function(database, task, key=value, ...))
    needs: datasets that must be loaded (otherwise the button is disabled)
    modifies: datasets the action may change in memory; if the action fails they are marked as changed, because they
        may be half modified (the action itself marks them as changed when it changes something)
    needs_saved: datasets that should have no unsaved changes, because the action reads the files on disk or writes
        files that should match the files on disk (the app asks before running it otherwise)
    confirm: if set, a question that has to be confirmed before the action runs (for actions that change files that
        cannot simply be regenerated)
    options: options chosen in a start dialog before the action runs (none: the action starts directly)
    """
    name: str
    group: str
    function: Callable
    needs: tuple[str, ...] = ()
    modifies: tuple[str, ...] = ()
    needs_saved: tuple[str, ...] = ()
    confirm: str | None = None
    options: tuple[Option, ...] = ()

    def default_options(self) -> dict[str, bool | int | str]:
        """
        Returns the default values of the options (key -> value).
        """
        return {option.key: option.default for option in self.options}

    @property
    def description(self) -> str:
        """
        The docstring of the function (used as tooltip of the button).
        """
        return (self.function.__doc__ or '').strip()
