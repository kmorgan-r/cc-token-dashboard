"""Terminal token-usage report. All parsing/aggregation lives in ccusage.py.

Usage:
  python scripts/report.py                       # group by PR (fallback to branch)
  python scripts/report.py --by branch
  python scripts/report.py --by repo
  python scripts/report.py --by session         # raw per-session rows
  python scripts/report.py --since 2026-04-15 --until 2026-04-30
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ccusage


def main():
    ap = argparse.ArgumentParser(description="Per-PR / per-session Claude Code token report.")
    ap.add_argument("--by", choices=["pr", "branch", "repo", "session"], default="pr")
    ap.add_argument("--since", help="YYYY-MM-DD; inclusive lower bound on timestamp_utc date")
    ap.add_argument("--until", help="YYYY-MM-DD; inclusive upper bound on timestamp_utc date")
    args = ap.parse_args()

    report = ccusage.build_report(by=args.by, since=args.since, until=args.until)
    if report["cloud_error"]:
        print(f"warning: {report['cloud_error']}", file=sys.stderr)
    enriched = report["sessions"]
    if not enriched:
        print("No sessions found yet. Run some Claude Code work first.")
        return

    if args.by == "session":
        enriched.sort(key=lambda r: r["total"], reverse=True)
        print(f"{'SESSION':<40} {'BRANCH':<35} {'PR':<6} {'TURNS':>6} {'TOTAL':>15}")
        print("-" * 110)
        for r in enriched:
            print(f"{r['session_id'][:38]:<40} {r['branch'][:33]:<35} {r['pr_number'] or '-':<6} "
                  f"{r['turns']:>6} {r['total']:>15,}")
        return

    groups = report["groups"]
    label = {"pr": "PR / BRANCH", "branch": "BRANCH", "repo": "REPO"}[args.by]
    print(f"{label:<45} {'SESSIONS':>9} {'TURNS':>7} {'INPUT':>12} {'OUTPUT':>10} "
          f"{'CACHE_READ':>14} {'TOTAL':>15}")
    print("-" * 125)
    for g in groups:
        print(f"{g['key'][:43]:<45} {g['n_sessions']:>9} {g['turns']:>7} {g['input']:>12,} "
              f"{g['output']:>10,} {g['cache_read']:>14,} {g['total']:>15,}")
    print()
    grand = report["totals"]["total"]
    print(f"Total across {len(groups)} groups ({len(enriched)} sessions): {grand:,} tokens")


if __name__ == "__main__":
    main()