# Journals lossless managed file moves across the SQLite and NTFS commit boundary.
import os
import sqlite3

from raai.db import Database, Problem, require, uid
from raai.storage import Storage, digest


class FileOperations:
    def __init__(self, db: Database, storage: Storage) -> None:
        self.db = db
        self.storage = storage

    def prepare(self, cx: sqlite3.Connection, change_id: str, item: dict) -> str:
        existing = cx.execute(
            """SELECT operation_id FROM file_operations WHERE change_set_id=?
            AND state='prepared' ORDER BY rowid DESC LIMIT 1""",
            (change_id,),
        ).fetchone()
        if existing:
            return existing[0]
        before, after = item["before"], item["after"]
        source = self.storage.source(before["relative_path"])
        target = self.storage.source(after["relative_path"])
        self.require_move_paths(source, target)
        current = require(
            cx.execute(
                "SELECT relative_path,working_source_sha FROM documents WHERE document_id=?",
                (before["document_id"],),
            ).fetchone()
        )
        sha = digest(source)
        if current["relative_path"] != before["relative_path"] or current["working_source_sha"] != sha:
            raise Problem("SOURCE_CHANGED", "Scan and review the changed source bytes before moving.", 409)
        identifier = uid()
        cx.execute(
            "INSERT INTO file_operations VALUES (?,?,?,?,?,'prepared')",
            (identifier, change_id, before["relative_path"], after["relative_path"], sha),
        )
        return identifier

    @staticmethod
    def require_move_paths(source, target) -> None:
        if not source.is_file() or target.exists() or not target.parent.is_dir():
            raise Problem("PATH_COLLISION", "The source or destination changed. Review the path again.", 409)

    def commit_link(self, cx: sqlite3.Connection, operation_id: str) -> None:
        operation = require(
            cx.execute(
                "SELECT * FROM file_operations WHERE operation_id=? AND state='prepared'", (operation_id,)
            ).fetchone()
        )
        source = self.storage.source(operation["from_key"])
        target = self.storage.source(operation["to_key"])
        self.require_move_paths(source, target)
        if digest(source) != operation["expected_hash"]:
            raise Problem("SOURCE_CHANGED", "The original changed during the move.", 409)
        os.link(source, target)
        cx.execute("UPDATE file_operations SET state='committed' WHERE operation_id=?", (operation_id,))

    def reconcile(self, operation_id: str | None = None) -> None:
        with self.db.connect(write=True) as cx:
            rows = list(
                cx.execute(
                    """SELECT * FROM file_operations WHERE state IN ('prepared','committed')
                AND (? IS NULL OR operation_id=?)""",
                    (operation_id, operation_id),
                )
            )
            for operation in rows:
                try:
                    state = self.reconcile_paths(operation)
                except (Problem, OSError):
                    state = "needs_review"
                cx.execute(
                    "UPDATE file_operations SET state=? WHERE operation_id=?",
                    (state, operation["operation_id"]),
                )

    def reconcile_paths(self, operation: sqlite3.Row) -> str:
        source = self.storage.source(operation["from_key"])
        target = self.storage.source(operation["to_key"])
        sha = operation["expected_hash"]
        committed = operation["state"] == "committed"
        keep, remove = (target, source) if committed else (source, target)
        if not keep.is_file() or digest(keep) != sha:
            return "needs_review"
        if remove.exists():
            if not remove.is_file() or not remove.samefile(keep):
                return "needs_review"
            remove.unlink()
        return "completed" if committed else "rolled_back"
