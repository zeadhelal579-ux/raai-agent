# Implements the durable job queue and lease-aware progress updates.
import json
import sqlite3
import time
from dataclasses import dataclass

from raai.db import Database, Problem, encode, now, uid

LEASE_SECONDS = 25
TERMINAL = {"completed", "failed", "interrupted", "stopped"}


def enqueue(
    cx: sqlite3.Connection, kind: str, payload: dict, priority: int = 20, retry_of: str | None = None
) -> str:
    job_id = uid()
    cx.execute(
        """INSERT INTO jobs(job_id,job_type,payload_json,priority,created_at,updated_at,retry_of)
                  VALUES (?,?,?,?,?,?,?)""",
        (job_id, kind, encode(payload), priority, now(), now(), retry_of),
    )
    return job_id


@dataclass(frozen=True)
class Lease:
    job_id: str
    kind: str
    payload: dict
    token: str

    def check(self, cx: sqlite3.Connection) -> None:
        row = cx.execute("SELECT * FROM jobs WHERE job_id=?", (self.job_id,)).fetchone()
        if not row or row["lease_token"] != self.token or row["lease_until"] <= time.time():
            raise Problem("LEASE_LOST", "The job lost its worker lease.", 409)
        if row["cancel_requested"]:
            raise Problem("CANCELLED", "The job was stopped.", 409)

    def progress(
        self, db: Database, stage: str, current: int | None = None, total: int | None = None
    ) -> None:
        with db.connect(write=True) as cx:
            self.check(cx)
            cx.execute("UPDATE jobs SET stage=?, updated_at=? WHERE job_id=?", (stage, now(), self.job_id))
            cx.execute(
                """INSERT INTO job_events SELECT ?,coalesce(max(seq),0)+1,?,?,?,?,?
                          FROM job_events WHERE job_id=?""",
                (self.job_id, stage, stage.replace("_", " "), current, total, now(), self.job_id),
            )


def claim(db: Database) -> Lease | None:
    with db.connect(write=True) as cx:
        timestamp = time.time()
        cx.execute(
            """UPDATE jobs SET state=CASE WHEN cancel_requested=1 THEN 'stopped' ELSE 'interrupted' END,
                      stage='worker_disconnected', lease_token=NULL, updated_at=?
                      WHERE state='running' AND lease_until<=?""",
            (now(), timestamp),
        )
        if cx.execute("SELECT 1 FROM jobs WHERE state='running' LIMIT 1").fetchone():
            return None
        row = cx.execute("""SELECT * FROM jobs WHERE state='queued'
                            ORDER BY priority,created_at,job_id LIMIT 1""").fetchone()
        if row is None:
            return None
        token = uid()
        cx.execute(
            """UPDATE jobs SET state='running',lease_token=?,lease_until=?,attempt=attempt+1,
                      updated_at=? WHERE job_id=?""",
            (token, timestamp + LEASE_SECONDS, now(), row["job_id"]),
        )
        return Lease(row["job_id"], row["job_type"], json.loads(row["payload_json"]), token)
