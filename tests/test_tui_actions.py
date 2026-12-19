import contextlib
import io
from unittest import mock

from arc import history
from arc.progress import Progress
from arc.tui import actions
from arc.tui.forms import CTRL_S, KEY_RIGHT, SUBMIT, Checkbox, Label
from helpers import TempEnvCase


def quiet():
    stack = contextlib.ExitStack()
    stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
    stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
    return stack


class ActionTests(TempEnvCase):
    def setUp(self):
        super().setUp()
        self.progress = Progress(enabled=False)

    def make_clone(self, name="proj"):
        src = self.make_source(name)
        (src / ".git").mkdir()
        (src / ".git" / "config").write_text('[remote "origin"]\n\turl = git@github.com:acme/proj.git\n')
        return src

    def make_project(self):
        src = self.make_clone()
        (src / ".bender").mkdir()
        (src / ".bender" / "project.yaml").write_text("slug: acme-proj\n")
        return src

    def archive(self, src=None):
        src = src or self.make_source()
        form = actions.add_form(self.config, str(src))
        with quiet():
            return src, actions.run_add(self.config, form, self.progress)

    def toggle(self, form, key):
        form.focus_key(key)
        form.handle_key(" ")

    def labels(self, form):
        return [f.label for f in form.fields if isinstance(f, Label)]

    def checkboxes(self, form):
        return [f.key for f in form.fields if isinstance(f, Checkbox)]

    def events(self):
        return [r["event"] for r in history.read(self.archive_dir)]

    # details

    def test_details(self):
        _, rec = self.archive()
        history.append(self.archive_dir, {"event": "restore", "id": rec["id"], "timestamp": "T1", "target_path": "/x"})
        history.append(self.archive_dir, {"event": "repo_unarchived", "id": rec["id"], "timestamp": "T2",
                                          "repo": "acme/proj"})
        history.append(self.archive_dir, {"event": "restore", "id": "other", "timestamp": "T3"})
        lines = actions.details(self.archive_dir, rec)
        self.assertEqual(lines[0], f"id: {rec['id']}")
        self.assertIn(f"source_path: {rec['source_path']}", lines)
        self.assertIn("source_deleted: False", lines)
        self.assertEqual(lines[-3:], ["events:", "  T1  restore  target_path=/x", "  T2  repo_unarchived  repo=acme/proj"])

    def test_details_no_events(self):
        _, rec = self.archive()
        self.assertEqual(actions.details(self.archive_dir, rec)[-1], "events: none")

    # add

    def test_folder_form_validates(self):
        form = actions.add_folder_form(self.config)
        for ch in str(self.work / "missing"):
            form.handle_key(ch)
        self.assertIsNone(form.handle_key(CTRL_S))
        self.assertIn("source does not exist", form.errors["folder"])
        form = actions.add_folder_form(self.config, str(self.archive_dir))
        self.assertIsNone(form.handle_key(CTRL_S))
        self.assertIn("overlaps ARCHIVE_DIR", form.errors["folder"])
        form = actions.add_folder_form(self.config, str(self.make_source()))
        self.assertEqual(form.handle_key(CTRL_S), SUBMIT)

    def test_add_plain_folder_with_delete(self):
        src = self.make_source()
        form = actions.add_form(self.config, str(src))
        self.assertEqual(self.checkboxes(form), ["delete"])
        self.toggle(form, "delete")
        self.assertEqual(actions.command_line(form), f"arc add {src} --delete")
        with quiet():
            rec = actions.run_add(self.config, form, self.progress)
        self.assertTrue(rec["source_deleted"])
        self.assertFalse(src.exists())
        self.assertTrue((self.archive_dir / rec["archive_path"]).is_file())

    def test_add_folder_with_tilde(self):
        self.make_source()
        form = actions.add_form(self.config, "~/../work/proj ")
        self.assertEqual(form.context["folder"], str(self.work / "proj"))

    def test_add_github_repo(self):
        src = self.make_clone()
        with mock.patch("arc.github.check", return_value=None):
            form = actions.add_form(self.config, str(src))
        self.assertEqual(self.checkboxes(form), ["delete", "repo"])
        self.toggle(form, "repo")
        with mock.patch("arc.github.archive") as gh_archive, quiet():
            actions.run_add(self.config, form, self.progress)
        gh_archive.assert_called_once_with("acme/proj")
        self.assertEqual(self.events(), ["add", "repo_archived"])

    def test_add_github_repo_not_checked(self):
        src = self.make_clone()
        with mock.patch("arc.github.check", return_value=None):
            form = actions.add_form(self.config, str(src))
        with mock.patch("arc.github.archive") as gh_archive, quiet():
            actions.run_add(self.config, form, self.progress)
        gh_archive.assert_not_called()

    def test_add_github_note(self):
        src = self.make_clone()
        with mock.patch("arc.github.check", return_value="gh is not installed"):
            form = actions.add_form(self.config, str(src))
        self.assertEqual(self.checkboxes(form), ["delete"])
        self.assertIn("note: GitHub repo acme/proj found, but gh is not installed; not archiving it", self.labels(form))

    def test_add_bender_project(self):
        src = self.make_project()
        with mock.patch("arc.bender.check", return_value=None), \
                mock.patch("arc.bender.resources", return_value=["github  acme/proj"]), \
                mock.patch("arc.github.check", return_value=None):
            form = actions.add_form(self.config, str(src))
        self.assertEqual(self.checkboxes(form), ["delete", "project", "repo"])
        self.assertIn("    github  acme/proj", self.labels(form))
        self.toggle(form, "project")
        self.assertNotIn("repo", [f.key for f in form.stops()])  # project and repo exclude each other
        with mock.patch("arc.bender.archive", return_value=[]) as archive, \
                mock.patch("arc.github.archive") as gh_archive, quiet():
            rec = actions.run_add(self.config, form, self.progress)
        archive.assert_called_once_with("acme-proj", rec["id"], self.archive_dir / rec["archive_path"], None)
        gh_archive.assert_not_called()
        self.assertEqual(self.events(), ["add", "project_archived"])

    def test_add_bender_note(self):
        src = self.make_project()
        with mock.patch("arc.bender.check", return_value="bender is not installed"), \
                mock.patch("arc.github.check", return_value=None):
            form = actions.add_form(self.config, str(src))
        self.assertEqual(self.checkboxes(form), ["delete", "repo"])
        self.assertIn("note: bender project acme-proj found, but bender is not installed; not archiving it",
                      self.labels(form))

    # restore

    def test_restore_defaults(self):
        src, rec = self.archive()
        history.append(self.archive_dir, {"event": "repo_archived", "id": rec["id"], "repo": "acme/proj"})
        (self.work / "proj").rename(self.work / "moved")
        form = actions.restore_form(self.config, rec)
        self.assertIn("GitHub repo of the archive: acme/proj", self.labels(form))
        self.assertEqual(form.handle_key(CTRL_S), SUBMIT)
        self.assertEqual(actions.restore_args(form), {"to": None, "force": False, "restore_repo_step": False,
                                                      "name": None, "visibility": None})
        self.assertEqual(actions.command_line(form), f"arc restore {rec['id']} --no-restore-repo")
        with mock.patch("arc.github.status") as status, mock.patch("sys.stdin", io.StringIO()) as stdin, quiet():
            dest = actions.run_restore(self.config, form, self.progress)
        status.assert_not_called()
        self.assertEqual(stdin.tell(), 0)
        self.assertEqual(dest, src)
        self.assertTrue((src / "a.txt").exists())

    def test_restore_other_folder_force_and_repo(self):
        _, rec = self.archive()
        form = actions.restore_form(self.config, rec)
        self.assertIn("none recorded", " ".join(self.labels(form)))
        form.focus_key("to")
        form.handle_key("\x15")
        for ch in "/tmp/x":
            form.handle_key(ch)
        self.toggle(form, "force")
        form.focus_key("github")
        form.handle_key(KEY_RIGHT)
        form.focus_key("repo_name")
        for ch in "acme/new":
            form.handle_key(ch)
        form.focus_key("visibility")
        form.handle_key(KEY_RIGHT)
        self.assertEqual(form.handle_key(CTRL_S), SUBMIT)
        self.assertEqual(actions.restore_args(form), {"to": "/tmp/x", "force": True, "restore_repo_step": True,
                                                      "name": "acme/new", "visibility": "public"})
        self.assertEqual(actions.command_line(form), f"arc restore {rec['id']} --to /tmp/x --force --restore-repo "
                                                     "--repo-name acme/new --visibility public")
        with mock.patch("arc.cli.restore_cmd") as restore_cmd:
            actions.run_restore(self.config, form, self.progress)
        restore_cmd.assert_called_once_with(self.config, rec["id"], self.progress, to="/tmp/x", force=True,
                                            restore_repo_step=True, name="acme/new", visibility="public")

    def test_restore_repo_defaults(self):
        _, rec = self.archive()
        form = actions.restore_form(self.config, rec)
        form.focus_key("github")
        form.handle_key(KEY_RIGHT)
        args = actions.restore_args(form)
        self.assertEqual((args["restore_repo_step"], args["name"], args["visibility"]), (True, None, "private"))

    def test_restore_bad_repo_name(self):
        _, rec = self.archive()
        form = actions.restore_form(self.config, rec)
        form.focus_key("github")
        form.handle_key(KEY_RIGHT)
        form.focus_key("repo_name")
        form.handle_key("x")
        self.assertIsNone(form.handle_key(CTRL_S))
        self.assertEqual(form.errors, {"repo_name": "the name must be owner/name"})

    def test_restore_repo_name_ignored_when_skipped(self):
        _, rec = self.archive()
        form = actions.restore_form(self.config, rec)
        form.focus_key("github")
        form.handle_key(KEY_RIGHT)
        form.focus_key("repo_name")
        form.handle_key("x")
        form.focus_key("github")
        form.handle_key(KEY_RIGHT)
        self.assertEqual(form.handle_key(CTRL_S), SUBMIT)
        self.assertIsNone(actions.restore_args(form)["name"])
