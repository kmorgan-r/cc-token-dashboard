"""Validate session-quality rows and read/write Supabase (PostgREST). Stdlib only.

Trust boundary: grader output derives from untrusted transcripts, so every row is
validated here before any network call. CLI: python3 -I quality/store.py <cmd> ...
"""
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I drops the script dir
import patterns  # noqa: E402

OUTCOMES = ("delivered", "partial", "failed", "waiting")
KINDS = ("hidden_workaround", "correction", "friction")
FIX_TARGETS = ("claude_md", "own_skill", "env_setup", "env_network", "plugin_config", "permissions",
               "model_behavior")
STATUSES = ("proposed", "pr_open", "applied", "rejected", "not_working")
EFFICIENCY = (0.1, 0.4, 0.7, 1.0)
RUBRICS = ("eff-v1",)
PASS_LINE = 0.4
WINDOW_DAYS = 28
PAGE = 1000
SECRET_RE = re.compile(r"(sb_secret_|sb_publishable_|(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{16}|gh[pousr]_[A-Za-z0-9]{20}"
                       r"|github_pat_|xox[abpr]-|AKIA[0-9A-Z]{16}|-----BEGIN"
                       r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"  # JWT, e.g. legacy Supabase service_role
                       r"|(?<![A-Za-z0-9])[sr]k_(?:live|test)_[A-Za-z0-9]{10}|AIza[0-9A-Za-z_-]{30})")
_RID = re.compile(r"^session_[A-Za-z0-9]+$")
_TSFMT = "%Y-%m-%dT%H:%M:%SZ"  # no '+', so query strings survive decoding


def norm_key(key):
    k = re.sub(r"[^a-z0-9:/._-]", "", re.sub(r"\s+", "-", key.lower()))
    parts = k.split(":")
    if len(parts) != 3 or not all(parts) or len(k) > 120:
        raise ValueError("pattern_key: need 3 non-empty ':' parts, <=120 chars: %r" % key)
    return k


def _scan(v, field):
    if isinstance(v, str):
        if SECRET_RE.search(v):
            raise ValueError("%s: looks like a secret" % field)
    elif isinstance(v, dict):
        for k, x in v.items():
            _scan(x, "%s.%s" % (field, k))
    elif isinstance(v, list):
        for x in v:
            _scan(x, field)


def _str(v, field, cap, min_len=0):
    if not isinstance(v, str) or not (min_len <= len(v) <= cap):
        raise ValueError("%s: need string of %d-%d chars" % (field, min_len, cap))
    return v


def _int(v, field):
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise ValueError("%s: need int >= 0" % field)
    return v


def _enum(v, field, allowed):
    if v not in allowed or not isinstance(v, str):
        raise ValueError("%s: must be one of %s" % (field, "|".join(allowed)))
    return v


def _ts(v, field):
    try:
        patterns.parse_ts(v)
    except Exception:
        raise ValueError("%s: bad timestamp" % field)
    return v


def _keys(d, required, optional, field):
    if not isinstance(d, dict):
        raise ValueError("%s: need object" % field)
    extra, missing = set(d) - set(required) - set(optional), set(required) - set(d)
    if extra or missing:
        raise ValueError("%s: unknown %s missing %s" % (field, sorted(extra), sorted(missing)))


def _remote_id(v, field):
    if not isinstance(v, str) or len(v) > 64 or not _RID.fullmatch(v):
        raise ValueError("%s: need session_<alnum>" % field)
    return v


def _finding(f, i):
    name = "findings[%d]" % i
    _keys(f, ("kind", "summary", "fix_target", "target", "fix", "pattern_key"), (), name)
    ft = _enum(f["fix_target"], name + ".fix_target", FIX_TARGETS)
    key = norm_key(_str(f["pattern_key"], name + ".pattern_key", 400))
    if key.split(":")[0] != ft:
        raise ValueError("%s.pattern_key: first part must equal fix_target" % name)
    return {"kind": _enum(f["kind"], name + ".kind", KINDS), "summary": _str(f["summary"], name + ".summary", 300),
            "fix_target": ft, "target": _str(f["target"], name + ".target", 120),
            "fix": _str(f["fix"], name + ".fix", 300), "pattern_key": key}


