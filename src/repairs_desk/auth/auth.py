"""Users, passwords and logins.

Run this file to create an account:

    python -m repairs_desk.auth.auth              a manager
    python -m repairs_desk.auth.auth tenant 3B    a tenant in apartment 3B
"""

import getpass
import hashlib
import hmac
import secrets
import sys
from contextlib import closing
from datetime import datetime, timedelta

from repairs_desk.storage.database import DATABASE_FILE, connect, create_tables, utc_now
from repairs_desk.utils.config import config as app_config

SALT_BYTES = 16
SCRYPT_SETTINGS = {"n": 2**14, "r": 8, "p": 5}
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
TOKEN_BYTES = 32
SESSION_HOURS = app_config["limits"]["session_hours"]
ROLES = {"tenant", "manager"}


def hash_password(password):
    """Turn a password into text that is safe to save.

    Args:
        password: The password exactly as typed.

    Returns:
        The salt and the hash as hex, joined by "$". The same password
        gives a different result each time.
    """
    salt = secrets.token_bytes(SALT_BYTES)
    hashed = hashlib.scrypt(password.encode("utf-8"), salt=salt, **SCRYPT_SETTINGS)
    return f"{salt.hex()}${hashed.hex()}"


def check_password(password, saved):
    """Check a typed password against a saved one.

    Args:
        password: The password exactly as typed.
        saved: Text returned by hash_password.

    Returns:
        True if they match, else False.
    """
    salt, expected = saved.split("$")
    hashed = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), **SCRYPT_SETTINGS)
    # compare_digest takes the same time wherever the first difference is.
    return hmac.compare_digest(hashed.hex(), expected)


# Checked when an email is unknown, so that login takes just as long and
# doesn't reveal which emails have an account.
DUMMY_HASH = hash_password(secrets.token_hex())


def clean_email(email):
    """Remove outer spaces and capitals, so one person can't have two accounts."""
    return email.strip().lower()


def clean_apartment(apartment):
    """Write an apartment one way, so " 3b" and "3B" are the same home."""
    return apartment.strip().upper()


def hash_token(token):
    """Hash a login token, so a copied database can't be used to log in.

    A fast hash is enough here: unlike a password, a token is long and
    random, so it can't be guessed.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def public_user(row):
    """Turn a row from users into a dict that is safe to pass around.

    The password hash is left out on purpose.
    """
    return {
        "user_id": row["user_id"],
        "email": row["email"],
        "role": row["role"],
        "apartment": row["apartment"],
    }


def password_problem(password):
    """Say what is wrong with a new password, or return None if it is fine."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"the password must have at least {MIN_PASSWORD_LENGTH} characters"
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"the password must have at most {MAX_PASSWORD_LENGTH} characters"
    return None


def create_user(connection, email, password, role, apartment=None):
    """Create an account. Only a manager should be able to call this.

    Args:
        connection: An open connection from connect.
        email: The person's email. Spaces and capitals are cleaned here.
        password: The first password, exactly as typed.
        role: "tenant" or "manager".
        apartment: Needed for a tenant, e.g. "3B". Ignored for a manager.

    Returns:
        A dict with a "status":
        "success", with the "user_id";
        "invalid", with the "reason"; or
        "already_exists" if the email has an account.
    """
    email = clean_email(email)
    name, _, domain = email.partition("@")
    if not name or not domain:
        return {"status": "invalid", "reason": "the email is not valid"}
    if role not in ROLES:
        return {"status": "invalid", "reason": "the role must be tenant or manager"}
    problem = password_problem(password)
    if problem is not None:
        return {"status": "invalid", "reason": problem}

    if role == "manager":
        apartment = None
    else:
        apartment = clean_apartment(apartment or "")
        if not apartment:
            return {"status": "invalid", "reason": "a tenant needs an apartment"}

    with connection:
        cursor = connection.execute(
            """
            INSERT INTO users (email, password_hash, role, apartment, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (email) DO NOTHING
            """,
            (email, hash_password(password), role, apartment, utc_now()),
        )
    if cursor.rowcount == 0:
        return {"status": "already_exists"}
    return {"status": "success", "user_id": cursor.lastrowid}


