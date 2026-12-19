# Command reference

```
arc [--version] <command> [options]
```

Every command except `arc update` reads its configuration (see [Getting started](getting-started.md#configure)).
Errors go to stderr as `arc: error: <message>`. See [Troubleshooting](troubleshooting.md) for each message.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | success |
| `1` | the operation failed (archive, restore, update or file system error) |
| `2` | usage or configuration error (unknown command or flag, `ARCHIVE_DIR` not set or missing, invalid `ZSTD_LEVEL`) |
| `130` | you canceled: `c` at a question, or Ctrl+C |

### Cancel

Press Ctrl+C at any time, or answer `c` to an `arc add` or `arc restore` question. arc stops without an error and prints `arc: user canceled` on stderr. When something is incomplete, arc says what, for example `arc: user canceled: nothing was archived`.

- Before the archive is moved into place, arc removes the partial file, so nothing is archived.
- During the source deletion (`--delete`), the archive is complete and recorded, but the source is only partly deleted. arc appends a `delete_failed` event.
- During the bender or GitHub step, the local archive is complete and recorded. Check the project or the repo.
- During `arc restore`, the target folder is only partly restored. Run the restore again with `--force`.
- During the GitHub step of `arc restore`, the folder is restored and recorded. arc says if GitHub was changed.

## Global options

| Option | Effect |
|---|---|
| `--version` | print the version and where it was installed from, then exit |
| `--help`, `-h` | print help; also works after a command, e.g. `arc restore --help` |

`arc --version` shows the install source in parentheses:

```
arc 0.4.1 (arc-0.4.1-py3-none-any.whl)     # installed from a release wheel
arc 0.4.1 (local: /Users/me/src/arc)        # installed from a local folder
arc 0.4.1 (local, editable: /Users/me/src/arc)
arc 0.4.1 (git: 3f11b38)
```

The `add`, `list`, `search` and `restore` commands also accept `--archive-dir DIR`. It overrides `ARCHIVE_DIR` from the environment and the config file for that one run.

## arc add

```
arc add FOLDER [--delete] [--project SLUG] [--archive-dir DIR]
```

Archives `FOLDER` into `ARCHIVE_DIR` as `<folder name>-<UTC timestamp>.tar.zst`, verifies it, and records it in the history.

| Option | Effect |
|---|---|
| `--delete` | delete `FOLDER` after the archive is verified and recorded (see [Safety](safety.md)) |
| `--archive-dir DIR` | use `DIR` as the archive directory |

Output: the archive id and the archive path, plus `deleted <path>` when `--delete` removed the source.

```
$ arc add ~/work/proj --delete
proj-20261111T101530Z  /Volumes/Data/archive/proj-20261111T101530Z.tar.zst
deleted /Users/me/work/proj
```

The archive id is the folder name plus the UTC time in seconds, so archiving the same folder twice within one second fails with `archive already exists`.
`FOLDER` must be a real directory: not a symlink, not `/`, and not inside or containing `ARCHIVE_DIR`.

### GitHub repo of the folder

If `FOLDER` is a clone of a GitHub repo, `arc add` can also archive the repo on GitHub. Before compression starts, it asks:

```
Archive GitHub repo acme/proj as well? [y/N/c]
```

Type `y` or `yes` to accept. Type `c` to cancel the whole `arc add` (see [Cancel](#cancel)). Any other answer, including Enter, means no. After the local archive is verified and recorded (and the source is deleted, with `--delete`), arc runs `gh repo archive acme/proj --yes` and prints `archived GitHub repo acme/proj`. The repo becomes read-only on GitHub. It is not deleted, and `gh repo unarchive acme/proj` reverses it.

arc asks only when all of these are true:

- The command runs on a terminal (stdin and stderr). Scripts and pipes never get the question, and arc then never changes GitHub.
- `FOLDER/.git/config` has an `origin` remote on `github.com`, in the form `git@github.com:owner/repo`, `ssh://git@github.com/owner/repo` or `https://github.com/owner/repo`. SSH host aliases (for example `github-work:owner/repo`), other hosts, and clones in a parent folder or a subfolder are not detected.
- The [GitHub CLI](https://cli.github.com/) (`gh`) is installed and logged in, the repo is not archived yet, and your account has admin permission on it. If not, arc prints an `arc: note:` line with the reason and continues with the local archive.

### Bender project of the folder

If `FOLDER` has the marker `.bender/project.yaml` that [bender](https://github.com/byteability/bender) writes, `arc add` gets the project's resources with `bender project show acme-proj --json`. It lists them, then asks this question before the GitHub question:

```
bender project acme-proj has these resources:
  github  acme/proj  https://github.com/acme/proj
  drive  Acme Proj  https://drive.google.com/drive/folders/...
  jira  ACME  https://acme.atlassian.net/browse/ACME
Archive bender project acme-proj and these resources as well? [y/N/c]
```

A project with no resources shows `(none)`. If `bender project show` fails, arc prints an `arc: note:` line with the reason, does not ask the bender question, and asks the GitHub question as usual.

After a yes, and after the local archive is verified and recorded (and the source is deleted, with `--delete`), arc runs:

```sh
bender project archive acme-proj --arc-id <id> --arc-file <archive file> [--removed <source path>]
```

`--removed` is given only when the source was deleted. bender archives the project's GitHub repo, Drive and Jira, records the archive in its registry, and drops the deployment of the deleted folder. arc prints `archived bender project acme-proj` and each bender warning as `arc: warning: bender: ...`. The GitHub question is then not asked, because bender archives the repo.

After a no, arc asks the GitHub question as usual.

`--project SLUG` records the archive as part of bender project `SLUG`: the `add` history event gets `"project": "SLUG"`. arc then asks neither question and does not call bender. bender sets it when `bender project archive SLUG --local` runs arc, and archives the project itself afterwards. arc asks the bender question only on a terminal and only when `bender` is on `PATH`. If it is not, arc prints an `arc: note:` line and continues. If bender fails, arc exits with status 1, and the local archive and its history record stay complete and usable.

arc stores no GitHub token. It uses the account that `gh` is logged in with.

## arc list

```
arc list [--limit N] [--archive-dir DIR]
```

Lists archives, newest first. Each line shows the id, the archive time (UTC), the archive size, `[deleted]` if the source was deleted, and the source path.

| Option | Effect |
|---|---|
| `--limit N` | show only the `N` newest archives |
| `--archive-dir DIR` | read the history in `DIR` |

```
$ arc list --limit 2
proj-20261111T101530Z  2026-11-11T10:15:30Z     1.2 GB  [deleted]  /Users/me/work/proj
notes-20261110T090000Z  2026-11-10T09:00:00Z   48.0 KB             /Users/me/notes
```

Prints nothing if there are no archives yet.

## arc search

```
arc search TERM [--archive-dir DIR]
```

Lists the archives whose source path or id contains `TERM`. Case is ignored. The output format is the same as `arc list`.

| Option | Effect |
|---|---|
| `--archive-dir DIR` | search the history in `DIR` |

```
$ arc search clientx
clientx-site-20261001T120000Z  2026-10-01T12:00:00Z   310.4 MB             /Users/me/work/clientx-site
```

## arc restore

```
arc restore ID [--to DIR] [--force] [--restore-repo [--repo-name OWNER/NAME] [--visibility private|public] | --no-restore-repo] [--archive-dir DIR]
```

Restores the archive `ID` (as shown by `list`/`search`). By default it goes back to its original location: the folder's original parent directory, under its original name. arc checks the archive's sha256 against the history before extracting anything.

On a terminal, without `--to`, arc first asks for the folder to restore into:

```
Restore into folder [/Users/me/work]:
```

Press Enter to keep the original location. Type another folder to use it as `--to` (`~` is expanded). Type `c` to cancel; nothing is restored. Scripts and pipes get no question.

| Option | Effect |
|---|---|
| `--to DIR` | restore into `DIR` instead; the folder is created as `DIR/<original folder name>`, and `DIR` is created if needed |
| `--force` | restore even if the target folder already exists; files from the archive overwrite existing files with the same path, other existing files are kept |
| `--restore-repo` | unarchive or create the GitHub repo of the archive without questions, on a terminal or not; see [GitHub repo of the archive](#github-repo-of-the-archive) |
| `--no-restore-repo` | skip the GitHub step: no questions, no `gh` call, no notes |
| `--repo-name OWNER/NAME` | with `--restore-repo`, the name of the repo arc creates (default: the same default as the question) |
| `--visibility private\|public` | with `--restore-repo`, the visibility of the repo arc creates (default: `private`) |
| `--archive-dir DIR` | read archives and history from `DIR` |

`--repo-name` and `--visibility` need `--restore-repo`, and `--repo-name` must be `owner/name`. Otherwise arc exits with status 2 and restores nothing.

Output: the restored path.

```
$ arc restore proj-20261111T101530Z --to /tmp/check
restored to /tmp/check/proj
```

Every restore is recorded in the history as a `restore` event.

### GitHub repo of the archive

On a terminal (or with `--restore-repo`, see [Without questions](#without-questions)), after the restore is recorded, arc looks for the GitHub repo of the archive. It uses the repo from the `repo_archived` event of `ID`, which `arc add` wrote when it archived the repo. If there is no such event, it uses the `origin` remote of the restored folder, with the same rules as [`arc add`](#github-repo-of-the-folder). Then arc checks the repo with `gh repo view`:

- **The repo is archived**, and your account has admin permission on it. arc asks `Unarchive GitHub repo acme/proj? [y/N/c]`. After a yes, it runs `gh repo unarchive acme/proj --yes` and prints `unarchived GitHub repo acme/proj`.
- **The repo does not exist** on GitHub (for example, it was deleted), and the restored folder is a git clone. arc prints a note and asks if it must create a new repo (see below).
- **The restored folder is a git clone without an `origin` remote.** arc asks if it must create a new repo.
- In all other cases (the repo is not archived, you have no admin permission, `gh` is not installed or fails) arc prints an `arc: note:` line with the reason and changes nothing.

To create a repo, arc asks three questions:

```
Create a GitHub repo for /Users/me/work/proj and push it? [y/N/c] y
GitHub repo [acme/proj]:
Visibility (private/public) [private]:
```

The default name is the old repo. Without an old repo, it is `<your gh login>/<folder name>`. The name must be `owner/name`; arc asks again for an invalid name or visibility. arc then runs `gh repo create acme/proj --private` (or `--public`), points the `origin` remote of the restored folder at the new repo, and pushes all branches and tags with `git push -u origin --all` and `git push origin --tags`. The remote URL uses SSH if the old `origin` used SSH, else HTTPS; without an old `origin`, it follows `gh config get git_protocol`. arc prints `created GitHub repo acme/proj`. This step needs `git` on `PATH`.

Type `c` at any of these questions to stop. The folder stays restored and GitHub is not changed. If a `gh` or `git` command fails, arc exits with status 1 and the folder stays restored. If the push fails, the repo exists and arc prints the command to push again.

#### Without questions

`--restore-repo` runs this step without questions, also in scripts and pipes:

- An archived repo is unarchived.
- A repo is created and the folder pushed when a question would offer it. The name is `--repo-name`, else the default name above. The visibility is `--visibility`, else `private`.
- A repo that is not archived only gets the `is not archived` note, and arc exits with status 0.
- In every other case, arc can't restore the repo. It prints `arc: error: restored to DIR but ...` with the reason, and exits with status 1. The folder stays restored and recorded.

```
$ arc restore proj-20261111T101530Z --to /tmp/check --restore-repo
restored to /tmp/check/proj
unarchived GitHub repo acme/proj
```

`--no-restore-repo` skips the step, also on a terminal. Without either flag, arc asks on a terminal and does nothing in scripts and pipes.

arc stores no GitHub token. It uses the account that `gh` and `git` are set up with.

## arc tui

```
arc tui [--archive-dir DIR]
```

Opens a full-screen terminal UI to browse the history and to add and restore archives. In the TUI, you answer every question in a form before anything runs. It needs a terminal, and it uses the `curses` module of Python, which exists on macOS and Linux.

| Option | Effect |
|---|---|
| `--archive-dir DIR` | use the history and archives in `DIR` |

The screen shows:

- the archives, newest first, in the same format as `arc list`;
- a filter line, which matches the same way as `arc search`;
- the details of the selected archive: every field of its history record, and its later events (`restore`, `repo_archived`, `repo_unarchived`, `repo_created`, `project_archived`, `delete_failed`).

When the terminal is narrower than 60 columns, the details go under the list instead of to its right.

| Key | In the list | In a form |
|---|---|---|
| ↑ ↓ | move the selection | previous / next field |
| PgUp PgDn Home End | move the selection by a page, or to the top or the end | |
| `/` | edit the filter (Enter: done, Esc: clear) | |
| `a` | open the add form | |
| `r`, Enter | open the restore form of the selected archive | |
| Tab, Shift+Tab | | next / previous field |
| Space | | toggle a checkbox, or the next choice |
| ← → | | change a choice, or move in a text field |
| Enter | | next field; on the last field or on the OK button, run |
| Ctrl+S | | run |
| Esc | | close the form; nothing runs |
| `q` | quit | |
| Ctrl+C | quit (exit `130`) | quit (exit `130`) |

**Add form.** First, enter the folder. arc checks it the same way as `arc add` and shows the error under the field when the folder cannot be archived. Then a second form shows:

- *Delete the source after archiving*, the same as `--delete`;
- *Archive bender project SLUG*, with its resources, when the folder belongs to a bender project ([Bender project of the folder](#bender-project-of-the-folder));
- *Archive GitHub repo OWNER/NAME*, when the folder is a clone ([GitHub repo of the folder](#github-repo-of-the-folder)). It is disabled while the bender project is checked.

When arc cannot archive the project or the repo, the form shows the same `note:` text as `arc add`.

**Restore form.** The form has these fields:

| Field | Same as |
|---|---|
| *Restore into folder* (default: the original parent folder) | `--to DIR` |
| *Overwrite an existing target* | `--force` |
| *GitHub repo*: `Skip` (default) | `--no-restore-repo` |
| *GitHub repo*: `Unarchive or create` | `--restore-repo` |
| *Repo name* (empty: the default of `--restore-repo`) | `--repo-name OWNER/NAME` |
| *Visibility* | `--visibility private\|public` |

After a form, arc leaves the full-screen mode and runs the same code as `arc add` or `arc restore`. It first shows the matching command (for example `$ arc restore proj-20261111T101530Z --to /tmp/x --no-restore-repo`), then the progress and the output. An error or a Ctrl+C stops only that operation: arc prints `arc: error: …` or `arc: user canceled: …`, and the TUI comes back after you press Enter. The TUI never asks questions on stdin.

## arc update

```
arc update [--force]
```

Installs the latest GitHub release if it's newer than the installed version. It needs [uv](https://docs.astral.sh/uv/), but no GitHub account, `gh`, or `ARCHIVE_DIR`.
The wheel is checked against the release's `SHA256SUMS` before installing.

| Option | Effect |
|---|---|
| `--force` | install the latest release even if it isn't newer, or if arc was installed from a local folder or git, whose version can't be compared with releases |

```
$ arc update
updated arc 0.4.0 → 0.4.1
$ arc update
arc 0.4.1 is already up to date
```

`arc update` only works when arc was installed with `uv tool install`. Otherwise, update it the way you installed it.
