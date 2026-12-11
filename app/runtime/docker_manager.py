import os
import json
import re
from urllib.parse import urlsplit

import docker
from dotenv import load_dotenv


load_dotenv()


class DockerManager:
    def __init__(self):
        self.client = docker.from_env()
        self.worker_image = os.getenv(
            "WORKER_IMAGE",
            "copilot-worker:1.0.1",
        )

    def plan(self, issue: dict, repository: str) -> dict:
        token = os.getenv("COPILOT_PLAN_TOKEN")
        if not token:
            raise RuntimeError("Set COPILOT_PLAN_TOKEN to a Copilot token without repository write access")
        parsed = urlsplit(repository)
        if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Planner requires a GitHub HTTPS repository URL without credentials or query parameters")
        container = self.client.containers.create(
            image=self.worker_image,
            environment={"WORKER_MODE": "plan", "TASK_JSON": json.dumps(issue),
                         "GIT_REPO_URL": repository, "COPILOT_GITHUB_TOKEN": token},
        )
        container.start()
        code = self.wait_for_worker(container)
        stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")
        stderr = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace")
        if code != 0:
            diagnostic = stderr.strip() or stdout.strip() or "No diagnostic output was produced."
            # Never include configured credentials or common token-bearing forms.
            for secret in (token, os.getenv("GH_TOKEN"), os.getenv("COPILOT_GITHUB_TOKEN")):
                if secret:
                    diagnostic = diagnostic.replace(secret, "[REDACTED]")
            diagnostic = re.sub(r"(?i)(authorization\s*:\s*(?:bearer|basic)\s+)\S+", r"\1[REDACTED]", diagnostic)
            diagnostic = re.sub(r"(?i)(https?://)[^\s/@]+:[^\s/@]+@", r"\1[REDACTED]@", diagnostic)
            diagnostic = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)\b", "[REDACTED]", diagnostic)
            raise RuntimeError(f"Planning worker failed ({code}): {diagnostic[-2000:]}")
        try:
            result = json.loads(stdout)
        except (ValueError, TypeError) as exc:
            raise RuntimeError("Planning worker returned invalid JSON on stdout") from exc
        if not isinstance(result, dict):
            raise RuntimeError("Planning worker returned a non-object JSON result")
        return result

    def spawn_worker(
        self,
        task_id: str,
        task_title: str,
        task_description: str,
        git_repo_url: str,
    ):
        environment = {
            "TASK_ID": task_id,
            "TASK_TITLE": task_title,
            "TASK_DESCRIPTION": task_description,
            "GIT_REPO_URL": git_repo_url,
            "GH_TOKEN": os.getenv("GH_TOKEN"),
            "COPILOT_GITHUB_TOKEN": os.getenv("COPILOT_GITHUB_TOKEN"),
        }

        container = self.client.containers.create(
            image=self.worker_image,
            environment=environment,
        )

        container.start()

        return container

    def get_worker_logs(self, container):
        return container.logs().decode("utf-8", errors="replace")

    def wait_for_worker(self, container):
        result = container.wait()

        return result.get("StatusCode", -1)

    def remove_worker(self, container):
        container.remove(force=True)
