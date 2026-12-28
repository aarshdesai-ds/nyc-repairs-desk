"""Tests for auth.py: accounts, passwords and logins.

Password hashing is slow on purpose, so most tests use weaker settings.
One test checks that the real settings are strong.
"""

import sqlite3

import pytest

from repairs_desk.auth import auth
from repairs_desk.storage import database

PASSWORD = "correct horse battery"
OTHER = "another long password"
NOW, LATER = "2026-12-25T10:00:00+00:00", "2026-12-25T21:59:59+00:00"
EXPIRED = "2026-12-25T22:00:00+00:00"
REAL_SETTINGS = dict(auth.SCRYPT_SETTINGS)


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch):
    monkeypatch.setattr(auth, "SCRYPT_SETTINGS", {"n": 2, "r": 8, "p": 1})


@pytest.fixture
def clock(monkeypatch):
    def set_time(text):
        monkeypatch.setattr(auth, "utc_now", lambda: text)

    set_time(NOW)
    return set_time


@pytest.fixture
def connection(clock):
    conn = database.connect(":memory:")
    database.create_tables(conn)
    yield conn
    conn.close()


@pytest.fixture
def tenant(connection):
    return auth.create_user(connection, "ana@example.com", PASSWORD, "tenant", "3B")["user_id"]


def log_in(connection, password=PASSWORD, email="ana@example.com"):
    return auth.log_in(connection, email, password)


# passwords


def test_password_round_trip():
    saved = auth.hash_password(PASSWORD)
    assert PASSWORD not in saved
    assert auth.check_password(PASSWORD, saved)


@pytest.mark.parametrize("wrong", ["", PASSWORD.upper(), PASSWORD + " ", " " + PASSWORD, OTHER])
def test_wrong_passwords_fail(wrong):
    assert not auth.check_password(wrong, auth.hash_password(PASSWORD))


def test_the_same_password_is_saved_differently_each_time():
    assert auth.hash_password(PASSWORD) != auth.hash_password(PASSWORD)


def test_passwords_can_use_any_characters():
    assert auth.check_password("pässwörd 密码 $$$", auth.hash_password("pässwörd 密码 $$$"))


def test_the_real_settings_are_strong():
    """OWASP's advice for scrypt with n=2**14 and r=8 is p=5."""
    assert REAL_SETTINGS == {"n": 2**14, "r": 8, "p": 5}


# create_user


def test_create_a_tenant(connection):
    result = auth.create_user(connection, "  Ana@Example.COM ", PASSWORD, "tenant", " 3b ")
    row = dict(connection.execute("SELECT * FROM users").fetchone())
    assert result == {"status": "success", "user_id": row["user_id"]}
    assert (row["email"], row["role"], row["apartment"], row["active"]) == (
        "ana@example.com",
        "tenant",
        "3B",
        1,
    )
    assert PASSWORD not in str(row)


def test_a_manager_has_no_apartment(connection):
    auth.create_user(connection, "boss@example.com", PASSWORD, "manager", "3B")
    assert log_in(connection, email="boss@example.com")["user"]["apartment"] is None


@pytest.mark.parametrize(
    "changes, word",
    [
        ({"email": "ana"}, "email"),
        ({"email": "@example.com"}, "email"),
        ({"email": "ana@"}, "email"),
        ({"email": "  "}, "email"),
        ({"role": "admin"}, "role"),
        ({"password": "x" * 11}, "at least"),
        ({"password": "x" * 129}, "at most"),
        ({"apartment": None}, "apartment"),
        ({"apartment": "  "}, "apartment"),
    ],
)
def test_bad_details_create_nothing(connection, changes, word):
    details = {
        "email": "ana@example.com",
        "password": PASSWORD,
        "role": "tenant",
        "apartment": "3B",
        **changes,
    }
    result = auth.create_user(connection, **details)
    assert result["status"] == "invalid" and word in result["reason"]
    assert connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


@pytest.mark.parametrize("length", [12, 128])
def test_password_length_limits_are_included(connection, length):
    assert auth.create_user(connection, "a@b.c", "x" * length, "manager")["status"] == "success"


def test_an_email_can_only_be_used_once(connection, tenant):
    result = auth.create_user(connection, "ANA@example.com", OTHER, "manager")
    assert result == {"status": "already_exists"}
    assert log_in(connection)["user"]["role"] == "tenant"
    assert log_in(connection, OTHER)["status"] == "failed"


# log_in and user_for_token


def test_log_in(connection, tenant):
    result = log_in(connection, email=" Ana@example.com ")
    user = {"user_id": tenant, "email": "ana@example.com", "role": "tenant", "apartment": "3B"}
    assert result == {"status": "success", "token": result["token"], "user": user}
    assert len(result["token"]) >= 43
    assert auth.user_for_token(connection, result["token"]) == user


def test_failed_logins_all_look_the_same(connection, tenant):
    wrong_password = log_in(connection, OTHER)
    unknown_email = log_in(connection, email="nobody@example.com")
    auth.close_account(connection, tenant)
    closed_account = log_in(connection)
    assert wrong_password == unknown_email == closed_account == {"status": "failed"}
    assert connection.execute("SELECT COUNT(*) FROM login_sessions").fetchone()[0] == 0


def test_an_unknown_email_still_costs_a_password_check(connection, monkeypatch):
    checked = []
    monkeypatch.setattr(auth, "check_password", lambda password, saved: checked.append(saved))
    log_in(connection, email="nobody@example.com")
    assert checked == [auth.DUMMY_HASH]


def test_the_token_itself_is_never_saved(connection, tenant):
    token = log_in(connection)["token"]
    saved = str([tuple(row) for row in connection.execute("SELECT * FROM login_sessions")])
    assert token not in saved


