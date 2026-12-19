# restore: flags to answer the GitHub repo questions in advance

Ticket: [#48](https://github.com/byteability/arc/issues/48). Related: [#29](https://github.com/byteability/arc/issues/29) (the same gap in `arc add`).

## Proposal

### Why

`arc restore` runs its GitHub step (unarchive the repo, or create a repo and push the restored clone) only on a terminal (`src/arc/cli.py`, `run()` calls `restore_repo()` only when `interactive()` is true). No flag answers its questions. So:

- a script or a pipe can never unarchive or create the repo of a restored archive;
- a user on a terminal cannot skip the questions.

### What changes

`arc restore` gets four options:

| Option | Effect |
|---|---|
| `--restore-repo` | run the GitHub step without questions, on a terminal or not; fail with an error when the repo cannot be restored |
| `--no-restore-repo` | skip the GitHub step: no questions, no `gh` call, no notes |
| `--repo-name OWNER/NAME` | the name of the repo that `--restore-repo` creates (default: the same default as the question) |
| `--visibility private\|public` | the visibility of the repo that `--restore-repo` creates (default: `private`) |

Without `--restore-repo` or `--no-restore-repo`, nothing changes: arc asks on a terminal and does nothing in scripts and pipes.

### Match with `arc add` (#29)

#29 proposes `--archive-repo` and `--no-archive-repo` for `arc add`, where `--archive-repo` still runs the `gh repo view` check and fails with an error, not a note. This change uses the same shape for restore: a `--<verb>-repo` / `--no-<verb>-repo` pair, where the positive flag fails with an error when the step cannot run. `arc add` itself is not changed here; #29 stays a separate ticket and can reuse the same helpers.

### Out of scope

- The `arc add` flags (#29).
- The restore folder question (`--to` already answers it).

## Design

### Parser

In `build_parser()`, on the `restore` subparser:

- `--restore-repo` with `action=argparse.BooleanOptionalAction`, `default=None`. This defines both `--restore-repo` and `--no-restore-repo` and gives `None` (ask as today), `True` or `False`.
- `--repo-name` with `metavar="OWNER/NAME"`.
- `--visibility` with `choices=("private", "public")`.

### Validation (before anything is restored)

In `main()` / `run()`, before `restore.restore()`:

- `--repo-name` or `--visibility` without `--restore-repo` → usage error, exit 2: `--repo-name and --visibility need --restore-repo`.
- `--repo-name` that fails `github.valid_name()` → usage error, exit 2: `--repo-name must be owner/name`.

So a bad command line restores nothing.

### When the GitHub step runs

```python
if args.restore_repo is True:
    restore_repo(args.id, dest, cfg.archive_dir, auto=Auto(name=args.repo_name, visibility=args.visibility))
elif args.restore_repo is None and interactive():
    restore_repo(args.id, dest, cfg.archive_dir)
```

`--no-restore-repo` skips the call, so arc does not even run `gh repo view`.

### `restore_repo()` with `--restore-repo`

`restore_repo()` takes an optional answers object. With answers, each question takes its answer from the object instead of `prompt()`/`ask()`, and each case that prints an `arc: note:` today and stops either succeeds or raises `GitHubError`. The message starts with `restored to DEST but`, so the user knows the folder is restored; exit status 1.

| Case | No flag (today, unchanged) | `--restore-repo` |
|---|---|---|
| repo archived, admin | ask, unarchive on yes | unarchive |
| repo not archived (`active`) | note | note `GitHub repo X is not archived`, exit 0 (the repo is already usable) |
| repo archived, no admin | note | error: `restored to DEST but GitHub repo X is archived, but you have no admin permission to unarchive it` |
| `gh` missing or fails | note | error: `restored to DEST but GitHub repo X found, but <reason>; not changing it` |
| repo missing, folder is a clone | note, ask to create | note, create and push |
| repo missing, folder is not a clone | note | error: `restored to DEST but GitHub repo X does not exist and DEST is not a git clone` |
| no repo, clone without `origin` | ask to create | create and push |
| no repo, not a clone or `origin` not on github.com | nothing | error: `restored to DEST but no GitHub repo was found and DEST is not a git clone without origin` |
| creation needed, `git` or `gh` missing | note | error: `restored to DEST but <the note text>` |
| create or push fails | error (unchanged) | error (unchanged) |

Create uses `--repo-name` if given, else the repo name from the history or the origin, else `<gh login>/<folder name>`, the same default as the `GitHub repo [...]:` question. Visibility is `--visibility`, else `private`. `--repo-name` and `--visibility` are ignored when arc unarchives a repo instead of creating one.

History events (`repo_unarchived`, `repo_created`) and output lines (`unarchived GitHub repo X`, `created GitHub repo X`) are the same as for the answers given on a terminal.

### Implementation shape

Keep one code path. Add a small `RepoAnswers` (or plain keyword arguments) to `restore_repo()`; a helper `skip(message)` prints the note in interactive mode and raises `GitHubError(f"restored to {dest} but {message}")` in flag mode. The questions become `answers is None and ask(...)` style branches, so the interactive flow does not change.

## Spec

### Requirement: answer the restore GitHub questions with flags

#### Scenario: unarchive in a script
- GIVEN archive `ID` has a `repo_archived` event for `acme/proj`, and `acme/proj` is archived with admin permission
- WHEN `arc restore ID --restore-repo` runs with stdin not a terminal
- THEN arc restores the folder, runs `gh repo unarchive acme/proj --yes`, appends `repo_unarchived`, prints `unarchived GitHub repo acme/proj`, and exits 0

#### Scenario: create in a script
- GIVEN the restored folder is a git clone without `origin`
- WHEN `arc restore ID --restore-repo --repo-name acme/new --visibility public` runs with no terminal
- THEN arc runs `gh repo create acme/new --public`, pushes all branches and tags, appends `repo_created` with `visibility: public`, and exits 0

#### Scenario: create with defaults
- GIVEN the repo of `ID` is `acme/proj`, it does not exist, and the restored folder is a clone
- WHEN `arc restore ID --restore-repo` runs
- THEN arc creates `acme/proj` as private and pushes

#### Scenario: no questions on a terminal
- WHEN `arc restore ID --restore-repo` or `arc restore ID --no-restore-repo` runs on a terminal
- THEN arc asks no GitHub question

#### Scenario: skip the step
- WHEN `arc restore ID --no-restore-repo` runs on a terminal
- THEN arc does not call `gh` and prints no GitHub note

#### Scenario: cannot restore the repo
- GIVEN the repo is archived and the user has no admin permission (or `gh` is missing, or no repo can be found or created)
- WHEN `arc restore ID --restore-repo` runs
- THEN the folder is restored and recorded, arc prints `arc: error: restored to DEST but ...`, and exits 1

#### Scenario: repo already active
- GIVEN the repo is not archived
- WHEN `arc restore ID --restore-repo` runs
- THEN arc prints the `is not archived` note and exits 0

#### Scenario: bad options
- WHEN `--repo-name` or `--visibility` is given without `--restore-repo`, or `--repo-name` is not `owner/name`
- THEN arc exits 2 and restores nothing

#### Scenario: no flag
- WHEN `arc restore ID` runs without the flags
- THEN the behavior is the same as before this change

## Tasks

1. Add `--restore-repo`/`--no-restore-repo`, `--repo-name`, `--visibility` to the `restore` parser.
2. Validate `--repo-name`/`--visibility` before the restore (exit 2).
3. Change `run()` to call `restore_repo()` for `--restore-repo`, skip it for `--no-restore-repo`, and keep the terminal check otherwise.
4. Let `restore_repo()` take the answers; turn the notes that stop the step into errors in flag mode; use `--repo-name`/`--visibility` for creation.
5. Tests in `tests/test_cli.py`: each scenario above, including no `gh` call with `--no-restore-repo` and no prompt read with `--restore-repo` on a terminal.
6. Docs: `docs/commands.md` (synopsis, options table, "GitHub repo of the archive"), `docs/troubleshooting.md` (the new error messages).
7. Run `PYTHONPATH=src python3 -m unittest discover -s tests`.
