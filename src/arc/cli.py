"""Command-line entry point."""

import argparse
import shutil
import sys
import tarfile
from datetime import UTC, datetime
from pathlib import Path

from arc import archiver, bender, config, github, history, restore, update
from arc.archiver import ArchiveError, Canceled
from arc.bender import BenderError
from arc.config import ConfigError
from arc.github import GitHubError
from arc.install import version_string
from arc.progress import Progress, human_size
from arc.tui import TuiError
from arc.update import UpdateError

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_CANCELED = 0, 1, 2, 130


def format_row(r: dict) -> str:
    deleted = "[deleted]" if r.get("source_deleted") else ""
    return f"{r.get('id', '?')}  {r.get('timestamp', '?')}  {human_size(r.get('size_after', 0)):>9}  {deleted:9}  {r.get('source_path', '?')}"


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--archive-dir", help="override ARCHIVE_DIR")

    parser = argparse.ArgumentParser(prog="arc", description="Archive folders to tar.zst with history and restore.")
    parser.add_argument("--version", action="version", version=version_string())
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add", parents=[common], help="archive a folder")
    p.add_argument("folder")
    p.add_argument("--delete", action="store_true", help="delete the source after a verified, recorded archive")
    p.add_argument("--project", metavar="SLUG",
                   help="record the bender project of the archive; set by bender, which archives the project itself")

    p = sub.add_parser("list", parents=[common], help="list archives, newest first")
    p.add_argument("--limit", type=int)

    p = sub.add_parser("search", parents=[common], help="search archives by source path or id")
    p.add_argument("term")

    p = sub.add_parser("restore", parents=[common], help="restore an archive by id")
    p.add_argument("id")
    p.add_argument("--to", help="restore into this directory instead of the original location")
    p.add_argument("--force", action="store_true", help="overwrite an existing target")
    p.add_argument("--restore-repo", action=argparse.BooleanOptionalAction, default=None,
                   help="unarchive or create the GitHub repo without questions (--no-restore-repo: skip that step)")
    p.add_argument("--repo-name", metavar="OWNER/NAME", help="name of the repo that --restore-repo creates")
    p.add_argument("--visibility", choices=("private", "public"),
                   help="visibility of the repo that --restore-repo creates (default: private)")

    sub.add_parser("tui", parents=[common], help="browse, add and restore archives in a terminal UI")

    p = sub.add_parser("update", help="install the latest release")
    p.add_argument("--force", action="store_true", help="reinstall the latest release even if it can't be compared")
    return parser


def prompt(question: str, default: str, canceled: str = "nothing was archived") -> str:
    """Return the answer, or default on an empty line. Raise Canceled on c (cancel) or Ctrl+C."""
    print(f"{question} ", end="", file=sys.stderr, flush=True)
    try:
        answer = sys.stdin.readline().strip()
    except KeyboardInterrupt:
        print(file=sys.stderr)
        raise Canceled(canceled) from None
    if answer.lower() in ("c", "cancel"):
        raise Canceled(canceled)
    return answer or default


def ask(question: str, canceled: str = "nothing was archived") -> bool:
    """Return True on yes and False on no. Raise Canceled on c (cancel) or Ctrl+C."""
    return prompt(f"{question} [y/N/c]", "", canceled).lower() in ("y", "yes")


def project_info(src: Path) -> tuple[str | None, list[str], str | None]:
    """Return (slug, resource lines, note) for the bender project of src. A note means it cannot be archived now."""
    slug = bender.detect(src)
    if slug is None:
        return None, [], None
    reason = bender.check()
    if reason:
        return slug, [], f"bender project {slug} found, but {reason}; not archiving it"
    try:
        return slug, bender.resources(slug), None
    except BenderError as e:
        return slug, [], f"bender project {slug} found, but bender could not show it ({e}); not archiving it"


