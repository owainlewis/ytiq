"""Accounts: passwords, web sessions and MCP tokens.

Pure functions over the database, with no FastAPI. app.py turns them into
routes and checks. Spec: docs/specs/2026-11-29-hosted-mcp-and-login.md.
"""

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
from collections import deque
from datetime import timedelta

from ytiq import db, sync

SESSION_DAYS = 30
MIN_PASSWORD = 12
TOKEN_PREFIX = "ytiq_"

# scrypt cost. 2^14 takes about 50 ms, which makes guessing slow without making login feel slow.
# Each run needs about 16 MB, so at most a few run at once: a burst of logins can't exhaust memory.
N, R, P = 2**14, 8, 1
_scrypt_slots = threading.BoundedSemaphore(4)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _scrypt_slots:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = _scrypt(password, salt, N, R, P)
    return f"scrypt${N}${R}${P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        got = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
    except ValueError:
        return False
    return hmac.compare_digest(got.hex(), digest)


# Checked against for unknown emails, so a miss takes as long as a wrong password.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- Users -------------------------------------------------------------------

def has_users(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def set_user(conn: sqlite3.Connection, email: str, password: str) -> int:
    """Create the account, or set its password if it exists. A new password signs out every web session,
    so a stolen cookie stops working. MCP tokens are kept: revoke those in Settings. Returns the user id."""
    email = email.strip()
    if "@" not in email:
        raise ValueError("Use an email address.")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Use a password of at least {MIN_PASSWORD} characters.")
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO users (email, password_hash, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(email) DO UPDATE SET password_hash = excluded.password_hash",
            (email, hash_password(password), sync.ts(sync.now())),
        )
        user_id = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()["id"]
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    return user_id


def ensure_default_user(conn: sqlite3.Connection) -> None:
    """The account from YTIQ_ADMIN_EMAIL and YTIQ_ADMIN_PASSWORD. Changing the password env resets it."""
    email, password = os.environ.get("YTIQ_ADMIN_EMAIL", "").strip(), os.environ.get("YTIQ_ADMIN_PASSWORD", "")
    if not email or not password:
        return
    row = conn.execute("SELECT password_hash FROM users WHERE email = ?", (email,)).fetchone()
    if row is None or not verify_password(password, row["password_hash"]):
        set_user(conn, email, password)


def check_login(conn: sqlite3.Connection, email: str, password: str) -> int | None:
    """The user id if the email and password match."""
    row = conn.execute("SELECT id, password_hash FROM users WHERE email = ?", (email.strip(),)).fetchone()
    ok = verify_password(password, row["password_hash"] if row else _DUMMY_HASH)
    return row["id"] if row and ok else None


# --- Sessions ----------------------------------------------------------------

def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = sync.now()
    with db.transaction(conn):
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (sync.ts(now),))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_digest(token), user_id, sync.ts(now), sync.ts(now + timedelta(days=SESSION_DAYS))),
        )
    return token


def session_user(conn: sqlite3.Connection, token: str | None) -> sqlite3.Row | None:
    if not token:
        return None
    return conn.execute(
        "SELECT u.id, u.email FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires_at > ?",
        (_digest(token), sync.ts(sync.now())),
    ).fetchone()


def end_session(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        with db.transaction(conn):
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_digest(token),))


# --- MCP tokens --------------------------------------------------------------

def create_token(conn: sqlite3.Connection, user_id: int, name: str) -> dict:
    """A new token. The full value is only ever returned here."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    with db.transaction(conn):
        cur = conn.execute(
            "INSERT INTO api_tokens (user_id, name, token_hash, prefix, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, name.strip() or "Claude", _digest(token), token[:12], sync.ts(sync.now())),
        )
    return {**token_row(conn, cur.lastrowid), "token": token}


def token_row(conn: sqlite3.Connection, token_id: int) -> dict:
    row = conn.execute("SELECT id, name, prefix, created_at, last_used_at FROM api_tokens WHERE id = ?", (token_id,)).fetchone()
    return dict(row)


def list_tokens(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT id, name, prefix, created_at, last_used_at FROM api_tokens WHERE user_id = ? ORDER BY id", (user_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def delete_token(conn: sqlite3.Connection, user_id: int, token_id: int) -> bool:
    with db.transaction(conn):
        cur = conn.execute("DELETE FROM api_tokens WHERE id = ? AND user_id = ?", (token_id, user_id))
    return cur.rowcount == 1


def token_user(conn: sqlite3.Connection, token: str | None) -> int | None:
    """The user id for a valid MCP token, and mark it used."""
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    row = conn.execute("SELECT id, user_id FROM api_tokens WHERE token_hash = ?", (_digest(token),)).fetchone()
    if row is None:
        return None
    with db.transaction(conn):
        conn.execute("UPDATE api_tokens SET last_used_at = ? WHERE id = ?", (sync.ts(sync.now()), row["id"]))
    return row["user_id"]


# --- Login rate limit --------------------------------------------------------

class LoginLimiter:
    """At most `per_email` login attempts per email in a sliding window, not counting successes.
    In memory: Cloud Run runs one instance.

    An attempt is counted before the password is checked, so a burst of parallel requests can't
    all slip past the limit. Not by IP address: behind Cloud Run's proxy the client can set it.
    The cost of that: anyone who knows the email can lock it out for the window. Unknown emails
    can't sign in anyway, so there is no total cap."""

    def __init__(self, per_email: int = 10, window: float = 15 * 60, clock=time.monotonic):
        self.per_email, self.window, self.clock = per_email, window, clock
        self.attempts: deque[tuple[float, str]] = deque()
        self.lock = threading.Lock()

    def try_attempt(self, email: str) -> bool:
        """Count an attempt. False if the email is over its limit (nothing is counted then)."""
        key = email.strip().lower()
        with self.lock:
            cutoff = self.clock() - self.window
            while self.attempts and self.attempts[0][0] < cutoff:
                self.attempts.popleft()
            if sum(1 for _, e in self.attempts if e == key) >= self.per_email:
                return False
            self.attempts.append((self.clock(), key))
            return True

    def succeeded(self, email: str) -> None:
        """A good password: forget this email's attempts."""
        key = email.strip().lower()
        with self.lock:
            self.attempts = deque(a for a in self.attempts if a[1] != key)
