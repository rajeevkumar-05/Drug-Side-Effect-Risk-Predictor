"""Local account storage with isolated connections and persistent throttling."""
from contextlib import contextmanager
from datetime import datetime, timezone
import re
import secrets
import sqlite3
import time
import unicodedata
import bcrypt


def username_key(username):
    return unicodedata.normalize("NFKC", username).strip().casefold()


class AccountError(ValueError):
    pass


class Accounts:
    SESSION_SECONDS = 3600
    WINDOW_SECONDS = 900
    MAX_ATTEMPTS = 5

    def __init__(self, settings, clock=time.time):
        self.path = settings.prepare().runtime_dir / "accounts.sqlite3"
        self.clock = clock
        # One dummy hash per service instance keeps unknown-user checks expensive too.
        self.dummy_hash = bcrypt.hashpw(secrets.token_bytes(24), bcrypt.gensalt(rounds=12))
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY, username TEXT NOT NULL,
                    username_key TEXT NOT NULL UNIQUE, password_hash BLOB NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS login_attempts (
                    username_key TEXT NOT NULL, attempted_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS attempt_time_idx ON login_attempts(attempted_at);
                CREATE INDEX IF NOT EXISTS attempt_user_idx ON login_attempts(username_key,attempted_at);
                CREATE TABLE IF NOT EXISTS saved (
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    medicine_id TEXT NOT NULL, saved_at TEXT NOT NULL,
                    PRIMARY KEY(user_id,medicine_id));
                CREATE TABLE IF NOT EXISTS history (
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    medicine_id TEXT NOT NULL, viewed_at TEXT NOT NULL,
                    PRIMARY KEY(user_id,medicine_id));
            """)

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            with con:
                yield con
        finally:
            con.close()

    def register(self, username, password):
        username = unicodedata.normalize("NFKC", username).strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
            raise AccountError("Choose 3–32 letters, numbers, dots, underscores, or hyphens for your username.")
        raw = password.encode("utf-8")
        if len(password) < 10 or len(raw) > 72:
            raise AccountError("Use at least 10 characters, up to 72 UTF-8 bytes. A short sentence works well.")
        hashed = bcrypt.hashpw(raw, bcrypt.gensalt(rounds=12))
        try:
            with self.connect() as con:
                con.execute("INSERT INTO users(username,username_key,password_hash,created_at) VALUES (?,?,?,?)",
                            (username, username_key(username), hashed, datetime.now(timezone.utc).isoformat()))
        except sqlite3.IntegrityError as exc:
            raise AccountError("That username is unavailable. Choose another one.") from exc

    def login(self, username, password):
        key, now = username_key(username)[:200], self.clock()
        # Reserve an attempt before password verification so simultaneous calls cannot bypass the limit.
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("DELETE FROM login_attempts WHERE attempted_at<?", (now - self.WINDOW_SECONDS,))
            attempts = con.execute("SELECT COUNT(*) FROM login_attempts WHERE username_key=?", (key,)).fetchone()[0]
            if attempts >= self.MAX_ATTEMPTS:
                raise AccountError("Too many attempts for this username. Try again in 15 minutes.")
            con.execute("INSERT INTO login_attempts VALUES (?,?)", (key, now))
            row = con.execute("SELECT id,username,password_hash FROM users WHERE username_key=?", (key,)).fetchone()
        raw = password.encode("utf-8")
        valid = False
        try:
            valid = bcrypt.checkpw(raw if len(raw) <= 72 else b"invalid-long-password", row["password_hash"] if row else self.dummy_hash)
        except (ValueError, TypeError):
            pass
        if not row or not valid or len(raw) > 72:
            raise AccountError("Username or password is incorrect.")
        with self.connect() as con:
            con.execute("DELETE FROM login_attempts WHERE username_key=?", (key,))
        return {"id": row["id"], "username": row["username"], "expires_at": now + self.SESSION_SECONDS}

    def valid_session(self, user):
        if not user or user.get("expires_at", 0) <= self.clock():
            return False
        with self.connect() as con:
            return con.execute("SELECT 1 FROM users WHERE id=?", (user["id"],)).fetchone() is not None

    def remember(self, user_id, medicine_id):
        with self.connect() as con:
            con.execute("INSERT OR REPLACE INTO history VALUES (?,?,?)", (user_id, medicine_id, datetime.now(timezone.utc).isoformat()))
            con.execute("""DELETE FROM history WHERE user_id=? AND medicine_id NOT IN
                (SELECT medicine_id FROM history WHERE user_id=? ORDER BY viewed_at DESC LIMIT 50)""", (user_id, user_id))

    def saved_ids(self, user_id):
        with self.connect() as con:
            return [r[0] for r in con.execute("SELECT medicine_id FROM saved WHERE user_id=? ORDER BY saved_at DESC", (user_id,))]

    def history_ids(self, user_id):
        with self.connect() as con:
            return [r[0] for r in con.execute("SELECT medicine_id FROM history WHERE user_id=? ORDER BY viewed_at DESC LIMIT 20", (user_id,))]

    def save(self, user_id, medicine_id):
        with self.connect() as con:
            con.execute("INSERT OR IGNORE INTO saved VALUES (?,?,?)", (user_id, medicine_id, datetime.now(timezone.utc).isoformat()))

    def remove(self, user_id, medicine_id):
        with self.connect() as con:
            con.execute("DELETE FROM saved WHERE user_id=? AND medicine_id=?", (user_id, medicine_id))

    def clear_history(self, user_id):
        with self.connect() as con:
            con.execute("DELETE FROM history WHERE user_id=?", (user_id,))

    def delete_account(self, user_id, password):
        with self.connect() as con:
            row = con.execute("SELECT password_hash FROM users WHERE id=?", (user_id,)).fetchone()
        try:
            valid = row and bcrypt.checkpw(password.encode("utf-8"), row[0])
        except (ValueError, TypeError):
            valid = False
        if not valid:
            raise AccountError("The password is incorrect.")
        with self.connect() as con:
            con.execute("DELETE FROM users WHERE id=?", (user_id,))
