"""Claude Code status line: repo · branch · this session's tokens · today's tokens.

Reads the statusLine JSON payload on stdin and prints one line. "today" counts every
session in the same project folder that was active since local midnight, subagents
included. Install with /token-statusline (see README). Never raises.
"""
import datetime
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ccusage


def fmt(n):
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= div:
            return f"{n / div:.1f}{unit}"
    return str(n)


def status_line(payload):
    session_id = payload.get("session_id", "")
    transcript = payload.get("transcript_path", "")
    cwd = (payload.get("workspace") or {}).get("current_dir") or payload.get("cwd") or ""
    sessions = {}
    if transcript:
        # shortcut: only this project folder; other worktrees of the same repo are not in "today".
        project_dir = pathlib.Path(transcript).parent
        midnight = datetime.datetime.combine(datetime.date.today(), datetime.time()).timestamp()
        files = [p for p in project_dir.rglob("*.jsonl") if p.stat().st_mtime >= midnight]
        sessions = ccusage.scan_transcripts(files)
    me = sessions.get(session_id, {})
    parts = [
        ccusage.repo_from_cwd(cwd) or pathlib.Path(cwd).name,
        me.get("branch", ""),
        f"session {fmt(me.get('total', 0))}",
        f"today {fmt(sum(s['total'] for s in sessions.values()))}",
    ]
    return " · ".join(p for p in parts if p)


def main():
    try:
        print(status_line(json.load(sys.stdin)))
    except Exception:
        print("tokens: n/a")


if __name__ == "__main__":
    main()
