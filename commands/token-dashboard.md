---
description: Launch the local Claude Code token-usage dashboard in your browser
---

Launch the token dashboard server in the background and open it in the browser.

Run this bash command (it starts the server detached and prints the URL):

```bash
bash -c 'nohup "${CLAUDE_PLUGIN_ROOT}/hooks/run.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/dashboard.py" --no-open >/dev/null 2>&1 &' && echo "Dashboard: http://127.0.0.1:18765"
```

Then report: "Token dashboard running at http://127.0.0.1:18765 — open it in your browser. Group by PR/branch/repo, set Plan $ to match your plan, and hit Refresh to re-parse live."