def validate_grade(row, now=None):
    _keys(row, ("remote_session_id", "session_id", "title", "repo", "session_created_at", "graded_through",
                "rubric_version", "grader_model", "outcome", "efficiency", "user_turns", "tool_calls",
                "tool_errors", "cost_usd", "coverage_complete", "findings"), (), "row")
    _scan(row, "row")
    out = {"remote_session_id": _remote_id(row["remote_session_id"], "remote_session_id"),
           "session_id": _str(row["session_id"], "session_id", 200),
           "title": _str(row["title"], "title", 200), "repo": _str(row["repo"], "repo", 200),
           "session_created_at": _ts(row["session_created_at"], "session_created_at"),
           "graded_through": _ts(row["graded_through"], "graded_through"),
           "rubric_version": _enum(row["rubric_version"], "rubric_version", RUBRICS),
           "grader_model": _str(row["grader_model"], "grader_model", 60),
           "outcome": _enum(row["outcome"], "outcome", OUTCOMES)}
    eff = row["efficiency"]
    if isinstance(eff, bool) or eff not in EFFICIENCY:
        raise ValueError("efficiency: must be one of 0.1/0.4/0.7/1.0")
    out["efficiency"] = eff
    for k in ("user_turns", "tool_calls", "tool_errors"):
        out[k] = _int(row[k], k)
    c = row["cost_usd"]
    if c is not None and (isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) or c < 0):
        raise ValueError("cost_usd: need number >= 0 or null")
    out["cost_usd"] = c
    if not isinstance(row["coverage_complete"], bool):
        raise ValueError("coverage_complete: need bool")
    out["coverage_complete"] = row["coverage_complete"]
    fs = row["findings"]
    if not isinstance(fs, list) or len(fs) > 20:
        raise ValueError("findings: need list of <=20")
    out["findings"] = [_finding(f, i) for i, f in enumerate(fs)]
    out["pass"] = eff >= PASS_LINE
    out["hidden_workarounds"] = sum(f["kind"] == "hidden_workaround" for f in out["findings"])
    out["user_corrections"] = sum(f["kind"] == "correction" for f in out["findings"])
    if (eff == 0.1) != (out["hidden_workarounds"] > 0):
        raise ValueError("efficiency: 0.1 if and only if there is a hidden_workaround finding")
    out["graded_at"] = (now or datetime.now(timezone.utc)).isoformat()
    _scan(out, "row")  # norm_key can build a secret prefix from stripped chars
    return out


def _pr_url(v):
    if not isinstance(v, str) or not v.startswith("https://github.com/") or len(v) > 500:
        raise ValueError("pr_url: must start https://github.com/")
    return v


def validate_proposal(p):
    _keys(p, ("pattern_key", "fix_target", "target", "title", "proposed_change", "evidence", "status",
              "attempt"), ("pr_url",), "proposal")
    _scan(p, "proposal")
    ft = _enum(p["fix_target"], "fix_target", tuple(t for t in FIX_TARGETS if t != "model_behavior"))
    key = norm_key(_str(p["pattern_key"], "pattern_key", 400))
    if key.split(":")[0] != ft:
        raise ValueError("pattern_key: first part must equal fix_target")
    ev = p["evidence"]
    if not isinstance(ev, list) or len(ev) > 50:
        raise ValueError("evidence: need list of <= 50 remote ids")
    ev = list(dict.fromkeys(_remote_id(e, "evidence") for e in ev))
    if len(ev) < 2:
        raise ValueError("evidence: need >= 2 distinct remote ids")
    out = {"pattern_key": key, "fix_target": ft, "target": _str(p["target"], "target", 120),
           "title": _str(p["title"], "title", 120), "proposed_change": _str(p["proposed_change"], "proposed_change", 4000),
           "evidence": ev,
           "status": _enum(p["status"], "status", ("proposed", "pr_open")),
           "attempt": p["attempt"]}
    if type(out["attempt"]) is not int or out["attempt"] not in (1, 2):
        raise ValueError("attempt: must be 1 or 2")
    if "pr_url" in p:
        out["pr_url"] = _pr_url(p["pr_url"])
    _scan(out, "proposal")
    return out


def validate_patch(p):
    _keys(p, (), ("status", "pr_url", "applied_at", "rejected_at", "suppress_until"), "patch")
    _scan(p, "patch")
    out = {}
    if "status" in p:
        out["status"] = _enum(p["status"], "status", STATUSES)
    if "pr_url" in p:
        out["pr_url"] = _pr_url(p["pr_url"])
    for k in ("applied_at", "rejected_at", "suppress_until"):
        if k in p:
            out[k] = _ts(p[k], k)
    if not out:
        raise ValueError("patch: empty")
    if out.get("status") == "rejected" and "suppress_until" not in out:
        raise ValueError("patch: status rejected needs suppress_until")
    return out


