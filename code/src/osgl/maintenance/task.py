"""
Building blocks shared by all maintenance actions: the Task (log output and cancel flag of a running action) and the
Action (description of an action for the maintenance app).

An action is a plain function action(database, task) that works on the loaded data (see database.Database) and
reports through task.log instead of print. Long running actions check task.wants_cancel regularly and stop early if
it is set. The functions do not depend on Qt, they can also be called from tests or scripts with a Task that prints.
"""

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


class Task:
    """
    A running action: where its output goes to and whether it should stop early.

    The maintenance app creates a Task for every action with a log function that sends the text to the log window (a
    Qt signal, so it can be called from the worker thread) and sets wants_cancel from the GUI thread when Cancel is
    pressed. Setting and reading a bool attribute is atomic in Python, so no lock is needed.

    Outside of the app (tests, scripts) Task() simply prints.
    """

    def __init__(self, log: Callable[[str], None] = print) -> None:
        """
        Creates a task that is not cancelled.

        log: receives every line of output of the action
        """
        self._log = log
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


@dataclass(frozen=True)
class Action:
    """
    Description of a maintenance action for the maintenance app.

    name: label of the button
    group: one of GROUPS, the actions are shown grouped
    function: the action itself, called as function(database, task) in the worker thread
    needs: datasets that must be loaded (otherwise the button is disabled)
    modifies: datasets the action may change in memory; if the action fails they are marked as changed, because they
        may be half modified (the action itself marks them as changed when it changes something)
    needs_saved: datasets that should have no unsaved changes, because the action reads the files on disk or writes
        files that should match the files on disk (the app asks before running it otherwise)
    confirm: if set, a question that has to be confirmed before the action runs (for actions that change files that
        cannot simply be regenerated)
    """
    name: str
    group: str
    function: Callable
    needs: tuple[str, ...] = ()
    modifies: tuple[str, ...] = ()
    needs_saved: tuple[str, ...] = ()
    confirm: str | None = None

    @property
    def description(self) -> str:
        """
        The docstring of the function (used as tooltip of the button).
        """
        return (self.function.__doc__ or '').strip()
