"""Find the GitHub repo of a folder, and archive, unarchive or create it on GitHub through the gh CLI."""

import json
import re
import shutil
import subprocess
from pathlib import Path

CHECK_TIMEOUT, ARCHIVE_TIMEOUT = 10, 30

_URL = re.compile(
    r"(?:git@github\.com:|ssh://git@github\.com/|https://(?:[^@/]+@)?github\.com/)"
    r"([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?/?",
    re.IGNORECASE,
)
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+")
_MISSING = "Could not resolve to a Repository"


class GitHubError(Exception):
    pass


def _origin_url(config: Path) -> str | None:
    section = None
    for line in config.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line
        elif section == '[remote "origin"]':
            key, sep, value = line.partition("=")
            if sep and key.strip().lower() == "url":
                return value.strip()
    return None


def origin_url(src: Path) -> str | None:
    """Return the url of the origin remote of the clone at src, or None."""
    git_dir = src / ".git"
    if not git_dir.is_dir():
        return None
    try:
        return _origin_url(git_dir / "config")
    except (OSError, UnicodeDecodeError):
        return None


def detect(src: Path) -> str | None:
    """Return "owner/repo" when src is the top folder of a github.com clone."""
    match = _URL.fullmatch(origin_url(src) or "")
    return f"{match[1]}/{match[2]}" if match else None


def _gh(*args: str, timeout: int) -> str:
    try:
        result = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise GitHubError(f"gh timed out after {timeout} s") from e
    except OSError as e:
        raise GitHubError(str(e)) from e
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        raise GitHubError(lines[0] if lines else f"gh exited with status {result.returncode}")
    return result.stdout


def check(repo: str) -> str | None:
    """Return the reason why the repo cannot be archived now, or None when it can."""
    if shutil.which("gh") is None:
        return "gh is not installed"
    try:
        info = json.loads(_gh("repo", "view", repo, "--json", "isArchived,viewerCanAdminister", timeout=CHECK_TIMEOUT))
    except (GitHubError, ValueError) as e:
        return f"gh could not read it ({e})"
    if info.get("isArchived"):
        return "it is already archived"
    if not info.get("viewerCanAdminister"):
        return "you have no admin permission on it"
    return None


def archive(repo: str) -> None:
    _gh("repo", "archive", repo, "--yes", timeout=ARCHIVE_TIMEOUT)


def valid_name(repo: str) -> bool:
    return bool(_NAME.fullmatch(repo)) and repo.split("/")[1] not in (".", "..")


def status(repo: str) -> tuple[str, str | None]:
    """Return (state, reason): state is archived, active, no-admin, missing, or error with a reason."""
    if shutil.which("gh") is None:
        return "error", "gh is not installed"
    try:
        info = json.loads(_gh("repo", "view", repo, "--json", "isArchived,viewerCanAdminister", timeout=CHECK_TIMEOUT))
    except GitHubError as e:
        return ("missing", None) if _MISSING in str(e) else ("error", f"gh could not read it ({e})")
    except ValueError as e:
        return "error", f"gh could not read it ({e})"
    if not info.get("isArchived"):
        return "active", None
    return ("archived" if info.get("viewerCanAdminister") else "no-admin"), None


def unarchive(repo: str) -> None:
    _gh("repo", "unarchive", repo, "--yes", timeout=ARCHIVE_TIMEOUT)


def login() -> str:
    return _gh("api", "user", "--jq", ".login", timeout=CHECK_TIMEOUT).strip()


def create(repo: str, visibility: str) -> None:
    _gh("repo", "create", repo, f"--{visibility}", timeout=ARCHIVE_TIMEOUT)


def _git(dest: Path, *args: str) -> None:
    try:
        result = subprocess.run(["git", "-C", str(dest), *args], capture_output=True, text=True)
    except OSError as e:
        raise GitHubError(str(e)) from e
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        raise GitHubError(lines[-1] if lines else f"git exited with status {result.returncode}")


def remote_url(dest: Path, repo: str) -> str:
    """Return the url for repo in the form of the old origin url, else of the gh git_protocol."""
    old = origin_url(dest)
    if old is None:
        try:
            ssh = _gh("config", "get", "git_protocol", timeout=CHECK_TIMEOUT).strip() == "ssh"
        except GitHubError:
            ssh = False
    else:
        ssh = old.lower().startswith(("git@", "ssh://"))
    return f"git@github.com:{repo}.git" if ssh else f"https://github.com/{repo}.git"


def push(dest: Path, repo: str) -> None:
    """Point origin of the clone at dest to repo, then push all branches and tags."""
    url = remote_url(dest, repo)
    _git(dest, "remote", "set-url" if origin_url(dest) is not None else "add", "origin", url)
    _git(dest, "push", "-u", "origin", "--all")
    _git(dest, "push", "origin", "--tags")
