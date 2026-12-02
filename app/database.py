import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_DIR = Path(os.environ.get("JOPS_HOME", Path.home() / ".juniper_ops_dashboard"))
DB_FILE = DB_DIR / "ops_dashboard.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS switches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL DEFAULT 22,
    username TEXT NOT NULL,
    password_enc TEXT NOT NULL,
    is_demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    switch_id INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    collected_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL,
    error_message TEXT,
    summary_json TEXT,
    raw_json TEXT,
    issues_json TEXT
);

CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    switch_id INTEGER NOT NULL REFERENCES switches(id) ON DELETE CASCADE,
    collected_at TEXT NOT NULL DEFAULT (datetime('now')),
    metric_name TEXT NOT NULL,
    metric_value REAL
);

CREATE INDEX IF NOT EXISTS idx_metrics_switch_name ON metrics(switch_id, metric_name, collected_at);
CREATE INDEX IF NOT EXISTS idx_collections_switch ON collections(switch_id, collected_at);

CREATE TABLE IF NOT EXISTS email_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    smtp_host TEXT,
    smtp_port INTEGER DEFAULT 587,
    security TEXT DEFAULT 'starttls',
    smtp_username TEXT,
    smtp_password_enc TEXT,
    from_address TEXT,
    to_addresses TEXT,
    send_daily_summary INTEGER DEFAULT 1,
    send_alerts INTEGER DEFAULT 1,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS admin_auth (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    salt_hex TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS custom_commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command_text TEXT UNIQUE NOT NULL,
    label TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init_db():
    DB_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        try:
            conn.execute("ALTER TABLE switches ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass  # already present (fresh DBs get it from SCHEMA above)


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ---- switches ----------------------------------------------------------

def add_switch(name: str, host: str, port: int, username: str, password_enc: str, is_demo: bool = False) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO switches (name, host, port, username, password_enc, is_demo) VALUES (?, ?, ?, ?, ?, ?)",
            (name, host, port, username, password_enc, 1 if is_demo else 0),
        )
        return cur.lastrowid


def get_switches():
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM switches ORDER BY name")]


def get_switch(switch_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM switches WHERE id = ?", (switch_id,)).fetchone()
        return dict(row) if row else None


def get_switch_by_name(name: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM switches WHERE name = ?", (name,)).fetchone()
        return dict(row) if row else None


def delete_switch(switch_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM switches WHERE id = ?", (switch_id,))


# ---- collections / metrics ---------------------------------------------

def save_collection(switch_id: int, status: str, summary: dict, raw: dict, issues: list, error_message: str = None):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO collections (switch_id, status, error_message, summary_json, raw_json, issues_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (switch_id, status, error_message, json.dumps(summary), json.dumps(raw), json.dumps(issues or [])),
        )


def save_metrics(switch_id: int, metrics: dict):
    with get_conn() as conn:
        conn.executemany(
            "INSERT INTO metrics (switch_id, metric_name, metric_value) VALUES (?, ?, ?)",
            [(switch_id, k, v) for k, v in metrics.items() if v is not None],
        )


def save_collection_at(switch_id: int, collected_at: str, status: str, summary: dict, raw: dict, issues: list, error_message: str = None):
    """Like save_collection but with an explicit timestamp, used to seed backdated demo history."""
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO collections (switch_id, collected_at, status, error_message, summary_json, raw_json, issues_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (switch_id, collected_at, status, error_message, json.dumps(summary), json.dumps(raw), json.dumps(issues or [])),
        )


def save_metrics_at(switch_id: int, collected_at: str, metrics: dict):
    """Like save_metrics but with an explicit timestamp, used to seed backdated demo history."""
    with get_conn() as conn:
        conn.executemany(
            "INSERT INTO metrics (switch_id, collected_at, metric_name, metric_value) VALUES (?, ?, ?, ?)",
            [(switch_id, collected_at, k, v) for k, v in metrics.items() if v is not None],
        )


def get_latest_collection(switch_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM collections WHERE switch_id = ? ORDER BY collected_at DESC LIMIT 1",
            (switch_id,),
        ).fetchone()
        return dict(row) if row else None


def get_metric_history(switch_id: int, metric_name: str, limit: int = 200):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT collected_at, metric_value FROM metrics "
            "WHERE switch_id = ? AND metric_name = ? ORDER BY collected_at DESC LIMIT ?",
            (switch_id, metric_name, limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]


def get_collection_history(switch_id: int, limit: int = 30):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, collected_at, status, error_message FROM collections "
            "WHERE switch_id = ? ORDER BY collected_at DESC LIMIT ?",
            (switch_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


# ---- email settings (singleton row) -------------------------------------

def get_email_settings():
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM email_settings WHERE id = 1").fetchone()
        return dict(row) if row else None


def save_email_settings(**fields):
    fields["updated_at"] = "now"
    with get_conn() as conn:
        existing = conn.execute("SELECT id FROM email_settings WHERE id = 1").fetchone()
        if existing:
            set_clause = ", ".join(f"{k} = ?" for k in fields if k != "updated_at")
            set_clause += ", updated_at = datetime('now')"
            values = [v for k, v in fields.items() if k != "updated_at"]
            conn.execute(f"UPDATE email_settings SET {set_clause} WHERE id = 1", values)
        else:
            cols = list(fields.keys())
            cols.remove("updated_at")
            placeholders = ", ".join(["?"] * len(cols))
            conn.execute(
                f"INSERT INTO email_settings (id, {', '.join(cols)}, updated_at) "
                f"VALUES (1, {placeholders}, datetime('now'))",
                [fields[c] for c in cols],
            )


# ---- admin auth (singleton row) -----------------------------------------

def get_admin_auth():
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM admin_auth WHERE id = 1").fetchone()
        return dict(row) if row else None


def set_admin_auth(username: str, password_hash: str, salt_hex: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO admin_auth (id, username, password_hash, salt_hex) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET username=excluded.username, password_hash=excluded.password_hash, "
            "salt_hex=excluded.salt_hex, created_at=datetime('now')",
            (username, password_hash, salt_hex),
        )


def delete_admin_auth():
    with get_conn() as conn:
        conn.execute("DELETE FROM admin_auth WHERE id = 1")


# ---- custom commands -----------------------------------------------------

def add_custom_command(command_text: str, label: str = None) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO custom_commands (command_text, label) VALUES (?, ?)",
            (command_text, label),
        )
        return cur.lastrowid


def get_custom_commands():
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM custom_commands ORDER BY created_at")]


def delete_custom_command(command_id: int):
    with get_conn() as conn:
        conn.execute("DELETE FROM custom_commands WHERE id = ?", (command_id,))