def confirm_project(folder: str, archive_dir: Path) -> str | None:
    """Ask if the bender project of the folder must be marked archived. Return its slug on a Yes answer."""
    src = archiver.validate_source(folder, archive_dir)
    if not interactive():
        return None
    slug, lines, note = project_info(src)
    if note:
        print(f"arc: note: {note}", file=sys.stderr)
    if slug is None or note:
        return None
    print(f"bender project {slug} has these resources:", file=sys.stderr)
    for line in lines or ["(none)"]:
        print(f"  {line}", file=sys.stderr)
    return slug if ask(f"Archive bender project {slug} and these resources as well?") else None


def archive_project(slug: str, rec: dict, archive_dir: Path) -> None:
    removed = rec["source_path"] if rec["source_deleted"] else None
    try:
        warnings = bender.archive(slug, rec["id"], archive_dir / rec["archive_path"], removed)
    except KeyboardInterrupt as e:
        raise Canceled(
            f"archived to {archive_dir / rec['archive_path']}, but archiving bender project {slug} was stopped") from e
    except BenderError as e:
        raise BenderError(
            f"archived to {archive_dir / rec['archive_path']} but archiving bender project {slug} failed: {e}") from e
    for warning in warnings:
        print(f"arc: warning: bender: {warning}", file=sys.stderr)
    try:
        history.append(archive_dir, {
            "event": "project_archived",
            "id": rec["id"],
            "timestamp": archiver.iso(datetime.now(UTC)),
            "project": slug,
        })
    except OSError as e:
        raise BenderError(f"bender project {slug} is archived but the history append failed: {e}") from e
    print(f"archived bender project {slug}")


def repo_info(src: Path) -> tuple[str | None, str | None]:
    """Return (repo, note) for the GitHub repo of src. A note means it cannot be archived now."""
    repo = github.detect(src)
    if repo is None:
        return None, None
    reason = github.check(repo)
    return repo, (f"GitHub repo {repo} found, but {reason}; not archiving it" if reason else None)


def confirm_repo(folder: str, archive_dir: Path) -> str | None:
    """Ask if the GitHub repo of the folder must be archived too. Return "owner/repo" on a Yes answer."""
    src = archiver.validate_source(folder, archive_dir)
    if not interactive():
        return None
    repo, note = repo_info(src)
    if note:
        print(f"arc: note: {note}", file=sys.stderr)
    if repo is None or note:
        return None
    return repo if ask(f"Archive GitHub repo {repo} as well?") else None


def archive_repo(repo: str, rec: dict, archive_dir: Path) -> None:
    try:
        github.archive(repo)
    except KeyboardInterrupt as e:
        raise Canceled(
            f"archived to {archive_dir / rec['archive_path']}, but archiving GitHub repo {repo} was stopped") from e
    except GitHubError as e:
        raise GitHubError(
            f"archived to {archive_dir / rec['archive_path']} but archiving GitHub repo {repo} failed: {e}") from e
    try:
        history.append(archive_dir, {
            "event": "repo_archived",
            "id": rec["id"],
            "timestamp": archiver.iso(datetime.now(UTC)),
            "repo": repo,
        })
    except OSError as e:
        raise GitHubError(f"GitHub repo {repo} is archived but the history append failed: {e}") from e
    print(f"archived GitHub repo {repo}")


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stderr.isatty()


def ask_restore_dir(cfg: config.Config, archive_id: str) -> str | None:
    """Ask the folder to restore into. Return None for the original parent folder."""
    parent = str(Path(restore.find(cfg.archive_dir, archive_id)["source_path"]).parent)
    answer = prompt(f"Restore into folder [{parent}]:", parent, "nothing was restored")
    return None if answer == parent else answer


def github_step(action: str, dest: Path, step):
    try:
        return step()
    except KeyboardInterrupt as e:
        raise Canceled(f"restored to {dest}, but {action} was stopped") from e
    except GitHubError as e:
        raise GitHubError(f"restored to {dest} but {action} failed: {e}") from e


