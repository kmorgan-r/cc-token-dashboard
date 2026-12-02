"""Tests for quality/patterns.py (synthetic data only)."""
import pathlib
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "quality"))

import patterns

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)  # a Tuesday
K = "env_setup:alice/app:missing-deps"


def iso(dt):
    return dt.isoformat() if dt is not None else None


def g(rid, days_ago, key, fix_target="env_setup", target="alice/app"):
    return {
        "remote_session_id": rid,
        "session_created_at": iso(NOW - timedelta(days=days_ago)),
        "findings": [{"pattern_key": key, "fix_target": fix_target, "target": target,
                      "summary": "sum " + rid, "fix": "fix " + rid}],
    }


def p(key, status, attempt=1, id=1, applied_at=None, suppress_until=None, created_at=None):
    return {
        "id": id, "pattern_key": key, "status": status, "attempt": attempt,
        "fix_target": key.split(":")[0], "target": "alice/app",
        "created_at": iso(created_at or NOW - timedelta(days=60)),
        "applied_at": iso(applied_at), "suppress_until": iso(suppress_until),
    }


TWO = [g("s1", 3, K), g("s2", 5, K)]


class T(unittest.TestCase):
    def test_two_sessions_qualify(self):
        c = patterns.candidates([g("s1", 3, K), g("s2", 5, K)], [], NOW)
        self.assertEqual([(x["pattern_key"], x["action"], x["attempt"], x["evidence"]) for x in c],
                         [(K, "new", 1, ["s1", "s2"])])
        self.assertEqual((c[0]["fix_target"], c[0]["target"], c[0]["proposal_id"]),
                         ("env_setup", "alice/app", None))
        self.assertEqual(sorted(c[0]["summaries"]), ["sum s1", "sum s2"])

    def test_one_session_or_same_session_twice_does_not(self):
        two_findings = g("s1", 3, K)
        two_findings["findings"] *= 2
        self.assertEqual(patterns.candidates([two_findings], [], NOW), [])

    def test_old_findings_outside_window_ignored(self):
        self.assertEqual(patterns.candidates([g("s1", 3, K), g("s2", 40, K)], [], NOW), [])

    def test_window_boundary_inclusive(self):
        self.assertEqual(len(patterns.candidates([g("s1", 3, K), g("s2", 28, K)], [], NOW)), 1)

    def test_model_behavior_never(self):
        mb = "model_behavior:model:x"
        self.assertEqual(patterns.candidates([g("a", 1, mb, "model_behavior"),
                                              g("b", 2, mb, "model_behavior")], [], NOW), [])

    def test_open_or_not_working_blocks(self):
        for st in ("proposed", "pr_open", "not_working"):
            self.assertEqual(patterns.candidates(TWO, [p(K, st)], NOW), [], st)

    def test_rejected_suppressed_until(self):
        self.assertEqual(patterns.candidates(
            TWO, [p(K, "rejected", suppress_until=NOW + timedelta(days=1))], NOW), [])
        self.assertEqual(len(patterns.candidates(
            TWO, [p(K, "rejected", suppress_until=NOW - timedelta(days=1))], NOW)), 1)

    def test_rejected_without_suppress_until_defaults_to_56_days(self):
        rej = lambda days_ago: dict(p(K, "rejected"), rejected_at=iso(NOW - timedelta(days=days_ago)))
        self.assertEqual(patterns.candidates(TWO, [rej(55)], NOW), [])
        self.assertEqual(len(patterns.candidates(TWO, [rej(57)], NOW)), 1)
        self.assertEqual(patterns.candidates(TWO, [p(K, "rejected")], NOW), [])  # no dates at all

    def test_latest_proposal_wins(self):
        old = p(K, "proposed", id=1, created_at=NOW - timedelta(days=90))
        new = p(K, "rejected", id=2, created_at=NOW - timedelta(days=30),
                suppress_until=NOW - timedelta(days=1))
        self.assertEqual(len(patterns.candidates(TWO, [new, old], NOW)), 1)

    def test_applied_fix_not_reproposed_from_old_findings(self):
        applied = p(K, "applied", applied_at=NOW - timedelta(days=10))
        grades = [g("a", 20, K), g("b", 15, K), g("c", 5, K)]  # only c is after the fix
        self.assertEqual(patterns.candidates(grades, [applied], NOW), [])

    def test_applied_recurs_gives_retry_then_not_working(self):
        grades = [g("a", 5, K), g("b", 4, K)]
        r = patterns.candidates(grades, [p(K, "applied", applied_at=NOW - timedelta(days=10))], NOW)
        self.assertEqual((r[0]["action"], r[0]["attempt"], r[0]["proposal_id"]), ("retry", 2, None))
        r = patterns.candidates(
            grades, [p(K, "applied", attempt=2, id=7, applied_at=NOW - timedelta(days=10))], NOW)
        self.assertEqual((r[0]["action"], r[0]["proposal_id"]), ("not_working", 7))

    def test_fix_held_three_weeks_starts_new_cycle(self):
        applied = p(K, "applied", applied_at=NOW - timedelta(days=27))
        grades = [g("a", 2, K), g("b", 1, K)]  # both after T+21d
        r = patterns.candidates(grades, [applied], NOW)
        self.assertEqual((r[0]["action"], r[0]["attempt"]), ("new", 1))

    def test_aliases_merge_keys(self):
        c = patterns.candidates([g("s1", 3, K), g("s2", 5, K + "-2")], [], NOW,
                                aliases={K + "-2": K})
        self.assertEqual(c[0]["evidence"], ["s1", "s2"])

    def test_aliases_apply_to_proposals(self):
        old = K + "-2"
        c = patterns.candidates(TWO, [p(old, "proposed")], NOW, aliases={old: K})
        self.assertEqual(c, [])

    def test_candidates_order(self):
        k2 = "env_setup:alice/app:aaa"
        gr = [g("a", 1, K), g("b", 2, K), g("c", 1, k2), g("d", 2, k2), g("e", 3, k2)]
        self.assertEqual([x["pattern_key"] for x in patterns.candidates(gr, [], NOW)], [k2, K])

    def test_pattern_table_before_after(self):
        applied = p(K, "applied", applied_at=NOW - timedelta(days=14))
        grades = [g("a", 20, K), g("b", 18, K), g("c", 16, "other:x:y"), g("d", 5, K), g("e", 3, "other:x:y")]
        row = next(r for r in patterns.pattern_table(grades, [applied], NOW) if r["pattern_key"] == K)
        self.assertEqual(row["before"], {"sessions": 2, "graded": 3})
        self.assertEqual(row["after"], {"sessions": 1, "graded": 2})
        self.assertEqual(row["applied_week"], "2026-11-16")
        self.assertEqual((row["status"], row["recent"]), ("applied", 3))

    def test_pattern_table_unapplied_and_order(self):
        t = patterns.pattern_table(TWO + [g("z", 1, "other:x:y")], [], NOW)
        self.assertEqual([(r["pattern_key"], r["recent"], r["status"], r["before"], r["applied_week"])
                          for r in t], [(K, 2, "", None, None), ("other:x:y", 1, "", None, None)])

    def test_parse_ts_variants(self):
        for s in ("2026-11-20T10:00:00Z", "2026-11-20T10:00:00+00:00", "2026-11-20T10:00:00.12+00:00"):
            self.assertEqual(patterns.parse_ts(s), datetime(
                2026, 11, 20, 10, 0, 0, 120000 if ".12" in s else 0, tzinfo=timezone.utc))
        want = datetime(2026, 11, 17, 3, 12, 45, 123456, tzinfo=timezone.utc)
        for s in ("2026-11-17T03:12:45.123456+00:00", "2026-11-17T03:12:45.1234567Z",
                  "2026-11-17T03:12:45.123456Z"):
            self.assertEqual(patterns.parse_ts(s), want)
        self.assertEqual(patterns.parse_ts("2026-11-17T05:12:45+02:00"),
                         datetime(2026, 11, 17, 3, 12, 45, tzinfo=timezone.utc))

    def test_week_of(self):
        self.assertEqual(patterns.week_of(NOW), "2026-11-30")
        self.assertEqual(patterns.week_of(datetime(2026, 11, 22, 23, 0, tzinfo=timezone.utc)), "2026-11-16")


if __name__ == "__main__":
    unittest.main()
