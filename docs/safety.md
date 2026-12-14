# Safety guarantees

arc is built so that a failure at any point leaves your data in at least one complete, findable place.

## What `arc add` does, in order

1. **Checks the source.** It must be an existing directory: not a symlink, not `/`, and not inside or containing `ARCHIVE_DIR`. An archive with the same id must not already exist.
2. **Writes to a temporary file.** The archive is written to `ARCHIVE_DIR/.tmp/<id>.part` and flushed to disk. A crash at this point leaves only a `.part` file, which never appears in the history.
3. **Verifies it.** arc computes the archive's sha256, then decompresses and reads the whole archive back. It checks that the number of entries matches what was written. If verification fails, the `.part` file is removed and nothing else changes.
4. **Moves it into place.** The `.part` file is renamed to `ARCHIVE_DIR/<id>.tar.zst` in one atomic step. An existing archive is never overwritten.
5. **Records it.** The `add` line, including the sha256, is appended to `history.jsonl` and flushed. If this fails, arc reports it and does **not** delete the source.
6. **Deletes the source**, only with `--delete` and only after steps 1–5 succeeded.

Without `--delete`, the source is never touched.

If deleting the source fails partway (for example, a file you aren't allowed to remove), arc appends a `delete_failed` event and exits with status 1. The archive is complete and usable; check the source folder for what is left. `arc list` won't mark that archive as `[deleted]`. The same applies when you press Ctrl+C during the deletion, but arc exits with status 130 and prints `arc: user canceled`.

## bender is changed only when you say yes

If the folder belongs to a bender project, `arc add` asks if the project must be archived too. The same rules apply as for GitHub below: the default is no, a run that is not on a terminal is never asked, and bender runs only after the local archive, the history record and the source deletion succeeded. bender archives but never deletes.

## GitHub is changed only when you say yes

If the folder is a clone of a GitHub repo, `arc add` asks if the repo must be archived on GitHub too (see the [command reference](commands.md#github-repo-of-the-folder)). The default answer is no, and a run that is not on a terminal is never asked.

After a yes, arc archives the repo only after steps 1–6 succeeded. If the local archive, the history record or the source deletion fails, GitHub is not changed. The repo is set to read-only, never deleted, and `gh repo unarchive` reverses it.

If GitHub refuses the request, arc exits with status 1. The local archive and its history record stay complete and usable.

After `arc restore`, arc can unarchive the repo, or create a new repo and push the restored clone (see the [command reference](commands.md#github-repo-of-the-archive)). The same rules apply: the default answer is no, a run that is not on a terminal is never asked, and GitHub changes only after the folder is restored and recorded. A new repo is private unless you type `public`. If a GitHub step fails, the restored folder stays as it is.

## `ARCHIVE_DIR` is never created

If `ARCHIVE_DIR` doesn't exist, every command except `update` stops with exit code 2. This is deliberate. If your archive disk isn't mounted, its mount point usually doesn't exist (or is a plain folder on the internal disk), and creating it would silently fill your internal disk. arc only creates its own `.tmp` folder inside an existing `ARCHIVE_DIR`.

## What `arc restore` checks

- **Checksum first.** The archive's sha256 is compared with the value in the history before anything is extracted. On a mismatch, nothing is written.
- **No silent overwrite.** If the target folder already exists, restore stops unless you pass `--force`. With `--force`, files from the archive replace files at the same path; other existing files are left alone.
- **Paths stay inside the target.** Extraction uses Python's `tar` extraction filter. It rejects absolute member paths and members that would be written outside the target directory, and clears setuid, setgid, sticky and group/other write bits. Symlinks, including absolute ones, are restored as links and not followed.

## What is and isn't preserved

| Item | Behavior |
|---|---|
| file contents, directory structure, modification times | preserved |
| permissions | preserved, except setuid, setgid, sticky and group/other write bits, which restore clears |
| symlinks | archived as links, not followed; targets outside the folder aren't included |
| `.DS_Store` files | skipped |
| extended attributes, ACLs, macOS resource forks, Finder tags | **not** preserved |
| owner and group | recorded in the archive; restoring them requires running as root |

## Integrity over time

The sha256 in the history lets you check an archive at any time, without restoring it:

```sh
shasum -a 256 /Volumes/Data/archive/proj-20261111T101530Z.tar.zst
jq -r 'select(.id == "proj-20261111T101530Z" and .event == "add") | .sha256' /Volumes/Data/archive/history.jsonl
```

arc keeps one copy of each archive. Back up `ARCHIVE_DIR`, including `history.jsonl`, like any other important data.
