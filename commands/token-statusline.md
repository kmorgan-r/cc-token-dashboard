---
description: Show repo, branch and token usage in the Claude Code status line
---

Run this bash command:

```bash
bash "${CLAUDE_PLUGIN_ROOT}/hooks/run.sh" "${CLAUDE_PLUGIN_ROOT}/scripts/install_statusline.py"
```

If the output starts with `NOT CHANGED`, tell the user which status line command is already configured and ask whether to replace it. Only if they agree, run the same command with ` --force` appended.

Otherwise report: "Status line installed. It shows repo · branch · session tokens · today's tokens and updates after each reply. Re-run /token-statusline after upgrading the plugin."
