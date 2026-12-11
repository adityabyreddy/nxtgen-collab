"""Password and signed-session helpers for the web application."""

import base64
import hashlib
import hmac
import os
import secrets
import time

from fastapi import Request
from dotenv import load_dotenv

SESSION_COOKIE = "nxtgen_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 7
load_dotenv()
# A deployment must set SESSION_SECRET; a random fallback avoids a shared,
# predictable key during local development (and invalidates sessions on restart).
_SECRET = os.getenv("SESSION_SECRET") or secrets.token_urlsafe(48)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return "pbkdf2_sha256$310000$%s$%s" % (
        base64.urlsafe_b64encode(salt).decode(),
        base64.urlsafe_b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, expected = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), base64.urlsafe_b64decode(salt), int(rounds)
        )
        return hmac.compare_digest(actual, base64.urlsafe_b64decode(expected))
    except (ValueError, TypeError):
        return False


def make_session(user_id: int) -> str:
    issued_at = str(int(time.time()))
    payload = f"{user_id}.{issued_at}"
    signature = hmac.new(_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def session_user_id(request: Request) -> int | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    try:
        user_id, issued_at, signature = token.split(".")
        payload = f"{user_id}.{issued_at}"
        expected = hmac.new(_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        if time.time() - int(issued_at) > SESSION_MAX_AGE:
            return None
        return int(user_id)
    except (ValueError, TypeError):
        return None
