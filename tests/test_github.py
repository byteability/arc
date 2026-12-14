import shutil
import subprocess
import unittest
from unittest import mock

from arc import github
from arc.github import GitHubError
from helpers import TempEnvCase


def done(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(["gh"], returncode, stdout, stderr)


class DetectTests(TempEnvCase):
    def clone(self, url, remote="origin", name="proj"):
        src = self.make_source(name)
        (src / ".git").mkdir()
        (src / ".git" / "config").write_text(
            f'[core]\n\tbare = false\n[remote "{remote}"]\n\turl = {url}\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n'
            '[branch "main"]\n\tremote = origin\n')
        return src

    def test_url_forms(self):
        for i, url in enumerate(("git@github.com:acme/proj.git", "ssh://git@github.com/acme/proj.git",
                                 "https://github.com/acme/proj", "https://me@GitHub.com/acme/proj.git/")):
            with self.subTest(url=url):
                self.assertEqual(github.detect(self.clone(url, name=f"c{i}")), "acme/proj")

    def test_no_repo(self):
        for i, url in enumerate(("git@gitlab.com:acme/proj.git", "github-work:acme/proj.git", "https://github.com/acme",
                                 "git@github.com:-x/proj.git", "https://github.com/acme/proj/extra")):
            with self.subTest(url=url):
                self.assertIsNone(github.detect(self.clone(url, name=f"c{i}")))

    def test_no_origin_remote(self):
        self.assertIsNone(github.detect(self.clone("git@github.com:acme/proj.git", remote="upstream")))

    def test_no_git_dir(self):
        self.assertIsNone(github.detect(self.make_source()))

    def test_git_is_a_file(self):
        src = self.make_source()
        (src / ".git").write_text("gitdir: ../elsewhere\n")
        self.assertIsNone(github.detect(src))

    def test_subfolder_of_clone(self):
        self.assertIsNone(github.detect(self.clone("git@github.com:acme/proj.git") / "sub"))

    def test_unreadable_config(self):
        src = self.make_source()
        (src / ".git").mkdir()
        self.assertIsNone(github.detect(src))  # config missing
        (src / ".git" / "config").write_bytes(b"\xff\xfe")
        self.assertIsNone(github.detect(src))


class GhTests(TempEnvCase):
    def check(self, result=None, which="/usr/bin/gh", side_effect=None):
        with mock.patch("arc.github.shutil.which", return_value=which), \
                mock.patch("arc.github.subprocess.run", return_value=result, side_effect=side_effect) as run:
            return github.check("acme/proj"), run

    def test_check_ok(self):
        reason, run = self.check(done(stdout='{"isArchived": false, "viewerCanAdminister": true}'))
        self.assertIsNone(reason)
        self.assertEqual(run.call_args.args[0],
                         ["gh", "repo", "view", "acme/proj", "--json", "isArchived,viewerCanAdminister"])
        self.assertEqual(run.call_args.kwargs["timeout"], 10)

    def test_check_gh_missing(self):
        reason, run = self.check(which=None)
        self.assertIn("not installed", reason)
        run.assert_not_called()

    def test_check_gh_fails(self):
        reason, _ = self.check(done(1, stderr="To get started with GitHub CLI, please run:  gh auth login\nmore\n"))
        self.assertIn("gh auth login", reason)
        self.assertNotIn("more", reason)

    def test_check_timeout(self):
        reason, _ = self.check(side_effect=subprocess.TimeoutExpired("gh", 10))
        self.assertIn("timed out", reason)

    def test_check_bad_json(self):
        self.assertIsNotNone(self.check(done(stdout="not json"))[0])

    def test_check_already_archived(self):
        reason, _ = self.check(done(stdout='{"isArchived": true, "viewerCanAdminister": true}'))
        self.assertIn("already archived", reason)

    def test_check_no_admin(self):
        reason, _ = self.check(done(stdout='{"isArchived": false, "viewerCanAdminister": false}'))
        self.assertIn("no admin permission", reason)

    def test_archive_ok(self):
        with mock.patch("arc.github.subprocess.run", return_value=done()) as run:
            github.archive("acme/proj")
        self.assertEqual(run.call_args.args[0], ["gh", "repo", "archive", "acme/proj", "--yes"])
        self.assertEqual(run.call_args.kwargs["timeout"], 30)
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_archive_failures(self):
        for kwargs, text in (({"return_value": done(1, stderr="HTTP 403: Must have admin rights\n")}, "HTTP 403"),
                             ({"return_value": done(2)}, "status 2"),
                             ({"side_effect": subprocess.TimeoutExpired("gh", 30)}, "timed out"),
                             ({"side_effect": FileNotFoundError("gh")}, "gh")):
            with self.subTest(text=text), mock.patch("arc.github.subprocess.run", **kwargs):
                with self.assertRaisesRegex(GitHubError, text):
                    github.archive("acme/proj")


class RestoreGhTests(TempEnvCase):
    def status(self, result=None, which="/usr/bin/gh"):
        with mock.patch("arc.github.shutil.which", return_value=which), \
                mock.patch("arc.github.subprocess.run", return_value=result):
            return github.status("acme/proj")

    def test_status_states(self):
        for stdout, state in (('{"isArchived": true, "viewerCanAdminister": true}', "archived"),
                              ('{"isArchived": true, "viewerCanAdminister": false}', "no-admin"),
                              ('{"isArchived": false, "viewerCanAdminister": false}', "active"),
                              ('{"isArchived": false, "viewerCanAdminister": true}', "active")):
            with self.subTest(state=state):
                self.assertEqual(self.status(done(stdout=stdout)), (state, None))

    def test_status_missing(self):
        stderr = "GraphQL: Could not resolve to a Repository with the name 'acme/proj'. (repository)\n"
        self.assertEqual(self.status(done(1, stderr=stderr)), ("missing", None))

    def test_status_errors(self):
        self.assertEqual(self.status(which=None), ("error", "gh is not installed"))
        state, reason = self.status(done(1, stderr="error connecting to api.github.com\n"))
        self.assertEqual(state, "error")
        self.assertIn("error connecting", reason)
        self.assertEqual(self.status(done(stdout="not json"))[0], "error")

    def test_gh_commands(self):
        for call, args, timeout in ((lambda: github.unarchive("acme/proj"), ["repo", "unarchive", "acme/proj", "--yes"], 30),
                                    (lambda: github.create("acme/proj", "private"), ["repo", "create", "acme/proj", "--private"], 30),
                                    (lambda: github.create("acme/proj", "public"), ["repo", "create", "acme/proj", "--public"], 30),
                                    (github.login, ["api", "user", "--jq", ".login"], 10)):
            with self.subTest(args=args), mock.patch("arc.github.subprocess.run", return_value=done(stdout="octo\n")) as run:
                call()
                self.assertEqual(run.call_args.args[0], ["gh", *args])
                self.assertEqual(run.call_args.kwargs["timeout"], timeout)
        with mock.patch("arc.github.subprocess.run", return_value=done(stdout="octo\n")):
            self.assertEqual(github.login(), "octo")

    def test_valid_name(self):
        for name in ("acme/proj", "a-1/p.r_o-j"):
            self.assertTrue(github.valid_name(name), name)
        for name in ("proj", "acme/", "/proj", "acme/proj/x", "-acme/proj", "acme/..", "acme/pr oj", ""):
            self.assertFalse(github.valid_name(name), name)

    def clone(self, url=None):
        self.count = getattr(self, "count", 0) + 1
        src = self.make_source(f"proj{self.count}")
        (src / ".git").mkdir()
        (src / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {url}\n' if url else "[core]\n")
        return src

    def test_remote_url_follows_old_origin(self):
        self.assertEqual(github.remote_url(self.clone("git@github.com:acme/old.git"), "acme/new"),
                         "git@github.com:acme/new.git")
        self.assertEqual(github.remote_url(self.clone("https://github.com/acme/old.git"), "acme/new"),
                         "https://github.com/acme/new.git")

    def test_remote_url_without_origin_uses_gh_protocol(self):
        src = self.clone()
        for result, url in ((done(stdout="ssh\n"), "git@github.com:acme/new.git"),
                            (done(stdout="https\n"), "https://github.com/acme/new.git"),
                            (done(1), "https://github.com/acme/new.git")):
            with self.subTest(url=url), mock.patch("arc.github.subprocess.run", return_value=result):
                self.assertEqual(github.remote_url(src, "acme/new"), url)

    def test_push_commands(self):
        for origin, verb in (("git@github.com:acme/old.git", "set-url"), (None, "add")):
            src = self.clone(origin)
            with self.subTest(verb=verb), \
                    mock.patch("arc.github.subprocess.run", return_value=done(stdout="ssh\n")) as run:
                github.push(src, "acme/new")
            git_calls = [c.args[0][3:] for c in run.call_args_list if c.args[0][0] == "git"]
            self.assertEqual(git_calls, [["remote", verb, "origin", "git@github.com:acme/new.git"],
                                         ["push", "-u", "origin", "--all"], ["push", "origin", "--tags"]])

    def test_push_failure(self):
        with mock.patch("arc.github.subprocess.run", return_value=done(1, stderr="hint\nfatal: no access\n")):
            with self.assertRaisesRegex(GitHubError, "fatal: no access"):
                github.push(self.clone("git@github.com:acme/old.git"), "acme/new")

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_push_all_branches_and_tags_with_real_git(self):
        src, bare = self.make_source(), self.root / "bare.git"
        git = lambda *a, cwd=src: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
        git("init", "-q", "--bare", str(bare), cwd=self.root)
        git("init", "-q", "-b", "main")
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
        git("branch", "dev")
        git("tag", "v1")
        git("remote", "add", "origin", "git@github.com:acme/old.git")
        with mock.patch("arc.github.remote_url", return_value=str(bare)):
            github.push(src, "acme/new")
        refs = subprocess.run(["git", "for-each-ref", "--format=%(refname)"], cwd=bare, capture_output=True,
                              text=True, check=True).stdout.split()
        self.assertEqual(sorted(refs), ["refs/heads/dev", "refs/heads/main", "refs/tags/v1"])
        self.assertEqual(github.origin_url(src), str(bare))
