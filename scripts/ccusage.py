"""cc-token-dashboard shared parsing/aggregation module.

Single source of truth for reading Claude Code token usage:
- sum_transcript(path): sum token usage over one transcript JSONL.
- session_usage(path): the same, plus the session's subagent transcripts.
- scan_transcripts(files): per-session usage, cwd, branch and last activity, read
  straight from transcripts (default: every JSONL under ~/.claude/projects).
- load_sessions(since, until): read ~/.claude/session-log.csv, filter, dedupe.
- load_cloud_sessions(): latest row per session from Supabase, when configured.
- repo_from_cwd(cwd): derive 'owner/name' from `git remote get-url origin`.
- build_report(by, since, until): merge the sources and group by pr/branch/repo.

stdlib only; `git` on PATH for repo_from_cwd. `gh` not required here.
"""
import csv
import json
import os
import pathlib
import re
import subprocess
import urllib.request
from collections import defaultdict

LOG_PATH = pathlib.Path.home() / ".claude" / "session-log.csv"
PROJECTS_DIR = pathlib.Path.home() / ".claude" / "projects"
TOKEN_KEYS = ("input", "output", "cache_read", "cache_create", "total", "turns")

_REPO_CACHE = {}
_REPO_RE = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", re.IGNORECASE)


def _usage_lines(path):
    """Yield (line, usage) for every line of a transcript JSONL that carries
    message.usage. Malformed lines are skipped individually; an unreadable file
    raises OSError."""
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            if '"usage"' not in raw:  # cheap pre-filter: most lines are not API responses
                continue
            try:
                d = json.loads(raw)
            except Exception:
                continue
            msg = d.get("message") if isinstance(d, dict) else None
            u = msg.get("usage") if isinstance(msg, dict) else None
            if isinstance(u, dict) and u:
                yield d, u


def _empty():
    return dict(input=0, output=0, cache_read=0, cache_create=0, turns=0, total=0)


def _add(acc, seen, d, u):
    """Add one usage line to acc unless already counted. Claude Code writes one API
    response as one line per content block, each repeating the same usage."""
    key = (d["message"].get("id"), d.get("requestId"))
    if key != (None, None):
        if key in seen:
            return
        seen.add(key)
    tin = u.get("input_tokens") or 0
    tout = u.get("output_tokens") or 0
    tcr = u.get("cache_read_input_tokens") or 0
    tcc = u.get("cache_creation_input_tokens") or 0
    acc["input"] += tin
    acc["output"] += tout
    acc["cache_read"] += tcr
    acc["cache_create"] += tcc
    acc["total"] += tin + tout + tcr + tcc
    acc["turns"] += 1


def _sum_files(paths):
    acc, seen = _empty(), set()
    for p in paths:
        for d, u in _usage_lines(p):
            _add(acc, seen, d, u)
    return acc


def sum_transcript(path):
    """Sum usage over one transcript JSONL. Returns dict(input, output, cache_read,
    cache_create, turns, total) or None when the file is missing/unreadable."""
    if not path or not pathlib.Path(path).is_file():
        return None
    try:
        return _sum_files([path])
    except Exception:
        return None


def session_usage(transcript_path):
    """Like sum_transcript, plus the subagent transcripts Claude Code stores next to
    the main one in <session-id>/subagents/*.jsonl."""
    if not transcript_path or not pathlib.Path(transcript_path).is_file():
        return None
    p = pathlib.Path(transcript_path)
    try:
        return _sum_files([p] + sorted(p.with_suffix("").rglob("*.jsonl")))
    except Exception:
        return None


def scan_transcripts(files=None):
    """Aggregate usage per sessionId over transcript files (default: every JSONL under
    PROJECTS_DIR, subagent transcripts included — their lines carry the parent's
    sessionId). Unreadable files are skipped. Returns {session_id: {input, output,
    cache_read, cache_create, turns, total, cwd, branch, timestamp_utc}} where branch
    and timestamp_utc come from the session's most recent API response."""
    if files is None:
        files = PROJECTS_DIR.rglob("*.jsonl") if PROJECTS_DIR.is_dir() else []
    sessions, seen = {}, defaultdict(set)
    for path in files:
        try:
            for d, u in _usage_lines(path):
                sid = d.get("sessionId") or pathlib.Path(path).stem
                s = sessions.get(sid)
                if s is None:
                    s = sessions[sid] = {**_empty(), "cwd": "", "branch": "", "timestamp_utc": ""}
                _add(s, seen[sid], d, u)
                s["cwd"] = s["cwd"] or d.get("cwd") or ""
                ts = d.get("timestamp") or ""
                if ts >= s["timestamp_utc"]:
                    s["timestamp_utc"] = ts
                    s["branch"] = d.get("gitBranch") or s["branch"]
        except Exception:
            continue
    return sessions


def load_sessions(since=None, until=None):
    """Read LOG_PATH, filter inclusive on the YYYY-MM-DD prefix of timestamp_utc,
    and dedupe to the latest row per session_id (SessionEnd fires on each resume).
    Returns [] when the log is missing."""
    rows = []
    if not LOG_PATH.exists():
        return rows
    with LOG_PATH.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            day = r["timestamp_utc"][:10]
            if since and day < since:
                continue
            if until and day > until:
                continue
            rows.append(r)
    latest = {}
    for r in rows:
        latest[r["session_id"]] = r
    return list(latest.values())


