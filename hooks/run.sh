#!/usr/bin/env bash
# Resolve a Python 3 interpreter across platforms and exec the script passed as $1.
# Order: python3 (macOS), python (Windows), py -3 (Windows py launcher).
# Exit 0 silently if no interpreter is found — never break a Claude Code session.
set -u

if command -v python3 >/dev/null 2>&1; then
  exec python3 "$@"
elif command -v python >/dev/null 2>&1; then
  exec python "$@"
elif command -v py >/dev/null 2>&1; then
  exec py -3 "$@"
fi

exit 0