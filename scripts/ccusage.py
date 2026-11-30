"""cc-token-dashboard shared parsing/aggregation module.

Single source of truth for reading Claude Code token usage:
- sum_transcript(path): sum token usage over a transcript JSONL.
- load_sessions(since, until): read ~/.claude/session-log.csv, filter, dedupe.
- repo_from_cwd(cwd): derive 'owner/name' from `git remote get-url origin`.
- build_report(by, since, until): join the two and group by pr/branch/repo.

stdlib only; `git` on PATH for repo_from_cwd. `gh` not required here.
"""
import csv
import json
import pathlib
import re
import subprocess
from collections import defaultdict

LOG_PATH = pathlib.Path.home() / ".claude" / "session-log.csv"

_REPO_CACHE = {}
_REPO_RE = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", re.IGNORECASE)


def sum_transcript(path):
    """Sum usage over a transcript JSONL. Returns dict(input, output, cache_read,
    cache_create, turns, total) or None when the file is missing/unreadable.
    Malformed JSONL lines are skipped individually."""
    tin = tout = tcr = tcc = turns = 0
    seen = set()
    p = pathlib.Path(path)
    if not path or not p.exists():
        return None
    try:
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                msg = d.get("message") if isinstance(d.get("message"), dict) else None
                u = msg.get("usage") if msg else None
                if not u:
                    continue
                # One API response is written as one line per content block, each repeating its usage.
                key = (msg.get("id"), d.get("requestId"))
                if key != (None, None):
                    if key in seen:
                        continue
                    seen.add(key)
                tin += u.get("input_tokens", 0)
                tout += u.get("output_tokens", 0)
                tcr += u.get("cache_read_input_tokens", 0)
                tcc += u.get("cache_creation_input_tokens", 0)
                turns += 1
    except Exception:
        return None
    return dict(input=tin, output=tout, cache_read=tcr, cache_create=tcc, turns=turns,
                total=tin + tout + tcr + tcc)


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


def build_report(by="pr", since=None, until=None):
    """Join sessions with transcripts and group by 'pr', 'branch', or 'repo'.
    Sessions whose transcript is missing/unreadable are skipped. Returns:
    {groups, sessions, totals, by, since, until}."""
    sessions = load_sessions(since=since, until=until)
    enriched = []
    for s in sessions:
        usage = sum_transcript(s["transcript_path"])
        if usage is None:
            continue
        enriched.append({
            "session_id": s["session_id"],
            "branch": s.get("branch", ""),
            "pr_number": s.get("pr_number", ""),
            "timestamp_utc": s.get("timestamp_utc", ""),
            "cwd": s.get("cwd", ""),
            "repo": repo_from_cwd(s.get("cwd", "")),
            **usage,
        })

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
        for k in ("input", "output", "cache_read", "cache_create", "total", "turns"):
            g[k] += r[k]
        g["n_sessions"] += 1

    group_list = sorted(groups.values(), key=lambda g: g["total"], reverse=True)
    totals = {k: sum(r[k] for r in enriched) for k in ("input", "output", "cache_read",
                                                       "cache_create", "total", "turns")}
    return {"groups": group_list, "sessions": enriched, "totals": totals, "by": by,
            "since": since, "until": until}