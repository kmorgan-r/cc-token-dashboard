"""Tests for scripts/ccusage.py. stdlib unittest only; repo_from_cwd is stubbed
via ccusage._REPO_CACHE so no git/network is required."""
import pathlib
import unittest

sys = __import__("sys")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import ccusage

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"


def _sessions_csv(tmp_path):
    """Copy the fixture sessions.csv into tmp_path with the @sample.jsonl@ placeholder
    replaced by the absolute path to tests/fixtures/sample.jsonl. Return the new path."""
    text = (FIXTURES / "sessions.csv").read_text(encoding="utf-8")
    sample = str(FIXTURES / "sample.jsonl").replace("\\", "/")
    text = text.replace("@sample.jsonl@", sample)
    out = tmp_path / "sessions.csv"
    out.write_text(text, encoding="utf-8")
    return out


class SumTranscriptTests(unittest.TestCase):
    def test_sums_usage_and_skips_non_usage_and_malformed_lines(self):
        result = ccusage.sum_transcript(str(FIXTURES / "sample.jsonl"))
        self.assertEqual(result, {
            "input": 400, "output": 600, "cache_read": 200, "cache_create": 30,
            "turns": 2, "total": 1230,
        })

    def test_missing_file_returns_none(self):
        self.assertIsNone(ccusage.sum_transcript("/no/such/transcript.jsonl"))


class LoadSessionsTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._orig_log_path = ccusage.LOG_PATH
        ccusage.LOG_PATH = _sessions_csv(pathlib.Path(self._tmp.name))
        self.addCleanup(self._restore_log_path)

    def _restore_log_path(self):
        ccusage.LOG_PATH = self._orig_log_path

    def _ids(self, rows):
        return sorted(r["session_id"] for r in rows)

    def test_dedupes_to_latest_row_per_session(self):
        rows = ccusage.load_sessions()
        self.assertEqual(self._ids(rows), ["ses-aaa", "ses-bbb"])
        aaa = next(r for r in rows if r["session_id"] == "ses-aaa")
        self.assertEqual(aaa["timestamp_utc"], "2026-04-20T12:00:00Z")

    def test_since_filter_is_inclusive(self):
        rows = ccusage.load_sessions(since="2026-04-15")
        self.assertEqual(self._ids(rows), ["ses-aaa", "ses-bbb"])

    def test_until_filter_is_inclusive(self):
        rows = ccusage.load_sessions(until="2026-04-15")
        self.assertEqual(self._ids(rows), ["ses-aaa", "ses-bbb"])

    def test_since_until_together(self):
        rows = ccusage.load_sessions(since="2026-04-15", until="2026-04-18")
        self.assertEqual(self._ids(rows), ["ses-bbb"])

    def test_missing_log_returns_empty(self):
        ccusage.LOG_PATH = pathlib.Path(self._tmp.name) / "absent.csv"
        self.assertEqual(ccusage.load_sessions(), [])


class BuildReportTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._orig_log_path = ccusage.LOG_PATH
        ccusage.LOG_PATH = _sessions_csv(pathlib.Path(self._tmp.name))
        self._orig_cache = ccusage._REPO_CACHE.copy()
        ccusage._REPO_CACHE.clear()
        ccusage._REPO_CACHE["/home/u/proj-a"] = "alice/proj-a"
        ccusage._REPO_CACHE["/home/u/proj-b"] = ""
        self.addCleanup(self._restore)

    def _restore(self):
        ccusage.LOG_PATH = self._orig_log_path
        ccusage._REPO_CACHE.clear()
        ccusage._REPO_CACHE.update(self._orig_cache)

    def test_totals(self):
        report = ccusage.build_report()
        self.assertEqual(report["totals"], {
            "input": 800, "output": 1200, "cache_read": 400, "cache_create": 60,
            "turns": 4, "total": 2460,
        })
        self.assertEqual(len(report["sessions"]), 2)

    def test_groups_by_pr_uses_no_pr_fallback(self):
        report = ccusage.build_report(by="pr")
        keys = {g["key"] for g in report["groups"]}
        self.assertIn("(no PR) main", keys)
        self.assertIn("PR 42", keys)

    def test_groups_by_branch(self):
        report = ccusage.build_report(by="branch")
        keys = {g["key"] for g in report["groups"]}
        self.assertEqual(keys, {"main", "feature"})

    def test_groups_by_repo_uses_no_remote_fallback(self):
        report = ccusage.build_report(by="repo")
        keys = {g["key"] for g in report["groups"]}
        self.assertIn("alice/proj-a", keys)
        self.assertIn("(no remote) proj-b", keys)

    def test_groups_are_sorted_by_total_desc(self):
        report = ccusage.build_report(by="pr")
        totals = [g["total"] for g in report["groups"]]
        self.assertEqual(totals, sorted(totals, reverse=True))


if __name__ == "__main__":
    unittest.main()