"""Find the bender project of a folder and mark it archived through the bender CLI."""

import json
import re
import shutil
import subprocess
from pathlib import Path

SHOW_TIMEOUT = 30  # bender pulls its registry first
ARCHIVE_TIMEOUT = 120  # bender archives GitHub, Drive and Jira, then pushes its registry

_SLUG = re.compile(r"""slug:\s*(['"]?)([A-Za-z0-9][A-Za-z0-9._-]*)\1\s*""")


class BenderError(Exception):
    pass


def detect(src: Path) -> str | None:
    """Return the slug in src/.bender/project.yaml, the marker that bender writes."""
    try:
        text = (src / ".bender" / "project.yaml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        if match := _SLUG.fullmatch(line):
            return match[2]
    return None


def check() -> str | None:
    """Return the reason why bender cannot be used now, or None when it can."""
    return "bender is not installed" if shutil.which("bender") is None else None


def _bender(*args: str, timeout: int) -> tuple[str, str]:
    """Run `bender project ARGS` and return its stdout and stderr."""
    try:
        result = subprocess.run(["bender", "project", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise BenderError(f"bender timed out after {timeout} s") from e
    except OSError as e:
        raise BenderError(str(e)) from e
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        raise BenderError(lines[-1] if lines else f"bender exited with status {result.returncode}")
    return result.stdout, result.stderr


def resources(slug: str) -> list[str]:
    """Return one line per resource of the project, from `bender project show --json`."""
    stdout, _ = _bender("show", slug, "--json", timeout=SHOW_TIMEOUT)
    lines = []
    try:
        for kind, res in json.loads(stdout)["resources"].items():
            name = {"github": f"{res.get('owner')}/{res.get('repo')}", "drive": res.get("name"),
                    "jira": res.get("key")}.get(kind)
            lines.append("  ".join(str(x) for x in (kind, name, res.get("url")) if x))
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise BenderError("bender printed no resource list") from e
    return lines


def archive(slug: str, arc_id: str, arc_file: Path, removed: str | None) -> list[str]:
    """Run `bender project archive` and return its warnings."""
    args = ["archive", slug, "--arc-id", arc_id, "--arc-file", str(arc_file)]
    if removed:
        args += ["--removed", removed]
    _, stderr = _bender(*args, timeout=ARCHIVE_TIMEOUT)
    return [line.removeprefix("warning: ") for line in stderr.splitlines() if line.startswith("warning: ")]
