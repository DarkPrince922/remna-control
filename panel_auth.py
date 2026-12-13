"""Password storage and revocable browser sessions for Remna Control."""

import getpass
import hashlib
import hmac
import re
import secrets
import sqlite3
import sys
import threading
import time
from collections import defaultdict, deque
from contextlib import closing, contextmanager
from http.cookies import CookieError, SimpleCookie

SESSION_SECONDS = 12 * 60 * 60
ATTEMPT_LIMIT = 5
ATTEMPT_WINDOW = 60
_ATTEMPTS = defaultdict(deque)
_ATTEMPT_LOCK = threading.Lock()
_HASH_SLOTS = threading.BoundedSemaphore(2)


@contextmanager
def _db(path):
    with closing(sqlite3.connect(path)) as conn, conn:
        yield conn


def initialize(path):
    with _db(path) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS panel_password (
                        id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB NOT NULL, digest BLOB NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS panel_sessions (
                        digest TEXT PRIMARY KEY, origin TEXT NOT NULL, expires INTEGER NOT NULL)""")
        conn.execute("DELETE FROM panel_sessions WHERE expires<=?", (int(time.time()),))


def configured(path):
    with _db(path) as conn:
        return conn.execute("SELECT 1 FROM panel_password WHERE id=1").fetchone() is not None


def _digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2)


def set_password(path, password, *, initial=False):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("Пароль должен содержать от 12 до 256 символов")
    salt = secrets.token_bytes(16)
    digest = _digest(password, salt)
    with _db(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if initial and conn.execute("SELECT 1 FROM panel_password WHERE id=1").fetchone():
            raise ValueError("Пароль уже установлен. Открой страницу входа.")
        conn.execute("""INSERT INTO panel_password(id,salt,digest) VALUES(1,?,?)
                        ON CONFLICT(id) DO UPDATE SET salt=excluded.salt,digest=excluded.digest""", (salt, digest))
        conn.execute("DELETE FROM panel_sessions")


def _generation(salt, digest):
    return hashlib.sha256(salt + digest).digest()


def verify_password(path, password, client):
    """Return a password generation to bind login to the current password."""
    now = time.monotonic()
    with _ATTEMPT_LOCK:
        for key in list(_ATTEMPTS):
            queue = _ATTEMPTS[key]
            while queue and queue[0] <= now - ATTEMPT_WINDOW:
                queue.popleft()
            if not queue:
                del _ATTEMPTS[key]
        if client not in _ATTEMPTS and len(_ATTEMPTS) >= 2048:
            return "limited", None
        queue = _ATTEMPTS[client]
        if len(queue) >= ATTEMPT_LIMIT or not _HASH_SLOTS.acquire(blocking=False):
            return "limited", None
        queue.append(now)
    try:
        if not isinstance(password, str) or not 1 <= len(password) <= 256:
            return "invalid", None
        with _db(path) as conn:
            record = conn.execute("SELECT salt,digest FROM panel_password WHERE id=1").fetchone()
        if record and hmac.compare_digest(_digest(password, record[0]), record[1]):
            with _ATTEMPT_LOCK:
                _ATTEMPTS.pop(client, None)
            return "valid", _generation(*record)
        return "invalid", None
    finally:
        _HASH_SLOTS.release()


def new_session(path, origin, password_generation):
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    now = int(time.time())
    with _db(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        record = conn.execute("SELECT salt,digest FROM panel_password WHERE id=1").fetchone()
        if not record or not hmac.compare_digest(password_generation, _generation(*record)):
            return None
        conn.execute("DELETE FROM panel_sessions WHERE expires<=?", (now,))
        conn.execute("INSERT INTO panel_sessions(digest,origin,expires) VALUES(?,?,?)",
                     (digest, origin, now + SESSION_SECONDS))
    return token


def _cookie_name(origin):
    return "__Host-remna_session" if origin.startswith("https://") else "remna_session"


def cookie(origin, token=None):
    value = f"{_cookie_name(origin)}={token or ''}; Path=/; HttpOnly; SameSite=Strict"
    value += f"; Max-Age={SESSION_SECONDS if token else 0}"
    if origin.startswith("https://"):
        value += "; Secure"
    return value


def session_digest(headers, origin):
    try:
        cookies = SimpleCookie(headers.get("Cookie", ""))
        token = cookies.get(_cookie_name(origin))
        if token and re.fullmatch(r"[A-Za-z0-9_-]{43}", token.value):
            return hashlib.sha256(token.value.encode()).hexdigest()
    except CookieError:
        pass
    return None


def authorized(path, digest, origin):
    if not digest:
        return False
    with _db(path) as conn:
        return conn.execute("SELECT 1 FROM panel_sessions WHERE digest=? AND origin=? AND expires>?",
                            (digest, origin, int(time.time()))).fetchone() is not None


def revoke(path, digest):
    if digest:
        with _db(path) as conn:
            conn.execute("DELETE FROM panel_sessions WHERE digest=?", (digest,))


def main():
    if sys.argv[1:] != ["set-password"]:
        raise SystemExit("Usage: python panel_auth.py set-password")
    from server import DB
    password = getpass.getpass("Новый пароль Remna Control: ")
    if password != getpass.getpass("Повтори пароль: "):
        raise SystemExit("Пароли не совпадают.")
    initialize(DB)
    try:
        set_password(DB, password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print("Пароль установлен. Предыдущие сессии закрыты.")


if __name__ == "__main__":
    main()
