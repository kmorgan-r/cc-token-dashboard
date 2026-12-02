"""Tests for scripts/ccusage.py. stdlib unittest only; repo_from_cwd is stubbed
via ccusage._REPO_CACHE so no git/network is required."""
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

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
        self._orig_projects = ccusage.PROJECTS_DIR
        ccusage.PROJECTS_DIR = pathlib.Path(self._tmp.name) / "projects"  # absent: no live transcripts
        env = mock.patch.dict(os.environ, {"CC_USAGE_SUPABASE_URL": "", "CC_USAGE_SUPABASE_SECRET_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self._restore)

    def _restore(self):
        ccusage.LOG_PATH = self._orig_log_path
        ccusage.PROJECTS_DIR = self._orig_projects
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



def _line(sid, mid, req, tokens, ts, cwd="/w/a", branch="main"):
    return json.dumps({"type": "assistant", "sessionId": sid, "requestId": req, "timestamp": ts,
                       "cwd": cwd, "gitBranch": branch,
                       "message": {"id": mid, "usage": {
                           "input_tokens": tokens, "output_tokens": 0,
                           "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}})


class LiveTranscriptTests(unittest.TestCase):
    """scan_transcripts / session_usage / build_report over a fake ~/.claude/projects."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        proj = root / "projects" / "-w-a"
        (proj / "ses-live" / "subagents").mkdir(parents=True)
        self.main = proj / "ses-live.jsonl"
        self.main.write_text("\n".join([
            _line("ses-live", "m1", "r1", 100, "2026-05-01T10:00:00Z", branch="old"),
            _line("ses-live", "m1", "r1", 100, "2026-05-01T10:00:00Z", branch="old"),  # 2nd content block
            _line("ses-live", "m2", "r2", 10, "2026-05-02T09:00:00Z", branch="feat"),
            "not json",
        ]) + "\n")
        (proj / "ses-live" / "subagents" / "agent-1.jsonl").write_text(
            _line("ses-live", "m3", "r3", 1000, "2026-05-01T11:00:00Z", branch="old") + "\n")
        csv_path = root / "session-log.csv"
        csv_path.write_text(
            "timestamp_utc,session_id,cwd,branch,pr_number,transcript_path\n"
            "2026-05-02T09:30:00Z,ses-live,/w/a,feat,7," + str(self.main) + "\n"
            "2026-05-01T08:00:00Z,ses-csv,/w/b,main,," + str(FIXTURES / "sample.jsonl") + "\n")
        for name, value in (("PROJECTS_DIR", root / "projects"), ("LOG_PATH", csv_path)):
            patcher = mock.patch.object(ccusage, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"CC_USAGE_SUPABASE_URL": "", "CC_USAGE_SUPABASE_SECRET_KEY": ""})
        env.start()
        self.addCleanup(env.stop)
        ccusage._REPO_CACHE.update({"/w/a": "alice/a", "/w/b": ""})
        self.addCleanup(lambda: [ccusage._REPO_CACHE.pop(k, None) for k in ("/w/a", "/w/b")])

    def _cloud(self, rows, error=None):
        patcher = mock.patch.object(ccusage, "load_cloud_sessions", return_value=(rows, error))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_scan_counts_subagents_once_per_response(self):
        s = ccusage.scan_transcripts()["ses-live"]
        self.assertEqual((s["total"], s["turns"]), (1110, 3))
        self.assertEqual((s["cwd"], s["branch"], s["timestamp_utc"]), ("/w/a", "feat", "2026-05-02T09:00:00Z"))

    def test_session_usage_adds_subagents_to_main_transcript(self):
        self.assertEqual(ccusage.sum_transcript(str(self.main))["total"], 110)
        self.assertEqual(ccusage.session_usage(str(self.main))["total"], 1110)
        self.assertIsNone(ccusage.session_usage(""))

    def test_report_merges_cloud_csv_and_live_without_double_counting(self):
        cloud_row = {"session_id": "ses-cloud", "source": "cloud", "cwd": "/home/user/x",
                     "repo": "alice/x", "branch": "b", "pr_number": "3",
                     "remote_session_id": "session_X",
                     "created_at": "2026-05-01T12:00:00+00:00", "input": 5, "output": 0,
                     "cache_read": 0, "cache_create": 0, "total": 5, "turns": 1}
        stale = dict(cloud_row, session_id="ses-live", total=1, source="local")
        self._cloud([cloud_row, stale])
        report = ccusage.build_report(by="repo")
        by_id = {s["session_id"]: s for s in report["sessions"]}
        self.assertEqual(set(by_id), {"ses-live", "ses-csv", "ses-cloud"})
        self.assertEqual((by_id["ses-live"]["total"], by_id["ses-live"]["pr_number"]), (1110, "7"))
        self.assertEqual((by_id["ses-cloud"]["source"], by_id["ses-cloud"]["repo"]), ("cloud", "alice/x"))
        self.assertEqual(by_id["ses-cloud"]["remote_session_id"], "session_X")
        self.assertEqual(by_id["ses-csv"]["remote_session_id"], "")
        self.assertEqual(report["totals"]["total"], 1110 + 1230 + 5)
        self.assertEqual({g["key"] for g in report["groups"]}, {"alice/a", "alice/x", "(no remote) b"})

    def test_date_filter_uses_last_activity(self):
        self._cloud([])
        ids = {s["session_id"] for s in ccusage.build_report(since="2026-05-02")["sessions"]}
        self.assertEqual(ids, {"ses-live"})

    def test_cloud_error_keeps_local_data(self):
        self._cloud([], "cloud sessions unavailable: boom")
        report = ccusage.build_report()
        self.assertEqual(report["cloud_error"], "cloud sessions unavailable: boom")
        self.assertIn("ses-live", {s["session_id"] for s in report["sessions"]})


class LoadCloudSessionsTests(unittest.TestCase):
    def test_unconfigured_returns_nothing(self):
        with mock.patch.dict(os.environ, {"CC_USAGE_SUPABASE_URL": "", "CC_USAGE_SUPABASE_SECRET_KEY": ""}):
            self.assertEqual(ccusage.load_cloud_sessions(), ([], None))

    def test_pages_until_short_page_and_reports_errors(self):
        env = {"CC_USAGE_SUPABASE_URL": "https://x.supabase.co/", "CC_USAGE_SUPABASE_SECRET_KEY": "sb_secret_t"}
        pages = [[{"session_id": str(i)} for i in range(1000)], [{"session_id": "last"}]]
        urls = []

        def fake_urlopen(req, timeout):
            urls.append(req.full_url)
            self.assertEqual(req.get_header("Apikey"), "sb_secret_t")
            return mock.MagicMock(__enter__=lambda s: __import__("io").BytesIO(json.dumps(pages.pop(0)).encode()),
                                  __exit__=lambda s, *a: False)

        with mock.patch.dict(os.environ, env), mock.patch.object(ccusage.urllib.request, "urlopen", fake_urlopen):
            rows, err = ccusage.load_cloud_sessions()
        self.assertEqual((len(rows), err), (1001, None))
        self.assertTrue(urls[0].startswith("https://x.supabase.co/rest/v1/cc_usage_sessions?"))
        self.assertIn("offset=1000", urls[1])

        with mock.patch.dict(os.environ, env), \
                mock.patch.object(ccusage.urllib.request, "urlopen", side_effect=OSError("down")):
            self.assertEqual(ccusage.load_cloud_sessions(), ([], "cloud sessions unavailable: down"))

if __name__ == "__main__":
    unittest.main()