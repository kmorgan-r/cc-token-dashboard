"""Tests for quality/store.py (synthetic data only; no network)."""
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "quality"))

import store

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
ENV = {"CC_USAGE_SUPABASE_URL": "https://x.supabase.co"}
F = {"kind": "hidden_workaround", "summary": "needed prisma generate by hand", "fix_target": "env_setup",
     "target": "alice/app", "fix": "run prisma generate in setup", "pattern_key": "env_setup:alice/app:prisma"}
VALID = {"remote_session_id": "session_A1", "session_id": "", "title": "t", "repo": "alice/app",
         "session_created_at": "2026-11-30T10:00:00Z", "graded_through": "2026-11-30T11:00:00Z",
         "rubric_version": "eff-v1", "grader_model": "test-model", "outcome": "delivered", "efficiency": 0.1,
         "user_turns": 3, "tool_calls": 10, "tool_errors": 1, "cost_usd": None, "coverage_complete": True,
         "findings": [F]}
PROP = {"pattern_key": "env_setup:alice/app:prisma", "fix_target": "env_setup", "target": "alice/app",
        "title": "t", "proposed_change": "do x", "evidence": ["session_a", "session_b"],
        "status": "proposed", "attempt": 1}


def resp(body=b""):
    m = mock.MagicMock()
    m.__enter__.return_value = m
    m.read.return_value = body
    return m


def run(argv, responses=None, env=ENV):
    """Run main with urlopen patched; returns (rc, stdout, stderr, requests)."""
    reqs, out, err = [], io.StringIO(), io.StringIO()
    queue = list(responses or [])

    def fake(req, timeout=None):
        reqs.append(req)
        return resp(queue.pop(0) if queue else b"")

    with mock.patch.dict(os.environ, env, clear=True), mock.patch("urllib.request.urlopen", fake), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = store.main(argv)
    return rc, out.getvalue(), err.getvalue(), reqs


def tmpfile(obj):
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    f.write(obj if isinstance(obj, str) else json.dumps(obj))
    f.close()
    return f.name


