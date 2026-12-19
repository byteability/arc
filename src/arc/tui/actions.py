"""Build the arc tui forms and details, and run add and restore from the form values with the CLI code."""

from pathlib import Path

from arc import archiver, cli, github, history
from arc.archiver import ArchiveError
from arc.config import Config
from arc.progress import Progress, human_size
from arc.tui.forms import Checkbox, Choice, Form, Label, TextField, Values

SKIP, RESTORE_REPO = "Skip", "Unarchive or create"
DETAIL_KEYS = ("id", "timestamp", "source_path", "archive_path", "size_before", "size_after", "file_count",
               "source_deleted", "project", "host", "user", "format", "sha256")


def details(archive_dir: Path, record: dict) -> list[str]:
    """The fields of an add record, then the later history events of the same archive."""
    lines = []
    keys = [k for k in DETAIL_KEYS if k in record] + [k for k in record if k not in DETAIL_KEYS and k != "event"]
    for key in keys:
        value = record[key]
        if key in ("size_before", "size_after") and isinstance(value, int):
            value = f"{human_size(value)} ({value} B)"
        lines.append(f"{key}: {value}")
    events = [r for r in history.read(archive_dir) if r.get("id") == record.get("id") and r.get("event") != "add"]
    lines.append("")
    lines.append("events:" if events else "events: none")
    for event in events:
        extra = "  ".join(f"{k}={v}" for k, v in event.items() if k not in ("event", "id", "timestamp"))
        lines.append(f"  {event.get('timestamp', '?')}  {event.get('event', '?')}  {extra}".rstrip())
    return lines


def add_folder_form(cfg: Config, folder: str = "") -> Form:
    """Step 1 of add: the folder, checked with validate_source on submit."""

    def validate(values: Values) -> dict[str, str]:
        try:
            archiver.validate_source(str(values["folder"]).strip(), cfg.archive_dir)
        except ArchiveError as e:
            return {"folder": str(e)}
        return {}

    return Form("Add: folder", [TextField("folder", "Folder", text=folder)], validate=validate, ok="Next")


def add_form(cfg: Config, folder: str) -> Form:
    """Step 2 of add: delete, and the bender project or GitHub repo of the folder when one can be archived."""
    src = archiver.validate_source(folder.strip(), cfg.archive_dir)
    fields = [Label(label=f"Folder: {src}"), Checkbox("delete", "Delete the source after archiving")]
    slug, resources, note = cli.project_info(src)
    project_ok = slug is not None and note is None
    if note:
        fields.append(Label(label=f"note: {note}"))
    elif project_ok:
        fields.append(Checkbox("project", f"Archive bender project {slug} and these resources as well"))
        fields.append(Label(label="\n".join(f"    {line}" for line in resources or ["(none)"])))
    repo, repo_note = cli.repo_info(src)
    if repo_note:
        fields.append(Label(label=f"note: {repo_note}"))
    elif repo:
        fields.append(Checkbox("repo", f"Archive GitHub repo {repo} as well",
                               enabled_if=lambda v: not v.get("project")))
    form = Form("Add: archive", fields, ok="Archive")
    form.context = {"folder": str(src), "project": slug if project_ok else None, "repo": repo if not repo_note else None}
    return form


def run_add(cfg: Config, form: Form, progress: Progress) -> dict:
    values, ctx = form.values(), form.context
    project = ctx["project"] if values.get("project") else None
    repo = ctx["repo"] if values.get("repo") and not project else None
    return cli.add(cfg, ctx["folder"], progress, delete=bool(values["delete"]), project=project, repo=repo)


def restore_form(cfg: Config, record: dict) -> Form:
    parent = str(Path(record["source_path"]).parent)
    repo = history.repo_for(cfg.archive_dir, record["id"])

    def create(values: Values) -> bool:
        return values.get("github") == RESTORE_REPO

    def validate(values: Values) -> dict[str, str]:
        name = str(values.get("repo_name") or "").strip()
        if create(values) and name and not github.valid_name(name):
            return {"repo_name": "the name must be owner/name"}
        return {}

    fields = [
        Label(label=f"Archive: {record['id']}  ({record['source_path']})"),
        TextField("to", "Restore into folder", text=parent),
        Checkbox("force", "Overwrite an existing target"),
        Label(label=""),
        Label(label=f"GitHub repo of the archive: {repo or 'none recorded'}"),
        Choice("github", "GitHub repo", options=(SKIP, RESTORE_REPO)),
        TextField("repo_name", "Repo name", enabled_if=create),
        Label(label="    empty: the repo of the archive, else <gh login>/<folder name>", enabled_if=create),
        Choice("visibility", "Visibility", options=("private", "public"), enabled_if=create),
    ]
    form = Form(f"Restore {record['id']}", fields, validate=validate, ok="Restore")
    form.context = {"id": record["id"], "parent": parent}
    return form


def restore_args(form: Form) -> dict:
    """The keyword arguments of cli.restore_cmd for the form values."""
    values, ctx = form.values(), form.context
    to = str(values["to"]).strip()
    create = values["github"] == RESTORE_REPO
    name = str(values["repo_name"]).strip()
    return {
        "to": None if to in ("", ctx["parent"]) else to,
        "force": bool(values["force"]),
        "restore_repo_step": create,
        "name": (name or None) if create else None,
        "visibility": values["visibility"] if create else None,
    }


def run_restore(cfg: Config, form: Form, progress: Progress) -> Path:
    return cli.restore_cmd(cfg, form.context["id"], progress, **restore_args(form))


def command_line(form: Form) -> str:
    """The arc command that does the same as the form, shown above the output."""
    values, ctx = form.values(), form.context
    if "folder" in ctx:
        parts = ["arc add", ctx["folder"]] + (["--delete"] if values["delete"] else [])
        return " ".join(parts)
    args = restore_args(form)
    parts = ["arc restore", ctx["id"]]
    if args["to"]:
        parts += ["--to", args["to"]]
    if args["force"]:
        parts.append("--force")
    parts.append("--restore-repo" if args["restore_repo_step"] else "--no-restore-repo")
    if args["name"]:
        parts += ["--repo-name", args["name"]]
    if args["visibility"]:
        parts += ["--visibility", args["visibility"]]
    return " ".join(parts)
