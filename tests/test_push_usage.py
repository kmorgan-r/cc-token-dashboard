"""Tests for hooks/push_usage. No network: urlopen is mocked."""
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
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


class MainTests(unittest.TestCase):
    def post(self, *errors):
        """Run main() with urlopen raising `errors` in turn; returns the posted rows."""
        rows, queue = [], list(errors)

        def fake(req, timeout=None):
            rows.append(json.loads(req.data))
            if queue:
                raise queue.pop(0)
            return mock.MagicMock()
        env = {"CC_USAGE_SUPABASE_URL": "https://x.supabase.co", "CC_USAGE_SUPABASE_KEY": "k"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("sys.stdin", io.StringIO("{}")), \
                mock.patch.object(push_usage, "build_row", lambda p: {"session_id": "s", "remote_session_id": "session_1"}), \
                mock.patch("urllib.request.urlopen", fake):
            push_usage.main()
        return rows

    MISSING_COL = (b'{"code":"PGRST204","message":"Could not find the \'remote_session_id\' column '
                   b'of \'cc_token_usage\' in the schema cache"}')

    def http(self, code, body=b""):
        return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(body))

    def test_missing_column_400_retries_without_remote_session_id(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rows = self.post(self.http(400, self.MISSING_COL))
        self.assertEqual(rows, [{"session_id": "s", "remote_session_id": "session_1"}, {"session_id": "s"}])
        self.assertIn("re-run supabase/cc_token_usage.sql", err.getvalue())

    def test_other_errors_not_retried(self):
        for err in (self.http(401), self.http(500), self.http(400, b'{"code":"22P02"}'),
                    urllib.error.URLError("down")):
            self.assertEqual(len(self.post(err)), 1)
        self.assertEqual(len(self.post()), 1)
        with contextlib.redirect_stderr(io.StringIO()):  # second 400 swallowed
            self.assertEqual(len(self.post(self.http(400, self.MISSING_COL), self.http(400))), 2)


if __name__ == "__main__":
    unittest.main()