class Validate(unittest.TestCase):
    def test_valid_grade_is_normalized(self):
        row = dict(VALID, findings=[dict(F, pattern_key="Env_Setup:alice/app:Prisma Generate")])
        out = store.validate_grade(row, now=NOW)
        self.assertEqual(out["findings"][0]["pattern_key"], "env_setup:alice/app:prisma-generate")
        self.assertEqual((out["pass"], out["hidden_workarounds"], out["user_corrections"]), (False, 1, 0))
        self.assertEqual(out["graded_at"], NOW.isoformat())

    def test_rejections(self):
        bad = {
            "unknown key": dict(VALID, extra=1),
            "bad outcome": dict(VALID, outcome="great"),
            "off-scale efficiency": dict(VALID, efficiency=0.5),
            "computed field supplied": dict(VALID, **{"pass": True}),
            "bool as int": dict(VALID, tool_calls=True),
            "bad remote id": dict(VALID, remote_session_id="cse_123"),
            "key/target mismatch": dict(VALID, findings=[dict(F, pattern_key="claude_md:alice/app:x")]),
            "long summary": dict(VALID, findings=[dict(F, summary="x" * 301)]),
            "secret": dict(VALID, findings=[dict(F, fix="set key sb_secret_abcdef123")]),
            "secret in title": dict(VALID, title="ghp_" + "a" * 20),
            "too many findings": dict(VALID, findings=[F] * 21),
            "bad ts": dict(VALID, graded_through="yesterday"),
            "missing key": {k: v for k, v in VALID.items() if k != "repo"},
            "finding extra key": dict(VALID, findings=[dict(F, extra="x")]),
            "bad key shape": dict(VALID, findings=[dict(F, pattern_key="env_setup:alice/app")]),
            "negative cost": dict(VALID, cost_usd=-1),
            "newline remote id": dict(VALID, remote_session_id="session_A1\n"),
            "long remote id": dict(VALID, remote_session_id="session_" + "a" * 60),
            "key normalizes to secret": dict(VALID, findings=[dict(F, fix_target="env_setup", pattern_key="env_setup:alice/app:SB_SECRET_abcdef")]),
            "key normalizes to sk": dict(VALID, findings=[dict(F, pattern_key="env_setup:alice/app:sk-#abcdefghijklmnop")]),
            "infinite cost": dict(VALID, cost_usd=float("inf")),
            "nan cost": dict(VALID, cost_usd=float("nan")),
            "non-bool coverage": dict(VALID, coverage_complete=1),
            "0.1 without hidden finding": dict(VALID, findings=[]),
            "hidden finding above 0.1": dict(VALID, efficiency=0.4),
            "unknown rubric": dict(VALID, rubric_version="eff-v1 "),
            "rubric v2": dict(VALID, rubric_version="eff-v2"),
        }
        for name, row in bad.items():
            with self.assertRaises(ValueError, msg=name):
                store.validate_grade(row, now=NOW)

    def test_pass_line(self):
        self.assertFalse(store.validate_grade(dict(VALID, efficiency=0.1), now=NOW)["pass"])
        ok = dict(VALID, efficiency=0.4, cost_usd=1.5, findings=[dict(F, kind="friction")])
        self.assertTrue(store.validate_grade(ok, now=NOW)["pass"])
        self.assertTrue(store.validate_grade(dict(ok, efficiency=1.0, findings=[]), now=NOW)["pass"])

    def test_proposal_rules(self):
        store.validate_proposal(dict(PROP, pr_url="https://github.com/alice/app/pull/1"))
        for name, p in {"model_behavior": dict(PROP, fix_target="model_behavior", pattern_key="model_behavior:model:x"),
                        "one evidence": dict(PROP, evidence=["session_a"]),
                        "bad status": dict(PROP, status="applied"),
                        "bad attempt": dict(PROP, attempt=3),
                        "float attempt": dict(PROP, attempt=1.0),
                        "dup evidence": dict(PROP, evidence=["session_a", "session_a"]),
                        "newline evidence": dict(PROP, evidence=["session_a", "session_b\n"]),
                        "long evidence id": dict(PROP, evidence=["session_a", "session_" + "b" * 60]),
                        "too much evidence": dict(PROP, evidence=["session_%d" % i for i in range(51)]),
                        "key normalizes to secret": dict(PROP, pattern_key="env_setup:alice/app:SB_SECRET_abcdef"),
                        "secret": dict(PROP, proposed_change="AKIA" + "A" * 16),
                        "bad pr url": dict(PROP, pr_url="http://evil.example")}.items():
            with self.assertRaises(ValueError, msg=name):
                store.validate_proposal(p)

    def test_sk_needs_left_boundary(self):
        for text in ("task-oriented-workflow-steps", "risk-assessment-checklist-x"):
            store.validate_proposal(dict(PROP, proposed_change=text))
        for text in ("sk-" + "a" * 16, "use sk-" + "a" * 16, "key=sk-" + "a" * 16):
            with self.assertRaises(ValueError, msg=text):
                store.validate_proposal(dict(PROP, proposed_change=text))

    def test_more_key_formats(self):
        for text in ("risk_level is high", "run task_test_case first", "use mask_test_validation",
                     "Stripe sk_live keys go in secrets", "set the eyJ prefix check", "AIza is a prefix"):
            store.validate_proposal(dict(PROP, proposed_change=text))
        for text in ("eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.c2ln",
                     "STRIPE_KEY=sk_live_" + "a1" * 6, "rk_test_" + "B" * 12, "key AIza" + "x_-9" * 8):
            with self.assertRaises(ValueError, msg=text[:12]):
                store.validate_proposal(dict(PROP, proposed_change=text))

    def test_proposal_evidence_deduped(self):
        out = store.validate_proposal(dict(PROP, evidence=["session_a", "session_b", "session_a"]))
        self.assertEqual(out["evidence"], ["session_a", "session_b"])

    def test_patch_allows_only_status_fields(self):
        store.validate_patch({"status": "applied", "applied_at": "2026-11-20T10:00:00Z"})
        store.validate_patch({"status": "rejected", "suppress_until": "2027-01-20T10:00:00Z"})
        for p in ({"title": "x"}, {"status": "nope"}, {"applied_at": "junk"},
                  {"status": "rejected", "rejected_at": "2026-11-20T10:00:00Z"}):
            with self.assertRaises(ValueError):
                store.validate_patch(p)


