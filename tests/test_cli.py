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
        self.assertEqual((code, err), (0, ""))  # stderr is not a TTY here: no progress output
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
        self.assertEqual((code, err), (0, ""))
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

    def test_human_size(self):
        self.assertEqual(cli.human_size(500), "500 B")
        self.assertEqual(cli.human_size(1536), "1.5 KB")
        self.assertEqual(cli.human_size(5 * 1024**3), "5.0 GB")
