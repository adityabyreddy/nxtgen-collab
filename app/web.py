from pathlib import Path

import re
import sqlite3

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app import auth, db
from app.models import Contributor, ContributorRole, ProjectCreate, ProjectUpdate, User, UserRole

router = APIRouter(tags=["web"])
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

ROLES = [r.value for r in ContributorRole]


def _current_user(request: Request) -> User | None:
    user_id = auth.session_user_id(request)
    return db.get_user(user_id) if user_id else None


def _require_user(request: Request) -> User:
    user = _current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Please log in")
    return user


def _require_owner(request: Request) -> User:
    user = _require_user(request)
    if user.role != UserRole.OWNER:
        raise HTTPException(status_code=403, detail="Owner access is required")
    return user


def _context(request: Request, **values: object) -> dict:
    return {"current_user": _current_user(request), **values}


def _signup_errors(username: str, email: str, password: str, confirm_password: str, role: str) -> list[str]:
    errors = []
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,50}", username):
        errors.append("Username must be 3–50 characters and use only letters, numbers, dots, underscores, or hyphens.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        errors.append("Enter a valid email address.")
    if len(password) < 8 or not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password) or not re.search(r"\d", password):
        errors.append("Password must have 8+ characters including uppercase, lowercase, and a number.")
    if password != confirm_password:
        errors.append("Passwords do not match.")
    if role not in {item.value for item in UserRole}:
        errors.append("Select a valid role.")
    return errors


async def _parse_contributors(request: Request) -> list[Contributor]:
    form = await request.form()
    names = form.getlist("contributor_name")
    roles = form.getlist("contributor_role")
    contributors = []
    for name, role in zip(names, roles):
        if name.strip():
            contributors.append(Contributor(name=name.strip(), role=ContributorRole(role)))
    return contributors


@router.get("/")
def index(request: Request):
    if _current_user(request) is None:
        return RedirectResponse(url="/login", status_code=303)
    projects = db.list_projects()
    return templates.TemplateResponse(
        request, "projects_list.html", _context(request, projects=projects)
    )


@router.get("/login")
def login_form(request: Request):
    if _current_user(request):
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(request, "login.html", _context(request, email="", error=None))


@router.post("/login")
def login(request: Request, email: str = Form(""), password: str = Form("")):
    email = email.strip().lower()
    stored = db.get_user_by_email(email)
    if stored is None or not auth.verify_password(password, stored[1]):
        return templates.TemplateResponse(request, "login.html", _context(request, email=email, error="Invalid email or password."), status_code=400)
    response = RedirectResponse(url="/", status_code=303)
    response.set_cookie(auth.SESSION_COOKIE, auth.make_session(stored[0].id), max_age=auth.SESSION_MAX_AGE, httponly=True, samesite="lax")
    return response


@router.get("/signup")
def signup_form(request: Request):
    if _current_user(request):
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(request, "signup.html", _context(request, username="", email="", role="user", errors=[]))


@router.post("/signup")
def signup(request: Request, username: str = Form(""), email: str = Form(""), password: str = Form(""), confirm_password: str = Form(""), role: str = Form("user")):
    username, email, role = username.strip(), email.strip().lower(), role.strip().lower()
    errors = _signup_errors(username, email, password, confirm_password, role)
    if not errors and db.user_exists(username, email):
        errors.append("An account with that username or email already exists.")
    if errors:
        return templates.TemplateResponse(request, "signup.html", _context(request, username=username, email=email, role=role, errors=errors), status_code=400)
    try:
        user = db.create_user(username, email, auth.hash_password(password), UserRole(role))
    except sqlite3.IntegrityError:
        return templates.TemplateResponse(request, "signup.html", _context(request, username=username, email=email, role=role, errors=["An account with that username or email already exists."]), status_code=400)
    response = RedirectResponse(url="/", status_code=303)
    response.set_cookie(auth.SESSION_COOKIE, auth.make_session(user.id), max_age=auth.SESSION_MAX_AGE, httponly=True, samesite="lax")
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(auth.SESSION_COOKIE)
    return response


@router.get("/projects/new")
def new_project_form(request: Request):
    _require_owner(request)
    return templates.TemplateResponse(
        request,
        "project_form.html",
        _context(request, project=None, roles=ROLES, mode="create"),
    )


@router.post("/projects/new")
async def create_project(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    git_repo_url: str = Form(""),
    jira_project_url: str = Form(""),
):
    _require_owner(request)
    contributors = await _parse_contributors(request)
    payload = ProjectCreate(
        name=name,
        description=description,
        git_repo_url=git_repo_url,
        jira_project_url=jira_project_url,
        contributors=contributors,
    )
    project = db.create_project(payload)
    return RedirectResponse(url=f"/projects/{project.id}", status_code=303)


@router.get("/projects/{project_id}")
def view_project(request: Request, project_id: int):
    _require_user(request)
    project = db.get_project(project_id)
    if project is None:
        return templates.TemplateResponse(
            request, "not_found.html", _context(request), status_code=404
        )
    return templates.TemplateResponse(
        request, "project_detail.html", _context(request, project=project)
    )


@router.get("/projects/{project_id}/issues")
def view_project_issues(request: Request, project_id: int):
    _require_user(request)
    project = db.get_project(project_id)
    if project is None:
        return templates.TemplateResponse(
            request, "not_found.html", _context(request), status_code=404
        )
    return templates.TemplateResponse(
        request, "project_issues.html", _context(request, project=project)
    )


@router.get("/projects/{project_id}/edit")
def edit_project_form(request: Request, project_id: int):
    _require_owner(request)
    project = db.get_project(project_id)
    if project is None:
        return templates.TemplateResponse(
            request, "not_found.html", _context(request), status_code=404
        )
    return templates.TemplateResponse(
        request,
        "project_form.html",
        _context(request, project=project, roles=ROLES, mode="edit"),
    )


@router.post("/projects/{project_id}/edit")
async def update_project(
    request: Request,
    project_id: int,
    name: str = Form(...),
    description: str = Form(""),
    git_repo_url: str = Form(""),
    jira_project_url: str = Form(""),
):
    _require_owner(request)
    contributors = await _parse_contributors(request)
    payload = ProjectUpdate(
        name=name,
        description=description,
        git_repo_url=git_repo_url,
        jira_project_url=jira_project_url,
        contributors=contributors,
    )
    project = db.update_project(project_id, payload)
    if project is None:
        return templates.TemplateResponse(
            request, "not_found.html", _context(request), status_code=404
        )
    return RedirectResponse(url=f"/projects/{project.id}", status_code=303)


@router.post("/projects/{project_id}/delete")
def delete_project(request: Request, project_id: int):
    _require_owner(request)
    db.delete_project(project_id)
    return RedirectResponse(url="/", status_code=303)
