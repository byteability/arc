import contextlib
import io
import os
import tarfile
from unittest import mock

from arc import cli, history
from arc.bender import BenderError
from arc.github import GitHubError
from helpers import TempEnvCase


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


class CliTests(TempEnvCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def setUp(self):
        super().setUp()
        os.environ["ARCHIVE_DIR"] = str(self.archive_dir)

    def test_end_to_end(self):
        src = self.make_source("ClientX")
        code, out, err = self.run_cli("add", str(src), "--delete")
        self.assertEqual(code, 0)
        self.assertNotIn("arc:", err)  # stderr is not a TTY here: no progress output
        self.assertEqual(out.count("\n"), 2)  # id + path, "deleted ..."
        archive_id = out.split()[0]
        self.assertTrue(archive_id.startswith("ClientX-"))
        self.assertFalse(src.exists())

        code, out, _ = self.run_cli("list", "--limit", "5")
        self.assertEqual(code, 0)
        self.assertIn(archive_id, out)
        self.assertIn("[deleted]", out)

        code, out, _ = self.run_cli("search", "clientx")
        self.assertEqual((code, out.count("\n")), (0, 1))
        code, out, _ = self.run_cli("search", "nomatch")
        self.assertEqual((code, out), (0, ""))

        code, out, _ = self.run_cli("restore", archive_id)
        self.assertEqual(code, 0)
        self.assertTrue((src / "a.txt").exists())

        code, _, err = self.run_cli("restore", archive_id)
        self.assertEqual(code, 1)
        self.assertIn("arc: error:", err)
        self.assertIn("--force", err)

    def test_error_starts_on_own_line_after_progress(self):
        src = self.make_source()
        out, err = io.StringIO(), FakeTTY()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(tarfile.TarFile, "addfile", side_effect=OSError("disk full")):
            code = cli.main(["add", str(src)])
        self.assertEqual(code, 1)
        self.assertIn("compressing", err.getvalue())
        self.assertIn("\narc: error: disk full", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def make_clone(self, name="proj"):
        src = self.make_source(name)
        (src / ".git").mkdir()
        (src / ".git" / "config").write_text('[remote "origin"]\n\turl = git@github.com:acme/proj.git\n')
        return src

    def run_tty(self, *argv, answer="y\n", reason=None, archive_error=None, stdin_tty=True):
        """Run on fake terminals with gh mocked. Returns (code, stdout, stderr, check mock, archive mock)."""
        out, err = io.StringIO(), FakeTTY()
        stdin = FakeTTY(answer) if stdin_tty else io.StringIO(answer)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", stdin), \
                mock.patch("arc.github.check", return_value=reason) as check, \
                mock.patch("arc.github.archive", side_effect=archive_error) as archive:
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue(), check, archive

    def events(self):
        return [(r["event"], r.get("repo")) for r in history.read(self.archive_dir)]

    def test_cancel_answer_archives_nothing(self):
        src = self.make_clone()
        code, out, err, _, archive = self.run_tty("add", str(src), "--delete", answer="c\n")
        self.assertEqual(code, 130)
        self.assertEqual(out, "")
        self.assertTrue(err.endswith("[y/N/c] arc: user canceled: nothing was archived\n"))
        archive.assert_not_called()
        self.assertTrue(src.exists())
        self.assertEqual(self.events(), [])

    def test_ctrl_c_at_prompt(self):
        src = self.make_clone()
        with mock.patch.object(FakeTTY, "readline", side_effect=KeyboardInterrupt):
            code, out, err, _, _ = self.run_tty("add", str(src))
        self.assertEqual(code, 130)
        self.assertTrue(err.endswith("[y/N/c] \narc: user canceled: nothing was archived\n"))
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.events(), [])

    def test_ctrl_c_while_archiving(self):
        src = self.make_source()
        with mock.patch.object(tarfile.TarFile, "addfile", side_effect=KeyboardInterrupt):
            code, out, err = self.run_cli("add", str(src))
        self.assertEqual((code, out, err), (130, "", "arc: user canceled\n"))
        self.assertEqual(self.events(), [])

    def test_ctrl_c_while_archiving_repo(self):
        src = self.make_clone()
        code, out, err, _, _ = self.run_tty("add", str(src), archive_error=KeyboardInterrupt)
        self.assertEqual(code, 130)
        self.assertIn(f"arc: user canceled: archived to {out.split()[1]}, but archiving GitHub repo acme/proj "
                      "was stopped\n", err)
        self.assertEqual(self.events(), [("add", None)])

    def test_repo_yes(self):
        src = self.make_clone()
        code, out, err, _, archive = self.run_tty("add", str(src), "--delete", answer="YES\n")
        self.assertEqual(code, 0)
        self.assertTrue(err.startswith("Archive GitHub repo acme/proj as well? [y/N/c] "))
        archive.assert_called_once_with("acme/proj")
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[1].startswith("deleted "))
        self.assertEqual(lines[2], "archived GitHub repo acme/proj")
        self.assertEqual(self.events(), [("add", None), ("repo_archived", "acme/proj")])
        records = list(history.read(self.archive_dir))
        self.assertEqual(records[1]["id"], records[0]["id"])
        self.assertFalse(src.exists())

    def test_repo_no_answers(self):
        for i, answer in enumerate(("\n", "n\n", "maybe\n", "")):  # "" is end of input
            with self.subTest(answer=answer):
                src = self.make_clone(f"c{i}")
                code, out, err, _, archive = self.run_tty("add", str(src), "--delete", answer=answer)
                self.assertEqual(code, 0)
                self.assertIn("Archive GitHub repo acme/proj", err)
                archive.assert_not_called()
                self.assertNotIn("archived GitHub repo", out)
                self.assertNotIn("repo_archived", [e for e, _ in self.events()])

    def test_repo_not_interactive(self):
        src = self.make_clone()
        with mock.patch("arc.github.check") as check, mock.patch("arc.github.archive") as archive:
            code, out, err = self.run_cli("add", str(src))
        self.assertEqual((code, err, out.count("\n")), (0, "", 1))
        check.assert_not_called()
        archive.assert_not_called()

    def test_repo_stdin_not_tty(self):
        code, _, err, check, archive = self.run_tty("add", str(self.make_clone()), stdin_tty=False)
        self.assertEqual(code, 0)
        self.assertNotIn("GitHub", err)
        check.assert_not_called()
        archive.assert_not_called()

    def test_repo_skip_note(self):
        code, out, err, _, archive = self.run_tty("add", str(self.make_clone()), reason="it is already archived")
        self.assertEqual(code, 0)
        self.assertTrue(err.startswith(
            "arc: note: GitHub repo acme/proj found, but it is already archived; not archiving it\n"))
        self.assertNotIn("[y/N]", err)
        archive.assert_not_called()
        self.assertEqual(out.count("\n"), 1)

    def test_no_repo_no_prompt(self):
        code, _, err, check, _ = self.run_tty("add", str(self.make_source()))
        self.assertEqual(code, 0)
        self.assertNotIn("GitHub", err)
        check.assert_not_called()

    def test_invalid_source_no_prompt(self):
        link = self.work / "link"
        link.symlink_to(self.make_clone())
        code, _, err, check, _ = self.run_tty("add", str(link))
        self.assertEqual(code, 1)
        self.assertNotIn("GitHub", err)
        check.assert_not_called()

    def test_repo_not_archived_when_local_archive_fails(self):
        src = self.make_clone()
        with mock.patch.object(tarfile.TarFile, "addfile", side_effect=OSError("disk full")):
            code, _, _, _, archive = self.run_tty("add", str(src))
        self.assertEqual(code, 1)
        archive.assert_not_called()

    def test_repo_not_archived_when_delete_fails(self):
        src = self.make_clone()
        with mock.patch("arc.archiver.shutil.rmtree", side_effect=OSError("denied")):
            code, _, _, _, archive = self.run_tty("add", str(src), "--delete")
        self.assertEqual(code, 1)
        archive.assert_not_called()
        self.assertEqual([e for e, _ in self.events()], ["add", "delete_failed"])

    def test_repo_archive_fails(self):
        src = self.make_clone()
        code, out, err, _, _ = self.run_tty("add", str(src), archive_error=GitHubError("HTTP 403"))
        self.assertEqual(code, 1)
        archive_path = out.split()[1]
        self.assertTrue(os.path.exists(archive_path))
        self.assertIn(f"arc: error: archived to {archive_path} but archiving GitHub repo acme/proj failed: HTTP 403", err)
        self.assertEqual(self.events(), [("add", None)])

    def make_project(self, name="proj", slug="acme-proj"):
        src = self.make_clone(name)
        (src / ".bender").mkdir()
        (src / ".bender" / "project.yaml").write_text(f"slug: {slug}\n")
        return src

    def run_bender(self, *argv, answer="y\n", reason=None, warnings=(), error=None,
                   resources=("github  acme/proj  https://github.com/acme/proj",), show_error=None):
        with mock.patch("arc.bender.check", return_value=reason), \
                mock.patch("arc.bender.resources", return_value=list(resources), side_effect=show_error), \
                mock.patch("arc.bender.archive", return_value=list(warnings), side_effect=error) as archive:
            code, out, err, _, gh_archive = self.run_tty(*argv, answer=answer)
        return code, out, err, archive, gh_archive

    def test_project_yes(self):
        src = self.make_project()
        code, out, err, archive, gh_archive = self.run_bender("add", str(src), "--delete", warnings=["no Jira"])
        self.assertEqual(code, 0)
        self.assertTrue(err.startswith(
            "bender project acme-proj has these resources:\n"
            "  github  acme/proj  https://github.com/acme/proj\n"
            "Archive bender project acme-proj and these resources as well? [y/N/c] "))
        self.assertNotIn("Archive GitHub repo", err)
        self.assertIn("arc: warning: bender: no Jira", err)
        gh_archive.assert_not_called()
        rec = next(history.read(self.archive_dir))
        archive.assert_called_once_with("acme-proj", rec["id"], self.archive_dir / rec["archive_path"], str(src))
        self.assertEqual(out.splitlines()[-1], "archived bender project acme-proj")
        records = list(history.read(self.archive_dir))
        self.assertEqual([(r["event"], r.get("project")) for r in records], [("add", None), ("project_archived", "acme-proj")])
        self.assertEqual(records[1]["id"], rec["id"])

    def test_project_kept_source_not_removed(self):
        _, _, _, archive, _ = self.run_bender("add", str(self.make_project()))
        self.assertIsNone(archive.call_args.args[3])

    def test_project_no_falls_back_to_repo(self):
        code, _, err, archive, gh_archive = self.run_bender("add", str(self.make_project()), answer="n\ny\n")
        self.assertEqual(code, 0)
        self.assertIn("Archive GitHub repo acme/proj as well? [y/N/c] ", err)
        archive.assert_not_called()
        gh_archive.assert_called_once_with("acme/proj")

    def test_project_bender_missing(self):
        code, _, err, archive, _ = self.run_bender("add", str(self.make_project()), reason="bender is not installed",
                                                   answer="n\n")
        self.assertEqual(code, 0)
        self.assertIn("arc: note: bender project acme-proj found, but bender is not installed; not archiving it\n", err)
        archive.assert_not_called()

    def test_project_no_resources(self):
        code, _, err, archive, _ = self.run_bender("add", str(self.make_project()), resources=())
        self.assertEqual(code, 0)
        self.assertIn("bender project acme-proj has these resources:\n  (none)\n", err)
        archive.assert_called_once()

    def test_project_show_fails(self):
        code, _, err, archive, gh_archive = self.run_bender("add", str(self.make_project()), answer="y\n",
                                                            show_error=BenderError("git pull failed"))
        self.assertEqual(code, 0)
        self.assertIn("arc: note: bender project acme-proj found, but bender could not show it (git pull failed); "
                      "not archiving it\n", err)
        self.assertNotIn("Archive bender project", err)
        archive.assert_not_called()
        gh_archive.assert_called_once_with("acme/proj")

    def test_project_not_interactive(self):
        with mock.patch("arc.bender.archive") as archive:
            code, _, err = self.run_cli("add", str(self.make_project()))
        self.assertEqual(code, 0)
        self.assertNotIn("arc:", err)
        archive.assert_not_called()

    def test_project_option_records_and_asks_nothing(self):
        src = self.make_project()
        code, out, err, archive, gh_archive = self.run_bender("add", str(src), "--delete", "--project", "acme-proj")
        self.assertEqual(code, 0)
        self.assertNotIn("[y/N]", err)
        archive.assert_not_called()
        gh_archive.assert_not_called()
        [rec] = history.read(self.archive_dir)
        self.assertEqual((rec["event"], rec["project"], rec["source_deleted"]), ("add", "acme-proj", True))
        self.assertNotIn("archived bender project", out)

    def test_no_project_field_without_option(self):
        self.run_cli("add", str(self.make_source()))
        [rec] = history.read(self.archive_dir)
        self.assertNotIn("project", rec)

    def test_project_archive_fails(self):
        code, out, err, _, _ = self.run_bender("add", str(self.make_project()), error=BenderError("no project"))
        self.assertEqual(code, 1)
        archive_path = out.split()[1]
        self.assertTrue(os.path.exists(archive_path))
        self.assertIn(f"arc: error: archived to {archive_path} but archiving bender project acme-proj failed: no project", err)
        self.assertEqual([e for e, _ in self.events()], ["add"])

    def test_empty_list(self):
        self.assertEqual(self.run_cli("list"), (0, "", ""))

    def test_config_error_exit_2(self):
        del os.environ["ARCHIVE_DIR"]
        code, _, err = self.run_cli("list")
        self.assertEqual(code, 2)
        self.assertIn("ARCHIVE_DIR", err)

    def test_archive_dir_flag(self):
        other = self.root / "other"
        other.mkdir()
        src = self.make_source()
        code, out, _ = self.run_cli("add", str(src), "--archive-dir", str(other))
        self.assertEqual(code, 0)
        self.assertIn(str(other), out)

    def test_operational_error_exit_1(self):
        code, _, err = self.run_cli("add", str(self.work / "missing"))
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err)

    def test_usage_error_exit_2(self):
        self.assertEqual(self.run_cli("bogus")[0], 2)

    def test_tui_needs_terminal(self):
        with mock.patch("arc.tui.run") as run:
            code, _, err = self.run_cli("tui")
        self.assertEqual((code, err), (2, "arc: error: arc tui needs a terminal\n"))
        run.assert_not_called()

    def test_tui_on_terminal(self):
        with mock.patch("arc.cli.interactive", return_value=True), mock.patch("arc.tui.run") as run:
            code, _, _ = self.run_cli("tui")
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.args[0].archive_dir, self.archive_dir)

    def test_tui_config_error(self):
        del os.environ["ARCHIVE_DIR"]
        with mock.patch("arc.cli.interactive", return_value=True), mock.patch("arc.tui.run") as run:
            code, _, err = self.run_cli("tui")
        self.assertEqual(code, 2)
        self.assertIn("ARCHIVE_DIR is not set", err)
        run.assert_not_called()

    def test_tui_without_curses(self):
        with mock.patch("arc.cli.interactive", return_value=True), mock.patch.dict("sys.modules", {"curses": None}):
            code, _, err = self.run_cli("tui")
        self.assertEqual((code, err), (1, "arc: error: arc tui needs the curses module (not available on this platform)\n"))

    def test_tui_ctrl_c(self):
        with mock.patch("arc.cli.interactive", return_value=True), \
                mock.patch("arc.tui.run", side_effect=KeyboardInterrupt):
            code, _, err = self.run_cli("tui")
        self.assertEqual((code, err), (130, "arc: user canceled\n"))

    def test_human_size(self):
        self.assertEqual(cli.human_size(500), "500 B")
        self.assertEqual(cli.human_size(1536), "1.5 KB")
        self.assertEqual(cli.human_size(5 * 1024**3), "5.0 GB")


