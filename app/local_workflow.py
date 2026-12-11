"""Run an assigned Jira task with a terminal approval boundary."""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from app import db, jira_client

ROLES = {
    "Backend developer": "Focus on server behavior, APIs, persistence and security.",
    "Frontend developer": "Focus on accessible UI, interactions and browser behavior.",
    "QA and test developer": "Focus on actual routes and behavior, isolated persistence and reproducible tests.",
    "DevOps developer": "Focus on deployment, automation, infrastructure and operational safety.",
    "General developer": "Address the task across the relevant components.",
}


def command(args, cwd=None, capture=True):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"}
    return subprocess.run(args, cwd=cwd, text=True, check=True, capture_output=capture, stdin=subprocess.DEVNULL, env=env).stdout.strip() if capture else subprocess.run(args, cwd=cwd, check=True, stdin=subprocess.DEVNULL, env=env)


def copilot(prompt, workspace, writable=False):
    args = ["copilot", "-p", prompt, "--silent", "--no-color", "--no-ask-user",
            "--disable-builtin-mcps", "--no-custom-instructions", "--disallow-temp-dir",
            "--deny-tool=shell", "--deny-tool=write" if not writable else "--allow-tool=write",
            "--available-tools", "view", "grep", "glob"]
    if writable:
        args += ["edit", "create"]
    return command(args, workspace)


def parse_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    return json.loads(text)


def load_task(project_id, issue_key):
    project = db.get_project(project_id)
    if not project or not project.git_repo_url or not project.jira_project_url:
        raise ValueError("Project, repository URL, and Jira project URL must be configured")
    issue = jira_client.fetch_issue_snapshot(project.jira_project_url, issue_key)
    return {"project_id": project_id, "project_title": project.name,
            "repository": project.git_repo_url, **issue}


def prepare(task, workspace):
    command(["git", "clone", "--", task["repository"], str(workspace)])
    base = command(["git", "rev-parse", "HEAD"], workspace)
    if not re.fullmatch(r"[0-9a-f]{40,64}", base):
        raise ValueError("Could not resolve repository base commit")
    return base


def create_plan(task, workspace, base):
    task_json = json.dumps(task, ensure_ascii=False)
    routing = parse_json(copilot("Choose one role from " + json.dumps(list(ROLES)) +
        ". Return only JSON with role and reason. Task: " + task_json, workspace))
    role = routing["role"]
    if role not in ROLES or not isinstance(routing.get("reason"), str) or not routing["reason"].strip():
        raise ValueError("Copilot returned an invalid role selection")
    plan = parse_json(copilot(
        "Inspect the repository and tests. Return only JSON with understanding (string), "
        "acceptance_criteria, files, prerequisites, steps, checks and blockers (arrays of strings). "
        "Reserve blockers exclusively for unresolved decisions, missing access, or missing inputs that make implementation impossible. "
        "Put dependency setup, small testability refactors, and test collection checks in prerequisites or steps, not blockers. "
        "Never omit a genuine blocker. The controller stops whenever blockers is nonempty. "
        "For Python pytest use exactly 'python -m pytest -q'; the controller creates an isolated environment and installs the project and pytest after approval. "
        "Other supported checks are pytest, npm test, and npm run without shell operators; do not propose uv run or commands outside these forms. "
        "For API testing inspect actual routes, including user and goal create, list, fetch, update and delete where present. "
        "Propose the smallest seam needed to mock reads and writes (for example an injectable connection factory "
        "at app creation if routes share a connection opener), and preserve existing temporary-SQLite integration coverage. "
        "For unittest.TestCase subclasses, "
        "verify pytest collection before proposing renames: pytest collects TestCase subclasses regardless of class name. "
        "Do not change files or execute commands. Role: " + role + ". " + ROLES[role] +
        " Task: " + task_json, workspace))
    if not isinstance(plan.get("understanding"), str) or not plan["understanding"].strip():
        raise ValueError("Plan lacks an understanding")
    for key in ("acceptance_criteria", "files", "prerequisites", "steps", "checks", "blockers"):
        if not isinstance(plan.get(key), list) or not all(isinstance(item, str) and item.strip() for item in plan[key]):
            raise ValueError(f"Invalid plan field: {key}")
    if not all(plan[k] for k in ("acceptance_criteria", "files", "steps", "checks")):
        raise ValueError("Plan is missing required details")
    for check in plan["checks"]:
        check_arguments(check)
    return {"task": task, "base_sha": base, "role": role, "role_reason": routing["reason"], "plan": plan}


