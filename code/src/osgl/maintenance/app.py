"""
The maintenance app: a single Qt (PySide6) window with all maintenance actions for the entries, developers,
inspirations and screenshots, and the generation of the derived files and the website.

Start it with (inside code/, with src on the Python path):

    python -m osgl.maintenance

Usage
- Load reads entries, developers, inspirations and the screenshots overview into memory (see database.Database).
  Every dataset is loaded independently, a malformed entry only makes the entries unavailable. The actions whose
  datasets are not loaded are disabled.
- The actions are grouped (see task.GROUPS). Most of them only report (checks), some change the loaded data in memory
  (the status line shows which datasets have unsaved changes), some write files directly (reports, generated files).
  The tooltip of each button shows the documentation of the action. Actions with options open a start dialog first
  (see OptionsDialog).
- Save opens a dialog with a checkbox per dataset with unsaved changes (all checked by default). By default the
  developers and inspirations are first updated from the entries (single source of truth), so that all files stay
  consistent. Entries are written all or nothing and only those whose content changed.
- The log window shows the output of the actions; it can be saved to a text file or cleared. Errors (tracebacks) are
  printed on the console, the log only says that the action failed.

How it works
- There is a single worker thread (Worker, living in a QThread). The GUI hands it one action at a time (with the
  values of its options) through the queued signal MainWindow.start_action; while an action runs, all other buttons are disabled, so actions never run
  concurrently and the GUI never touches the data while an action works on it.
- Every action gets a task.Task. Its log function is the signal Worker.log_line, emitting it from the worker thread
  delivers the text to the log window in the GUI thread (Qt queues signals across threads). print is not redirected,
  everything that is printed (e.g. by the website generator) still goes to the console.
- Cancel sets Task.wants_cancel. Long running actions check it regularly and stop early; actions that cannot be
  interrupted (e.g. the website generation) simply run to the end.
- The progress bar on the right side of the status bar is shown while an action runs. It is busy (moving, no
  percentage) until the action reports its progress with Task.progress(done, total), which emits the signal
  Worker.progress; actions that do not report their progress (short ones, the website generation) stay busy.
- When the action is done, Worker.finished tells the GUI the outcome (finished, cancelled or failed), and the GUI
  enables the buttons again and updates the status line.

Adding an action
1. Write a function action(database, task) in the fitting module (entries, developers, inspirations, screenshots,
   sync, outputs). Use task.log instead of print, check task.wants_cancel and call task.progress(done, total) in long
   loops (or pass task.cancel_requested and task.progress to the library functions that take them), call
   database.mark_changed for every dataset changed in memory and give it a docstring (it becomes the tooltip). Put the
   actual logic into plain functions that can be tested without the database.
2. Add an task.Action for it to the ACTIONS list of that module (name, group, needed, modified and to be saved
   datasets, optional confirmation question). It is collected below and appears in the app.
3. If the action has settings the user should choose, add them as task.Option to Action.options and as keyword
   arguments with the same defaults to the function. The app asks for them in a start dialog and passes them as
   keyword arguments (function(database, task, key=value, ...)).
"""

import datetime
import sys
import time
import traceback

from PySide6 import QtCore, QtGui, QtWidgets

from osgl import utils, constants as c
from osgl.maintenance import developers, entries, inspirations, outputs, screenshots, sync
from osgl.maintenance.database import Database
from osgl.maintenance.task import Task, Action, DATASETS, GROUPS, ENTRIES, DEVELOPERS, INSPIRATIONS

# all actions of the app, shown grouped by their group (in this order within a group)
ACTIONS = (entries.ACTIONS + developers.ACTIONS + inspirations.ACTIONS + screenshots.ACTIONS + sync.ACTIONS
           + outputs.ACTIONS)

# outcomes of an action (see Worker.finished)
FINISHED = 'finished'
CANCELLED = 'cancelled'
FAILED = 'failed'


def load_all(database: Database, task: Task) -> None:
    """
    Loads entries, developers, inspirations and the screenshots overview from disk (see Database.load).
    """
    database.load(task)


LOAD_ACTION = Action('Load', 'App', load_all)


