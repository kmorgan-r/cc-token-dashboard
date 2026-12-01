"""Tests for hooks/push_usage.build_row. No network: main() is not called."""
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))

import push_usage
import ccusage  # importable once push_usage has extended sys.path

SAMPLE = str(ROOT / "tests" / "fixtures" / "sample.jsonl")


class BuildRowTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cwd = self._tmp.name
        ccusage._REPO_CACHE[self.cwd] = "alice/proj-a"
        self.addCleanup(ccusage._REPO_CACHE.pop, self.cwd, None)

    def test_cloud_row_has_session_totals_and_repo(self):
        payload = {"session_id": "ses-1", "transcript_path": SAMPLE, "cwd": self.cwd}
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            row = push_usage.build_row(payload)
        self.assertEqual(row["source"], "cloud")
        self.assertEqual(row["repo"], "alice/proj-a")
        self.assertEqual(row["branch"], "")  # tmp dir is not a git repo
        self.assertEqual(row["pr_number"], "")  # no branch, so no gh lookup
        self.assertEqual(row["total"], 1230)
        self.assertEqual(row["turns"], 2)

    def test_local_when_not_remote(self):
        payload = {"session_id": "ses-1", "transcript_path": SAMPLE, "cwd": self.cwd}
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(push_usage.build_row(payload)["source"], "local")

    def test_remote_session_id_from_env(self):
        payload = {"session_id": "ses-1", "transcript_path": SAMPLE, "cwd": self.cwd}
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true",
                                          "CLAUDE_CODE_REMOTE_SESSION_ID": "cse_01AbC"}):
            self.assertEqual(push_usage.build_row(payload)["remote_session_id"], "session_01AbC")

    def test_remote_session_id_empty_when_unset_or_malformed(self):
        payload = {"session_id": "ses-1", "transcript_path": SAMPLE, "cwd": self.cwd}
        for env in ({}, {"CLAUDE_CODE_REMOTE_SESSION_ID": "weird"}):
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(push_usage.build_row(payload)["remote_session_id"], "")

    def test_nothing_to_report(self):
        self.assertIsNone(push_usage.build_row({"transcript_path": SAMPLE}))
        self.assertIsNone(push_usage.build_row({"session_id": "s", "transcript_path": ""}))
        self.assertIsNone(push_usage.build_row({"session_id": "s", "transcript_path": "/no/such"}))


if __name__ == "__main__":
    unittest.main()
