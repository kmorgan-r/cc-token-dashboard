"""Session-quality data for the dashboard's Quality view, read from Supabase."""
import os
import pathlib
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / "quality"))  # appended: quality/trace.py must not shadow stdlib trace
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import ccusage
import patterns

GRADE_COLS = ("remote_session_id,session_id,session_created_at,rubric_version,"
              "efficiency,hidden_workarounds,findings,graded_at")


def load_quality(now=None):
    """(None, None) when not configured, (None, "quality data unavailable: ...") on any
    error, else (data, None). All row values are untrusted grader output: JSON only."""
    if not (os.environ.get("CC_USAGE_SUPABASE_URL") and os.environ.get("CC_USAGE_SUPABASE_SECRET_KEY")):
        return None, None
    now = now or datetime.now(timezone.utc)
    try:
        # shortcut: newest rubric is picked client-side from all grades; filter server-side if the table grows large.
        all_grades = ccusage.supabase_get(f"cc_session_grades?select={GRADE_COLS}&order=graded_at.desc,id")
        rubric = max(all_grades, key=lambda g: patterns.parse_ts(g["graded_at"]))["rubric_version"] if all_grades else None
        grades = [g for g in all_grades if g["rubric_version"] == rubric]
        weekly = sorted((w for w in ccusage.supabase_get("cc_quality_weekly?select=*&order=week,rubric_version")
                         if w.get("rubric_version") == rubric), key=lambda w: w["week"])
        props = ccusage.supabase_get("cc_improvement_proposals?select=*&order=created_at,id")
        reports = ccusage.supabase_get("cc_quality_reports?select=*&order=week.desc")
        by_id = {}
        for g in grades:
            v = {"efficiency": g.get("efficiency"), "hidden_workarounds": g.get("hidden_workarounds")}
            for k in (g.get("session_id"), g.get("remote_session_id")):
                if k:
                    by_id[k] = v
        data = {
            "weekly": weekly,
            "patterns": patterns.pattern_table(grades, props, now),
            "proposals": [p for p in props if p.get("status") in ("proposed", "pr_open")],
            "applied": [{"pattern_key": p["pattern_key"], "title": p.get("title"),
                         "week": patterns.week_of(patterns.parse_ts(p["applied_at"]))}
                        for p in props if p.get("status") == "applied" and p.get("applied_at")],
            "note": max(reports, key=lambda r: r["week"]) if reports else None,
            "grades": by_id,
        }
        return data, None
    except Exception as e:
        return None, f"quality data unavailable: {e}"
