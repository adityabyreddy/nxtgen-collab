import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.runtime.docker_manager import DockerManager


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.container = self.client.containers.create.return_value
        self.environment = patch.dict("os.environ", {
            "COPILOT_PLAN_TOKEN": "read-only-secret",
            "GH_TOKEN": "implementation-secret",
            "COPILOT_GITHUB_TOKEN": "other-secret",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.docker = patch("app.runtime.docker_manager.docker.from_env", return_value=self.client)
        self.docker.start()
        self.addCleanup(self.docker.stop)
        self.manager = DockerManager()

    def logs(self, stdout, stderr):
        def get_logs(*, stdout, stderr):
            return self.stdout if stdout else self.stderr
        self.stdout, self.stderr = stdout, stderr
        self.container.logs.side_effect = get_logs

    def test_private_clone_failure_redacts_credentials(self):
        self.container.wait.return_value = {"StatusCode": 128}
        self.logs(b"", b"clone failed: read-only-secret https://user:password@github.com/x/y\n")
        with self.assertRaises(RuntimeError) as caught:
            self.manager.plan({"key": "GM-3"}, "https://github.com/example/private.git")
        message = str(caught.exception)
        self.assertIn("failed (128)", message)
        self.assertIn("clone failed", message)
        self.assertNotIn("read-only-secret", message)
        self.assertNotIn("password", message)
        env = self.client.containers.create.call_args.kwargs["environment"]
        self.assertEqual(env["COPILOT_GITHUB_TOKEN"], "read-only-secret")
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("implementation-secret", str(env))

    def test_copilot_failure_and_empty_fallback(self):
        self.container.wait.return_value = {"StatusCode": 1}
        self.logs(b"", b"Copilot planning failed: unavailable\n")
        with self.assertRaisesRegex(RuntimeError, r"failed \(1\).*Copilot planning failed"):
            self.manager.plan({}, "https://github.com/example/repo")
        self.logs(b"", b"")
        with self.assertRaisesRegex(RuntimeError, "No diagnostic output"):
            self.manager.plan({}, "https://github.com/example/repo")

    def test_success_parses_only_stdout(self):
        self.container.wait.return_value = {"StatusCode": 0}
        expected = {"base_sha": "a" * 40, "plan": {"task_summary": "test"}}
        self.logs(json.dumps(expected).encode(), b"Copilot warning on stderr\n")
        self.assertEqual(self.manager.plan({}, "https://github.com/example/repo"), expected)
        self.container.logs.assert_any_call(stdout=True, stderr=False)
        self.container.logs.assert_any_call(stdout=False, stderr=True)

    def test_invalid_output_and_credential_url(self):
        self.container.wait.return_value = {"StatusCode": 0}
        self.logs(b"not-json", b"warning")
        with self.assertRaisesRegex(RuntimeError, "invalid JSON"):
            self.manager.plan({}, "https://github.com/example/repo")
        with self.assertRaises(ValueError):
            self.manager.plan({}, "https://token@github.com/example/repo")


class WorkerScriptTests(unittest.TestCase):
    def test_plan_modes_with_mocked_commands(self):
        bash = shutil.which("bash")
        if os.name == "nt":
            git = shutil.which("git")
            candidate = Path(git).parent.parent / "bin" / "bash.exe" if git else None
            bash = str(candidate) if candidate and candidate.is_file() else None
        if not bash:
            self.skipTest("Bash is not available")
        script = Path(__file__).parent / "workers" / "copilot-woker" / "run.sh"
        harness = r'''
if command -v cygpath >/dev/null 2>&1; then PROJECT_WORKDIR=$(cygpath -u "$PROJECT_WORKDIR"); fi
git() {
  case " $* " in
    *" clone "*)
      [[ "${GH_TOKEN:-}" == "$COPILOT_GITHUB_TOKEN" ]] || return 90
      [[ "$*" == *credential.https://github.com.helper* ]] || return 91
      if [[ "$SCENARIO" == clone_fail ]]; then echo 'private clone failed' >&2; return 7; fi
      mkdir -p "$PROJECT_WORKDIR" ;;
    *" rev-parse "*) printf '%040d\n' 0 ;;
    *" remote remove origin "*) : ;;
    *) return 92 ;;
  esac
}
jq() {
  case "$1" in
    -n) echo '{}' ;;
    -e) read -r input || true; [[ "$input" == \{*\} ]] ;;
    -cn) echo '{"base_sha":"0000000000000000000000000000000000000000","plan":{"task_summary":"ok"}}' ;;
    *) return 93 ;;
  esac
}
copilot() {
  [[ -z "${GH_TOKEN:-}" ]] || return 94
  echo 'copilot diagnostic' >&2
  if [[ "$SCENARIO" == copilot_fail ]]; then return 8; fi
  echo '{"task_summary":"ok"}'
}
source "$1"
'''
        with tempfile.TemporaryDirectory() as directory:
            for scenario, code in (("clone_fail", 7), ("copilot_fail", 8), ("success", 0)):
                env = {**os.environ, "WORKER_MODE": "plan", "TASK_JSON": "{}",
                       "GIT_REPO_URL": "https://github.com/example/repo",
                       "COPILOT_GITHUB_TOKEN": "read-only-secret", "SCENARIO": scenario,
                       "PROJECT_WORKDIR": str(Path(directory) / scenario)}
                env.pop("GH_TOKEN", None)
                result = subprocess.run([bash, "-c", harness, "test", str(script)], env=env,
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                if scenario == "clone_fail":
                    self.assertIn("Repository clone failed (exit 7)", result.stderr)
                    self.assertEqual(result.stdout, "")
                elif scenario == "copilot_fail":
                    self.assertIn("Copilot planning failed (exit 8)", result.stderr)
                    self.assertEqual(result.stdout, "")
                else:
                    self.assertEqual(json.loads(result.stdout)["plan"]["task_summary"], "ok")
                    self.assertIn("copilot diagnostic", result.stderr)


if __name__ == "__main__":
    unittest.main()
