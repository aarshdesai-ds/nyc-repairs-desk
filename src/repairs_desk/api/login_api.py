"""The login part of the web API.

The browser keeps the login token in a cookie that page scripts cannot
read. Protect an endpoint by giving it this input:

    user: dict = Depends(require_manager)
    user: dict = Depends(require_tenant)
"""

import os
import time
from contextlib import closing
from threading import Lock

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from repairs_desk.auth.auth import (
    MAX_PASSWORD_LENGTH,
    SESSION_HOURS,
    clean_email,
    log_in,
    log_out,
    user_for_token,
)
from repairs_desk.storage.database import DATABASE_FILE, connect, create_tables
from repairs_desk.utils.config import config as app_config

COOKIE = "repairs_session"
COOKIE_SETTINGS = {"httponly": True, "secure": True, "samesite": "strict", "path": "/"}
MAX_ATTEMPTS = app_config["limits"]["login_attempts"]
WINDOW_SECONDS = app_config["limits"]["login_window_seconds"]

router = APIRouter(tags=["login"])
_attempts = {}
_lock = Lock()


class LoginForm(BaseModel):
    """What the login page sends."""

    email: str = Field(max_length=254)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH)


def client_address(request):
    """Find the address of the person who sent a request.

    On Fly.io every request arrives through Fly's own server, which puts
    the real address in a header. Anywhere else that header could be made
    up by the sender, so it is ignored.
    """
    if os.environ.get("FLY_APP_NAME"):
        return request.headers.get("fly-client-ip", "")
    return request.client.host if request.client else ""


def allow_attempt(key):
    """Count one login attempt, and say whether it may go ahead.

    Attempts are kept in memory, so a restart clears them.

    Args:
        key: Who is trying: their address and the email they typed.

    Returns:
        False after MAX_ATTEMPTS tries within WINDOW_SECONDS, else True.
    """
    now = time.monotonic()
    with _lock:
        for old in [k for k, times in _attempts.items() if times[-1] <= now - WINDOW_SECONDS]:
            del _attempts[old]
        recent = [t for t in _attempts.get(key, []) if t > now - WINDOW_SECONDS]
        if len(recent) >= MAX_ATTEMPTS:
            return False
        _attempts[key] = [*recent, now]
        return True


def forget_attempts(key):
    """Start counting again, after a login that worked."""
    with _lock:
        _attempts.pop(key, None)


def current_user(repairs_session: str = Cookie(default="", include_in_schema=False)) -> dict:
    """Find who is logged in, or refuse the request with a 401.

    Returns:
        A dict with "user_id", "email", "role" and "apartment".
    """
    user = None
    if repairs_session:
        with closing(connect(DATABASE_FILE)) as connection:
            create_tables(connection)
            user = user_for_token(connection, repairs_session)
    if user is None:
        raise HTTPException(status_code=401, detail="Please log in.")
    return user


def require_manager(user: dict = Depends(current_user)) -> dict:
    """Let only a manager through. Anyone else gets a 403.

    Returns:
        The manager, as a dict like the one from current_user.
    """
    if user["role"] != "manager":
        raise HTTPException(status_code=403, detail="Only a manager can do this.")
    return user


def require_tenant(user: dict = Depends(current_user)) -> dict:
    """Let only a tenant through. Anyone else gets a 403.

    Returns:
        The tenant, as a dict like the one from current_user.
    """
    if user["role"] != "tenant":
        raise HTTPException(status_code=403, detail="Only a tenant can do this.")
    return user


@router.post("/login")
def login(form: LoginForm, request: Request, response: Response) -> dict:
    """Log in, and remember it in a cookie."""
    key = (client_address(request), clean_email(form.email))
    if not allow_attempt(key):
        raise HTTPException(
            status_code=429, detail="Too many attempts. Please try again in 15 minutes."
        )
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = log_in(connection, form.email, form.password)
    if result["status"] != "success":
        raise HTTPException(status_code=401, detail="The email or password is wrong.")
    forget_attempts(key)
    response.set_cookie(COOKIE, result["token"], max_age=SESSION_HOURS * 3600, **COOKIE_SETTINGS)
    return {"user": result["user"]}


@router.post("/logout")
def logout(
    response: Response, repairs_session: str = Cookie(default="", include_in_schema=False)
) -> dict:
    """End the login session and remove the cookie."""
    if repairs_session:
        with closing(connect(DATABASE_FILE)) as connection:
            create_tables(connection)
            log_out(connection, repairs_session)
    response.delete_cookie(COOKIE, **COOKIE_SETTINGS)
    return {"status": "success"}


@router.get("/me")
def me(user: dict = Depends(current_user)) -> dict:
    """Show who is logged in."""
    return {"user": user}