def record_repo_event(archive_dir: Path, event: str, archive_id: str, repo: str, **extra: str) -> None:
    try:
        history.append(archive_dir, {"event": event, "id": archive_id, "timestamp": archiver.iso(datetime.now(UTC)),
                                     "repo": repo, **extra})
    except OSError as e:
        raise GitHubError(f"GitHub repo {repo} is changed but the history append failed: {e}") from e


def restore_repo(archive_id: str, dest: Path, archive_dir: Path, auto: bool = False,
                 name: str | None = None, visibility: str | None = None) -> None:
    """Unarchive the GitHub repo of a restored archive, or create one and push the restored clone.

    With auto (--restore-repo), ask nothing: unarchive or create with name and visibility (or the defaults),
    and raise GitHubError where the questions would stop with a note.
    """
    canceled = f"restored to {dest}; GitHub was not changed"

    def note(message: str) -> None:
        print(f"arc: note: {message}", file=sys.stderr)

    def stop(message: str, auto_detail: str = "") -> None:
        if auto:
            raise GitHubError(f"restored to {dest} but {message}{auto_detail}")
        note(message)

    repo = history.repo_for(archive_dir, archive_id) or github.detect(dest)
    is_clone = (dest / ".git").is_dir()
    if repo is None:
        if not is_clone or github.origin_url(dest) is not None:
            if auto:
                stop(f"no GitHub repo was found and {dest} is not a git clone without origin")
            return
        if shutil.which("gh") is None:
            return stop(f"{dest} is a git clone without origin, but gh is not installed; not creating a GitHub repo")
    else:
        state, reason = github.status(repo)
        if state == "archived":
            if auto or ask(f"Unarchive GitHub repo {repo}?", canceled):
                github_step(f"unarchiving GitHub repo {repo}", dest, lambda: github.unarchive(repo))
                record_repo_event(archive_dir, "repo_unarchived", archive_id, repo)
                print(f"unarchived GitHub repo {repo}")
            return
        if state == "active":
            return note(f"GitHub repo {repo} is not archived")
        if state == "error":
            return stop(f"GitHub repo {repo} found, but {reason}; not changing it")
        if state == "no-admin":
            return stop(f"GitHub repo {repo} is archived, but you have no admin permission to unarchive it")
        if not is_clone:
            return stop(f"GitHub repo {repo} does not exist", f" and {dest} is not a git clone")
        note(f"GitHub repo {repo} does not exist")
    if shutil.which("git") is None:
        return stop(f"git is not installed; not creating a GitHub repo for {dest}")
    if not auto and not ask(f"Create a GitHub repo for {dest} and push it?", canceled):
        return
    if name is None:
        default = repo or f"{github_step('reading the gh login', dest, github.login)}/{dest.name}"
        if auto:
            name = default
        else:
            while not github.valid_name(name := prompt(f"GitHub repo [{default}]:", default, canceled)):
                print("arc: the name must be owner/name", file=sys.stderr)
    if visibility is None:
        if auto:
            visibility = "private"
        else:
            while (visibility := prompt("Visibility (private/public) [private]:", "private", canceled).lower()) \
                    not in ("private", "public"):
                print("arc: the visibility must be private or public", file=sys.stderr)
    github_step(f"creating GitHub repo {name}", dest, lambda: github.create(name, visibility))
    record_repo_event(archive_dir, "repo_created", archive_id, name, visibility=visibility)
    try:
        github.push(dest, name)
    except (GitHubError, KeyboardInterrupt) as e:
        again = f"git -C {dest} push -u origin --all && git -C {dest} push origin --tags"
        if isinstance(e, KeyboardInterrupt):
            raise Canceled(f"created GitHub repo {name}, but the push was stopped; to push again, run: {again}") from e
        raise GitHubError(f"created GitHub repo {name}, but the push failed: {e}; to push again, run: {again}") from e
    print(f"created GitHub repo {name}")


