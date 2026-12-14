"""Tests for quality/trace.py (synthetic fixtures only)."""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "quality"))

import trace

assert hasattr(trace, "stats"), "imported stdlib trace, not quality/trace.py"

FX = ROOT / "tests" / "fixtures"
P1, P2 = str(FX / "events_page1.txt"), str(FX / "events_page2.txt")
N_PAGE1 = 8


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = trace.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


def page_file(tmp, data):
    p = pathlib.Path(tmp) / "p.txt"
    d = {"ccr": {"data": data, "first_id": "a", "last_id": "b", "has_more": False}}
    p.write_text('<other-session nonce="n">\n' + json.dumps(d) + "\n</other-session>\n")
    return str(p)


class TraceTests(unittest.TestCase):
    def test_stats_counts_only_human_turns(self):
        s = trace.stats(trace.events([trace.load(P1), trace.load(P2)]))
        self.assertEqual((s["session_id"], s["user_turns"], s["peer_turns"]), ("cli-uuid-1", 1, 1))
        self.assertEqual((s["tool_calls"], s["tool_errors"], s["cost_usd"]), (2, 1, 0.42))
        self.assertEqual(s["events"], s["parsed"])
        self.assertEqual(s["last_event_at"], "2026-12-01T00:04:00.000000Z")

    def test_dedupe_across_pages(self):
        evs = trace.events([trace.load(P1), trace.load(P2)])
        self.assertEqual(len(evs), N_PAGE1 + 1)

    def test_trace_labels(self):
        out = "\n".join(l for e in trace.events([trace.load(P1)]) for l in trace.lines(e))
        for label in ("USER:", "PEER:", "SYS:", "[sub]", "-> ERROR", "RESULT", "CALL Bash", "AI:"):
            self.assertIn(label, out)
        self.assertNotIn("SYS: peer note", out)

    def test_format_change_exits_2(self):
        with tempfile.TemporaryDirectory() as t:
            rc, _, err = run_cli("stats", page_file(t, [{"created_at": "x", "weird": {}}]))
        self.assertEqual(rc, 2)
        self.assertIn("PARSE FAILURE", err)

    def test_moved_fields_exit_2(self):
        def renamed(e):
            k = trace.kind_of(e)
            e[k]["renamed"] = e[k].pop("internal_anthropic_catchall")

        def no_message(e):
            trace.body_of(e, trace.kind_of(e)).pop("message", None)

        def user_only(e):
            if "user" in e:
                renamed(e)
        for change in (renamed, no_message, user_only):
            data = trace.load(P1)["data"]
            for e in data:
                change(e)
            with tempfile.TemporaryDirectory() as t:
                rc, _, err = run_cli("stats", page_file(t, data))
            self.assertEqual(rc, 2, change.__name__)
            self.assertIn("PARSE FAILURE", err)

    def test_empty_session_is_not_a_failure(self):
        with tempfile.TemporaryDirectory() as t:
            rc, out, _ = run_cli("stats", page_file(t, []))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["events"], 0)

    def test_page_without_data_is_empty(self):
        # list_events with kinds omits "data" when the filter leaves a page empty
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t) / "p.txt"
            p.write_text(json.dumps({"ccr": {"has_more": True, "first_id": "a", "last_id": "b"}}))
            rc, out, _ = run_cli("meta", str(p))
            self.assertEqual((rc, json.loads(out)["events"], json.loads(out)["first_id"]), (0, 0, "a"))
            rc, out, _ = run_cli("stats", P1, str(p))
        self.assertEqual((rc, json.loads(out)["events"]), (0, N_PAGE1))

    def test_meta_and_trace_cli(self):
        rc, out, _ = run_cli("meta", P1)
        self.assertEqual((rc, json.loads(out)["session"]), (0, "cli-uuid-1"))
        rc, out, _ = run_cli("trace", P1, P2)
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("USER:"), 1)


if __name__ == "__main__":
    unittest.main()
