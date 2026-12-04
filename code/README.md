# Code Architecture

This folder contains the `osgl` Python package and scripts to maintain the Open Source Games List database.

## Folder Layout

```
code/
├── pyproject.toml          # package definition, dependencies, entry points, pytest configuration
├── src/osgl/               # the osgl package
├── tests/                  # pytest test suite
├── scripts/                # one-off tools, not part of the package
└── *.txt, *.json           # data files (backlog, rejected list, archive lists, ...)
```

## Architecture Overview

### Core Modules (`src/osgl/`)

- **`osg.py`**: Main game/entry operations (reading/writing/parsing entries, developers, inspirations)
- **`parse.py`**: Lark grammar-based parsing for markdown entry files and listing files
- **`constants.py`**: Centralized paths, configuration, validation constants, and lookup tables
- **`utils.py`**: Generic utilities (file I/O, subprocess, archive handling)
- **`archive.py`**: Git repository archiving helpers
- **`statistics.py`**: Statistics calculation and visualization
- **`rejected.py`**: Rejected entries management
- **`links.py`**: Online check of external links (requests, status and redirect reports), shared by the entries,
  developers and inspirations maintenance
- **`external/`**: Wrappers around external services
  - **`github.py`**: GitHub API integration (PyGithub)
  - **`gitlab.py`**: GitLab API integration (Python-GitLab)
  - **`codeberg.py`**: Codeberg (Forgejo) REST API integration (requests, waits for the reset of the rate limit)
  - **`wikipedia.py`**: Wikipedia search integration and check of Wikipedia links with the MediaWiki API (missing
    articles, redirects, disambiguation pages)

### Maintenance App (`src/osgl/maintenance/`)

A single Qt (PySide6) app with all maintenance actions (`python -m osgl.maintenance`, see Running the Maintenance App).

- **`app.py`**: The window (actions, log, save dialog) and the worker thread that runs the actions
- **`database.py`**: The loaded data (entries, developers, inspirations, screenshots overview) with the unsaved
  changes, loading and saving, and the update of the developers and inspirations from the entries
- **`task.py`**: `Task` (log output and cancel flag of a running action) and `Action` (description of an action)
- **`entries.py`**: Checks of the entry files (template leftovers, inconsistencies, external and Wikipedia links),
  backlog and rejected list cleanup (TODO: many consistency checks)
- **`developers.py`**: Checks of `developers.md` (duplicates, orphans, homepages, consistency with the entries)
- **`inspirations.py`**: Checks of `inspirations.md` (duplicates, ambiguous names, orphans, media and Wikipedia
  links, consistency with the entries), search and fix of Wikipedia links
- **`screenshots.py`**: Verify the screenshot files and update their sizes in the screenshots overview
- **`sync.py`**: External sources: statistics of the GitHub, GitLab and Codeberg repositories with a report, import
  of the GitHub contributors as developers, repositories not starred yet, comparisons with osgameclones and with
  awesome lists of open source games with a report and new entries
- **`outputs.py`**: Generate README and TOCs, statistics, the repository list and (by calling `osgl.website.generate`)
  the website

### Archive (`src/osgl/archiving/`)

- **`update.py`**: Clone/update git repositories in local archive
- **`detect_submodules.py`**: Detect git submodules of the archived repositories
- **`git_statistics.py`**: Extract statistics from archived repositories

### Synchronization (`src/osgl/sync/`)

Import and synchronization of external sources (GitHub, GitLab, LibreGameWiki, SourceForge, Codeberg, osgameclones,
awesome lists).

- **`github_import.py`**, **`gitlab_import.py`**, **`codeberg_import.py`**: Repository statistics, GitHub developer
  import and the repositories not starred yet. Plain functions without a command line interface, used by the
  maintenance app (`maintenance/sync.py`)