def log_in(connection, email, password):
    """Check an email and password, and start a login session.

    Args:
        connection: An open connection from connect.
        email: The email as typed.
        password: The password exactly as typed.

    Returns:
        A dict with a "status" of "success", the secret "token" and the
        "user", or just "failed". It never says whether the email, the
        password or a closed account was the reason.
    """
    row = connection.execute(
        "SELECT * FROM users WHERE email = ?",
        (clean_email(email),),
    ).fetchone()

    saved = DUMMY_HASH if row is None else row["password_hash"]
    password_ok = check_password(password, saved)
    if row is None or not password_ok or not row["active"]:
        return {"status": "failed"}

    now = utc_now()
    expires_at = datetime.fromisoformat(now) + timedelta(hours=SESSION_HOURS)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    with connection:
        connection.execute("DELETE FROM login_sessions WHERE expires_at <= ?", (now,))
        connection.execute(
            """
            INSERT INTO login_sessions (token_hash, user_id, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (hash_token(token), row["user_id"], now, expires_at.isoformat(timespec="seconds")),
        )
    return {"status": "success", "token": token, "user": public_user(row)}


def user_for_token(connection, token):
    """Find who is logged in. Call this at the start of every request.

    Args:
        connection: An open connection from connect.
        token: The token that came with the request.

    Returns:
        A dict with "user_id", "email", "role" and "apartment", or None
        if the token is unknown or expired, or the account is closed.
    """
    row = connection.execute(
        """
        SELECT users.*
        FROM login_sessions
        JOIN users ON users.user_id = login_sessions.user_id
        WHERE login_sessions.token_hash = ?
          AND login_sessions.expires_at > ?
          AND users.active = 1
        """,
        (hash_token(token), utc_now()),
    ).fetchone()
    if row is None:
        return None
    return public_user(row)


def log_out(connection, token):
    """End one login session. An unknown token is ignored."""
    with connection:
        connection.execute("DELETE FROM login_sessions WHERE token_hash = ?", (hash_token(token),))


def change_password(connection, user_id, old_password, new_password):
    """Change a password, and log the person out everywhere.

    Args:
        connection: An open connection from connect.
        user_id: The logged-in user's ID, never one sent in a request.
        old_password: The current password, exactly as typed.
        new_password: The new password, exactly as typed.

    Returns:
        A dict with a "status" of "success", "wrong_password", or
        "invalid" with the "reason".
    """
    row = connection.execute(
        "SELECT password_hash FROM users WHERE user_id = ? AND active = 1",
        (user_id,),
    ).fetchone()
    if row is None or not check_password(old_password, row["password_hash"]):
        return {"status": "wrong_password"}
    problem = password_problem(new_password)
    if problem is not None:
        return {"status": "invalid", "reason": problem}

    with connection:
        connection.execute(
            "UPDATE users SET password_hash = ? WHERE user_id = ?",
            (hash_password(new_password), user_id),
        )
        connection.execute("DELETE FROM login_sessions WHERE user_id = ?", (user_id,))
    return {"status": "success"}


def close_account(connection, user_id):
    """Turn off an account, e.g. when a tenant moves out.

    The account is kept, so old records still make sense, but it can't
    log in and every session ends at once.

    Args:
        connection: An open connection from connect.
        user_id: The account to close.

    Returns:
        A dict with a "status" of "success" or "not_found".
    """
    with connection:
        cursor = connection.execute("UPDATE users SET active = 0 WHERE user_id = ?", (user_id,))
        connection.execute("DELETE FROM login_sessions WHERE user_id = ?", (user_id,))
    return {"status": "success" if cursor.rowcount else "not_found"}


def main(role="manager", apartment=None):
    """Ask for an email and password, and create an account.

    Args:
        role: "manager" or "tenant".
        apartment: The tenant's apartment, e.g. "3B".
    """
    email = input(f"Email for the new {role}: ")
    password = getpass.getpass("Password (hidden): ")
    if getpass.getpass("Password again: ") != password:
        print("The passwords don't match, so nothing was created.")
        return
    with closing(connect(DATABASE_FILE)) as connection:
        create_tables(connection)
        result = create_user(connection, email, password, role, apartment)
    if result["status"] == "success":
        print(f"{role.capitalize()} account created.")
    elif result["status"] == "already_exists":
        print("That email already has an account, so nothing was created.")
    else:
        print(f"Nothing was created: {result['reason']}.")


if __name__ == "__main__":
    main(*sys.argv[1:3])
