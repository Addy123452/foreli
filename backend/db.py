"""Shared PostgreSQL storage on Vercel, local SQLite for development."""
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(
    os.environ.get("FORELI_DB_PATH", Path(__file__).resolve().parent / "foreli.db")
)

# Each entry is a migration applied in order. Entry index 0 -> user_version 1,
# entry index 1 -> user_version 2, and so on.
MIGRATIONS = [
    # v1: tasks
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        title             TEXT    NOT NULL,
        description       TEXT,
        status            TEXT    NOT NULL DEFAULT 'todo',
        priority          TEXT    NOT NULL DEFAULT 'medium',
        due_at            TEXT,
        scheduled_at      TEXT,
        estimated_minutes INTEGER,
        tags              TEXT    NOT NULL DEFAULT '[]',
        created_at        TEXT    NOT NULL,
        updated_at        TEXT    NOT NULL,
        completed_at      TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
    CREATE INDEX IF NOT EXISTS idx_tasks_due_at ON tasks(due_at);
    """,
    # v2: predictions
    """
    CREATE TABLE IF NOT EXISTS predictions (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        type              TEXT    NOT NULL,
        title             TEXT    NOT NULL,
        risk_level        TEXT    NOT NULL DEFAULT 'medium',
        probability       REAL,
        explanation       TEXT    NOT NULL,
        factors           TEXT    NOT NULL DEFAULT '[]',
        recommendation    TEXT,
        horizon           TEXT,
        related_task_ids  TEXT    NOT NULL DEFAULT '[]',
        fingerprint       TEXT    NOT NULL,
        status            TEXT    NOT NULL DEFAULT 'active',
        actual_outcome    TEXT,
        feedback          TEXT,
        created_at        TEXT    NOT NULL,
        resolved_at       TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_predictions_status ON predictions(status);
    CREATE INDEX IF NOT EXISTS idx_predictions_fingerprint ON predictions(fingerprint);
    """,
    # v3: authentication (users + server-side sessions)
    """
    CREATE TABLE IF NOT EXISTS users (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        email         TEXT    NOT NULL UNIQUE,
        password_hash TEXT    NOT NULL,
        created_at    TEXT    NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sessions (
        token      TEXT    PRIMARY KEY,
        user_id    INTEGER NOT NULL,
        created_at TEXT    NOT NULL,
        expires_at TEXT    NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
    """,
    # v4: password reset tokens
    """
    CREATE TABLE IF NOT EXISTS password_resets (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id    INTEGER NOT NULL,
        token_hash TEXT    NOT NULL UNIQUE,
        expires_at TEXT    NOT NULL,
        used       INTEGER NOT NULL DEFAULT 0,
        created_at TEXT    NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_password_resets_user ON password_resets(user_id);
    """,
    # v5: per-user task scoping
    """
    ALTER TABLE tasks ADD COLUMN user_id INTEGER;
    CREATE INDEX IF NOT EXISTS idx_tasks_user ON tasks(user_id);
    """,
    # v6: per-user prediction scoping
    """
    ALTER TABLE predictions ADD COLUMN user_id INTEGER;
    CREATE INDEX IF NOT EXISTS idx_predictions_user ON predictions(user_id);
    """,
    # v7: user profile / quiz data for personalized predictions
    """
    CREATE TABLE IF NOT EXISTS user_profiles (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id         INTEGER NOT NULL UNIQUE,
        city            TEXT,
        commute_mode    TEXT,        -- walk, bike, drive, transit, none
        commute_minutes INTEGER,     -- one-way commute in minutes
        work_type       TEXT,        -- office, remote, hybrid, field, student
        exercise_days   INTEGER,     -- days per week
        sleep_hours     REAL,        -- average hours per night
        stress_level    INTEGER,     -- 1-5
        created_at      TEXT    NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    );
    CREATE INDEX IF NOT EXISTS idx_user_profiles_user ON user_profiles(user_id);
    """,
    # v8: only a digest is stored. Generating a new code revokes the old one.
    """
    ALTER TABLE users ADD COLUMN recovery_hash TEXT;
    CREATE UNIQUE INDEX idx_recovery_hash ON users(recovery_hash);
    """,
    # v9: estimates captured before completion, independently of feedback.
    """
    CREATE TABLE IF NOT EXISTS deadline_forecasts (
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
        due_local TEXT NOT NULL,
        due_server TEXT NOT NULL,
        issued_at TEXT NOT NULL,
        probability REAL NOT NULL,
        baseline REAL NOT NULL,
        outcome INTEGER
    );
    """,
]


def postgres_url():
    return os.getenv("FORELI_DATABASE_URL") or os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")


def needs_database():
    return os.getenv("VERCEL") == "1" and not postgres_url()


def connect():
    if needs_database():
        raise RuntimeError("Shared database is not configured")
    if postgres_url():
        from . import postgres
        return postgres.connect(postgres_url())
    # check_same_thread=False: FastAPI may enter this sync-generator dependency
    # and run the endpoint/exit on different threadpool threads. Each request
    # gets its own connection, so cross-thread use is sequential, not concurrent.
    conn = sqlite3.connect(
        DB_PATH,
        detect_types=sqlite3.PARSE_DECLTYPES,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Apply pending schema migrations for the selected database."""
    if postgres_url():
        from . import postgres
        return postgres.initialize(postgres_url(), MIGRATIONS)
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        for index, script in enumerate(MIGRATIONS, start=1):
            if index > current:
                conn.executescript(script)
                conn.execute(f"PRAGMA user_version = {index}")
        conn.commit()
    finally:
        conn.close()


def get_db():
    """FastAPI dependency yielding a connection with commit/rollback handling."""
    if needs_database():
        from fastapi import HTTPException
        raise HTTPException(503, "Shared database not connected. Sign-in is temporarily unavailable.")
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