def supabase_get(path):
    """All rows of a PostgREST GET. `path` is what follows /rest/v1/, query included.
    Needs CC_USAGE_SUPABASE_URL and CC_USAGE_SUPABASE_SECRET_KEY; raises on any error."""
    url = os.environ.get("CC_USAGE_SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("CC_USAGE_SUPABASE_SECRET_KEY", "")
    sep = "&" if "?" in path else "?"
    # shortcut: pages of 1000 = Supabase's default max-rows; lower that setting and rows go missing.
    page, rows = 1000, []
    while True:
        req = urllib.request.Request(
            f"{url}/rest/v1/{path}{sep}limit={page}&offset={len(rows)}",
            headers={"apikey": key},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            batch = json.load(r)
        rows += batch
        if len(batch) < page:
            return rows


def load_cloud_sessions():
    """Latest row per session from the Supabase view cc_usage_sessions. Needs
    CC_USAGE_SUPABASE_URL and CC_USAGE_SUPABASE_SECRET_KEY (keep the secret key on
    your own machine only). Returns (rows, error): ([], None) when not configured,
    ([], message) on failure so callers can still show local data."""
    if not (os.environ.get("CC_USAGE_SUPABASE_URL") and os.environ.get("CC_USAGE_SUPABASE_SECRET_KEY")):
        return [], None
    try:
        return supabase_get("cc_usage_sessions?select=*&order=created_at.desc"), None
    except Exception as e:
        return [], f"cloud sessions unavailable: {e}"


def repo_from_cwd(cwd):
    """Derive 'owner/name' from `git -C cwd remote get-url origin`. Memoized per cwd
    in _REPO_CACHE. Returns '' on any failure (empty cwd, non-git, no GitHub remote)."""
    if not cwd:
        return ""
    cached = _REPO_CACHE.get(cwd, ...)
    if cached is not ...:
        return cached
    repo = ""
    try:
        out = subprocess.run(
            ["git", "-C", cwd, "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5,
        )
        if out.returncode == 0 and out.stdout:
            m = _REPO_RE.search(out.stdout.strip())
            if m:
                repo = f"{m.group(1)}/{m.group(2)}"
    except Exception:
        repo = ""
    _REPO_CACHE[cwd] = repo
    return repo


def _row(session_id, cwd, branch, pr_number, timestamp_utc, source, repo, usage, remote_session_id=""):
    return {"session_id": session_id, "remote_session_id": remote_session_id or "", "branch": branch or "", "pr_number": pr_number or "",
            "timestamp_utc": timestamp_utc or "", "cwd": cwd or "", "source": source,
            "repo": repo if repo is not None else repo_from_cwd(cwd or ""),
            **{k: usage.get(k) or 0 for k in TOKEN_KEYS}}


def build_report(by="pr", since=None, until=None):
    """Merge three sources into one row per session, then group by 'pr', 'branch' or
    'repo'. Later sources win for the same session_id:
      1. Supabase rows (cloud sessions), when configured;
      2. session-log.csv rows whose transcript is outside PROJECTS_DIR;
      3. transcripts under PROJECTS_DIR (live, includes running sessions), taking
         PR numbers from the CSV.
    Date filters apply to each session's last activity (YYYY-MM-DD, inclusive).
    Returns {groups, sessions, totals, by, since, until, cloud_error}."""
    rows = {}
    cloud, cloud_error = load_cloud_sessions()
    for r in cloud:
        rows[r["session_id"]] = _row(r["session_id"], r.get("cwd"), r.get("branch"),
                                     r.get("pr_number"), r.get("created_at"),
                                     r.get("source") or "cloud", r.get("repo") or "", r,
                                     r.get("remote_session_id"))

    scanned = scan_transcripts()
    csv_rows = {s["session_id"]: s for s in load_sessions()}
    for sid, s in csv_rows.items():
        if sid in scanned:
            continue
        usage = sum_transcript(s["transcript_path"])
        if usage is not None:
            rows[sid] = _row(sid, s.get("cwd"), s.get("branch"), s.get("pr_number"),
                             s.get("timestamp_utc"), "local", None, usage)
    for sid, u in scanned.items():
        s = csv_rows.get(sid, {})
        rows[sid] = _row(sid, u["cwd"] or s.get("cwd"), u["branch"] or s.get("branch"),
                         s.get("pr_number"), u["timestamp_utc"], "local", None, u)

    enriched = [r for r in rows.values()
                if not (since and r["timestamp_utc"][:10] < since)
                and not (until and r["timestamp_utc"][:10] > until)]

    groups = defaultdict(lambda: {"key": "", "input": 0, "output": 0, "cache_read": 0,
                                  "cache_create": 0, "total": 0, "turns": 0, "n_sessions": 0})
    for r in enriched:
        if by == "pr":
            key = f"PR {r['pr_number']}" if r["pr_number"] else f"(no PR) {r['branch'] or '-'}"
        elif by == "repo":
            key = r["repo"] or f"(no remote) {pathlib.Path(r['cwd']).name or '-'}"
        else:
            key = r["branch"] or "-"
        g = groups[key]
        g["key"] = key
        for k in TOKEN_KEYS:
            g[k] += r[k]
        g["n_sessions"] += 1

    group_list = sorted(groups.values(), key=lambda g: g["total"], reverse=True)
    totals = {k: sum(r[k] for r in enriched) for k in TOKEN_KEYS}
    return {"groups": group_list, "sessions": enriched, "totals": totals, "by": by,
            "since": since, "until": until, "cloud_error": cloud_error}
