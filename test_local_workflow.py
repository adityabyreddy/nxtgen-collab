import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import local_workflow as workflow


TASK = {"project_id": 7, "project_title": "Collab", "repository": "https://github.com/example/repo",
        "key": "GM-2", "title": "Write automated tests for API endpoints",
        "description": "Cover every API route using pytest and mock persistence."}
PLAN = {"understanding": "Test the API routes", "acceptance_criteria": ["All routes covered"],
        "files": ["main.py", "tests/test_users.py"],
        "prerequisites": ["Make pytest available in the implementation environment"],
        "steps": ["Introduce the smallest mockable connection seam and cover user and goal routes",
                  "Preserve temporary SQLite integration tests and verify pytest collection"],
        "checks": ["python -m pytest -q"], "blockers": []}


class WorkflowTest(unittest.TestCase):
    def run_flow(self, answer, plan=None):
        output = io.StringIO()
        replies = [json.dumps({"role": "QA and test developer", "reason": "API test task"}), json.dumps(plan or PLAN)]
        with tempfile.TemporaryDirectory() as data_dir, \
             patch.object(workflow.db, "DB_PATH", Path(data_dir) / "test.db"), \
             patch.object(workflow, "load_task", return_value=TASK) as load, \
             patch.object(workflow, "prepare", return_value="a" * 40), \
             patch.object(workflow, "copilot", side_effect=replies) as copilot, \
             patch.object(workflow, "implement") as implement, contextlib.redirect_stdout(output):
            def inspect_prompt(prompt):
                implement.assert_not_called()
                return answer(prompt)
            result = workflow.run(7, "GM-2", input_fn=inspect_prompt)
        load.assert_called_once_with(7, "GM-2")
        self.assertEqual(copilot.call_count, 2)
        self.assertIn("mock persistence", copilot.call_args_list[1].args[0])
        self.assertIn("Reserve blockers exclusively", copilot.call_args_list[1].args[0])
        self.assertIn("python -m pytest -q", copilot.call_args_list[1].args[0])
        self.assertIn("temporary-SQLite integration coverage", copilot.call_args_list[1].args[0])
        self.assertIn("QA and test developer", output.getvalue())
        self.assertIn("tests/test_users.py", output.getvalue())
        return result, implement, output.getvalue()

    def test_reject(self):
        prompts = []
        result, implement, output = self.run_flow(lambda prompt: prompts.append(prompt) or "R")
        self.assertEqual(result, 1)
        self.assertEqual(len(prompts), 1)
        self.assertIn("mockable connection seam", output)
        self.assertIn("Make pytest available", output)
        implement.assert_not_called()

    def test_genuine_blocker_stops_before_prompt(self):
        blocked = {**PLAN, "blockers": ["Required API specification is unavailable"]}
        prompts = []
        result, implement, output = self.run_flow(lambda prompt: prompts.append(prompt), plan=blocked)
        self.assertEqual(result, 1)
        self.assertFalse(prompts)
        self.assertIn("Required API specification is unavailable", output)
        implement.assert_not_called()

    def test_unsupported_check_is_rejected_before_approval(self):
        replies = [json.dumps({"role": "QA and test developer", "reason": "tests"}),
                   json.dumps({**PLAN, "checks": ["uv run pytest -q"]})]
        with patch.object(workflow, "copilot", side_effect=replies):
            with self.assertRaisesRegex(ValueError, "Unsupported check"):
                workflow.create_plan(TASK, Path("."), "a" * 40)

    def test_approve_once_with_reviewed_plan(self):
        result, implement, output = self.run_flow(lambda _: "A")
        self.assertEqual(result, 0)
        implement.assert_called_once()
        approved = implement.call_args.args[0]
        self.assertEqual(approved["plan"], PLAN)
        self.assertEqual(approved["role"], "QA and test developer")
        self.assertIn(approved["base_sha"], output)

    def test_eof_and_interrupt(self):
        for error in (EOFError, KeyboardInterrupt):
            def cancel(_):
                raise error()
            _, implement, _ = self.run_flow(cancel)
            implement.assert_not_called()

    def test_plan_invocation_denies_writes_and_shell(self):
        with patch.object(workflow, "command", return_value="{}") as command:
            workflow.copilot("plan", ".")
        args = command.call_args.args[0]
        self.assertIn("--deny-tool=write", args)
        self.assertIn("--deny-tool=shell", args)
        self.assertIn("--disable-builtin-mcps", args)

    def test_implementation_receives_reviewed_role_and_plan(self):
        approved = {"task": TASK, "role": "QA and test developer", "role_reason": "tests",
                    "base_sha": "a" * 40, "plan": PLAN}
        def fake_command(args, cwd=None):
            if args[:2] == ["git", "diff"]:
                return "tests/test_api.py"
            if args[:3] == ["gh", "pr", "create"]:
                return "https://github.com/example/repo/pull/1"
            return ""
        with patch.object(workflow, "command", side_effect=fake_command) as commands, \
             patch.object(workflow, "copilot", return_value="Implemented") as copilot, \
             patch.object(workflow.subprocess, "run") as check:
            check.return_value.returncode = 0
            workflow.implement(approved, Path("."))
        self.assertTrue(copilot.call_args.kwargs["writable"])
        self.assertIn(json.dumps(approved, ensure_ascii=False), copilot.call_args.args[0])
        self.assertTrue(any(call.args[0][-4:] == ["install", "--no-cache-dir", ".", "pytest"]
                            for call in commands.call_args_list))
        check.assert_called_once()
        self.assertEqual(check.call_args.args[0][1:], ["-m", "pytest", "-q"])


if __name__ == "__main__":
    unittest.main()
