# Owns database initialization, transactions and query primitives.
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from raai.config import DEFAULT_FOLDERS


class Problem(Exception):
    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def uid() -> str:
    return uuid4().hex


def now() -> str:
    return datetime.now(UTC).isoformat()


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def require(row: sqlite3.Row | None) -> sqlite3.Row:
    if row is None:
        raise Problem("NOT_FOUND", "Resource not found.", 404)
    return row


def active(cx: sqlite3.Connection) -> str:
    return require(cx.execute("SELECT active_snapshot_id FROM workspace_settings").fetchone())[0]


class Database:
    def __init__(self, root: Path) -> None:
        self.path = root / ".agent" / "db" / "workspace.sqlite3"

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        cx = sqlite3.connect(self.path, timeout=12)
        cx.row_factory = sqlite3.Row
        try:
            cx.execute("PRAGMA foreign_keys=ON")
            if write:
                cx.execute("BEGIN IMMEDIATE")
            yield cx
            if write:
                cx.commit()
        finally:
            cx.close()

    def initialize(self, root: Path) -> None:
        with self.connect() as cx:
            cx.execute("PRAGMA journal_mode=WAL")
            version = cx.execute("PRAGMA user_version").fetchone()[0]
            for script in sorted(Path(__file__).with_name("migrations").glob("*.sql")):
                next_version = int(script.name.split("_", 1)[0])
                if next_version > version:
                    cx.executescript(
                        "BEGIN IMMEDIATE;\n"
                        + script.read_text(encoding="utf-8")
                        + f"\nPRAGMA user_version={next_version}; COMMIT;"
                    )
        with self.connect(write=True) as cx:
            if cx.execute("SELECT 1 FROM workspace_settings").fetchone():
                return
            snapshot = uid()
            cx.execute("INSERT INTO snapshots VALUES (?,NULL,NULL,?)", (snapshot, now()))
            cx.execute(
                "INSERT INTO workspace_settings(workspace_id,active_snapshot_id) VALUES (?,?)",
                (uid(), snapshot),
            )
            parent = uid()
            cx.execute("INSERT INTO folders VALUES (?,NULL,'Sources','','')", (parent,))
            for folder in DEFAULT_FOLDERS:
                from raai.storage import confined

                confined(root, f"sources/{folder}").mkdir(exist_ok=True)
                cx.execute("INSERT INTO folders VALUES (?,?,?,?,?)", (uid(), parent, folder, folder, folder))
