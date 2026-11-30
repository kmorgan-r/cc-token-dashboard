"""SessionEnd hook: append a row to ~/.claude/session-log.csv so sessions can be
joined against transcript JSONLs by branch/PR.

Reads the hook payload (session_id, transcript_path) from stdin, resolves branch via
git and PR number via gh (both best-effort, short timeouts, empty fallbacks), and
appends a CSV row. A missing gh, detached HEAD, or non-git cwd all still produce a
usable row. Never raises — this is observability tooling that must not disrupt a session.
"""
import csv
import datetime
import json
import os
import pathlib
import subprocess
import sys
import urllib.parse

LOG_PATH = pathlib.Path.home() / ".claude" / "session-log.csv"
HEADER = ["timestamp_utc", "session_id", "cwd", "branch", "pr_number", "transcript_path"]


def git(args, cwd):
    try:
        out = subprocess.run(
            ["git"] + args,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=3,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return ""


def gh_pr_for_branch(branch, cwd):
    """Newest PR (any state) whose head is `branch` in the cwd's GitHub repo, or ''.
    Uses the REST API: `gh pr` needs GraphQL, which Claude Code on the web refuses."""
    if not branch or branch == "-":
        return ""
    head = urllib.parse.quote(branch, safe="/")
    try:
        out = subprocess.run(
            ["gh", "api", f"repos/{{owner}}/{{repo}}/pulls?head={{owner}}:{head}&state=all",
             "--jq", ".[0].number // empty"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return ""


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}

    cwd = os.getcwd()
    session_id = payload.get("session_id", "")
    transcript_path = payload.get("transcript_path", "")
    branch = git(["rev-parse", "--abbrev-ref", "HEAD"], cwd) or "-"
    pr_number = gh_pr_for_branch(branch, cwd)
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    new_file = not LOG_PATH.exists()
    with LOG_PATH.open("a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(HEADER)
        writer.writerow([timestamp, session_id, cwd, branch, pr_number, transcript_path])


if __name__ == "__main__":
    main()