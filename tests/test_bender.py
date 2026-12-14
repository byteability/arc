import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from arc import bender
from arc.bender import BenderError


class DetectTests(unittest.TestCase):
    def marker(self, text):
        root = Path(tempfile.mkdtemp())
        (root / ".bender").mkdir()
        (root / ".bender" / "project.yaml").write_text(text)
        return root

    def test_slug(self):
        for text in ("slug: acme-portal\n", "slug: 'acme-portal'\n", 'other: 1\nslug: "acme-portal"\n'):
            with self.subTest(text=text):
                self.assertEqual(bender.detect(self.marker(text)), "acme-portal")

    def test_no_slug(self):
        self.assertIsNone(bender.detect(Path(tempfile.mkdtemp())))
        self.assertIsNone(bender.detect(self.marker("name: x\n")))
        self.assertIsNone(bender.detect(self.marker("slug: \n")))


class ResourcesTests(unittest.TestCase):
    def run_resources(self, stdout="", returncode=0, stderr=""):
        result = subprocess.CompletedProcess([], returncode, stdout, stderr)
        with mock.patch("arc.bender.subprocess.run", return_value=result) as run:
            lines = bender.resources("acme")
        self.assertEqual(run.call_args.args[0], ["bender", "project", "show", "acme", "--json"])
        return lines

    def test_lines(self):
        stdout = json.dumps({"resources": {
            "github": {"owner": "acme", "repo": "proj", "url": "https://github.com/acme/proj"},
            "drive": {"name": "Acme Proj", "url": "https://drive.google.com/x"},
            "jira": {"key": "ACME", "url": "https://acme.atlassian.net/browse/ACME"},
            "openspec": {"tools": ["claude"]},
        }})
        self.assertEqual(self.run_resources(stdout), [
            "github  acme/proj  https://github.com/acme/proj",
            "drive  Acme Proj  https://drive.google.com/x",
            "jira  ACME  https://acme.atlassian.net/browse/ACME",
            "openspec",
        ])
        self.assertEqual(self.run_resources('{"resources": {}}'), [])

    def test_failure(self):
        with self.assertRaisesRegex(BenderError, "git pull failed"):
            self.run_resources(returncode=1, stderr="error: git pull failed\n")
        for stdout in ("", "[]", '{"resources": []}', '{"resources": {"github": 1}}'):
            with self.subTest(stdout=stdout), self.assertRaisesRegex(BenderError, "no resource list"):
                self.run_resources(stdout)


class ArchiveTests(unittest.TestCase):
    def run_archive(self, returncode=0, stderr="", removed=None, side_effect=None):
        result = subprocess.CompletedProcess([], returncode, "", stderr)
        with mock.patch("arc.bender.subprocess.run", return_value=result, side_effect=side_effect) as run:
            warnings = bender.archive("acme", "acme-1", Path("/arc/acme-1.tar.zst"), removed)
        return run.call_args.args[0], warnings

    def test_arguments(self):
        args, warnings = self.run_archive(removed="/w/acme", stderr="warning: needs Jira Premium\nother\n")
        self.assertEqual(args, ["bender", "project", "archive", "acme", "--arc-id", "acme-1",
                                "--arc-file", "/arc/acme-1.tar.zst", "--removed", "/w/acme"])
        self.assertEqual(warnings, ["needs Jira Premium"])
        args, _ = self.run_archive()
        self.assertNotIn("--removed", args)

    def test_failure(self):
        with self.assertRaisesRegex(BenderError, "no project 'acme'"):
            self.run_archive(returncode=1, stderr="Traceback\nerror: no project 'acme' in the registry\n")
        with self.assertRaisesRegex(BenderError, "timed out"):
            self.run_archive(side_effect=subprocess.TimeoutExpired("bender", 1))

    def test_check(self):
        with mock.patch("arc.bender.shutil.which", return_value=None):
            self.assertEqual(bender.check(), "bender is not installed")
        with mock.patch("arc.bender.shutil.which", return_value="/bin/bender"):
            self.assertIsNone(bender.check())


if __name__ == "__main__":
    unittest.main()
