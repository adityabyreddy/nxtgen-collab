from fastapi import APIRouter, HTTPException, Request

from app import auth, db, jira_client
from app.models import ImplementationPlan, JiraAssigneeUpdate, JiraIssue, Project, ProjectCreate, ProjectUpdate, UserRole
from app.runtime.docker_manager import DockerManager


router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("/{project_id}/issues/{issue_key}/plan")
def get_plan(request: Request, project_id: int, issue_key: str):
    _require_role(request)
    _project_or_404(project_id)
    return db.latest_plan(project_id, issue_key.upper())


@router.post("/{project_id}/issues/{issue_key}/plan")
def generate_plan(request: Request, project_id: int, issue_key: str):
    _require_role(request)
    project = _project_or_404(project_id)
    if not project.git_repo_url:
        raise HTTPException(status_code=400, detail="Configure a repository URL first")
    try:
        issue = jira_client.fetch_issue_snapshot(project.jira_project_url, issue_key)
    except (jira_client.JiraConfigError, jira_client.JiraApiError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    run_id = db.create_plan_run(project_id, issue, project.git_repo_url)
    try:
        result = DockerManager().plan(issue, project.git_repo_url)
        import re
        if not re.fullmatch(r"[0-9a-f]{40}", result["base_sha"]):
            raise ValueError("Worker returned an invalid base commit")
        plan = ImplementationPlan.model_validate(result["plan"])
        db.finish_plan_run(run_id, "ready", plan.model_dump(), result["base_sha"])
    except Exception as exc:
        db.finish_plan_run(run_id, "failed", error=str(exc))
    return db.latest_plan(project_id, issue["key"])


def _require_role(request: Request, owner: bool = False) -> None:
    user_id = auth.session_user_id(request)
    user = db.get_user(user_id) if user_id else None
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if owner and user.role != UserRole.OWNER:
        raise HTTPException(status_code=403, detail="Owner access is required")


def _project_or_404(project_id: int) -> Project:
    project = db.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("", response_model=list[Project])
def list_projects(request: Request) -> list[Project]:
    _require_role(request)
    return db.list_projects()


@router.post("", response_model=Project, status_code=201)
def create_project(request: Request, payload: ProjectCreate) -> Project:
    _require_role(request, owner=True)
    return db.create_project(payload)


@router.get("/{project_id}", response_model=Project)
def get_project(request: Request, project_id: int) -> Project:
    _require_role(request)
    return _project_or_404(project_id)


@router.put("/{project_id}", response_model=Project)
def update_project(request: Request, project_id: int, payload: ProjectUpdate) -> Project:
    _require_role(request, owner=True)
    project = db.update_project(project_id, payload)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.delete("/{project_id}", status_code=204)
def delete_project(request: Request, project_id: int) -> None:
    _require_role(request, owner=True)
    if not db.delete_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")


@router.get("/{project_id}/issues", response_model=list[JiraIssue])
def get_project_issues(request: Request, project_id: int) -> list[JiraIssue]:
    _require_role(request)
    project = _project_or_404(project_id)
    try:
        return jira_client.fetch_project_issues(project.jira_project_url)
    except jira_client.JiraConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except jira_client.JiraApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/{project_id}/issues/{issue_key}/assignees")
def get_issue_assignees(request: Request, project_id: int, issue_key: str) -> list[dict]:
    _require_role(request)
    project = _project_or_404(project_id)
    try:
        server_url = jira_client.parse_server_url(project.jira_project_url)
        return jira_client.fetch_assignable_users(issue_key, server_url)
    except jira_client.JiraConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except jira_client.JiraApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.put("/{project_id}/issues/{issue_key}/assignee")
def update_issue_assignee(
    request: Request, project_id: int, issue_key: str, payload: JiraAssigneeUpdate
) -> dict:
    _require_role(request, owner=True)
    project = _project_or_404(project_id)
    try:
        server_url = jira_client.parse_server_url(project.jira_project_url)
        jira_client.assign_issue(issue_key, payload.account_id, server_url)
        return {
            "message": "Issue assigned successfully",
            "issue_key": issue_key,
            "account_id": payload.account_id,
        }
    except jira_client.JiraConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except jira_client.JiraApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/{project_id}/issues/{issue_key}/start")
def start_issue(request: Request, project_id: int, issue_key: str) -> dict:
    _require_role(request, owner=True)
    project = _project_or_404(project_id)
    if not project.git_repo_url:
        raise HTTPException(status_code=400, detail="Project does not have a Git repository URL configured")
    try:
        server_url = jira_client.parse_server_url(project.jira_project_url)
        issue = next((item for item in jira_client.fetch_project_issues(project.jira_project_url)
                      if item["key"].upper() == issue_key.upper()), None)
        if issue is None:
            raise HTTPException(status_code=404, detail=f"Jira issue {issue_key} not found")
        container = DockerManager().spawn_worker(
            task_id=issue["key"], task_title=issue["title"],
            task_description=f"Implement Jira issue {issue['key']}: {issue['title']}",
            git_repo_url=project.git_repo_url,
        )
        jira_client.transition_issue(issue["key"], "IN PROGRESS", server_url)
        return {"message": "Issue started successfully", "issue_key": issue["key"],
                "status": "IN PROGRESS", "container_id": container.id}
    except HTTPException:
        raise
    except jira_client.JiraConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except jira_client.JiraApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to start issue: {exc}") from exc