class Worker(QtCore.QObject):
    """
    Runs the actions, one at a time, in the worker thread (the object is moved to a QThread by the main window).

    Signals:
    log_line(text): a line of output of the running action (Task.log emits it)
    progress(done, total): the progress of the running action (Task.progress emits it)
    finished(name, outcome, seconds): the action is done, outcome is FINISHED, CANCELLED or FAILED
    """

    log_line = QtCore.Signal(str)
    progress = QtCore.Signal(int, int)
    finished = QtCore.Signal(str, str, float)

    def __init__(self, database: Database) -> None:
        """
        Creates the worker for the given database (the actions are called with it).
        """
        super().__init__()
        self.database = database

    @QtCore.Slot(object, object, object)
    def run(self, action: Action, task: Task, options: dict) -> None:
        """
        Runs an action with the values of its options as keyword arguments (called through a queued signal, so it
        runs in the worker thread) and emits finished.

        If the action raises an exception, the traceback is printed on the console and the datasets the action may
        modify are marked as changed (they may be half modified, reload to discard).
        """
        start_time = time.perf_counter()
        try:
            action.function(self.database, task, **options)
        except Exception:
            traceback.print_exc()
            for name in action.modifies:
                if self.database.is_loaded(name):
                    self.database.mark_changed(name)
            outcome = FAILED
        else:
            outcome = CANCELLED if task.wants_cancel else FINISHED
        self.finished.emit(action.name, outcome, time.perf_counter() - start_time)


class SaveDialog(QtWidgets.QDialog):
    """
    Asks which datasets to save: a checkbox per dataset (enabled and checked if it has unsaved changes, greyed out
    otherwise) and a checkbox for updating the developers and inspirations from the entries before saving. Warns if
    the selection would leave the files inconsistent.
    """

    def __init__(self, database: Database, parent: QtWidgets.QWidget | None = None) -> None:
        """
        Creates the dialog for the current state of the database (only called while no action runs).
        """
        super().__init__(parent)
        self.setWindowTitle('Save')
        self.database = database
        layout = QtWidgets.QVBoxLayout(self)

        layout.addWidget(QtWidgets.QLabel('Save these datasets:'))
        self.checkboxes = {}
        for name in DATASETS:
            checkbox = QtWidgets.QCheckBox()
            checkbox.setChecked(True)
            checkbox.toggled.connect(self.update_state)
            layout.addWidget(checkbox)
            self.checkboxes[name] = checkbox

        self.update_listings = QtWidgets.QCheckBox('Update developers and inspirations from the entries first')
        self.update_listings.setToolTip('Recomputes the games of the developers and the inspired entries of the '
                                        'inspirations from the entries (single source of truth). Only datasets that '
                                        'actually change are written.')
        self.update_listings.setChecked(True)
        self.update_listings.setEnabled(database.is_loaded(ENTRIES) and
                                        (database.is_loaded(DEVELOPERS) or database.is_loaded(INSPIRATIONS)))
        self.update_listings.toggled.connect(self.update_state)
        layout.addWidget(self.update_listings)

        self.warning = QtWidgets.QLabel()
        self.warning.setStyleSheet('color: #b00020')
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save |
                                             QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.save_button = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)

        self.update_state()

    def _may_change(self, name: str) -> bool:
        """
        Returns whether the dataset has unsaved changes or may get them from updating the listings from the entries.
        """
        if not self.database.is_loaded(name):
            return False
        if name in self.database.changed:
            return True
        return (name in (DEVELOPERS, INSPIRATIONS) and self.update_listings.isEnabled()
                and self.update_listings.isChecked())

    def update_state(self) -> None:
        """
        Updates labels and enabled state of the dataset checkboxes and the warning (called whenever a checkbox
        changes).
        """
        for name, checkbox in self.checkboxes.items():
            if not self.database.is_loaded(name):
                state = 'not loaded'
            elif name in self.database.changed:
                state = 'changed'
            elif self._may_change(name):
                state = 'unchanged, may change by the update from the entries'
            else:
                state = 'unchanged'
            checkbox.setText(f'{name.capitalize()} ({state})')
            checkbox.setEnabled(self._may_change(name))

        selected = self.selection()
        warnings = []
        if ENTRIES in selected:
            if not (self.update_listings.isEnabled() and self.update_listings.isChecked()):
                warnings.append('The developers and inspirations are not updated from the entries.')
            else:
                for name in (DEVELOPERS, INSPIRATIONS):
                    if self._may_change(name) and name not in selected:
                        warnings.append(f'The {name} may not match the saved entries.')
        self.warning.setText(' '.join(warnings))
        self.warning.setVisible(bool(warnings))
        self.save_button.setEnabled(bool(selected))

    def selection(self) -> set[str]:
        """
        Returns the names of the datasets selected for saving.
        """
        return {name for name, checkbox in self.checkboxes.items() if checkbox.isEnabled() and checkbox.isChecked()}

    def update_listings_selected(self) -> bool:
        """
        Returns whether the developers and inspirations should be updated from the entries before saving.
        """
        return self.update_listings.isEnabled() and self.update_listings.isChecked()


