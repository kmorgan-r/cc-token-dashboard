"""Tests for scripts/quality_data.py and /api/quality (synthetic data only)."""
import json
import os
import pathlib
import sys
import threading
import unittest
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.request import urlopen

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import ccusage
import dashboard
import quality_data

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
CONFIGURED = {"CC_USAGE_SUPABASE_URL": "https://x.supabase.co", "CC_USAGE_SUPABASE_SECRET_KEY": "sb_secret_t"}
KEY = "env_setup:alice/app:missing-deps"


def grade(rid, sid, days, v="eff-v10", at="2026-11-30T00:00:00Z"):
    return {"remote_session_id": rid, "session_id": sid, "rubric_version": v, "efficiency": 0.8,
            "hidden_workarounds": 1, "graded_at": at,
            "session_created_at": "2026-11-%02dT10:00:00Z" % (30 - days),
            "findings": [{"pattern_key": KEY, "fix_target": "env_setup", "target": "alice/app"}]}


def fake_get(path):
    if path.startswith("cc_quality_weekly"):
        return [{"week": "2026-11-23", "rubric_version": "eff-v9"},
                {"week": "2026-11-23", "rubric_version": "eff-v10"}]
    if path.startswith("cc_session_grades"):
        assert "+" not in path
        return [grade("session_A", "cli-uuid-1", 1),
                grade("session_B", "", 2),
                grade("session_C", "cli-uuid-3", 3, v="eff-v9", at="2026-11-01T00:00:00Z")]
    if path.startswith("cc_improvement_proposals"):
        return [{"id": 1, "pattern_key": KEY, "status": "applied", "attempt": 1, "title": "t",
                 "applied_at": "2026-11-18T00:00:00Z", "created_at": "2026-11-10T00:00:00Z"},
                {"id": 2, "pattern_key": "other:k", "status": "proposed", "attempt": 1, "title": "o",
                 "created_at": "2026-11-20T00:00:00Z"}]
    if path.startswith("cc_quality_reports"):
        return [{"week": "2026-11-23", "summary_md": "old"}, {"week": "2026-11-30", "summary_md": "new"}]
    raise AssertionError(path)


class LoadQualityTests(unittest.TestCase):
    def test_not_configured(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(quality_data.load_quality(), (None, None))

    def test_missing_tables_is_an_error_not_a_crash(self):
        with mock.patch.object(ccusage, "supabase_get", side_effect=RuntimeError("404 relation does not exist")), \
             mock.patch.dict(os.environ, CONFIGURED):
            data, err = quality_data.load_quality()
        self.assertIsNone(data)
        self.assertIn("quality data unavailable", err)

    def test_assembles_view_data(self):
        with mock.patch.object(ccusage, "supabase_get", side_effect=fake_get), \
             mock.patch.dict(os.environ, CONFIGURED):
            data, err = quality_data.load_quality(now=NOW)
        self.assertIsNone(err)
        self.assertEqual({r["rubric_version"] for r in data["weekly"]}, {"eff-v10"})
        self.assertEqual([p["status"] for p in data["proposals"]], ["proposed"])
        self.assertEqual(data["applied"], [{"pattern_key": KEY, "title": "t", "week": "2026-11-16"}])
        self.assertEqual(data["note"]["week"], "2026-11-30")
        self.assertEqual(set(data["grades"]), {"cli-uuid-1", "session_A", "session_B"})
        self.assertEqual(data["grades"]["cli-uuid-1"], {"efficiency": 0.8, "hidden_workarounds": 1})
        self.assertEqual(data["patterns"][0]["pattern_key"], KEY)
        self.assertEqual(data["patterns"][0]["recent"], 2)


class ApiTests(unittest.TestCase):
    def get(self, result):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with mock.patch.object(quality_data, "load_quality", **result):
            return json.load(urlopen("http://127.0.0.1:%d/api/quality" % srv.server_address[1]))

    def test_api_quality_endpoint(self):
        body = self.get({"return_value": ({"weekly": []}, None)})
        self.assertEqual((body["configured"], body["error"], body["weekly"]), (True, None, []))

    def test_api_quality_error_and_unconfigured_still_200(self):
        self.assertEqual(self.get({"return_value": (None, None)}), {"configured": False, "error": None})
        body = self.get({"return_value": (None, "quality data unavailable: x")})
        self.assertEqual((body["configured"], body["error"]), (True, "quality data unavailable: x"))
        self.assertTrue(self.get({"side_effect": ValueError("boom")})["error"])


if __name__ == "__main__":
    unittest.main()