- **`repositories.py`**: Shared by all three: which repositories of an entry are looked at (the first one of the
  service and all with `@add` in the comment), the statistics notes in the comments (`@archived`, `@created`,
  `@stars`, `@forks`, all other notes are kept) and the report (archived and inactive per entry: main repository = first
  "Code repository" if it is on the service and not a mirror, activity = latest of the entry's repositories there)
  and the backups of this project (`BACKUP_PREFIXES`, `codeberg.org/osgames`): checked for not found, moved and
  languages, but without statistics notes and never archived, inactive or reactivated
- **`osgameclones_synchronization.py`**: Comparison with osgameclones (local clone of its repository, key
  `osgameclones-folder`): matching by name and URL, differences of the matched entries without the configured noise,
  ranking of the osgameclones entries we do not have as candidates for new entries, the report. Plain functions with
  the mappings and the comparison and priority configuration at the top, used by the maintenance app
  (`maintenance/sync.py`)
- **`awesome_lists.py`**: Comparison with awesome lists and similar lists of open source games on GitHub (`LISTS`:
  bobeff/open-source-games, awesome-game-remakes, leereilly/games, awesome-open-source-games, awesome-godot,
  awesome-ttygames, awesome-gamedev), one list per run: parsing (markdown lists in their variants, YAML), matching
  with our entries and rejected entries by name and URL, details of the repositories of the candidates (license,
  languages, topics, homepage, activity, fork; GitHub, GitLab, Codeberg), ranking and new entries as complete as
  possible, the report. Candidates without machine-readable open source license are not excluded but ranked lower
  and listed separately. The mappings of headings, topics, licenses and languages are at the top; the report lists
  values that are not mapped yet
- **`new_entries.py`**: Shared by the osgameclones and awesome lists synchronizations: keys of URLs for comparing,
  test against the rejected entries, index of our entries by name and URL, file names and writing of new entries
- The other modules are still scripts (legacy, see Running the Maintenance App)

### Website (`src/osgl/website/`)

- **`generate.py`**: Generates the static website in `../docs`
- **`templates/`**: Jinja templates
- **`static/`**: CSS, JavaScript, fonts and images copied to the website
- **`design.md`**: Design notes for the static website, including the improved labels of links to popular
  services (icon and short label instead of the raw URL, rules in `LINK_RULES` of `generate.py`)

### Grammars (`src/osgl/grammars/`)

- **`entries.lark`**: Lark grammar for parsing entry markdown files
- **`listing.lark`**: Lark grammar for parsing developer and inspiration listing files

### Data Files (`code/`)

- **`backlog.txt`**, **`rejected.txt`**: Curated lists of candidate and rejected games
- **`archives.json`**, **`archives.git-submodules.json`**: Repositories of the local archive
- **`inconsistencies.txt`**, **`github_report.txt`**, **`gitlab_report.txt`**, **`codeberg_report.txt`**,
  **`osgameclones_report.txt`**, **`awesome_lists_report.txt`**: Reports written by the maintenance app
  (inconsistency check, GitHub, GitLab and Codeberg repository statistics, osgameclones and awesome lists
  synchronization)

All paths are defined in `constants.py`. The repository root is found by searching upwards for the `entries` folder
and `template.md`.

### Scripts (`scripts/`)

One-off tools that import from the `osgl` package but are not part of it (custom source conversions, collage
creation, duplicate check). Some of them need additional dependencies that are not listed in `pyproject.toml`.

## Setup & Dependencies

### Requirements
- Does not need to be compatible with older Python versions. Currently runs with Python 3.12+
- Dependencies listed in `pyproject.toml` (unpinned for flexibility, minimum versions only where a feature needs them)

### Install
During development the package `osgl` is **not installed** in the active Python environment. It is used directly from
the source tree in `src/` by putting that folder on the Python path. Only the dependencies from `pyproject.toml`
(and pytest) need to be installed in the environment.

```bash
# run inside the code/ folder (Windows PowerShell: $env:PYTHONPATH = "src")
PYTHONPATH=src python -m osgl.maintenance
```

- pytest does this automatically (`pythonpath = src` in `pytest.ini`)
- VS Code does this automatically (`PYTHONPATH` in `.vscode/settings.json` and `.vscode/launch.json`)
- The repository root is found from the location of the package source, so the working directory does not matter

Installing the package is optional and only needed for the `osgl-*` commands. If done, it must be installed in
editable mode (`-e`), because it works on the data of the repository it is located in (the `dev` extra installs
pytest):

```bash
pip install -e .[dev]   # run inside the code/ folder
```

### Configuration
- Local settings (e.g. paths on your machine) are stored in `local-config.ini` in the project root (not tracked in Git).
  It is read by `osgl/constants.py` and accessed via `get_config(key)`, which raises a `RuntimeError` with a
  descriptive message if the file, the `[general]` section or the key is missing. It is needed by the archive
  tools (`osgl.archiving.update`, `osgl.archiving.detect_submodules`) and the osgameclones synchronization.

  ```ini
  [general]
  # local folder where the game repositories are archived (subfolders git/, svn/, hg/ are created inside)
  archive-folder = D:\path\to\osgl-archive
  # local clone of the osgameclones repository (https://github.com/opengaming/osgameclones)
  osgameclones-folder = D:\path\to\osgameclones
  ```

  | Key              | Used by                                                       | Description                                  |
  |------------------|---------------------------------------------------------------|----------------------------------------------|
  | `archive-folder` | `osgl.archiving.update`, `osgl.archiving.detect_submodules`   | Root folder of the local repository archive. |
  | `osgameclones-folder` | maintenance action "osgameclones: compare and create new entries" | Local clone of the osgameclones repository (with its `games` folder). |
- Tokens for GitHub, GitLab and Codeberg are stored in `private.properties` in the project root (not tracked in
  Git), read by the actions of the group "External sources" of the maintenance app. The file is either JSON
  (`{"github-token": "...", "gitlab-token": "...", "codeberg-token": "..."}`) or a Java properties file:

  ```ini
  github-token = ...
  gitlab-token = ...
  codeberg-token = ...
  ```

  | Key            | Needed for                                                                                   |
  |----------------|----------------------------------------------------------------------------------------------|
  | `github-token` | GitHub statistics (the GraphQL API needs a token), developer import, starred repositories   |
  | `gitlab-token` | Optional for the GitLab statistics (higher rate limits), needed for the starred repositories |
  | `codeberg-token` | Optional for the Codeberg statistics, needed for the starred repositories (scope read:user) |

## Running the Maintenance App

Without an installed package (the usual case during development, `src/` on the Python path, see Install) all tools
are run as modules:

```bash
python -m osgl.maintenance               # maintenance app (entries, developers, inspirations, screenshots, outputs)
python -m osgl.archiving.update          # clone/update archived repositories
python -m osgl.website.generate          # generate the static website (also available in the maintenance app)
```

The maintenance app works like this:

- **Load** reads entries, developers, inspirations and the screenshots overview. Each is loaded independently (a
  malformed entry makes only the entries unavailable, the problems are shown in the log). Actions whose data is not
  loaded are disabled.
- **Actions** are grouped by what they work on (Entries, Developers, Inspirations, Screenshots, Online checks,
  External sources, Generate files); the tooltip of a button shows the documentation of the action. Checks only report. Some actions
  change the loaded data in memory (e.g. "Remove orphans", "Fix Wikipedia redirects", "Check screenshots and update
  sizes"), the status line shows which data has unsaved changes. Some actions write files directly (inconsistency
  report, backlog, rejected list, generated files); actions that read the files on disk or generate files from the
  entries ask before running while there are unsaved changes. Actions with options (e.g. the number of new entries
  of the osgameclones synchronization or the list of the awesome lists synchronization) ask for them in a start
  dialog.
- **Save** opens a dialog with a checkbox for every dataset with unsaved changes (all checked by default, unchanged
  datasets greyed out). By default, the developers (`Games`) and inspirations (`Inspired entries`) are first updated
  from the entries, so all files stay consistent. Entries are checked first and written all or nothing, and only
  those whose content changed.
- **Log** shows the output of the actions and can be saved to a text file or cleared. Errors (tracebacks) are
  printed on the console, the log only says that an action failed. The website generation also prints its progress
  on the console.
- **Cancel** stops long running actions (online checks, duplicate checks, Wikipedia search) soon; other actions run
  to the end. Only one action runs at a time, in a single worker thread, so the window stays responsive.
- **Progress bar** on the right side of the status bar shows the progress of the running action (requests, URLs,
  entries or compared names done). Actions that do not report their progress (short ones, the website generation)
  show a busy bar. Long loops report with `task.progress(done, total)` or pass `task.progress` to the library
  functions that take a `progress` callback.

To add an action, write a function `action(database, task)` in the fitting module of `maintenance/` and add an
`Action` for it to the `ACTIONS` list of that module (details in the docstring of `maintenance/app.py`). Options of
an action are `Option`s in `Action.options` and keyword arguments with the same defaults of the function.

The website generator overwrites the files in `docs/` and only at the end removes files it did not write again
(e.g. pages of renamed entries), so `docs/` is never empty, even if a run fails or a file is locked. Pages whose
content did not change keep their previous text (including the "Last updated" date).

With an editable install, the same main tools are also available as commands: `osgl-maintenance`, `osgl-archive`,
`osgl-website`.

New tools do not get a command line interface, they become actions of the maintenance app (see Code Organization).
The remaining modules with a command line entry point are legacy and are moved to the maintenance app when they are
reworked; until then they are run as modules, e.g.:

```bash
python -m osgl.archiving.git_statistics
python -m osgl.sync.libregamewiki_import
```

### Updating the repository statistics (every three months)

The statistics of the GitHub, GitLab and Codeberg repositories (stars, forks, creation year, archived) are stored as
notes in the comments of the field "Code repository" and shown on the website. Update them from time to time (e.g. every
three months) in the maintenance app:

1. Load
2. "GitHub: update repository statistics" (about 15 GraphQL requests, needs `github-token`), "GitLab: update
   repository statistics" and "Codeberg: update repository statistics" (two requests per repository each)
3. Review the reports `github_report.txt`, `gitlab_report.txt` and `codeberg_report.txt`: repositories that are not
   found or moved (update the URL), repositories used by several entries (duplicates?), active entries with an
   archived main repository (marked if `@archived` was already noted), active entries without activity in their
   repositories for 3 years (last push on GitHub, any activity on GitLab, last update on Codeberg; set "inactive
   since"?), inactive entries with activity in these 3 years (reactivated?) and languages not in the entry. Mirrors
   and secondary repositories do not make an entry archived or inactive. The backups of this project on Codeberg
   (`codeberg.org/osgames`) get no statistics notes (existing ones are removed) and are only checked for not found,
   moved and languages. Nothing of this is changed automatically.
4. Save, review the diff of the entries, then regenerate the README/TOCs, statistics and the website

"GitHub: import developers" adds the contributors with at least 5 commits as developers of the entries and to
`developers.md`. It needs several thousand requests (waits for the reset of the rate limit, can be cancelled; the
developers imported so far are kept). Developers removed by hand are added again by the next import unless they are
listed in `ignored_contributors` (or the entry in `ignored_entries`) in `sync/github_import.py`.

## Data Flow

1. **Entry files** (`../entries/*.md`) → parsed by `parse.py` → internal dictionary representation
2. **Listing files** (`../developers.md`, `../inspirations.md`) → parsed by `parse.py`
3. **External APIs** (GitHub, GitLab, Codeberg, Wikipedia) → enriched via `external/github.py`, `external/gitlab.py`,
   `external/codeberg.py`, etc.
4. **Git repositories** → archived locally via `archiving/update.py` → statistics generated by `archiving/git_statistics.py`
5. **Generated files** → `../docs/data/entries.json`, `../statistics.md`, `../entries/screenshots/README.md`

### Repository archive

`osgl-archive` (`archiving/update.py`) clones or updates all repositories listed in `archives.json` and
`archives.git-submodules.json` into the `archive-folder` (subfolders `git/`, `git-submodules/`, `svn/`, `hg/`;
repositories no longer listed are moved to `<type>.unused/`). What is archived depends on the repository type:

| Type | Commands                                     | What is archived                                                                                                                                                                                                                                                        |
|------|----------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| git  | `git clone --mirror`, `git fetch --all`      | Bare repository with all refs (refspec `+refs/*:refs/*`): all branches, tags and on GitHub also the pull request heads (`refs/pull/*`). Branches deleted upstream are kept (no `--prune`), force-pushed branches are overwritten (old commits may be lost by garbage collection). |
| hg   | `hg clone`, `hg pull -u`                     | Full history with all named branches, bookmarks and tags.                                                                                                                                                                                                               |
| svn  | `svn checkout`, `svn update`                 | Only a working copy of the latest revision of the given URL (often only trunk), the history stays on the server. A full copy would need `svnrdump dump` or `svnsync`.                                                                                                   |

Git LFS objects are archived for git repositories with `git lfs fetch --all origin` after cloning/updating; they
are stored in `lfs/objects/` of the bare repository. This requires `git-lfs` (otherwise it is skipped with a
message) and is only done for repositories that use LFS, detected by `filter=lfs` in the `.gitattributes` of `HEAD`
or by already archived LFS objects. LFS used only on branches other than `HEAD` is therefore not detected. Failed
LFS fetches (e.g. exceeded bandwidth quota) are reported, but do not affect the archived repository.

Error handling: all commands run non-interactively (no credential prompts), git aborts stalled http transfers
(`http.lowSpeedLimit`/`http.lowSpeedTime`) and every command has an overall timeout. Failures that look transient
(network problems) are retried a few times, permanent ones (e.g. repository not found) are not. Clones go into a
temporary `<folder>.incomplete` folder that is renamed only on success. All failures are printed at the end and
written to `failures.json` in the archive folder, next to `infos.json` (repository sizes); repositories that keep
failing permanently are candidates for updating the entries.

### Entries, developers and inspirations

The entries are the source of truth for the mapping of developers to projects (`Developer` field) and of
inspirations to projects (`Inspiration` field). The listing files only add details:

- `developers.md`: per developer the contact, homepage and organization; the `Games` lists mirror the entries
- `inspirations.md`: per inspiration the media links; the `Inspired entries` lists mirror the entries (whether an
  inspiration is itself an entry is not stored but derived from the entry titles, see `osg.is_included_inspiration`)

When entries are renamed, added or removed, or their developers or inspirations change, both listings must be
adapted. In principle, the entries and both listings should always be changed together, otherwise the data becomes
inconsistent (and e.g. the website generation fails on unknown references). Saving in the maintenance app updates
both listings from the entries by default (`maintenance/database.py`). Renaming developers or inspirations in all
files in one step is planned.

## Code Style & Conventions

### Docstring Style
- Follow **PEP 257** conventions, every function should have a docstring
- Use multi-line docstrings for all functions/classes with a detailed explanation.
- Place the opening triple quotes (`"""`) on their own line; begin the documentation text on the following line. Do not use one-line docstrings such as `"""Does something."""`.
- Place the closing triple quotes on their own line after the documentation text.
- Include parameter descriptions for non-obvious parameters
- Avoid comments with multiple = or - as lines

### Naming Conventions
- **Functions/variables**: `snake_case`
- **Classes**: `PascalCase` (e.g., `MainWindow`, `EntryTransformer`)
- **Constants**: `UPPER_SNAKE_CASE` (e.g., `HEIGHT = 128`)
- **Private members**: Prefix with `_` (e.g., `_internal_state`)
- **Variable names**: Use expressive, extended variable names. (e.g. `number`, `language`)
- **Modules**: no `osg_` prefix inside the `osgl` package; avoid local variables that shadow imported module names
  (e.g. `parse`, `rejected`)

### Code Organization
- Keep modules focused and single-purpose
- Always use absolute imports (`from osgl import osg`, `from osgl.external import github`)
- Generic utility functions in `utils.py` (general-purpose, no OSG-specific logic)
- OSG-specific operations in `osg.py` and the other modules of the package
- Parsing logic isolated in `parse.py` using Lark grammars
- Constants centralized in `constants.py`, it also acts as the central configuration file (except for credentials and local paths)
- No command line interfaces: maintenance functionality becomes an action of the maintenance app (no `argparse`, no
  new `if __name__ == "__main__":` blocks or console scripts). The logic goes into plain, testable functions, the
  action `action(database, task)` into `maintenance/` (see Running the Maintenance App)
- Legacy runnable modules put their work into a `main()` function, called from `if __name__ == "__main__":`

### Error Handling & Validation
- Raise `RuntimeError` for logical errors or validation failures
- Include descriptive error messages referencing the problematic entry/developer
- Use assertions for internal logic that should never fail (e.g., `assert len(x) <= 1`)
- Print informative messages for maintenance operations (users run these interactively); actions of the maintenance
  app use `task.log` instead of `print` so the messages appear in the log window

### Data Structures
- Parse markdown into dictionaries with field names as keys
- Convert between list (for iteration/sorting) and dictionary (for lookup) formats as needed
- Use `str.casefold()` for case-insensitive string comparisons
- Leverage `difflib.SequenceMatcher` for fuzzy name matching (similarity ratio)

### File I/O
- All text files are UTF-8 encoded with `errors='ignore'` for robustness
- Use `pathlib.Path` for all path operations (all paths in `constants.py`)
- Read/write operations centralized in `utils.py` and `osg.py`

### Dependencies
- The dependencies in `pyproject.toml` are intentionally unpinned to allow flexible version updates
- The CSS framework of the website, Bulma, is fixed to version 0.9.4 (`src/osgl/website/static/css/bulma.min.css`,
  copied unchanged into `docs/`) and is not updated during development: later versions are much larger and changed
  class names. Templates and `osgl.min.css` may only use what Bulma 0.9.4 offers (documentation of that version:
  https://versions.bulma.io/0.9.4/documentation/)
- The table of all entries (`table.html`) uses Simple-DataTables 10.4.0, LGPL-3.0 (`src/osgl/website/static/js/simple-datatables.js`
  and `static/css/simple-datatables.css`, unchanged copies of `dist/umd/simple-datatables.js` and `dist/style.css` of
  the release from jsDelivr with a header naming version and source). It can be updated, the upgrade notes are in
  its documentation (`docs/documentation/Upgrading.md` in the release); the options used are in `templates/table.jinja`
- Test compatibility with Python 3.12+ before committing changes

### Comments
- Add comments for complex logic, workarounds, or non-intuitive patterns
- Mark TODO items for future improvements (searchable in maintenance scripts)

### Testing
- Tests are in `tests/` and use pytest, configured in `pytest.ini`; run them inside the `code/` folder. They import
  `osgl` directly from `src/` (`pythonpath` setting), so the package does not need to be installed, only its dependencies:
  ```bash
  pytest          # all tests
  pytest -m fast  # quick tests only
  pytest -m slow  # tests that process all entries of the database
  ```
- Mark tests that process the whole database with `@pytest.mark.slow`; all other tests are marked `fast` automatically
  (see `tests/conftest.py`)
- Tests in `test_database.py` run on the actual entries, developers and inspirations of the repository
- The Qt UI is not tested automatically; new logic should preferably go into plain functions that can be tested
  (see `test_maintenance.py`)

## Common Tasks

### Adding a New Consistency Check
1. Add TODO in `maintenance/entries.py` (or the module of the developers or inspirations)
2. Implement the check as a plain function and an action function `action(database, task)` that reports its result
   with `task.log`
3. Add an `Action` for it to the `ACTIONS` list of the module (it then appears in the maintenance app)
4. Test the plain function with sample data

### Modifying Entry Format
1. Update grammar in `grammars/entries.lark`
2. Update `constants.py` field definitions
3. Update parsing in `parse.py` if needed
4. Run `pytest` and load the entries in the maintenance app to validate all entries

### Adding External Data Source
1. Write the import as plain functions in a module in `sync/` (working on the loaded entries in memory)
2. Add actions for it to `maintenance/sync.py` (group "External sources")
3. Use existing patterns (GitHub, GitLab, Codeberg), ensure data is normalized to internal entry format
4. Test the plain functions without network access (fake clients, see `tests/test_github_import.py`)
5. Document in this README

## Troubleshooting

- **Import errors** (`No module named 'osgl'`): `code/src` is not on the Python path, set `PYTHONPATH` (see Install);
  for other missing modules, install the dependencies from `pyproject.toml`
- **Root folder not found**: The package was installed in non-editable mode and is not called from within the repository
- **API rate limits**: the GitHub GraphQL API needs a token; the GitHub developer import waits for the reset of the
  rate limit; for GitLab a token gives higher limits (see Configuration); the Codeberg statistics wait for the reset
  of the rate limit (announced in the response header `ratelimit`)
- **Encoding issues**: Most scripts handle UTF-8
