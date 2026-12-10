"""The grading subagents must stay limited to the tools they need (session text is untrusted)."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOLS = "Read, Write, Bash, ToolSearch, mcp__claude-code-remote__list_events"
GRADE = (ROOT / "quality" / "grade-prompt.md").read_text()


class GraderAgentTest(unittest.TestCase):
    def test_agent_tools_are_the_allowlist(self):
        text = (ROOT / "agents" / "cc-quality-grader.md").read_text()
        head = re.match(r"---\n(.*?)\n---\n", text, re.S).group(1)
        fields = dict(line.partition(": ")[::2] for line in head.splitlines())
        self.assertEqual(fields["name"], "cc-quality-grader")
        self.assertEqual(fields["tools"], TOOLS)

    def test_grade_prompt_dispatches_only_that_agent(self):
        self.assertIn("subagent type `cc-token-dashboard:cc-quality-grader`", GRADE)
        self.assertNotIn("general-purpose", GRADE)
        self.assertIn("error: subagent type cc-token-dashboard:cc-quality-grader unavailable", GRADE)

    def test_grader_prompt_names_every_agent_tool(self):
        line = re.search(r"Call no tool other than (.*?)Make", GRADE, re.S).group(1)
        for tool in TOOLS.split(", "):
            self.assertIn(tool.rsplit("__", 1)[-1], line)


if __name__ == "__main__":
    unittest.main()