def add(cfg: config.Config, folder: str, progress: Progress, delete: bool = False, project: str | None = None,
        repo: str | None = None, record_project: str | None = None) -> dict:
    """Archive folder, then archive its bender project or GitHub repo when given. Return the add record."""
    rec = archiver.create(folder, cfg, delete=delete, progress=progress, project=record_project)
    print(f"{rec['id']}  {cfg.archive_dir / rec['archive_path']}")
    if rec["source_deleted"]:
        print(f"deleted {rec['source_path']}")
    if project:
        archive_project(project, rec, cfg.archive_dir)
    if repo:
        archive_repo(repo, rec, cfg.archive_dir)
    return rec


def restore_cmd(cfg: config.Config, archive_id: str, progress: Progress, to: str | None = None, force: bool = False,
                restore_repo_step: bool | None = None, name: str | None = None,
                visibility: str | None = None) -> Path:
    """Restore an archive, then run the GitHub step: True without questions, False never, None asks on a terminal."""
    dest = restore.restore(cfg, archive_id, to=to, force=force, progress=progress)
    print(f"restored to {dest}", flush=True)
    if restore_repo_step or (restore_repo_step is None and interactive()):
        restore_repo(archive_id, dest, cfg.archive_dir, auto=bool(restore_repo_step), name=name, visibility=visibility)
    return dest


def run(args: argparse.Namespace, progress: Progress) -> None:
    if args.command == "update":
        print(update.update(force=args.force))
        return
    cfg = config.load({"ARCHIVE_DIR": args.archive_dir})
    if args.command == "add":
        project = None if args.project else confirm_project(args.folder, cfg.archive_dir)
        repo = None if project or args.project else confirm_repo(args.folder, cfg.archive_dir)
        add(cfg, args.folder, progress, delete=args.delete, project=project, repo=repo, record_project=args.project)
    elif args.command in ("list", "search"):
        rows = (history.list_archives(cfg.archive_dir, args.limit) if args.command == "list"
                else history.search(cfg.archive_dir, args.term))
        for r in rows:
            print(format_row(r))
    elif args.command == "restore":
        to = args.to if args.to is not None or not interactive() else ask_restore_dir(cfg, args.id)
        restore_cmd(cfg, args.id, progress, to=to, force=args.force, restore_repo_step=args.restore_repo,
                    name=args.repo_name, visibility=args.visibility)
    elif args.command == "tui":
        from arc import tui
        tui.run(cfg)


ERRORS = (ConfigError, ArchiveError, BenderError, GitHubError, UpdateError, TuiError, OSError, tarfile.TarError)


def report(e: BaseException, progress: Progress) -> int:
    """Print an error or a cancel the way every command does, and return the exit code."""
    progress.close()
    if isinstance(e, (Canceled, KeyboardInterrupt)):
        detail = f": {e}" if isinstance(e, Canceled) else ""
        print(f"arc: user canceled{detail}", file=sys.stderr)
        return EXIT_CANCELED
    print(f"arc: error: {e}", file=sys.stderr)
    return EXIT_USAGE if isinstance(e, ConfigError) else EXIT_ERROR


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "restore":
        if (args.repo_name is not None or args.visibility is not None) and not args.restore_repo:
            parser.error("--repo-name and --visibility need --restore-repo")
        if args.repo_name is not None and not github.valid_name(args.repo_name):
            parser.error("--repo-name must be owner/name")
    if args.command == "tui" and not interactive():
        print("arc: error: arc tui needs a terminal", file=sys.stderr)
        return EXIT_USAGE
    progress = Progress()
    try:
        run(args, progress)
    except (*ERRORS, Canceled, KeyboardInterrupt) as e:
        return report(e, progress)
    return EXIT_OK

if __name__ == "__main__":
    sys.exit(main())