def check_arguments(check):
    if re.search(r"[;&|<>`\r\n]", check):
        raise ValueError(f"Check cannot be run safely without a shell: {check}")
    args = shlex.split(check, posix=os.name != "nt")
    if not args or Path(args[0]).name.lower() not in {"pytest", "pytest.exe", "python", "python.exe", "npm", "npm.cmd"}:
        raise ValueError(f"Unsupported check: {check}")
    if Path(args[0]).name.lower().startswith("python") and (len(args) < 3 or args[1:3] != ["-m", "pytest"]):
        raise ValueError(f"Only python -m pytest is supported: {check}")
    if Path(args[0]).name.lower().startswith("npm") and (len(args) < 2 or args[1] not in {"test", "run"}):
        raise ValueError(f"Unsupported npm check: {check}")
    return args


def implement(approved, workspace):
    task, plan = approved["task"], approved["plan"]
    key = task["key"]
    branch = "feat/" + key
    if command(["git", "ls-remote", "--heads", "origin", branch], workspace):
        raise RuntimeError(f"Remote branch {branch} already exists; stopping to avoid overwriting it")
    command(["git", "checkout", "-b", branch, approved["base_sha"]], workspace)
    prompt = ("Implement precisely this approved plan. Do not run commands. " + ROLES[approved["role"]] +
              " Approved plan and task: " + json.dumps(approved, ensure_ascii=False))
    print(copilot(prompt, workspace, writable=True), flush=True)
    python_env = None
    if any(Path(check_arguments(c)[0]).name.lower().startswith(("python", "pytest")) for c in plan["checks"]):
        env_dir = workspace.parent / "check-venv"
        print("Preparing isolated Python environment with project dependencies and pytest...", flush=True)
        command([sys.executable, "-m", "venv", str(env_dir)], workspace)
        python_env = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        command([str(python_env), "-m", "pip", "install", "--no-cache-dir", ".", "pytest"], workspace)
    for check in plan["checks"]:
        print(f"Running check: {check}", flush=True)
        args = check_arguments(check)
        if Path(args[0]).name.lower().startswith("pytest"):
            args = [str(python_env), "-m", "pytest", *args[1:]]
        elif Path(args[0]).name.lower().startswith("python"):
            args[0] = str(python_env)
        result = subprocess.run(args, cwd=workspace, stdin=subprocess.DEVNULL)
        if result.returncode:
            raise RuntimeError(f"Check failed ({result.returncode}): {check}")
        print(f"Passed: {check}", flush=True)
    command(["git", "add", "--all"], workspace)
    if not command(["git", "diff", "--cached", "--name-only"], workspace):
        raise RuntimeError("No changes to commit")
    command(["git", "commit", "-m", f"Task {key} implemented"], workspace)
    command(["git", "push", "origin", branch], workspace)
    url = command(["gh", "pr", "create", "--title", f"Feat: {key} - {task['title']}",
                   "--body", f"Implements {key}.\n\nApproved plan:\n\n" + json.dumps(plan, indent=2),
                   "--head", branch], workspace)
    print(f"Pull request: {url}")


def run(project_id, issue_key, input_fn=input):
    task = load_task(project_id, issue_key)
    with tempfile.TemporaryDirectory(prefix="nextgen-task-") as directory:
        workspace = Path(directory) / "repository"
        base = prepare(task, workspace)
        approved = create_plan(task, workspace, base)
        # Retain the reviewed plan outside the isolated repository checkout.
        plan_dir = db.DB_PATH.parent / "workflow-plans"
        plan_dir.mkdir(parents=True, exist_ok=True)
        plan_path = plan_dir / f"{project_id}-{task['key']}-{uuid.uuid4().hex}.json"
        plan_text = json.dumps(approved, indent=2, ensure_ascii=False)
        plan_path.write_text(plan_text, encoding="utf-8")
        print(f"Plan saved: {plan_path}\n{plan_text}", flush=True)
        if approved["plan"]["blockers"]:
            print("Plan has blockers; implementation stopped.")
            return 1
        try:
            answer = input_fn("\n[A] Approve and implement\n[R] Reject and exit\n> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled.")
            return 1
        if answer != "a":
            print("Rejected.")
            return 1
        if plan_path.read_text(encoding="utf-8") != plan_text:
            raise RuntimeError("Saved plan changed after display; approval is invalid")
        implement(json.loads(plan_text), workspace)
        return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_id", type=int)
    parser.add_argument("issue_key")
    args = parser.parse_args()
    try:
        return run(args.project_id, args.issue_key)
    except (ValueError, KeyError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        print(f"Workflow stopped: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
