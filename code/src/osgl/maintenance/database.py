"""
The data the maintenance app works on: entries, developers, inspirations and the screenshots overview, loaded once
into memory, changed by the actions and written back on request.

The entries are the single source of truth for which developers worked on which entries and which inspirations an
entry has. The fields "Games" of the developers and "Inspired entries" of the inspirations are derived from the
entries (update_developers_from_entries, update_inspirations_from_entries), normally just before saving.

Every dataset is loaded independently: if, for example, an entry is malformed, the entries are not available, but
the developers and inspirations still are. Which datasets have unsaved changes is tracked in Database.changed. The
actions mark a dataset as changed themselves (Database.mark_changed) when they change it in memory.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from osgl import osg, utils, constants as c
from osgl.maintenance.task import Task, ENTRIES, DEVELOPERS, INSPIRATIONS, SCREENSHOTS, DATASETS


def update_developers_from_entries(developers: dict, entries: list) -> tuple[bool, list[str]]:
    """
    Rebuilds the field "Games" of all developers from the field "Developer" of the entries (single source of truth).
    Developers that are listed in an entry but not yet in the developers are added (with only a name and games).
    Developers without games are kept (see developers.remove_orphans).

    developers: the developers (as returned by osg.read_developers), changed in place
    entries: the entries (as returned by osg.read_entries)
    Returns a tuple of whether anything changed and the names of the added developers.
    """
    previous_games = {name: sorted(developer['Games']) for name, developer in developers.items()}
    # delete all games of all developers
    for developer in developers.values():
        developer['Games'] = []
    # add every entry to all developers of this entry
    added = []
    for entry in entries:
        entry_name = entry['Title']
        for developer_name in entry.get('Developer', []):
            if developer_name in developers:
                developers[developer_name]['Games'].append(entry_name)
            else:
                # completely new developer
                developers[developer_name] = {'Name': developer_name, 'Games': [entry_name]}
                added.append(developer_name)
    changed = bool(added) or any(sorted(developers[name]['Games']) != games for name, games in previous_games.items())
    return changed, added


def update_inspirations_from_entries(inspirations: dict, entries: list) -> tuple[bool, list[str]]:
    """
    Rebuilds the field "Inspired entries" of all inspirations from the field "Inspiration" of the entries (single
    source of truth). Inspirations that are listed in an entry but not yet in the inspirations are added (with only a
    name and the inspired entries). Inspirations without inspired entries are kept.

    inspirations: the inspirations (as returned by osg.read_inspirations), changed in place
    entries: the entries (as returned by osg.read_entries)
    Returns a tuple of whether anything changed and the names of the added inspirations.
    """
    previous_entries = {name: sorted(inspiration['Inspired entries']) for name, inspiration in inspirations.items()}
    # delete all inspired entries of all inspirations
    for inspiration in inspirations.values():
        inspiration['Inspired entries'] = []
    # add every entry to all inspirations of this entry
    added = []
    for entry in entries:
        entry_name = entry['Title']
        for inspiration_name in entry.get('Inspiration', []):
            if inspiration_name in inspirations:
                inspirations[inspiration_name]['Inspired entries'].append(entry_name)
            else:
                inspirations[inspiration_name] = {'Name': inspiration_name, 'Inspired entries': [entry_name]}
                added.append(inspiration_name)
    changed = bool(added) or any(sorted(inspirations[name]['Inspired entries']) != names
                                 for name, names in previous_entries.items())
    return changed, added


def prepare_entry_writes(entries: list, log: Callable[[str], None] = print,
                         wants_cancel: Callable[[], bool] = lambda: False) -> list[tuple[Path, str]] | None:
    """
    Creates the file content of all entries and returns only those whose content differs from the file on disk (or
    whose file does not exist yet). Their content is checked exactly as reading the entry would do it
    (osg.check_entry_content), so that nothing is written that could not be read again. Unchanged entries were read
    from that very content and need no check.

    Nothing is written here, so the caller can write all or nothing: if any entry fails the check, all problems are
    passed to log and None is returned.

    entries: the entries (osg.create_entry_content sorts some of their fields in place)
    log: receives the problems
    wants_cancel: checked for every entry, if it returns True None is returned (nothing should be written)
    Returns a list of (path, content) of the entries that need to be written, or None.
    """
    writes = []
    problems = 0
    for entry in entries:
        if wants_cancel():
            return None
        path = c.entries_path / entry['File']
        content = osg.create_entry_content(entry)
        if path.is_file() and utils.read_text(path) == content:
            continue
        try:
            osg.check_entry_content(content, entry['File'])
        except RuntimeError as e:
            log(str(e))
            problems += 1
            continue
        writes.append((path, content))
    if problems:
        log(f'{problems} entries would not be readable again')
        return None
    return writes


class Database:
    """
    Entries, developers, inspirations and the screenshots overview in memory, with the information which of them have
    unsaved changes.

    A dataset that is not loaded (or could not be loaded) is None. The attribute names are the dataset names of
    osgl.maintenance.task (entries, developers, inspirations, screenshots).

    The maintenance app only accesses the database from the worker thread (inside actions) or from the GUI thread
    while no action is running, so no locking is needed.
    """

    def __init__(self) -> None:
        """
        Creates an empty database, nothing is loaded.
        """
        # the datasets are None while not loaded (typed as Any, the actions only run when their datasets are loaded)
        self.entries: Any = None  # list of entries (dicts), see osg.read_entries
        self.developers: Any = None  # developer name -> developer (dict), see osg.read_developers
        self.inspirations: Any = None  # inspiration name -> inspiration (dict), see osg.read_inspirations
        self.screenshots: Any = None  # entry file name -> {id: [width, height, url]}, see osg.read_screenshots_overview
        self.changed: set[str] = set()  # datasets with unsaved changes
        self.wikipedia_results: Any = None  # results of the last online check of the inspirations' Wikipedia links

    def is_loaded(self, name: str) -> bool:
        """
        Returns whether the dataset with this name (see osgl.maintenance.task.DATASETS) is loaded.
        """
        return getattr(self, name) is not None

    def mark_changed(self, name: str) -> None:
        """
        Marks a dataset as having unsaved changes. Called by the actions whenever they change data in memory.
        """
        self.changed.add(name)

    def entries_by_title(self) -> dict[str, dict]:
        """
        Returns a dict mapping the title of each entry to the entry, for fast lookups (titles are unique, otherwise
        the website could not be generated).
        """
        return {entry['Title']: entry for entry in self.entries}

    def summary(self) -> str:
        """
        Returns a short text with the number of loaded items per dataset and the unsaved datasets (for the status
        line of the app and the log).
        """
        parts = []
        for name in DATASETS:
            data = getattr(self, name)
            parts.append(f'{name}: {len(data) if data is not None else "not loaded"}')
        text = ', '.join(parts)
        if self.changed:
            text += f" | unsaved: {', '.join(name for name in DATASETS if name in self.changed)}"
        return text

    def load(self, task: Task) -> None:
        """
        Loads (or reloads) all datasets from disk, each one independently. Problems are reported to the log and the
        dataset stays unloaded. Discards all unsaved changes and the results of the last Wikipedia check.
        """
        readers = {
            ENTRIES: lambda: osg.read_entries(log=task.log),
            DEVELOPERS: lambda: osg.read_developers(log=task.log),
            INSPIRATIONS: osg.read_inspirations,
            SCREENSHOTS: osg.read_screenshots_overview,
        }
        for name, reader in readers.items():
            setattr(self, name, None)
            try:
                data = reader()
            except Exception as e:
                task.log(f'{name} could not be loaded: {e}')
                continue
            setattr(self, name, data)
            task.log(f'{len(data)} {name} loaded')
        self.changed.clear()
        self.wikipedia_results = None

    def update_developers(self, task: Task) -> None:
        """
        Updates the games of the developers from the entries (see update_developers_from_entries), marks the
        developers as changed if that changed anything and logs the added developers. Entries and developers must be
        loaded.
        """
        changed, added = update_developers_from_entries(self.developers, self.entries)
        for name in added:
            task.log(f' new developer: {name}')
        if changed:
            self.mark_changed(DEVELOPERS)
        task.log(f"developers updated from entries ({len(added)} added, {'changed' if changed else 'unchanged'})")

    def update_inspirations(self, task: Task) -> None:
        """
        Updates the inspired entries of the inspirations from the entries (see update_inspirations_from_entries),
        marks the inspirations as changed if that changed anything and logs the added inspirations. Entries and
        inspirations must be loaded.
        """
        changed, added = update_inspirations_from_entries(self.inspirations, self.entries)
        for name in added:
            task.log(f' new inspiration: {name}')
        if changed:
            self.mark_changed(INSPIRATIONS)
        task.log(f"inspirations updated from entries ({len(added)} added, {'changed' if changed else 'unchanged'})")

    def update_listings(self, task: Task) -> None:
        """
        Updates the games of the developers and the inspired entries of the inspirations from the entries (single
        source of truth), see update_developers and update_inspirations. Datasets that are not loaded are skipped.
        """
        if self.entries is None:
            task.log('entries not loaded, developers and inspirations not updated from them')
            return
        if self.developers is not None:
            self.update_developers(task)
        if self.inspirations is not None:
            self.update_inspirations(task)

    def save(self, task: Task, selection: set[str], update_listings: bool) -> None:
        """
        Writes the selected datasets that have unsaved changes.

        If update_listings is set, the developers and inspirations are first updated from the entries (see
        update_listings). The entries are written all or nothing: first the content of every changed entry is
        created and checked (prepare_entry_writes), only if all are fine the files are written, and only the entries
        whose content differs from the file on disk. Then the developers, the inspirations and the screenshots
        overview are written (each as a whole file).

        selection: names of the datasets to save (as chosen in the save dialog)
        """
        if update_listings:
            self.update_listings(task)
        to_save = [name for name in DATASETS if name in selection and name in self.changed]
        if not to_save:
            task.log('nothing to save')
            return

        if ENTRIES in to_save:
            task.log('checking entries')
            writes = prepare_entry_writes(self.entries, task.log, task.cancel_requested)
            if writes is None:
                task.log('saving cancelled or entries not valid, nothing written')
                return
            for path, content in writes:
                utils.write_text(path, content)
            self.changed.discard(ENTRIES)
            task.log(f'{len(writes)} changed entries written')
        if DEVELOPERS in to_save:
            osg.write_developers(self.developers)
            self.changed.discard(DEVELOPERS)
            task.log(f'{len(self.developers)} developers written')
        if INSPIRATIONS in to_save:
            osg.write_inspirations(self.inspirations)
            self.changed.discard(INSPIRATIONS)
            task.log(f'{len(self.inspirations)} inspirations written')
        if SCREENSHOTS in to_save:
            osg.write_screenshots_overview(self.screenshots)
            self.changed.discard(SCREENSHOTS)
            task.log(f'screenshots overview with {len(self.screenshots)} entries written')

        unsaved = [name for name in DATASETS if name in self.changed]
        if unsaved:
            task.log(f"still unsaved: {', '.join(unsaved)}")
