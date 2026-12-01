"""Point ~/.claude/settings.json's statusLine at this plugin's scripts/statusline.py.

Plugins cannot register a status line, and the plugin's path contains its version,
so re-run this after each plugin upgrade. Refuses to replace a different statusLine
unless --force is given. Prints what it did.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SETTINGS = pathlib.Path.home() / ".claude" / "settings.json"


def statusline_command(root):
    r = root.as_posix()
    return f'bash "{r}/hooks/run.sh" "{r}/scripts/statusline.py"'


def install(settings_path, root, force=False):
    """Return a message; write settings only when safe."""
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    command = statusline_command(root)
    current = (data.get("statusLine") or {}).get("command", "")
    ours = "scripts/statusline.py" in current and "cc-token-dashboard" in current
    if current and current != command and not ours and not force:
        return f"NOT CHANGED: statusLine already runs: {current}\nRe-run with --force to replace it."
    data["statusLine"] = {"type": "command", "command": command}
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return f"statusLine set to: {command}"


if __name__ == "__main__":
    print(install(SETTINGS, ROOT, force="--force" in sys.argv))