class RestoreTtyTests(TempEnvCase):
    """arc restore on fake terminals, with gh and git mocked."""

    run_cli, events = CliTests.run_cli, CliTests.events

    def setUp(self):
        super().setUp()
        os.environ["ARCHIVE_DIR"] = str(self.archive_dir)

    def archived(self, clone=True, repo="acme/proj", origin="git@github.com:acme/proj.git", name="proj"):
        src = self.make_source(name)
        if clone:
            (src / ".git").mkdir()
            (src / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {origin}\n' if origin else "[core]\n")
        code, out, _ = self.run_cli("add", str(src), "--delete")
        self.assertEqual(code, 0)
        archive_id = out.split()[0]
        if repo:
            history.append(self.archive_dir, {"event": "repo_archived", "id": archive_id, "repo": repo})
        return src, archive_id

    def restore(self, *argv, answer="\n", state=("archived", None), which="/usr/bin/tool", login="octo",
                unarchive=None, create=None, push=None, stdin_tty=True):
        out, err = io.StringIO(), FakeTTY()
        stdin = FakeTTY(answer) if stdin_tty else io.StringIO(answer)
        self.gh = {}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", stdin), \
                mock.patch("arc.cli.shutil.which", return_value=which), \
                mock.patch("arc.github.status", return_value=state) as self.gh["status"], \
                mock.patch("arc.github.unarchive", side_effect=unarchive) as self.gh["unarchive"], \
                mock.patch("arc.github.login", return_value=login) as self.gh["login"], \
                mock.patch("arc.github.create", side_effect=create) as self.gh["create"], \
                mock.patch("arc.github.push", side_effect=push) as self.gh["push"]:
            try:
                code = cli.main(["restore", *argv])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def restore_events(self):
        return [e for e in self.events() if e[0] not in ("add", "repo_archived")]

    # restore folder prompt

    def test_folder_default(self):
        src, archive_id = self.archived(clone=False, repo=None)
        code, out, err = self.restore(archive_id, answer="\n")
        self.assertEqual(code, 0)
        self.assertTrue(err.startswith(f"Restore into folder [{src.parent}]: "))
        self.assertEqual(out, f"restored to {src}\n")
        self.assertTrue((src / "a.txt").exists())

    def test_folder_other_with_tilde(self):
        src, archive_id = self.archived(clone=False, repo=None)
        code, out, _ = self.restore(archive_id, answer="~/r\n")
        self.assertEqual(code, 0)
        self.assertEqual(out, f"restored to {self.home / 'r' / 'proj'}\n")
        self.assertFalse(src.exists())

    def test_folder_flag_skips_prompt(self):
        _, archive_id = self.archived(clone=False, repo=None)
        code, out, err = self.restore(archive_id, "--to", str(self.root / "r"), answer="")
        self.assertEqual(code, 0)
        self.assertNotIn("Restore into folder", err)
        self.assertEqual(out, f"restored to {self.root / 'r' / 'proj'}\n")

    def test_folder_cancel(self):
        src, archive_id = self.archived()
        code, out, err = self.restore(archive_id, answer="c\n")
        self.assertEqual((code, out), (130, ""))
        self.assertTrue(err.endswith("arc: user canceled: nothing was restored\n"))
        self.assertFalse(src.exists())
        self.assertEqual(self.restore_events(), [])

    def test_folder_unknown_id(self):
        code, _, err = self.restore("nope-20261110T101530Z")
        self.assertEqual(code, 1)
        self.assertNotIn("Restore into folder", err)

    def test_not_interactive(self):
        src, archive_id = self.archived()
        code, out, err = self.restore(archive_id, answer="y\n", stdin_tty=False)
        self.assertEqual((code, out), (0, f"restored to {src}\n"))
        self.assertNotIn("Restore into folder", err)
        self.assertNotIn("GitHub", err)
        for m in self.gh.values():
            m.assert_not_called()
        self.assertEqual(self.restore_events(), [("restore", None)])

    # unarchive

    def test_unarchive_yes(self):
        src, archive_id = self.archived(origin="git@github.com:acme/renamed.git")
        code, out, err = self.restore(archive_id, answer="\ny\n")
        self.assertEqual(code, 0)
        self.assertIn("Unarchive GitHub repo acme/proj? [y/N/c] ", err)
        self.gh["status"].assert_called_once_with("acme/proj")
        self.gh["unarchive"].assert_called_once_with("acme/proj")
        self.assertEqual(out.splitlines(), [f"restored to {src}", "unarchived GitHub repo acme/proj"])
        self.assertEqual(self.restore_events(), [("restore", None), ("repo_unarchived", "acme/proj")])

    def test_unarchive_default_no(self):
        _, archive_id = self.archived()
        code, out, _ = self.restore(archive_id, answer="\n\n")
        self.assertEqual(code, 0)
        self.gh["unarchive"].assert_not_called()
        self.assertEqual(self.restore_events(), [("restore", None)])

    def test_repo_from_restored_clone(self):
        _, archive_id = self.archived(repo=None)
        self.restore(archive_id, answer="\n\n")
        self.gh["status"].assert_called_once_with("acme/proj")

    def test_notes(self):
        for i, (state, text) in enumerate(((("active", None), "GitHub repo acme/proj is not archived"),
                                           (("no-admin", None), "no admin permission"),
                                           (("error", "gh is not installed"), "gh is not installed"))):
            with self.subTest(state=state):
                _, archive_id = self.archived(name=f"p{i}")
                code, out, err = self.restore(archive_id, "--to", str(self.root / f"r{i}"), state=state)
                self.assertEqual((code, out.count("\n")), (0, 1))
                self.assertIn(f"arc: note: ", err)
                self.assertIn(text, err)
                self.assertNotIn("[y/N/c]", err)
                self.gh["unarchive"].assert_not_called()
                self.gh["create"].assert_not_called()

    def test_unarchive_fails(self):
        src, archive_id = self.archived()
        code, out, err = self.restore(archive_id, answer="\ny\n", unarchive=GitHubError("HTTP 403"))
        self.assertEqual(code, 1)
        self.assertIn(f"arc: error: restored to {src} but unarchiving GitHub repo acme/proj failed: HTTP 403", err)
        self.assertTrue((src / "a.txt").exists())
        self.assertEqual(self.restore_events(), [("restore", None)])

    def test_ctrl_c_at_unarchive_prompt(self):
        src, archive_id = self.archived()
        with mock.patch.object(FakeTTY, "readline", side_effect=["\n", KeyboardInterrupt]):
            code, _, err = self.restore(archive_id)
        self.assertEqual(code, 130)
        self.assertTrue(err.endswith(f"arc: user canceled: restored to {src}; GitHub was not changed\n"))
        self.assertTrue((src / "a.txt").exists())
        self.gh["unarchive"].assert_not_called()

    # create

    def test_create_deleted_repo_defaults(self):
        src, archive_id = self.archived()
        code, out, err = self.restore(archive_id, answer="\ny\n\n\n", state=("missing", None))
        self.assertEqual(code, 0)
        self.assertIn("arc: note: GitHub repo acme/proj does not exist\n", err)
        self.assertIn(f"Create a GitHub repo for {src} and push it? [y/N/c] GitHub repo [acme/proj]: "
                      "Visibility (private/public) [private]: ", err)
        self.gh["create"].assert_called_once_with("acme/proj", "private")
        self.gh["push"].assert_called_once_with(src, "acme/proj")
        self.gh["login"].assert_not_called()
        self.assertEqual(out.splitlines()[-1], "created GitHub repo acme/proj")
        self.assertEqual(self.restore_events(), [("restore", None), ("repo_created", "acme/proj")])
        self.assertEqual(list(history.read(self.archive_dir))[-1]["visibility"], "private")

    def test_create_clone_without_origin(self):
        src, archive_id = self.archived(repo=None, origin=None)
        code, out, err = self.restore(archive_id, answer="\ny\nproj\nacme/new\nsecret\nPublic\n")
        self.assertEqual(code, 0)
        self.gh["status"].assert_not_called()
        self.assertIn("GitHub repo [octo/proj]: arc: the name must be owner/name\n", err)
        self.assertIn("arc: the visibility must be private or public\n", err)
        self.gh["create"].assert_called_once_with("acme/new", "public")
        self.assertEqual(out.splitlines()[-1], "created GitHub repo acme/new")

    def test_create_no_answer(self):
        _, archive_id = self.archived(repo=None, origin=None)
        code, _, _ = self.restore(archive_id, answer="\n\n")
        self.assertEqual(code, 0)
        self.gh["create"].assert_not_called()
        self.gh["push"].assert_not_called()

    def test_create_cancel_at_visibility(self):
        src, archive_id = self.archived()
        code, _, err = self.restore(archive_id, answer="\ny\n\ncancel\n", state=("missing", None))
        self.assertEqual(code, 130)
        self.assertTrue(err.endswith(f"arc: user canceled: restored to {src}; GitHub was not changed\n"))
        self.gh["create"].assert_not_called()

    def test_no_create_prompt(self):
        cases = (({"clone": False}, ("missing", None), "/usr/bin/tool", "does not exist"),
                 ({}, ("missing", None), None, "git is not installed"),
                 ({"repo": None, "origin": None}, None, None, "gh is not installed"),
                 ({"repo": None, "origin": "git@gitlab.com:acme/proj.git"}, None, "/usr/bin/tool", None))
        for i, (kwargs, state, which, text) in enumerate(cases):
            with self.subTest(text=text):
                _, archive_id = self.archived(**kwargs, name=f"p{i}")
                code, _, err = self.restore(archive_id, "--to", str(self.root / f"r{i}"), answer="y\n",
                                            state=state, which=which)
                self.assertEqual(code, 0)
                self.assertNotIn("[y/N/c]", err)
                if text:
                    self.assertIn(text, err)
                else:
                    self.assertNotIn("arc:", err)
                    self.gh["status"].assert_not_called()
                self.gh["create"].assert_not_called()

    def test_create_fails(self):
        src, archive_id = self.archived()
        code, _, err = self.restore(archive_id, answer="\ny\n\n\n", state=("missing", None),
                                    create=GitHubError("name already exists"))
        self.assertEqual(code, 1)
        self.assertIn(f"arc: error: restored to {src} but creating GitHub repo acme/proj failed: name already exists",
                      err)
        self.gh["push"].assert_not_called()
        self.assertEqual(self.restore_events(), [("restore", None)])

    def test_push_fails(self):
        src, archive_id = self.archived()
        code, _, err = self.restore(archive_id, answer="\ny\n\n\n", state=("missing", None),
                                    push=GitHubError("Permission denied"))
        self.assertEqual(code, 1)
        self.assertIn("arc: error: created GitHub repo acme/proj, but the push failed: Permission denied; "
                      f"to push again, run: git -C {src} push -u origin --all", err)
        self.assertEqual(self.restore_events(), [("restore", None), ("repo_created", "acme/proj")])

    # --restore-repo / --no-restore-repo

    def flag_restore(self, archive_id, *argv, **kwargs):
        """Restore with no terminal on stdin, or on a terminal with no answers, so a question would fail."""
        kwargs.setdefault("answer", "")
        return self.restore(archive_id, "--to", str(self.root / "r"), *argv, **kwargs)

    def test_flag_unarchive_in_script(self):
        src, archive_id = self.archived()
        dest = self.root / "r" / "proj"
        code, out, err = self.flag_restore(archive_id, "--restore-repo", stdin_tty=False)
        self.assertEqual(code, 0)
        self.assertNotIn("arc:", err)
        self.gh["unarchive"].assert_called_once_with("acme/proj")
        self.assertEqual(out.splitlines(), [f"restored to {dest}", "unarchived GitHub repo acme/proj"])
        self.assertEqual(self.restore_events(), [("restore", None), ("repo_unarchived", "acme/proj")])

    def test_flag_create_in_script(self):
        _, archive_id = self.archived(repo=None, origin=None)
        dest = self.root / "r" / "proj"
        code, out, err = self.flag_restore(archive_id, "--restore-repo", "--repo-name", "acme/new",
                                           "--visibility", "public", stdin_tty=False)
        self.assertEqual(code, 0)
        self.assertNotIn("arc:", err)
        self.gh["login"].assert_not_called()
        self.gh["create"].assert_called_once_with("acme/new", "public")
        self.gh["push"].assert_called_once_with(dest, "acme/new")
        self.assertEqual(out.splitlines()[-1], "created GitHub repo acme/new")
        self.assertEqual(self.restore_events(), [("restore", None), ("repo_created", "acme/new")])
        self.assertEqual(list(history.read(self.archive_dir))[-1]["visibility"], "public")

    def test_flag_create_defaults(self):
        for i, (kwargs, state, expected) in enumerate((({}, ("missing", None), "acme/proj"),
                                                       ({"repo": None, "origin": None}, None, "octo/p1"))):
            with self.subTest(expected=expected):
                _, archive_id = self.archived(**kwargs, name=f"p{i}")
                code, _, err = self.restore(archive_id, "--to", str(self.root / f"r{i}"), "--restore-repo",
                                            answer="", state=state)
                self.assertEqual(code, 0)
                self.assertNotIn("[y/N/c]", err)
                self.assertNotIn("GitHub repo [", err)
                self.gh["create"].assert_called_once_with(expected, "private")

    def test_flag_no_questions_on_terminal(self):
        for flag in ("--restore-repo", "--no-restore-repo"):
            with self.subTest(flag=flag):
                _, archive_id = self.archived(name=flag.strip("-"))
                with mock.patch.object(FakeTTY, "readline", side_effect=AssertionError("question asked")):
                    code, _, err = self.restore(archive_id, "--to", str(self.root / flag.strip("-")), flag)
                self.assertEqual(code, 0)
                self.assertNotIn("[y/N/c]", err)

    def test_no_restore_repo_skips_step(self):
        _, archive_id = self.archived()
        code, out, err = self.flag_restore(archive_id, "--no-restore-repo")
        self.assertEqual((code, out.count("\n")), (0, 1))
        self.assertNotIn("arc:", err)
        for m in self.gh.values():
            m.assert_not_called()
        self.assertEqual(self.restore_events(), [("restore", None)])

    def test_flag_cannot_restore_repo(self):
        dest = lambda i: self.root / f"r{i}" / f"p{i}"
        cases = (({}, ("no-admin", None), "/usr/bin/tool",
                  "GitHub repo acme/proj is archived, but you have no admin permission to unarchive it"),
                 ({}, ("error", "gh is not installed"), "/usr/bin/tool",
                  "GitHub repo acme/proj found, but gh is not installed"),
                 ({"clone": False}, ("missing", None), "/usr/bin/tool",
                  "GitHub repo acme/proj does not exist and {dest} is not a git clone"),
                 ({"clone": False, "repo": None}, None, "/usr/bin/tool",
                  "no GitHub repo was found and {dest} is not a git clone without origin"),
                 ({"repo": None, "origin": "git@gitlab.com:acme/proj.git"}, None, "/usr/bin/tool",
                  "no GitHub repo was found and {dest} is not a git clone without origin"),
                 ({"repo": None, "origin": None}, None, None, "gh is not installed; not creating a GitHub repo"),
                 ({}, ("missing", None), None, "git is not installed; not creating a GitHub repo"))
        for i, (kwargs, state, which, text) in enumerate(cases):
            with self.subTest(text=text):
                _, archive_id = self.archived(**kwargs, name=f"p{i}")
                code, out, err = self.restore(archive_id, "--to", str(self.root / f"r{i}"), "--restore-repo",
                                              answer="", state=state, which=which)
                self.assertEqual((code, out), (1, f"restored to {dest(i)}\n"))
                self.assertIn(f"arc: error: restored to {dest(i)} but ", err)
                self.assertIn(text.format(dest=dest(i)), err)
                self.assertTrue((dest(i) / "a.txt").exists())
                self.gh["unarchive"].assert_not_called()
                self.gh["create"].assert_not_called()
                self.assertEqual([r["event"] for r in history.read(self.archive_dir) if r["id"] == archive_id
                                  and r["event"] not in ("add", "repo_archived")], ["restore"])

    def test_flag_repo_active(self):
        _, archive_id = self.archived()
        code, _, err = self.flag_restore(archive_id, "--restore-repo", state=("active", None))
        self.assertEqual(code, 0)
        self.assertIn("arc: note: GitHub repo acme/proj is not archived\n", err)
        self.gh["unarchive"].assert_not_called()

    def test_flag_bad_options(self):
        _, archive_id = self.archived(name="bad")
        for argv, text in ((("--repo-name", "acme/new"), "--repo-name and --visibility need --restore-repo"),
                           (("--visibility", "public"), "--repo-name and --visibility need --restore-repo"),
                           (("--no-restore-repo", "--visibility", "public"),
                            "--repo-name and --visibility need --restore-repo"),
                           (("--restore-repo", "--repo-name", "new"), "--repo-name must be owner/name"),
                           (("--restore-repo", "--visibility", "secret"), "invalid choice")):
            with self.subTest(argv=argv):
                code, out, err = self.flag_restore(archive_id, *argv, stdin_tty=False)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(text, err)
                self.assertFalse((self.root / "r" / "bad").exists())
                for m in self.gh.values():
                    m.assert_not_called()