class OptionsDialog(QtWidgets.QDialog):
    """
    The start dialog of an action with options (Action.options): a checkbox per bool option, a number field per int
    option and a selection box per str option (Option.choices), filled with the default values. Start runs the action
    with the chosen values.
    """

    def __init__(self, action: Action, parent: QtWidgets.QWidget | None = None) -> None:
        """
        Creates the dialog for the options of the action.
        """
        super().__init__(parent)
        self.setWindowTitle(action.name)
        layout = QtWidgets.QVBoxLayout(self)
        description = QtWidgets.QLabel(action.description)
        description.setWordWrap(True)
        layout.addWidget(description)

        form = QtWidgets.QFormLayout()
        self.widgets: dict[str, QtWidgets.QWidget] = {}
        for option in action.options:
            if isinstance(option.default, bool):
                widget = QtWidgets.QCheckBox(option.label)
                widget.setChecked(option.default)
                form.addRow(widget)
            elif isinstance(option.default, str):
                widget = QtWidgets.QComboBox()
                widget.addItems(list(option.choices))
                widget.setCurrentText(option.default)
                form.addRow(option.label, widget)
            else:
                widget = QtWidgets.QSpinBox()
                widget.setRange(option.minimum, option.maximum)
                widget.setValue(option.default)
                form.addRow(option.label, widget)
            widget.setToolTip(option.tooltip)
            self.widgets[option.key] = widget
        layout.addLayout(form)

        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        start_button = buttons.addButton('Start', QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        start_button.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict[str, bool | int | str]:
        """
        Returns the chosen values of the options (key -> value).
        """
        values = {}
        for key, widget in self.widgets.items():
            if isinstance(widget, QtWidgets.QCheckBox):
                values[key] = widget.isChecked()
            elif isinstance(widget, QtWidgets.QComboBox):
                values[key] = widget.currentText()
            elif isinstance(widget, QtWidgets.QSpinBox):
                values[key] = widget.value()
        return values


class MainWindow(QtWidgets.QMainWindow):
    """
    The main window: Load, Save and Cancel at the top together with the status line, the actions grouped on the
    left and the log on the right.

    Signals:
    start_action(action, task, options): hands an action with the values of its options to the worker (queued, it
        runs in the worker thread)
    """

    start_action = QtCore.Signal(object, object, object)

    def __init__(self) -> None:
        """
        Creates the window, the database (nothing loaded) and the worker thread.
        """
        super().__init__()
        self.setWindowTitle('OSGL maintenance')
        self.resize(1300, 850)

        self.database = Database()
        self.running_task: Task | None = None  # the task of the running action (None while idle)
        self.running_action: Action | None = None
        self.close_requested = False  # close the window when the running action has stopped

        # worker thread
        self.worker_thread = QtCore.QThread(self)
        self.worker = Worker(self.database)
        self.worker.moveToThread(self.worker_thread)
        self.start_action.connect(self.worker.run)
        self.worker.log_line.connect(self.append_log)
        self.worker.progress.connect(self.show_progress)
        self.worker.finished.connect(self.action_finished)
        self.worker_thread.start()

        # top row: load, save, cancel, status
        self.load_button = QtWidgets.QPushButton('Load')
        self.load_button.setToolTip('Loads (or reloads) entries, developers, inspirations and the screenshots '
                                    'overview from disk. Discards unsaved changes.')
        self.load_button.clicked.connect(self.load)
        self.save_button = QtWidgets.QPushButton('Save...')
        self.save_button.setToolTip('Writes the changed datasets (choose which in the dialog).')
        self.save_button.clicked.connect(self.save)
        self.cancel_button = QtWidgets.QPushButton('Cancel')
        self.cancel_button.setToolTip('Asks the running action to stop. Long running checks stop soon, other '
                                      'actions run to the end.')
        self.cancel_button.clicked.connect(self.cancel)
        self.status = QtWidgets.QLabel()
        top = QtWidgets.QHBoxLayout()
        for button in (self.load_button, self.save_button, self.cancel_button):
            top.addWidget(button)
        top.addWidget(self.status, 1)

        # left: grouped actions
        self.action_buttons: list[tuple[Action, QtWidgets.QPushButton]] = []
        actions_widget = QtWidgets.QWidget()
        actions_layout = QtWidgets.QVBoxLayout(actions_widget)
        for group in GROUPS:
            box = QtWidgets.QGroupBox(group)
            box_layout = QtWidgets.QVBoxLayout(box)
            for action in (action for action in ACTIONS if action.group == group):
                button = QtWidgets.QPushButton(action.name)
                button.setToolTip(action.description)
                button.clicked.connect(lambda checked=False, action=action: self.run_action(action))
                box_layout.addWidget(button)
                self.action_buttons.append((action, button))
            actions_layout.addWidget(box)
        actions_layout.addStretch()
        actions_scroll = QtWidgets.QScrollArea()
        actions_scroll.setWidget(actions_widget)
        actions_scroll.setWidgetResizable(True)

        # right: log
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        self.log.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        save_log_button = QtWidgets.QPushButton('Save log...')
        save_log_button.clicked.connect(self.save_log)
        clear_log_button = QtWidgets.QPushButton('Clear log')
        clear_log_button.clicked.connect(self.log.clear)
        log_buttons = QtWidgets.QHBoxLayout()
        log_buttons.addStretch()
        log_buttons.addWidget(save_log_button)
        log_buttons.addWidget(clear_log_button)
        log_widget = QtWidgets.QWidget()
        log_layout = QtWidgets.QVBoxLayout(log_widget)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.addWidget(self.log)
        log_layout.addLayout(log_buttons)

        splitter = QtWidgets.QSplitter()
        splitter.addWidget(actions_scroll)
        splitter.addWidget(log_widget)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 920])

        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)
        layout.addLayout(top)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(central)

        # status bar: progress bar of the running action on the right side (hidden while idle)
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setFixedWidth(300)
        self.progress_bar.setFormat('%v / %m (%p%)')
        self.progress_bar.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress_bar)

        self.update_state()

    @QtCore.Slot(str)
    def append_log(self, text: str) -> None:
        """
        Appends a line to the log window (connected to Worker.log_line, runs in the GUI thread).
        """
        self.log.appendPlainText(text)

    @QtCore.Slot(int, int)
    def show_progress(self, done: int, total: int) -> None:
        """
        Shows the progress of the running action in the progress bar (connected to Worker.progress, runs in the GUI
        thread). A progress arriving after the action has finished is ignored.
        """
        if self.running_task is None:
            return
        self.progress_bar.setRange(0, max(total, 0))
        self.progress_bar.setValue(max(0, min(done, total)))

    def update_state(self) -> None:
        """
        Enables and disables the buttons and updates the status line, depending on whether an action runs and which
        datasets are loaded.
        """
        busy = self.running_task is not None
        if busy:
            # move the focus away before disabling the buttons: if the focused (clicked) button is disabled, Qt moves
            # the focus along the tab order and the actions panel scrolls to each widget passed on the way
            self.log.setFocus()
        self.load_button.setEnabled(not busy)
        self.save_button.setEnabled(not busy and bool(self.database.changed))
        self.cancel_button.setEnabled(busy)
        for action, button in self.action_buttons:
            button.setEnabled(not busy and all(self.database.is_loaded(name) for name in action.needs))
        if busy:
            self.status.setText(f'running: {self.running_action.name}')
        else:
            self.status.setText(self.database.summary())

    def _start(self, action: Action, options: dict | None = None) -> None:
        """
        Hands an action (with the values of its options, none by default) to the worker thread and disables the
        buttons until it is done.
        """
        task = Task(self.worker.log_line.emit, self.worker.progress.emit)
        self.running_task = task
        self.running_action = action
        self.progress_bar.setRange(0, 0)  # busy until the action reports its progress
        self.progress_bar.setVisible(True)
        self.append_log(f'[{datetime.datetime.now():%H:%M:%S}] {action.name} started')
        self.update_state()
        if options:
            self.append_log(', '.join(f'{key}={value}' for key, value in options.items()))
        self.start_action.emit(action, task, options or {})

    def _ask(self, title: str, question: str) -> bool:
        """
        Asks a yes/no question, returns True for yes.
        """
        answer = QtWidgets.QMessageBox.question(self, title, question)
        return answer == QtWidgets.QMessageBox.StandardButton.Yes

    def run_action(self, action: Action) -> None:
        """
        Runs an action after the necessary questions: whether to run anyway if datasets it needs saved have unsaved
        changes (it works with the files on disk), the start dialog with its options and the confirmation question of
        the action.
        """
        if self.running_task is not None:
            return
        unsaved = [name for name in action.needs_saved if name in self.database.changed]
        if unsaved and not self._ask(action.name, f"There are unsaved changes in {', '.join(unsaved)}. This action "
                                                  'works with the files on disk and will not see them. Run anyway?'):
            return
        options = {}
        if action.options:
            dialog = OptionsDialog(action, self)
            if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                return
            options = dialog.values()
        if action.confirm and not self._ask(action.name, action.confirm):
            return
        self._start(action, options)

    def load(self) -> None:
        """
        Loads all datasets (asks first if there are unsaved changes, they are discarded).
        """
        if self.database.changed and not self._ask('Load', 'Discard the unsaved changes in '
                                                           f"{', '.join(sorted(self.database.changed))} and load?"):
            return
        self._start(LOAD_ACTION)

    def save(self) -> None:
        """
        Opens the save dialog and saves the selected datasets in the worker thread.
        """
        dialog = SaveDialog(self.database, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        selection = dialog.selection()
        update_listings = dialog.update_listings_selected()

        def save_selection(database: Database, task: Task) -> None:
            """
            Saves the datasets selected in the save dialog (see Database.save).
            """
            database.save(task, selection, update_listings)

        self._start(Action('Save', 'App', save_selection))

    def cancel(self) -> None:
        """
        Asks the running action to stop (sets Task.wants_cancel).
        """
        if self.running_task is not None:
            self.running_task.wants_cancel = True
            self.append_log('cancel requested')

    @QtCore.Slot(str, str, float)
    def action_finished(self, name: str, outcome: str, seconds: float) -> None:
        """
        Called when the worker is done with an action: logs the outcome, enables the buttons again and closes the
        window if that was requested while the action was running.
        """
        self.running_task = None
        self.running_action = None
        self.progress_bar.setVisible(False)
        self.progress_bar.reset()
        text = f'[{datetime.datetime.now():%H:%M:%S}] {name} {outcome} ({seconds:.1f}s)'
        if outcome == FAILED:
            text += ' - see the console for the error'
        self.append_log(text)
        self.update_state()
        if self.close_requested:
            self.close_requested = False
            self.close()

    def save_log(self) -> None:
        """
        Saves the content of the log window to a text file (UTF-8).
        """
        default = c.code_path / f'maintenance-log-{datetime.datetime.now():%Y%m%d-%H%M%S}.txt'
        file, _ = QtWidgets.QFileDialog.getSaveFileName(self, 'Save log', str(default), 'Text files (*.txt)')
        if file:
            utils.write_text(file, self.log.toPlainText() + '\n')

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """
        Closing while an action runs: asks to cancel it and closes when it has stopped. Closing with unsaved
        changes: asks whether to discard them. Stops the worker thread before closing.
        """
        if self.running_task is not None:
            if self._ask('Close', 'An action is running. Cancel it and close when it has stopped?'):
                self.cancel()
                self.close_requested = True
            event.ignore()
            return
        if self.database.changed and not self._ask('Close', 'Discard the unsaved changes in '
                                                            f"{', '.join(sorted(self.database.changed))}?"):
            event.ignore()
            return
        self.worker_thread.quit()
        self.worker_thread.wait()
        event.accept()


def main() -> int:
    """
    Starts the maintenance app.
    """
    app = QtWidgets.QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
