# Running the application

From the project root, start the FastAPI application with:

```powershell
uv run uvicorn main:app --host 127.0.0.1 --port 8002
```

The FastAPI entry point is `main.py` in the project root.

# Local Jira-to-PR workflow

Configure the project's Git repository and Jira project URL in Nextgen Collab,
and set `JIRA_EMAIL` and `JIRA_API_TOKEN` in `.env` as needed. Install Git,
GitHub CLI (`gh`) and GitHub Copilot CLI, and sign in to both GitHub CLIs.
The local Git configuration must have a commit author. The project database
must already contain the selected project. Run from this repository in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m app.local_workflow <project-id> GM-2
```

The workflow clones the configured repository to a temporary directory and
saves the plan under `data/workflow-plans`. It presents one terminal approval
prompt. A rejected or interrupted run never starts implementation. Approved
checks currently support `pytest`, `python -m pytest`, and `npm test`/`npm run`
without shell operators; unsupported checks stop the run. A pre-existing
remote feature branch also stops the run. The command does not merge the PR.
For Python checks, after approval the controller creates a separate virtual
environment and installs the checkout and pytest using pip. Installation must
succeed before checks run; installation or test failures stop the workflow.
