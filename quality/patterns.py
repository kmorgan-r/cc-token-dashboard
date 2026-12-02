"""Which recurring patterns qualify for a fix, and before/after counts. Pure functions, stdlib only."""
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
WINDOW = timedelta(days=28)
RECUR = timedelta(days=21)
SUPPRESS = timedelta(days=56)  # same as the weekly run's suppress_until fill-in
MIN_SESSIONS = 2
_TS = re.compile(r"^(.*?[T ]\d\d:\d\d:\d\d)(?:\.(\d+))?(.*)$")
_EPOCH = datetime.min.replace(tzinfo=UTC)


def parse_ts(s):
    """ISO string (Z or offset, 0-6+ fraction digits) -> aware UTC datetime. Py3.9-safe."""
    s = s.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    m = _TS.match(s)
    if not m:
        raise ValueError("bad timestamp: %r" % s)
    base, frac, tz = m.groups()
    dt = datetime.fromisoformat("%s.%s%s" % (base, (frac or "")[:6].ljust(6, "0"), tz))
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC)


def week_of(ts):
    d = ts.astimezone(UTC).date()
    return (d - timedelta(days=d.weekday())).isoformat()


def _ts(v):
    return parse_ts(v) if v else None


def _sessions(grades, aliases=None):
    """[(rid, created, finding_with_canonical_key)] — one row per finding."""
    aliases = aliases or {}
    out = []
    for gr in grades:
        created = parse_ts(gr["session_created_at"])
        for f in gr.get("findings") or []:
            k = f.get("pattern_key")
            if k:
                out.append((gr["remote_session_id"], created, dict(f, pattern_key=aliases.get(k, k))))
    return out


def _latest(proposals, aliases=None):
    aliases = aliases or {}
    best = {}
    for pr in proposals:
        k = aliases.get(pr["pattern_key"], pr["pattern_key"])
        rank = (_ts(pr.get("created_at")) or _EPOCH, pr.get("id") or 0)
        if k not in best or rank > best[k][0]:
            best[k] = (rank, pr)
    return {k: v[1] for k, v in best.items()}


def _common(rows, field, fallback=""):
    """Most frequent value of field; tie -> the one from the most recent session."""
    c = Counter(f.get(field) for _, _, f in rows if f.get(field))
    if not c:
        return fallback
    top = max(c.values())
    for _, _, f in sorted(rows, key=lambda r: r[1], reverse=True):
        if c.get(f.get(field)) == top:
            return f[field]


def _first3(rows, field):
    seen = []
    for _, _, f in sorted(rows, key=lambda r: r[1], reverse=True):
        v = f.get(field)
        if v and v not in seen:
            seen.append(v)
    return seen[:3]


def candidates(grades, proposals, now, aliases=None):
    cutoff = now - WINDOW
    by_key = {}
    for row in _sessions(grades, aliases):
        if row[1] >= cutoff:
            by_key.setdefault(row[2]["pattern_key"], []).append(row)
    latest = _latest(proposals, aliases)
    out = []
    for key, rows in by_key.items():
        fix_target = _common(rows, "fix_target")
        if fix_target == "model_behavior":
            continue
        action, attempt, pid, use = "new", 1, None, rows
        pr = latest.get(key)
        if pr:
            st = pr["status"]
            if st in ("proposed", "pr_open", "not_working"):
                continue
            if st == "rejected":
                su = _ts(pr.get("suppress_until")) or (_ts(pr.get("rejected_at")) or now) + SUPPRESS
                if su > now:
                    continue
            elif st == "applied":
                t = _ts(pr.get("applied_at")) or _ts(pr.get("created_at"))
                after = [r for r in rows if r[1] > t]
                inside = [r for r in after if r[1] <= t + RECUR]
                late = [r for r in after if r[1] > t + RECUR]
                if len({r[0] for r in inside}) >= MIN_SESSIONS:
                    use = inside
                    if (pr.get("attempt") or 1) >= 2:
                        action, attempt, pid = "not_working", 2, pr["id"]
                    else:
                        action, attempt = "retry", 2
                elif len({r[0] for r in late}) >= MIN_SESSIONS:
                    use = late
                else:
                    continue
        if action == "new" and len({r[0] for r in use}) < MIN_SESSIONS:
            continue
        out.append({
            "pattern_key": key, "fix_target": fix_target, "target": _common(rows, "target"),
            "action": action, "attempt": attempt,
            "evidence": sorted({r[0] for r in use}),
            "summaries": _first3(use, "summary"), "fixes": _first3(use, "fix"),
            "proposal_id": pid,
        })
    out.sort(key=lambda c: (-len(c["evidence"]), c["pattern_key"]))
    return out


def _counts(rows, graded, key, lo, hi):
    sess = {r[0] for r in rows if r[2]["pattern_key"] == key and lo <= r[1] < hi}
    return {"sessions": len(sess),
            "graded": len({rid for rid, c in graded.items() if lo <= c < hi})}


def pattern_table(grades, proposals, now):
    rows = _sessions(grades)
    graded = {gr["remote_session_id"]: parse_ts(gr["session_created_at"]) for gr in grades}
    latest = _latest(proposals)
    cutoff = now - WINDOW
    keys = {r[2]["pattern_key"] for r in rows if r[1] >= cutoff} | set(latest)
    table = []
    for key in keys:
        mine = [r for r in rows if r[2]["pattern_key"] == key]
        pr = latest.get(key) or {}
        t = _ts(pr.get("applied_at")) if pr.get("status") == "applied" else None
        table.append({
            "pattern_key": key,
            "fix_target": _common(mine, "fix_target", pr.get("fix_target", "")),
            "target": _common(mine, "target", pr.get("target", "")),
            "recent": len({r[0] for r in mine if r[1] >= cutoff}),
            "status": pr.get("status", ""),
            "applied_week": week_of(t) if t else None,
            "before": _counts(rows, graded, key, t - WINDOW, t) if t else None,
            "after": _counts(rows, graded, key, t, min(t + WINDOW, now)) if t else None,
        })
    table.sort(key=lambda r: (-r["recent"], r["pattern_key"]))
    return table
