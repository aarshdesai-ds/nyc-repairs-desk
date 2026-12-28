"""Tests for login_api.py, on a temporary database."""

from contextlib import closing

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from repairs_desk.api import login_api
from repairs_desk.auth import auth
from repairs_desk.storage import database

PASSWORD = "correct horse battery"


@pytest.fixture
def path(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setattr(login_api, "DATABASE_FILE", path)
    monkeypatch.setattr(login_api, "_attempts", {})
    with closing(database.connect(path)) as connection:
        database.create_tables(connection)
        auth.create_user(connection, "boss@example.com", PASSWORD, "manager")
        auth.create_user(connection, "ana@example.com", PASSWORD, "tenant", "3B")
    return path


@pytest.fixture
def client(path):
    app = FastAPI()
    app.include_router(login_api.router)

    @app.get("/secret")
    def secret(user: dict = Depends(login_api.require_manager)):
        return {"by": user["user_id"]}

    @app.get("/home")
    def home(user: dict = Depends(login_api.require_tenant)):
        return {"apartment": user["apartment"]}

    return TestClient(app, base_url="https://testserver")


def log_in(client, email="boss@example.com", password=PASSWORD):
    return client.post("/login", json={"email": email, "password": password})


def test_a_manager_can_log_in_and_out(client):
    assert client.get("/secret").status_code == client.get("/me").status_code == 401
    response = log_in(client, " BOSS@example.com ")
    assert response.json() == {
        "user": {"user_id": 1, "email": "boss@example.com", "role": "manager", "apartment": None}
    }
    assert client.get("/secret").json() == {"by": 1}
    token = client.cookies[login_api.COOKIE]
    assert token not in response.text
    client.post("/logout")
    assert login_api.COOKIE not in client.cookies
    client.cookies.set(login_api.COOKIE, token)
    assert client.get("/secret").status_code == 401, "the token itself must stop working"


def test_the_cookie_is_safe(client):
    cookie = log_in(client).headers["set-cookie"].lower()
    for part in (
        "httponly",
        "secure",
        "samesite=strict",
        "path=/",
        f"max-age={auth.SESSION_HOURS * 3600}",
    ):
        assert part in cookie


def test_a_tenant_is_not_a_manager(client):
    log_in(client, "ana@example.com")
    assert client.get("/me").json()["user"]["apartment"] == "3B"
    assert client.get("/secret").status_code == 403
    assert client.get("/home").json() == {"apartment": "3B"}


def test_a_manager_is_not_a_tenant(client):
    assert client.get("/home").status_code == 401
    log_in(client)
    assert client.get("/home").status_code == 403


def test_a_closed_account_loses_access_at_once(client, path):
    log_in(client)
    with closing(database.connect(path)) as connection, connection:
        connection.execute("UPDATE users SET active = 0")
    assert client.get("/secret").status_code == 401


def test_a_failed_login_never_says_why(client):
    answers = [log_in(client, password="wrong password"), log_in(client, "nobody@example.com")]
    assert {(a.status_code, a.text) for a in answers} == {
        (401, '{"detail":"The email or password is wrong."}')
    }
    assert not client.cookies
    client.cookies.set(login_api.COOKIE, "made-up")
    assert client.get("/secret").status_code == 401


def test_guessing_is_stopped_for_a_while(client, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(login_api.time, "monotonic", lambda: now[0])
    codes = [
        log_in(client, password="wrong password").status_code
        for _ in range(login_api.MAX_ATTEMPTS + 1)
    ]
    assert codes == [401] * login_api.MAX_ATTEMPTS + [429]
    assert log_in(client, " Boss@Example.com").status_code == 429, (
        "even the right password has to wait"
    )
    assert log_in(client, "ana@example.com").status_code == 200, "other people are not affected"
    now[0] += login_api.WINDOW_SECONDS + 1
    assert log_in(client).status_code == 200
    assert login_api._attempts == {}, (
        "a login that works clears the count, and old ones are removed"
    )


def test_each_attempt_expires_on_its_own(monkeypatch):
    monkeypatch.setattr(login_api, "_attempts", {})
    now = [0.0]
    monkeypatch.setattr(login_api.time, "monotonic", lambda: now[0])
    login_api.allow_attempt("someone else")
    assert login_api.allow_attempt("a")
    now[0] = 600
    assert [login_api.allow_attempt("a") for _ in range(login_api.MAX_ATTEMPTS)] == [True] * 4 + [
        False
    ]
    now[0] = login_api.WINDOW_SECONDS + 1
    assert [login_api.allow_attempt("a") for _ in range(2)] == [True, False], (
        "only the first attempt has expired"
    )
    assert set(login_api._attempts) == {"a"}, "forgotten people do not fill the memory"


@pytest.mark.parametrize("on_fly, codes", [(True, [429, 401]), (False, [429, 429])])
def test_the_real_address_is_used_only_on_fly(client, monkeypatch, on_fly, codes):
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    if on_fly:
        monkeypatch.setenv("FLY_APP_NAME", "repairs-desk")

    def guess(address):
        form = {"email": "boss@example.com", "password": "wrong password"}
        return client.post("/login", json=form, headers={"Fly-Client-IP": address}).status_code

    for _ in range(login_api.MAX_ATTEMPTS):
        guess("203.0.113.1")
    assert [guess("203.0.113.1"), guess("203.0.113.2")] == codes
