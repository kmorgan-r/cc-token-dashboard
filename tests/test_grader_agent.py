"""The grading subagents must stay limited to the tools they need (session text is untrusted)."""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOLS = "Read, Write, Bash, ToolSearch, mcp__claude-code-remote__list_events"


class GraderAgentTest(unittest.TestCase):
    def test_agent_tools_are_the_allowlist(self):
        head = (ROOT / "agents" / "cc-quality-grader.md").read_text().split("---")[1]
        fields = dict(line.split(": ", 1) for line in head.strip().splitlines())
        self.assertEqual(fields["name"], "cc-quality-grader")
        self.assertEqual(fields["tools"], TOOLS)

    def test_grade_prompt_dispatches_only_that_agent(self):
        text = (ROOT / "quality" / "grade-prompt.md").read_text()
        self.assertIn("subagent type `cc-token-dashboard:cc-quality-grader`", text)
        self.assertNotIn("general-purpose", text)


if __name__ == "__main__":
    unittest.main()
