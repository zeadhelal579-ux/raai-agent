# Provides API pagination, request replay and a typed service bundle.
import hashlib
import json
import sqlite3
from dataclasses import dataclass

from raai.config import Config, ModelProfile
from raai.db import Database, Problem, encode, now, require
from raai.knowledge import Knowledge
from raai.library import Library
from raai.storage import Storage
from raai.tasks import Tasks


@dataclass(frozen=True)
class Services:
    config: Config
    db: Database
    storage: Storage
    library: Library
    knowledge: Knowledge
    tasks: Tasks

    def options(self, cx: sqlite3.Connection) -> dict:
        saved = require(cx.execute("SELECT options_json FROM workspace_settings").fetchone())
        return json.loads(saved[0])

    def profile(self, cx: sqlite3.Connection) -> ModelProfile:
        return ModelProfile.model_validate(
            self.options(cx).get("profile", self.config.profile().model_dump())
        )


def page(rows: list[dict], id_key: str, limit: int, cursor: str | None) -> dict:
    start = 0
    if cursor:
        found = next((index for index, row in enumerate(rows) if row[id_key] == cursor), None)
        if found is None:
            raise Problem("INVALID_CURSOR", "Refresh the list before continuing.", 422)
        start = found + 1
    items = rows[start : start + limit]
    return {"items": items, "next_cursor": items[-1][id_key] if start + limit < len(rows) else None}


def replay(cx: sqlite3.Connection, key: str | None, action: str, body: dict, operation) -> dict:
    if not key:
        return operation()
    if len(key) > 128:
        raise Problem("INVALID_IDEMPOTENCY_KEY", "Request key is too long.")
    token = action + ":" + key
    fingerprint = hashlib.sha256(encode(body).encode()).hexdigest()
    previous = cx.execute("SELECT * FROM idempotency_keys WHERE request_key=?", (token,)).fetchone()
    if previous:
        if previous["payload_hash"] != fingerprint:
            raise Problem("IDEMPOTENCY_MISMATCH", "This key was used for another request.", 409)
        return json.loads(previous["response_json"])
    result = operation()
    cx.execute("INSERT INTO idempotency_keys VALUES (?,?,?,?)", (token, fingerprint, encode(result), now()))
    return result