class Cli(unittest.TestCase):
    def test_put_grade_upserts_with_proxy_key(self):
        rc, out, _, reqs = run(["put-grade", tmpfile(VALID)])
        self.assertEqual(rc, 0)
        req = reqs[0]
        self.assertTrue(req.full_url.endswith("/rest/v1/cc_session_grades?on_conflict=remote_session_id,rubric_version"))
        self.assertEqual(req.get_method(), "POST")
        self.assertIn("resolution=merge-duplicates", req.headers["Prefer"])
        self.assertEqual(req.headers["Apikey"], "proxy-injected")

    def test_secret_key_env_used(self):
        _, _, _, reqs = run(["put-grade", tmpfile(VALID)], env=dict(ENV, CC_USAGE_SUPABASE_SECRET_KEY="k1"))
        self.assertEqual(reqs[0].headers["Apikey"], "k1")

    def test_secret_rejected_before_network(self):
        rc, _, err, reqs = run(["put-grade", tmpfile(dict(VALID, findings=[dict(F, fix="sk-" + "a" * 16)]))])
        self.assertEqual((rc, reqs), (1, []))
        self.assertTrue(err.startswith("error: invalid: "))

    def test_only_validation_errors_say_invalid(self):
        import urllib.error

        def down(req, timeout=None):
            raise urllib.error.URLError("timed out")
        err = io.StringIO()
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch("urllib.request.urlopen", down), \
                contextlib.redirect_stderr(err):
            self.assertEqual(store.main(["put-proposal", tmpfile(PROP)]), 1)
        self.assertEqual(err.getvalue().strip(), "error: <urlopen error timed out>")
        rc, _, err2, _ = run(["put-proposal", tmpfile(dict(PROP, title="x" * 121))])
        self.assertEqual((rc, err2.strip()), (1, "error: invalid: title: need string of 0-120 chars"))

    def test_missing_url(self):
        rc, _, err, reqs = run(["keys"], env={})
        self.assertEqual((rc, err.strip()), (1, "error: CC_USAGE_SUPABASE_URL not set"))

    def test_check_needs_no_env_or_network(self):
        rc, out, _, reqs = run(["check", tmpfile(VALID)], env={})
        self.assertEqual((rc, out.strip(), reqs), (0, "ok", []))
        self.assertEqual(run(["check", tmpfile("{not json")], env={})[0], 1)

    def test_request_body_rejects_nan(self):
        with mock.patch.dict(os.environ, ENV, clear=True):
            with self.assertRaises(ValueError):
                store.request("POST", "t", {"x": float("inf")})

    def test_http_error(self):
        import urllib.error
        def boom(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 409, "x", {}, io.BytesIO(b"dup" * 200))
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch("urllib.request.urlopen", boom):
            with self.assertRaises(RuntimeError) as cm:
                store.request("GET", "t")
        self.assertIn("409", str(cm.exception))
        self.assertLessEqual(len(str(cm.exception)), 320)

    def test_no_raw_plus_in_urls(self):
        for argv in (["findings"], ["keys"], ["candidates"]):
            _, _, _, reqs = run(argv, [b"[]", b"[]"])
            for r in reqs:
                self.assertNotIn("+", r.full_url, argv)
                self.assertIn("Z", r.full_url) if "session_created_at=gte" in r.full_url else None

    def test_non_json_reply_is_a_store_failure(self):
        rc, _, err, _ = run(["proposals"], [b"<html>bad gateway</html>"])
        self.assertEqual(rc, 1)
        self.assertTrue(err.startswith("error: store returned non-JSON"), err)

    def test_grade_reads_filter_current_rubric(self):
        for argv in (["findings"], ["keys"], ["candidates"]):
            _, _, _, reqs = run(argv, [b"[]", b"[]"])
            self.assertIn("rubric_version=eq.%s&" % store.RUBRICS[-1], reqs[0].full_url, argv)

    def test_paging(self):
        page = json.dumps([{"remote_session_id": "session_%d" % i, "graded_through": "t"} for i in range(1000)]).encode()
        rc, out, _, reqs = run(["graded", "--rubric", "eff-v1"], [page, b'[{"remote_session_id":"session_z","graded_through":"t"}]'])
        self.assertEqual(len(reqs), 2)
        self.assertIn("offset=1000", reqs[1].full_url)
        self.assertEqual(len(json.loads(out)), 1001)

    def test_keys_counts_sessions(self):
        rows = [{"remote_session_id": "session_a", "findings": [F, F]},
                {"remote_session_id": "session_b", "findings": [F, dict(F, pattern_key="env_setup:alice/app:z")]}]
        _, out, _, _ = run(["keys"], [json.dumps(rows).encode()])
        self.assertEqual(json.loads(out)[0], {"pattern_key": "env_setup:alice/app:prisma", "sessions": 2})

    def test_candidates(self):
        g = lambda r, d: {"remote_session_id": r, "session_created_at": d, "findings": [F]}
        grades = [g("session_a", "2026-11-25T00:00:00Z"), g("session_b", "2026-11-26T00:00:00Z")]
        _, out, _, reqs = run(["candidates"], [json.dumps(grades).encode(), b"[]"])
        self.assertEqual(json.loads(out)[0]["evidence"], ["session_a", "session_b"])

    def test_patch_proposal_id_must_be_int(self):
        p = tmpfile({"status": "applied"})
        for bad in ("abc", "1&status=eq.x", "0", "-3", "1.5"):
            rc, _, _, reqs = run(["patch-proposal", bad, p])
            self.assertEqual((rc, reqs), (1, []), bad)
        rc, _, _, reqs = run(["patch-proposal", "7", p])
        self.assertEqual((rc, reqs[0].get_method()), (0, "PATCH"))
        self.assertTrue(reqs[0].full_url.endswith("cc_improvement_proposals?id=eq.7"))

    def test_put_report(self):
        rc, _, _, reqs = run(["put-report", "2026-11-30", tmpfile("# hi")])
        self.assertEqual(rc, 0)
        self.assertTrue(reqs[0].full_url.endswith("cc_quality_reports?on_conflict=week"))
        self.assertEqual(json.loads(reqs[0].data), {"week": "2026-11-30", "summary_md": "# hi"})
        for week, text in (("2026-12-01", "x"), ("nope", "x"), ("2026-11-30", "x" * 3001),
                           ("2026-11-30", "key sb_secret_abc")):
            self.assertEqual(run(["put-report", week, tmpfile(text)])[0], 1, (week, text[:5]))

    def test_isolated_subprocess(self):
        r = subprocess.run([sys.executable, "-I", str(ROOT / "quality" / "store.py"), "check", tmpfile(VALID)],
                           capture_output=True, text=True, cwd="/")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok"), r.stderr)


if __name__ == "__main__":
    unittest.main()
