"""Tests for scripts/statusline.py and scripts/install_statusline.py."""
import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import ccusage
import install_statusline
import statusline


def _line(sid, mid, tokens):
    return json.dumps({"sessionId": sid, "requestId": mid, "timestamp": "2026-05-01T10:00:00Z",
                       "cwd": "/w/a", "gitBranch": "feat",
                       "message": {"id": mid, "usage": {"input_tokens": tokens}}})


class StatusLineTests(unittest.TestCase):
    def test_session_and_today_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = pathlib.Path(tmp)
            (proj / "me.jsonl").write_text(_line("me", "m1", 1500) + "\n" + _line("me", "m1", 1500) + "\n")
            (proj / "other.jsonl").write_text(_line("other", "m2", 2_000_000) + "\n")
            ccusage._REPO_CACHE["/w/a"] = "alice/a"
            self.addCleanup(ccusage._REPO_CACHE.pop, "/w/a", None)
            line = statusline.status_line({"session_id": "me", "transcript_path": str(proj / "me.jsonl"),
                                           "workspace": {"current_dir": "/w/a"}})
        self.assertEqual(line, "alice/a · feat · session 1.5k · today 2.0M")

    def test_new_session_without_transcript(self):
        line = statusline.status_line({"session_id": "x", "cwd": "/no/such/dir"})
        self.assertEqual(line, "dir · session 0 · today 0")


class InstallStatusLineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = pathlib.Path(tmp.name) / "settings.json"
        self.root = pathlib.Path("/plugins/cc-token-dashboard/1.1.0")
        self.cmd = install_statusline.statusline_command(self.root)

    def _read(self):
        return json.loads(self.settings.read_text())

    def test_fresh_install_keeps_other_settings(self):
        self.settings.write_text(json.dumps({"env": {"A": "1"}}))
        install_statusline.install(self.settings, self.root)
        self.assertEqual(self._read(), {"env": {"A": "1"},
                                        "statusLine": {"type": "command", "command": self.cmd}})

    def test_refuses_to_replace_another_status_line_without_force(self):
        other = {"statusLine": {"type": "command", "command": "bash other.sh"}}
        self.settings.write_text(json.dumps(other))
        msg = install_statusline.install(self.settings, self.root)
        self.assertTrue(msg.startswith("NOT CHANGED"))
        self.assertEqual(self._read(), other)
        install_statusline.install(self.settings, self.root, force=True)
        self.assertEqual(self._read()["statusLine"]["command"], self.cmd)

    def test_upgrade_replaces_older_version_of_ours(self):
        old = install_statusline.statusline_command(pathlib.Path("/plugins/cc-token-dashboard/1.0.0"))
        self.settings.write_text(json.dumps({"statusLine": {"type": "command", "command": old}}))
        install_statusline.install(self.settings, self.root)
        self.assertEqual(self._read()["statusLine"]["command"], self.cmd)


if __name__ == "__main__":
    unittest.main()
