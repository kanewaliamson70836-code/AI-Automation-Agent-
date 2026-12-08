"""SQLite storage, encrypted secrets and access codes."""
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet

SCHEMA = """
CREATE TABLE IF NOT EXISTS brands(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, voice TEXT DEFAULT '', audience TEXT DEFAULT '',
  hashtags TEXT DEFAULT '', banned_words TEXT DEFAULT '', timezone TEXT DEFAULT 'Asia/Karachi',
  region TEXT DEFAULT 'PK', ai_provider TEXT DEFAULT 'template');
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, code_hash TEXT UNIQUE NOT NULL,
  role TEXT NOT NULL, brand_id INTEGER REFERENCES brands(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS gallery(
  id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  name TEXT NOT NULL, file TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat(
  id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  who TEXT NOT NULL, text TEXT NOT NULL, posts TEXT DEFAULT '', at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  platform TEXT NOT NULL, secret TEXT NOT NULL, UNIQUE(brand_id, platform));
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  platform TEXT NOT NULL, title TEXT DEFAULT '', body TEXT DEFAULT '', media TEXT DEFAULT '',
  media_url TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'draft', scheduled_at TEXT,
  published_at TEXT, remote_id TEXT, error TEXT DEFAULT '', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbox(
  id INTEGER PRIMARY KEY, brand_id INTEGER NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  platform TEXT NOT NULL, remote_id TEXT, author TEXT, text TEXT NOT NULL,
  draft TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'new', flag TEXT DEFAULT '',
  created_at TEXT NOT NULL, UNIQUE(brand_id, platform, remote_id));
CREATE TABLE IF NOT EXISTS metrics(
  post_id INTEGER PRIMARY KEY REFERENCES posts(id) ON DELETE CASCADE,
  views INTEGER DEFAULT 0, likes INTEGER DEFAULT 0, comments INTEGER DEFAULT 0,
  shares INTEGER DEFAULT 0, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, brand_id INTEGER, actor TEXT, action TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feedback(
  id INTEGER PRIMARY KEY, brand_id INTEGER REFERENCES brands(id) ON DELETE CASCADE,
  actor TEXT, text TEXT NOT NULL, at TEXT NOT NULL);
"""


def data_dir() -> Path:
    d = Path(os.environ.get("SM_DATA", Path(__file__).resolve().parent.parent / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def connect():
    con = sqlite3.connect(data_dir() / "agent.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    with connect() as con:
        con.executescript(SCHEMA)


def query(sql, *args) -> list[dict]:
    with connect() as con:
        return [dict(r) for r in con.execute(sql, args)]


def one(sql, *args) -> dict | None:
    rows = query(sql, *args)
    return rows[0] if rows else None


def run(sql, *args) -> tuple[int, int]:
    """Execute a write; returns (last row id, rows changed)."""
    with connect() as con:
        cur = con.execute(sql, args)
        return cur.lastrowid, cur.rowcount


def audit(brand_id, actor, action):
    run("INSERT INTO audit(brand_id,actor,action,at) VALUES(?,?,?,?)", brand_id, actor, action, now())


def _fernet() -> Fernet:
    path = data_dir() / "secret.key"
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return Fernet(path.read_bytes())


def seal(data: dict) -> str:
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def unseal(token: str) -> dict:
    return json.loads(_fernet().decrypt(token.encode()))


def hash_code(code: str) -> str:
    # Codes are long and random, so a plain SHA-256 is enough.
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def new_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no look-alike characters
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))


def ensure_owner(reset: bool = False) -> str | None:
    """Create the owner code on first run (or replace it). Returns the new code, else None."""
    owner = one("SELECT id FROM users WHERE role='admin'")
    if owner and not reset:
        return None
    code = new_code()
    if owner:
        run("UPDATE users SET code_hash=? WHERE id=?", hash_code(code), owner["id"])
        run("DELETE FROM sessions WHERE user_id=?", owner["id"])
    else:
        run("INSERT INTO users(name,code_hash,role) VALUES('Owner',?,'admin')", hash_code(code))
    (data_dir() / "OWNER-CODE.txt").write_text(code + "\n", encoding="utf-8")
    return code
