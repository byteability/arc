# tui: browse, add and restore archives in a terminal UI

Ticket: [#44](https://github.com/byteability/arc/issues/44).

## Proposal

### Why

Today arc asks its questions one at a time on stdin (`Restore into folder [...]`, `Archive GitHub repo X as well? [y/N/c]`, `Visibility (private/public) [private]:` …). You can only see the history as `arc list` / `arc search` lines, and you cannot see the restore and GitHub events of an archive at all. The ticket asks for a TUI where all the questions and data are in a form.

### What changes

A new command, `arc tui [--archive-dir DIR]`, opens a full-screen terminal UI:

- **Archive list.** A table of the archives, newest first (id, time, size, `[deleted]`, source path), with a filter box that matches the same way `arc search` does.
- **Details pane.** All the fields of the selected archive's `add` record, plus its later events from the history (`restore`, `repo_archived`, `repo_unarchived`, `repo_created`, `project_archived`, `delete_failed`).
- **Add form.** Fields for the folder, *Delete the source after archiving*, and, when they are detected, *Archive bender project SLUG* (the resources are listed) and *Archive GitHub repo OWNER/NAME*.
- **Restore form.** Fields for *Restore into folder* (default: the original parent folder), *Overwrite an existing target* (`--force`), and the GitHub step: *Skip* or *Unarchive or create the repo*, then *Repo name* and *Visibility*.

You answer every question in the form first. Then arc runs the operation with the same code as `arc add` / `arc restore`, shows its output and progress, and returns to the list.

The toolkit is the standard library `curses`, so arc keeps zero runtime dependencies (operator decision). `curses` exists on macOS and Linux. On Windows, `arc tui` fails with a clear error.

### Out of scope

- `arc update` in the TUI (run it from the shell).
- Mouse support, colors beyond the terminal default plus reverse video for the selection, and themes.
- Changes to how the existing commands behave.

## Design

### Module layout

| File | Role |
|---|---|
| `src/arc/tui/__init__.py` | `run(cfg) -> int`, the entry point; imports `curses` lazily |
| `src/arc/tui/forms.py` | pure form model with no curses: `TextField`, `Checkbox`, `Choice`, `Form` (focus, key handling, validation, values) |
| `src/arc/tui/screens.py` | curses drawing and the main loop: list, details pane, filter, form rendering |
| `src/arc/tui/actions.py` | builds the forms from the history, the folder and the archive, and runs the operations from the form values |

The model is kept apart from drawing so that the tests can drive forms with key codes and no terminal.

### CLI

- `build_parser()` gets `sub.add_parser("tui", parents=[common], help="browse, add and restore archives in a terminal UI")`.
- `run()` handles `tui`: it loads the config, then calls `tui.run(cfg)`.
- If `interactive()` is false, `arc tui` fails with `arc: error: arc tui needs a terminal` and exit 2.
- If `import curses` fails, `arc tui` fails with `arc: error: arc tui needs the curses module (not available on this platform)` and exit 1.

### Keys

| Where | Key | Action |
|---|---|---|
| list | ↑/↓, PgUp/PgDn, Home/End | move the selection |
| list | `/` | edit the filter (Enter or Esc leaves the filter box; Esc also clears it) |
| list | `a` | open the add form |
| list | `r` or Enter | open the restore form for the selected archive |
| list | `q` | quit (exit 0) |
| form | Tab / Shift+Tab, ↓/↑ | next / previous field |
| form | Space | toggle a checkbox; ←/→ change a choice |
| form | Enter on **OK** (or Ctrl+S anywhere) | submit |
| form | Esc, or Enter on **Cancel** | close without doing anything |
| anywhere | Ctrl+C | quit with exit 130 and `arc: user canceled`, the same as the other commands |

### Forms in detail

**Add**

1. Step 1 has one field, *Folder*, a text field with `~` expansion. On submit, arc runs `archiver.validate_source()`. An error stays in the form as a message under the field.
2. Step 2 is the same form with more fields, filled in by the same detection as `confirm_project()` / `confirm_repo()`:
   - *Delete the source after archiving* `[ ]`
   - when `bender.detect()` finds a project and `bender.check()` passes: *Archive bender project SLUG* `[ ]`, with the lines from `bender.resources()` shown read-only under it
   - else, when `github.detect()` finds a repo and `github.check()` passes: *Archive GitHub repo OWNER/NAME* `[ ]`
   - when a check fails, its `note:` text is shown read-only in place of the checkbox, the same text that the CLI prints

   The bender project and the GitHub repo exclude each other, as they do in `run()` today.
3. On OK, the TUI calls a new `cli.add(cfg, folder, delete, project, repo, progress)`. This is `run()`'s add branch moved into a function, so `arc add` and the TUI share one code path.

**Restore**

- *Restore into folder*: a text field. The default is the parent of `source_path`. An empty value or the default means the original location, the same as `ask_restore_dir()`.
- *Overwrite an existing target* `[ ]`
- *GitHub repo*: a `Choice` of `Skip` / `Unarchive or create`. The default is `Skip`. Above it, a read-only line shows the repo from `history.repo_for()`, or `none recorded` when there is none.
- *Repo name*: a text field, enabled only for `Unarchive or create`. When it is empty, arc uses the default of `--restore-repo`. On submit, the name is validated with `github.valid_name()`.
- *Visibility*: a `Choice` of `private` / `public`, enabled only for `Unarchive or create`.

On OK, the TUI calls a new `cli.restore_cmd(cfg, id, to, force, restore_repo, name, visibility, progress)`. This is `run()`'s restore branch moved into a function. *Unarchive or create* maps to `restore_repo=True` (the `--restore-repo` path, which asks no question), and *Skip* maps to `False`. So the TUI never reads stdin.

The form does not call `gh repo view` when it opens. The status check happens while the operation runs, as it does for `--restore-repo`.

### Running an operation

1. `curses.def_prog_mode()` and `curses.endwin()` hand the terminal back to normal mode.
2. arc prints `arc add FOLDER …` / `arc restore ID …` as a header, then runs the shared function with a normal `Progress()`. The progress bars, the output lines and the `arc: note:` / `arc: warning:` lines appear exactly as they do in the CLI.
3. Errors are caught the same way `main()` catches them (`ConfigError`, `ArchiveError`, `BenderError`, `GitHubError`, `OSError`, `tarfile.TarError`, `Canceled`) and printed as `arc: error: …` or `arc: user canceled: …`. A Ctrl+C during the operation cancels only the operation, not the TUI.
4. arc waits for `Press Enter to return to arc tui`, then `curses.reset_prog_mode()`, reloads the history, and selects the new archive (after add) or keeps the selection (after restore).

This keeps every safety rule of `docs/safety.md`, because the code that runs is the code that `arc add` and `arc restore` run.

### Terminal handling

- `curses.wrapper()` restores the terminal on any exception.
- Resize (`KEY_RESIZE`) redraws the screen. When the screen is narrower than 60 columns, the details pane goes under the list instead of to its right.
- Long values are cut with `…`, and text fields scroll horizontally.

## Spec

### Requirement: arc tui command

#### Scenario: open on a terminal
- GIVEN `ARCHIVE_DIR` is set and stdin and stderr are terminals
- WHEN `arc tui` runs
- THEN arc shows the archive list, newest first, and exits 0 on `q`

#### Scenario: no terminal
- WHEN `arc tui` runs with stdin or stderr not a terminal
- THEN arc prints `arc: error: arc tui needs a terminal` and exits 2

#### Scenario: no curses
- GIVEN `import curses` fails
- WHEN `arc tui` runs
- THEN arc prints `arc: error: arc tui needs the curses module (not available on this platform)` and exits 1

#### Scenario: config error
- GIVEN `ARCHIVE_DIR` is not set
- WHEN `arc tui` runs
- THEN arc prints the same configuration error as the other commands and exits 2

### Requirement: browse the history

#### Scenario: filter
- WHEN the user types `proj` in the filter box
- THEN the list shows the same archives as `arc search proj`

#### Scenario: details
- GIVEN archive `ID` was restored once and its repo was unarchived
- WHEN `ID` is selected
- THEN the details pane shows the fields of its `add` record and its `restore` and `repo_unarchived` events

### Requirement: add form

#### Scenario: archive with delete
- WHEN the user submits the add form with folder `~/work/proj` and *Delete the source* checked
- THEN arc archives and deletes the source exactly as `arc add ~/work/proj --delete` does, shows the output, and selects the new archive in the list

#### Scenario: invalid folder
- WHEN the folder does not exist or is inside `ARCHIVE_DIR`
- THEN the form shows the `validate_source` error and archives nothing

#### Scenario: GitHub repo detected
- GIVEN the folder is a clone of `acme/proj` that can be archived
- WHEN the user checks *Archive GitHub repo acme/proj* and submits
- THEN arc archives the folder and then the repo, and appends `repo_archived`

#### Scenario: bender project detected
- GIVEN the folder belongs to bender project `proj`
- THEN the form lists its resources, and a checked *Archive bender project proj* archives it after the folder

### Requirement: restore form

#### Scenario: defaults
- WHEN the user submits the restore form for `ID` without changes
- THEN arc restores to the original location, runs no GitHub step, and asks nothing on stdin

#### Scenario: other folder and force
- WHEN the folder is `/tmp/x` and *Overwrite* is checked
- THEN arc behaves as `arc restore ID --to /tmp/x --force`

#### Scenario: GitHub repo
- WHEN *GitHub repo* is `Unarchive or create`, the name is `acme/new` and the visibility is `public`
- THEN arc behaves as `arc restore ID --restore-repo --repo-name acme/new --visibility public`

#### Scenario: bad repo name
- WHEN the repo name is not `owner/name`
- THEN the form shows `the name must be owner/name` and restores nothing

### Requirement: errors and cancel inside the TUI

#### Scenario: operation fails
- WHEN a restore fails (for example, the target exists without *Overwrite*)
- THEN arc prints `arc: error: …`, waits for Enter, and returns to the list. The TUI does not exit.

#### Scenario: cancel a form
- WHEN the user presses Esc in a form
- THEN nothing is archived or restored

#### Scenario: Ctrl+C during an operation
- WHEN the user presses Ctrl+C while an archive is being written
- THEN arc prints `arc: user canceled: nothing was archived` and returns to the list after Enter

## Tasks

1. Move `run()`'s add and restore branches into `cli.add()` and `cli.restore_cmd()`, with no change in behavior. The existing tests must stay green.
2. Add `src/arc/tui/forms.py` (`TextField`, `Checkbox`, `Choice`, read-only `Label`, `Form` with focus, enable conditions, validation and values).
3. Add `src/arc/tui/actions.py`: build the add form (both steps) and the restore form from the history, the folder and the detection helpers; turn the values into calls to `cli.add()` / `cli.restore_cmd()`; collect the details lines of an archive (`add` record and later events).
4. Add `src/arc/tui/screens.py` and `src/arc/tui/__init__.py`: the curses list, filter, details pane, form rendering, key loop, resize, and running an operation outside curses.
5. Add the `tui` subcommand to `build_parser()` and `run()`, with the terminal and curses checks.
6. Tests:
   - `tests/test_tui_forms.py`: key handling, focus, toggles, choices, validation, and disabled fields.
   - `tests/test_tui_actions.py`: the forms built for a plain folder, a clone and a bender project; the values mapped to the right `cli.add` / `cli.restore_cmd` arguments; the details lines.
   - `tests/test_cli.py`: `arc tui` without a terminal exits 2, and without curses exits 1.
7. Docs: `## arc tui` in `docs/commands.md` (keys and forms), a line in `README.md` quick start, and the new errors in `docs/troubleshooting.md`.
8. Run `PYTHONPATH=src python3 -m unittest discover -s tests`.