def request(method, path, body=None, prefer=""):
    base = os.environ.get("CC_USAGE_SUPABASE_URL", "").rstrip("/")
    if not base:
        raise RuntimeError("CC_USAGE_SUPABASE_URL not set")
    headers = {"apikey": os.environ.get("CC_USAGE_SUPABASE_SECRET_KEY") or "proxy-injected",
               "Content-Type": "application/json"}
    if prefer:
        headers["Prefer"] = prefer
    req = urllib.request.Request(base + "/rest/v1/" + path, method=method, headers=headers,
                                 data=None if body is None else json.dumps(body, allow_nan=False).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError("HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:300]))
    try:
        return json.loads(raw) if raw.strip() else None
    except ValueError:  # JSONDecodeError is a ValueError, which main() reports as bad input
        raise RuntimeError("store returned non-JSON: %r" % raw[:100])


def get_all(path):
    # shortcut: pages of 1000 = PostgREST default max-rows; lower that setting and rows go missing.
    rows = []
    while True:
        batch = request("GET", "%s&limit=%d&offset=%d" % (path, PAGE, len(rows)))
        rows += batch
        if len(batch) < PAGE:
            return rows


def _cutoff(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime(_TSFMT)


def _load(file):
    with open(file, encoding="utf-8") as f:
        return json.load(f)


def _arg(argv, flag, default):
    return argv[argv.index(flag) + 1] if flag in argv else default


def _cmd(argv):
    cmd, a = argv[0], argv[1:]
    if cmd == "check":
        validate_grade(_load(a[0]))
        return "ok"
    if cmd == "graded":
        rub = urllib.parse.quote(_arg(a, "--rubric", "eff-v1"), safe="")
        rows = get_all("cc_session_grades?select=remote_session_id,graded_through&rubric_version=eq.%s"
                       "&order=remote_session_id.asc" % rub)
        return json.dumps({r["remote_session_id"]: r["graded_through"] for r in rows})
    if cmd in ("keys", "findings"):
        days = int(_arg(a, "--days", WINDOW_DAYS))
        rows = get_all("cc_session_grades?select=remote_session_id,session_created_at,repo,findings"
                       "&rubric_version=eq.%s&session_created_at=gte.%s&order=session_created_at.asc,remote_session_id.asc"
                       % (RUBRICS[-1], _cutoff(days)))
        if cmd == "findings":
            return json.dumps(rows)
        seen = {}
        for r in rows:
            for k in {f["pattern_key"] for f in r["findings"] or [] if f.get("pattern_key")}:
                seen.setdefault(k, set()).add(r["remote_session_id"])
        return json.dumps(sorted(({"pattern_key": k, "sessions": len(s)} for k, s in seen.items()),
                                 key=lambda x: (-x["sessions"], x["pattern_key"])))
    if cmd == "candidates":
        grades = get_all("cc_session_grades?select=remote_session_id,session_created_at,findings"
                         "&rubric_version=eq.%s&session_created_at=gte.%s&order=remote_session_id.asc"
                         % (RUBRICS[-1], _cutoff(WINDOW_DAYS)))
        props = get_all("cc_improvement_proposals?select=*&order=id.asc")
        aliases = _load(_arg(a, "--aliases", "")) if "--aliases" in a else None
        return json.dumps(patterns.candidates(grades, props, datetime.now(timezone.utc), aliases))
    if cmd == "proposals":
        return json.dumps(get_all("cc_improvement_proposals?select=*&order=id.asc"))
    if cmd == "weekly":
        return json.dumps(get_all("cc_quality_weekly?select=*"))
    if cmd == "put-grade":
        row = validate_grade(_load(a[0]))
        request("POST", "cc_session_grades?on_conflict=remote_session_id,rubric_version", row,
                "resolution=merge-duplicates,return=minimal")
        return "ok %s" % row["remote_session_id"]
    if cmd == "put-proposal":
        request("POST", "cc_improvement_proposals", validate_proposal(_load(a[0])), "return=minimal")
        return "ok"
    if cmd == "patch-proposal":
        if not re.fullmatch(r"[1-9][0-9]*", a[0]):
            raise ValueError("id: need positive integer")
        request("PATCH", "cc_improvement_proposals?id=eq.%s" % a[0], validate_patch(_load(a[1])), "return=minimal")
        return "ok %s" % a[0]
    if cmd == "put-report":
        week = a[0]
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", week) or datetime.strptime(week, "%Y-%m-%d").weekday() != 0:
            raise ValueError("week: need a Monday YYYY-MM-DD")
        with open(a[1], encoding="utf-8") as f:
            text = f.read()
        _str(text, "report", 3000)
        _scan(text, "report")
        request("POST", "cc_quality_reports?on_conflict=week", {"week": week, "summary_md": text},
                "resolution=merge-duplicates,return=minimal")
        return "ok %s" % week
    raise ValueError("unknown command: %s" % cmd)


def main(argv):
    try:
        if not argv:
            raise ValueError("usage: store.py <cmd> ...")
        print(_cmd(argv))
        return 0
    except ValueError as e:  # bad input only: the weekly run may fix the file and retry
        print("error: invalid: %s" % e, file=sys.stderr)
        return 1
    except (RuntimeError, OSError, IndexError, KeyError, TypeError, urllib.error.URLError) as e:
        print("error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
