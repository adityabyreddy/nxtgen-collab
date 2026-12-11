import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from app.models import Project, ProjectCreate, ProjectUpdate, User, UserRole

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "projects.db"


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def get_conn():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                git_repo_url TEXT DEFAULT '',
                jira_project_url TEXT DEFAULT '',
                contributors TEXT DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'owner')),
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("""CREATE TABLE IF NOT EXISTS plan_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL, issue_key TEXT NOT NULL,
            revision INTEGER NOT NULL, issue_snapshot TEXT NOT NULL,
            repository TEXT NOT NULL, status TEXT NOT NULL,
            plan_json TEXT, base_sha TEXT, error TEXT,
            created_at TEXT NOT NULL,
            UNIQUE(project_id, issue_key, revision)
        )""")


def create_plan_run(project_id: int, issue: dict, repository: str) -> int:
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        revision = conn.execute(
            "SELECT COALESCE(MAX(revision), 0) + 1 FROM plan_runs WHERE project_id = ? AND issue_key = ?",
            (project_id, issue["key"]),
        ).fetchone()[0]
        cursor = conn.execute(
            "INSERT INTO plan_runs (project_id, issue_key, revision, issue_snapshot, repository, status, created_at) VALUES (?, ?, ?, ?, ?, 'planning', ?)",
            (project_id, issue["key"], revision, json.dumps(issue), repository, datetime.now(timezone.utc).isoformat()),
        )
        return cursor.lastrowid


def finish_plan_run(run_id: int, status: str, plan: dict | None = None, base_sha: str | None = None, error: str | None = None) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE plan_runs SET status = ?, plan_json = ?, base_sha = ?, error = ? WHERE id = ?",
                     (status, json.dumps(plan) if plan is not None else None, base_sha, error, run_id))


def latest_plan(project_id: int, issue_key: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM plan_runs WHERE project_id = ? AND issue_key = ? ORDER BY revision DESC LIMIT 1", (project_id, issue_key)).fetchone()
    if not row:
        return None
    result = dict(row)
    result["issue_snapshot"] = json.loads(result["issue_snapshot"])
    result["plan"] = json.loads(result.pop("plan_json")) if result["plan_json"] else None
    return result


def _row_to_user(row: sqlite3.Row) -> User:
    return User(
        id=row["id"], username=row["username"], email=row["email"],
        role=UserRole(row["role"]), created_at=row["created_at"]
    )


def create_user(username: str, email: str, password_hash: str, role: UserRole) -> User:
    now = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        cursor = conn.execute(
            "INSERT INTO users (username, email, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
            (username, email, password_hash, role.value, now),
        )
    return get_user(cursor.lastrowid)  # type: ignore[return-value]


def get_user(user_id: int) -> User | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _row_to_user(row) if row else None


def get_user_by_email(email: str) -> tuple[User, str] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    return (_row_to_user(row), row["password_hash"]) if row else None


def user_exists(username: str, email: str) -> bool:
    with get_conn() as conn:
        return conn.execute(
            "SELECT 1 FROM users WHERE username = ? OR email = ?", (username, email)
        ).fetchone() is not None


def _row_to_project(row: sqlite3.Row) -> Project:
    return Project(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        git_repo_url=row["git_repo_url"],
        jira_project_url=row["jira_project_url"],
        contributors=json.loads(row["contributors"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def list_projects() -> list[Project]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM projects ORDER BY id DESC").fetchall()
        return [_row_to_project(r) for r in rows]


def get_project(project_id: int) -> Project | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        return _row_to_project(row) if row else None


def create_project(data: ProjectCreate) -> Project:
    now = datetime.now(timezone.utc).isoformat()
    contributors_json = json.dumps([c.model_dump() for c in data.contributors])
    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO projects
                (name, description, git_repo_url, jira_project_url, contributors, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data.name,
                data.description,
                data.git_repo_url,
                data.jira_project_url,
                contributors_json,
                now,
                now,
            ),
        )
        new_id = cursor.lastrowid
    return get_project(new_id)  # type: ignore[return-value]


def update_project(project_id: int, data: ProjectUpdate) -> Project | None:
    if get_project(project_id) is None:
        return None
    now = datetime.now(timezone.utc).isoformat()
    contributors_json = json.dumps([c.model_dump() for c in data.contributors])
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE projects
            SET name = ?, description = ?, git_repo_url = ?, jira_project_url = ?,
                contributors = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                data.name,
                data.description,
                data.git_repo_url,
                data.jira_project_url,
                contributors_json,
                now,
                project_id,
            ),
        )
    return get_project(project_id)


def delete_project(project_id: int) -> bool:
    with get_conn() as conn:
        cursor = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return cursor.rowcount > 0
