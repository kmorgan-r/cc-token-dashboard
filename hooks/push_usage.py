"""Stop hook: upload this session's running token totals to Supabase so sessions in
ephemeral containers (Claude Code on the web) are tracked after the container is gone.

No-op unless CC_USAGE_SUPABASE_URL and CC_USAGE_SUPABASE_KEY (a publishable key) are
set. Appends one row per turn with the session's cumulative totals; readers keep the
latest row per session_id, like load_sessions does for the CSV. Never raises — this is
observability tooling that must not disrupt a session.
"""
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import ccusage
from log_session_end import gh_pr_for_branch, git


def build_row(payload):
    """Return the row to upload, or None when there is nothing to report."""
    session_id = payload.get("session_id", "")
    usage = ccusage.session_usage(payload.get("transcript_path", ""))
    if not session_id or not usage:
        return None
    cwd = payload.get("cwd") or os.getcwd()
    branch = git(["rev-parse", "--abbrev-ref", "HEAD"], cwd)
    # cse_<suffix> in the env maps to session_<suffix>, the id the cloud grading joins on.
    rsid = os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID", "")
    remote_session_id = "session_" + rsid[len("cse_"):] if rsid.startswith("cse_") else ""
    return {
        "session_id": session_id,
        "source": "cloud" if os.environ.get("CLAUDE_CODE_REMOTE") else "local",
        "cwd": cwd,
        "repo": ccusage.repo_from_cwd(cwd),
        "branch": branch,
        "pr_number": gh_pr_for_branch(branch, cwd),
        "remote_session_id": remote_session_id,
        **usage,
    }


def post(url, key, row):
    req = urllib.request.Request(
        f"{url}/rest/v1/cc_token_usage",
        data=json.dumps(row).encode("utf-8"),
        method="POST",
        headers={"apikey": key, "Content-Type": "application/json",
                 "Prefer": "return=minimal"},
    )
    urllib.request.urlopen(req, timeout=5).close()


def main():
    url = os.environ.get("CC_USAGE_SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("CC_USAGE_SUPABASE_KEY", "")
    if not (url and key):
        return
    try:
        row = build_row(json.load(sys.stdin))
        if row is None:
            return
        try:
            post(url, key, row)
        except urllib.error.HTTPError as e:
            if e.code != 400 or b"remote_session_id" not in e.read():
                raise
            # Table not migrated yet (no remote_session_id column): still keep the token row.
            print("cc-token-dashboard: cc_token_usage has no remote_session_id column; "
                  "re-run supabase/cc_token_usage.sql", file=sys.stderr)
            row.pop("remote_session_id", None)
            post(url, key, row)
    except Exception:
        pass


if __name__ == "__main__":
    main()