@pytest.mark.parametrize("token", ["", "made-up", "' OR 1=1 --"])
def test_an_unknown_token_is_nobody(connection, tenant, token):
    log_in(connection)
    assert auth.user_for_token(connection, token) is None


def test_the_saved_hash_cannot_be_used_as_a_token(connection, tenant):
    log_in(connection)
    saved = connection.execute("SELECT token_hash FROM login_sessions").fetchone()[0]
    assert auth.user_for_token(connection, saved) is None


def test_a_session_ends_after_12_hours(connection, tenant, clock):
    token = log_in(connection)["token"]
    clock(LATER)
    assert auth.user_for_token(connection, token)
    clock(EXPIRED)
    assert auth.user_for_token(connection, token) is None


def test_logging_in_removes_only_expired_sessions(connection, tenant, clock):
    log_in(connection)
    clock(LATER)
    log_in(connection)
    assert connection.execute("SELECT COUNT(*) FROM login_sessions").fetchone()[0] == 2
    clock(EXPIRED)
    log_in(connection)
    assert connection.execute("SELECT COUNT(*) FROM login_sessions").fetchone()[0] == 2


def test_log_out_ends_only_that_session(connection, tenant):
    phone, laptop = log_in(connection)["token"], log_in(connection)["token"]
    auth.log_out(connection, phone)
    auth.log_out(connection, "made-up")
    assert auth.user_for_token(connection, phone) is None
    assert auth.user_for_token(connection, laptop)


# change_password and close_account


def test_change_password_logs_out_everywhere_but_only_that_person(connection, tenant):
    auth.create_user(connection, "bo@example.com", PASSWORD, "tenant", "4C")
    mine, other = log_in(connection)["token"], log_in(connection, email="bo@example.com")["token"]
    assert auth.change_password(connection, tenant, PASSWORD, OTHER) == {"status": "success"}
    assert auth.user_for_token(connection, mine) is None
    assert auth.user_for_token(connection, other)
    assert log_in(connection)["status"] == "failed"
    assert log_in(connection, OTHER)["status"] == "success"
    assert log_in(connection, email="bo@example.com")["status"] == "success"


@pytest.mark.parametrize(
    "old, new, status",
    [
        (OTHER, OTHER, "wrong_password"),
        (PASSWORD, "short", "invalid"),
        (PASSWORD, "x" * 129, "invalid"),
    ],
)
def test_a_refused_change_keeps_the_old_password(connection, tenant, old, new, status):
    token = log_in(connection)["token"]
    assert auth.change_password(connection, tenant, old, new)["status"] == status
    assert auth.user_for_token(connection, token)
    assert log_in(connection)["status"] == "success"


def test_change_password_for_an_unknown_user(connection):
    assert auth.change_password(connection, 99, PASSWORD, OTHER) == {"status": "wrong_password"}


def test_closing_an_account_ends_its_sessions_only(connection, tenant):
    auth.create_user(connection, "bo@example.com", PASSWORD, "tenant", "4C")
    mine, other = log_in(connection)["token"], log_in(connection, email="bo@example.com")["token"]
    assert auth.close_account(connection, tenant) == {"status": "success"}
    assert auth.user_for_token(connection, mine) is None
    assert auth.user_for_token(connection, other)
    owners = [row[0] for row in connection.execute("SELECT user_id FROM login_sessions")]
    assert tenant not in owners  # so reopening the account can't revive an old login
    assert auth.close_account(connection, 99) == {"status": "not_found"}


def test_a_closed_account_is_refused_even_with_a_live_session(connection, tenant):
    token = log_in(connection)["token"]
    connection.execute("UPDATE users SET active = 0")
    assert auth.user_for_token(connection, token) is None


def test_the_database_itself_refuses_a_tenant_without_an_apartment(connection):
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO users (email, password_hash, role, created_at) VALUES ('a', 'b', 'tenant', 'c')"
        )


# main


@pytest.mark.parametrize(
    "typed, message, created",
    [
        ([PASSWORD, PASSWORD], "Manager account created.", 1),
        ([PASSWORD, OTHER], "don't match", 0),
        (["short", "short"], "at least 12", 0),
    ],
)
def test_main_creates_a_manager(tmp_path, monkeypatch, capsys, typed, message, created):
    monkeypatch.setattr(auth, "DATABASE_FILE", tmp_path / "test.db")
    monkeypatch.setattr("builtins.input", lambda prompt: "boss@example.com")
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt, answers=iter(typed): next(answers))
    auth.main()
    output = capsys.readouterr().out
    assert message in output and PASSWORD not in output
    conn = database.connect(tmp_path / "test.db")
    database.create_tables(conn)
    assert (
        conn.execute("SELECT COUNT(*) FROM users WHERE role = 'manager'").fetchone()[0] == created
    )
    conn.close()


@pytest.mark.parametrize(
    "args, message, saved",
    [
        (("tenant", "3b"), "Tenant account created.", [("tenant", "3B")]),
        (("tenant",), "a tenant needs an apartment", []),
        (("admin",), "the role must be tenant or manager", []),
    ],
)
def test_main_creates_a_tenant(tmp_path, monkeypatch, capsys, args, message, saved):
    monkeypatch.setattr(auth, "DATABASE_FILE", tmp_path / "test.db")
    monkeypatch.setattr("builtins.input", lambda prompt: "ana@example.com")
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt: PASSWORD)
    auth.main(*args)
    assert message in capsys.readouterr().out
    conn = database.connect(tmp_path / "test.db")
    assert [tuple(row) for row in conn.execute("SELECT role, apartment FROM users")] == saved
    conn.close()
