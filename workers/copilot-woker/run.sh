#!/bin/bash

set -euo pipefail

if [[ "${WORKER_MODE:-implement}" == "plan" ]]; then
    : "${TASK_JSON:?TASK_JSON is required}"
    : "${GIT_REPO_URL:?GIT_REPO_URL is required}"
    : "${COPILOT_GITHUB_TOKEN:?COPILOT_GITHUB_TOKEN is required}"
    # Scope the read-only GitHub token and credential helper to this clone only.
    if GH_TOKEN="$COPILOT_GITHUB_TOKEN" GIT_TERMINAL_PROMPT=0 \
        git -c credential.helper= \
            -c 'credential.https://github.com.helper=!gh auth git-credential' \
            clone --quiet "$GIT_REPO_URL" "$PROJECT_WORKDIR" >&2; then
        :
    else
        status=$?
        printf 'Repository clone failed (exit %s).\n' "$status" >&2
        exit "$status"
    fi
    cd "$PROJECT_WORKDIR"
    base_sha=$(git rev-parse HEAD)
    git remote remove origin
    prompt=$(jq -n --argjson issue "$TASK_JSON" '{instruction: "Read the repository and its tests. Return only JSON with task_summary (string), acceptance_criteria (array of strings), proposed_changes (array of strings), implementation_steps (array of strings), verification_steps (array of strings), and blockers (array of strings). Do not modify files or access remote repositories.", issue: $issue}')
    if plan=$(copilot -p "$prompt"); then
        :
    else
        status=$?
        printf 'Copilot planning failed (exit %s).\n' "$status" >&2
        exit "$status"
    fi
    if ! printf '%s' "$plan" | jq -e -s 'length == 1 and (.[0] | type == "object")' >/dev/null 2>&1; then
        printf 'Copilot planning output is not a JSON object.\n' >&2
        exit 1
    fi
    jq -cn --arg sha "$base_sha" --argjson plan "$plan" '{base_sha:$sha,plan:$plan}'
    exit 0
fi

echo "Starting the worker script..."

echo "Preparing the environment..."
git config --global user.name "AI Bot"
git config --global user.email "ai-dev-bot@nxtgencollab.com"

: "${TASK_ID:?TASK_ID is required}"
: "${TASK_TITLE:?TASK_TITLE is required}"
: "${TASK_DESCRIPTION:?TASK_DESCRIPTION is required}"
: "${GIT_REPO_URL:?GIT_REPO_URL is required}"

jq -n \
  --arg id "$TASK_ID" \
  --arg title "$TASK_TITLE" \
  --arg description "$TASK_DESCRIPTION" \
  '{id: $id, title: $title, description: $description}' > /opt/task.json

echo "Task information populated dynamically."
echo "Task ID: $TASK_ID"
echo "Task Title: $TASK_TITLE"

echo "Step-1(Start): Cloning the repository..."
gh auth setup-git
git clone "$GIT_REPO_URL" "$PROJECT_WORKDIR"

cd "$PROJECT_WORKDIR"
git checkout -b "feat/$TASK_ID"
git status
echo "Step-1(End): Repository cloned."

echo "Step-2(Start): Reading the task from task.json..."
TASK=$(cat /opt/task.json)
echo "Step-2(End): Task read as '$TASK'."

echo "Step-3(Start): Executing the task..."
copilot -p "$(cat /opt/task.json)" --allow-all
echo "Step-3(End): Task executed."

echo "Step-4(Start): Committing and pushing changes..."

echo "Cleaning generated development artifacts..."
rm -rf .venv
rm -rf __pycache__
rm -rf .pytest_cache
rm -rf .mypy_cache
rm -rf .ruff_cache

git status
git add .

if git diff --cached --quiet; then
    echo "No changes to commit."
else
    git commit -m "Task $TASK_ID implemented"
    git push origin feat/$TASK_ID
fi

echo "Step-4(End): Changes committed and pushed."
echo "Step-5(Start): Create a pull request..."
gh pr create --title "Feat: $TASK_ID - $TASK_TITLE" --body "This pull request implements task $TASK_ID: $TASK_DESCRIPTION" --head feat/$TASK_ID
echo "Step-5(End): Pull request created."

echo "Worker script completed successfully..."
