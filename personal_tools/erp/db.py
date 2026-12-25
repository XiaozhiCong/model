"""数据库连接与表结构定义（仅依赖标准库 sqlite3）。"""
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "erp.db"


class ERPError(Exception):
    """业务错误，CLI 层会将其以友好方式输出。"""


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    project_id   INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    priority     INTEGER NOT NULL DEFAULT 2 CHECK (priority IN (1, 2, 3)),
    status       TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'doing', 'done')),
    due_date     TEXT,
    start_date   TEXT,
    parent_id    INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS task_links (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    src_id     INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    dst_id     INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    color      TEXT NOT NULL DEFAULT '#4a5568',
    width      INTEGER NOT NULL DEFAULT 2,
    dash       TEXT NOT NULL DEFAULT 'solid',
    shape      TEXT NOT NULL DEFAULT 'curve',
    arrow      TEXT NOT NULL DEFAULT 'end',
    label      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (src_id, dst_id),
    CHECK (src_id != dst_id)
);

CREATE TABLE IF NOT EXISTS time_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    ended_at   TEXT
);

CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    content    TEXT NOT NULL DEFAULT '',
    tags       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contacts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL,
    phone    TEXT NOT NULL DEFAULT '',
    email    TEXT NOT NULL DEFAULT '',
    birthday TEXT,
    note     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS transactions (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    date     TEXT NOT NULL,
    kind     TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
    category TEXT NOT NULL DEFAULT '其他',
    cents    INTEGER NOT NULL CHECK (cents > 0),
    note     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS habits (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS habit_logs (
    habit_id INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
    date     TEXT NOT NULL,
    PRIMARY KEY (habit_id, date)
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(due_date);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
"""


def connect(path=None) -> sqlite3.Connection:
    """打开数据库（不存在则创建）。path 优先级：参数 > 环境变量 ERP_DB > 默认路径。"""
    path = str(path or os.environ.get("ERP_DB") or DEFAULT_DB)
    if path != ":memory:":
        Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        path = str(Path(path).expanduser())
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    _migrate(conn)
    conn.commit()
    return conn


def _migrate(conn):
    """为旧版数据库补充新增列。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    if "start_date" not in cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN start_date TEXT")
    if "parent_id" not in cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN parent_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_id)")
