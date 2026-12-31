# Catalogs sources, detects changes, and creates reviewable immutable revisions.
import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from raai.config import Config
from raai.db import Database, Problem, active, encode, now, require, uid
from raai.jobs import Lease, enqueue
from raai.parsers import PARSER_VERSION, read_isolated
from raai.snapshots import membership, retain_sections
from raai.storage import Storage, digest, is_link, safe_name
from raai.taxonomy import suggest_folder


def folder(cx: sqlite3.Connection, relative: str) -> sqlite3.Row:
    key = relative.casefold()
    existing = cx.execute("SELECT * FROM folders WHERE path_key=?", (key,)).fetchone()
    if existing:
        return existing
    parent, _, name = relative.rpartition("/")
    parent_row = folder(cx, parent)
    identifier = uid()
    cx.execute(
        "INSERT INTO folders VALUES (?,?,?,?,?)", (identifier, parent_row["folder_id"], name, relative, key)
    )
    return require(cx.execute("SELECT * FROM folders WHERE folder_id=?", (identifier,)).fetchone())


def evidence_insert(
    cx: sqlite3.Connection, parsed: dict, *, revision: str | None = None, attachment: str | None = None
) -> str:
    identifier = uid()
    counts = {"expected": len(parsed["units"]), "warning": parsed.get("warning")}
    for entry in parsed["units"]:
        state = entry["state"]
        counts[state] = counts.get(state, 0) + 1
    cx.execute(
        "INSERT INTO parse_runs VALUES (?,?,?,?,?,?,?)",
        (identifier, revision, attachment, PARSER_VERSION, parsed["status"], encode(counts), now()),
    )
    units = []
    evidence = []
    for entry in parsed["units"]:
        unit_id = uid()
        units.append(
            (
                unit_id,
                identifier,
                entry["kind"],
                entry["locator"],
                entry["state"],
                entry["warning"],
                entry.get("section_key"),
            )
        )
        for item in entry["items"]:
            checksum = hashlib.sha256(item["text"].encode("utf-8")).hexdigest()
            evidence.append((uid(), unit_id, item["locator"], item["text"], encode(item["typed"]), checksum))
    cx.executemany(
        """INSERT INTO parse_units(parse_unit_id,parse_run_id,kind,locator,state,warning,section_key)
                      VALUES (?,?,?,?,?,?,?)""",
        units,
    )
    cx.executemany("INSERT INTO evidence VALUES (?,?,?,?,?,?)", evidence)
    cx.execute(
        """INSERT INTO evidence_fts(rowid,search_text,keywords)
                  SELECT e.rowid,e.source_text,e.locator_json
                  FROM evidence e JOIN parse_units u USING(parse_unit_id) WHERE u.parse_run_id=?""",
        (identifier,),
    )
    return identifier


def proposal(
    cx: sqlite3.Connection, entity: str, before: dict, after: dict, *, change_id: str | None = None
) -> str:
    if change_id is None:
        change_id = uid()
        cx.execute(
            "INSERT INTO change_sets(change_set_id,base_snapshot_id,created_at) VALUES (?,?,?)",
            (change_id, active(cx), now()),
        )
    else:
        cx.execute("UPDATE change_sets SET plan_version=plan_version+1 WHERE change_set_id=?", (change_id,))
    cx.execute(
        "INSERT INTO change_items(item_id,change_set_id,entity,before_json,after_json) VALUES (?,?,?,?,?)",
        (uid(), change_id, entity, encode(before), encode(after)),
    )
    return change_id


class Library:
    def __init__(self, db: Database, storage: Storage, config: Config) -> None:
        self.db = db
        self.storage = storage
        self.config = config

    def folders(self) -> list[dict]:
        with self.db.connect() as cx:
            return [dict(row) for row in cx.execute("SELECT * FROM folders ORDER BY relative_path")]

    def create_folder(self, parent_id: str, name: str) -> dict:
        safe_name(name)
        with self.db.connect(write=True) as cx:
            parent = require(cx.execute("SELECT * FROM folders WHERE folder_id=?", (parent_id,)).fetchone())
            path = "/".join(filter(None, [parent["relative_path"], name]))
            target = self.storage.source(path)
            if (
                target.exists()
                or cx.execute("SELECT 1 FROM folders WHERE path_key=?", (path.casefold(),)).fetchone()
            ):
                raise Problem("FOLDER_EXISTS", "A folder with that name already exists.", 409)
            target.mkdir()
            return dict(folder(cx, path))

    def scan(self, lease: Lease) -> None:
        with self.db.connect() as cx:
            record = require(
                cx.execute(
                    """SELECT s.scan_id,f.relative_path FROM scan_results s
                                           JOIN folders f USING(folder_id) WHERE scan_id=?""",
                    (lease.payload["scan_id"],),
                ).fetchone()
            )
            catalog = {
                row["path_key"]: dict(row)
                for row in cx.execute("SELECT * FROM documents WHERE working_source_sha IS NOT NULL")
            }
        root = self.storage.source(record["relative_path"])
        items = []
        observed = set()
        directories = []
        lease.progress(self.db, "scanning_folders")
        for current, dirs, files in os.walk(root, followlinks=False):
            current_dir = Path(current)
            dirs[:] = sorted(name for name in dirs if not is_link(current_dir / name) and _valid_name(name))
            relative_dir = current_dir.relative_to(self.storage.source("")).as_posix()
            if relative_dir != ".":
                directories.append(relative_dir)
            for name in sorted(files, key=lambda name: (" (" in name, name.casefold())):
                path = current_dir / name
                if not _valid_name(name) or is_link(path) or not path.is_file():
                    continue
                relative = path.relative_to(self.storage.source("")).as_posix()
                observed.add(relative.casefold())
                previous = catalog.get(relative.casefold())
                size = path.stat().st_size
                if size > self.config.max_file_mib * 1024**2:
                    checksum, state = "", "too_large"
                else:
                    checksum = digest(path)
                    state = (
                        "new"
                        if previous is None
                        else "changed"
                        if previous["working_source_sha"] != checksum
                        else "unchanged"
                    )
                if state != "unchanged":
                    items.append(
                        {
                            "scan_item_id": uuid5(NAMESPACE_URL, record["scan_id"] + relative).hex,
                            "relative_path": relative,
                            "sha256": checksum,
                            "size": size,
                            "state": state,
                            "document_id": previous["document_id"] if previous else None,
                            "suggested_folder": suggest_folder(name) if state == "new" else None,
                        }
                    )
        prefix = record["relative_path"].casefold()
        for key, previous in catalog.items():
            if key not in observed and (not prefix or key.startswith(prefix + "/")):
                items.append(
                    {
                        "scan_item_id": uuid5(NAMESPACE_URL, record["scan_id"] + key).hex,
                        "relative_path": previous["relative_path"],
                        "state": "missing",
                        "document_id": previous["document_id"],
                    }
                )
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            for relative in directories:
                folder(cx, relative)
            cx.execute(
                "UPDATE scan_results SET items_json=? WHERE scan_id=?", (encode(items), record["scan_id"])
            )

    def create_import(self, entries: list[dict], request_key: str | None = None) -> dict:
        with self.db.connect(write=True) as cx:
            payload = encode(entries)
            fingerprint = hashlib.sha256(payload.encode()).hexdigest()
            if request_key:
                cached = cx.execute(
                    "SELECT * FROM idempotency_keys WHERE request_key=?", (request_key,)
                ).fetchone()
                if cached:
                    if cached["payload_hash"] != fingerprint:
                        raise Problem("IDEMPOTENCY_MISMATCH", "This key was used for another request.", 409)
                    return json.loads(cached["response_json"])
            batch_id = uid()
            job_id = enqueue(cx, "import", {"batch_id": batch_id}, 40)
            cx.execute(
                "INSERT INTO import_batches(batch_id,job_id,requested_at) VALUES (?,?,?)",
                (batch_id, job_id, now()),
            )
            cx.executemany(
                "INSERT INTO import_items(item_id,batch_id,manifest_json,state) VALUES (?,?,?,'queued')",
                [(uid(), batch_id, encode(entry)) for entry in entries],
            )
            result = {"batch_id": batch_id, "job_id": job_id}
            if request_key:
                cx.execute(
                    "INSERT INTO idempotency_keys VALUES (?,?,?,?)",
                    (request_key, fingerprint, encode(result), now()),
                )
            return result

    def import_batch(self, lease: Lease) -> bool:
        with self.db.connect() as cx:
            entries = list(
                cx.execute(
                    "SELECT * FROM import_items WHERE batch_id=? ORDER BY rowid", (lease.payload["batch_id"],)
                )
            )
        for position, entry in enumerate(entries, 1):
            if entry["state"] not in {"queued", "failed"}:
                continue
            lease.progress(self.db, "reading_files", position - 1, len(entries))
            try:
                self.import_item(lease, entry)
            except (Problem, OSError) as error:
                with self.db.connect(write=True) as cx:
                    lease.check(cx)
                    cx.execute(
                        "UPDATE import_items SET state='failed',detail_json=? WHERE item_id=?",
                        (encode({"warning": getattr(error, "code", "FILE_IO_ERROR")}), entry["item_id"]),
                    )
            with self.db.connect() as cx:
                waiting = cx.execute(
                    "SELECT 1 FROM jobs WHERE state='queued' AND priority<40 LIMIT 1"
                ).fetchone()
            if waiting and position < len(entries):
                return False
        lease.progress(self.db, "files_reviewable", len(entries), len(entries))
        return True

    def import_item(self, lease: Lease, entry: sqlite3.Row) -> None:
        data = json.loads(entry["manifest_json"])
        sha, size, relative = data["sha256"], data["size"], data["relative_path"]
        if data.get("scan"):
            scanned = self.storage.source(relative)
            with scanned.open("rb") as source:
                actual, size = self.storage.store(source, self.config.max_file_mib * 1024**2)
            if actual != sha or digest(scanned) != sha:
                raise Problem("SOURCE_CHANGED", "Scan this folder again before importing.", 409)
        source = self.storage.object(sha)
        suffix = Path(relative).suffix.lower()
        with self.db.connect() as cx:
            duplicate = cx.execute(
                """SELECT r.document_id,r.document_revision_id FROM document_revisions r
                                      JOIN documents d USING(document_id) WHERE r.sha256=? AND
                                      (d.path_key=? OR (? IS NULL AND d.distribution='normal'))
                                      ORDER BY (d.path_key=?) DESC LIMIT 1""",
                (sha, relative.casefold(), data.get("document_id"), relative.casefold()),
            ).fetchone()
        if duplicate:
            self.save_duplicate(lease, entry["item_id"], duplicate)
            return
        parsed = read_isolated(source, suffix, self.config.ocr_language)
        path = self.storage.source(relative)
        target_dir = relative.rpartition("/")[0]
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            existing = cx.execute(
                "SELECT * FROM documents WHERE path_key=?", (relative.casefold(),)
            ).fetchone()
            if existing and existing["document_id"] != data.get("document_id"):
                raise Problem(
                    "PATH_COLLISION", "Choose another name or confirm the existing document lineage.", 409
                )
            if data.get("document_id"):
                existing = require(
                    cx.execute(
                        "SELECT * FROM documents WHERE document_id=?", (data["document_id"],)
                    ).fetchone()
                )
            if not data.get("scan") and not existing:
                if path.exists():
                    if digest(path) != sha:
                        raise Problem("PATH_COLLISION", "A different file already exists at this path.", 409)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    stage = self.storage.file(f".agent/staging/{uid()}")
                    try:
                        shutil.copyfile(source, stage)
                        os.link(stage, path)
                    finally:
                        stage.unlink(missing_ok=True)
            cx.execute("INSERT OR IGNORE INTO objects VALUES (?,?,?)", (sha, size, now()))
            document_id = existing["document_id"] if existing else uid()
            if existing is None:
                owner_folder = folder(cx, target_dir)
                cx.execute(
                    """INSERT INTO documents(document_id,folder_id,display_name,relative_path,path_key,
                              working_source_sha) VALUES (?,?,?,?,?,?)""",
                    (document_id, owner_folder["folder_id"], path.name, relative, relative.casefold(), sha),
                )
            elif data.get("scan") and existing["path_key"] == relative.casefold():
                cx.execute(
                    "UPDATE documents SET working_source_sha=? WHERE document_id=?", (sha, document_id)
                )
            older = cx.execute(
                """SELECT document_revision_id FROM document_revisions
                                  WHERE document_id=? ORDER BY rowid DESC LIMIT 1""",
                (document_id,),
            ).fetchone()
            revision = uid()
            cx.execute(
                """INSERT INTO document_revisions(document_revision_id,document_id,sha256,
                          parent_revision_id,original_path,observed_at,format,source_published_at)
                          VALUES (?,?,?,?,?,?,?,?)""",
                (
                    revision,
                    document_id,
                    sha,
                    older[0] if older else None,
                    relative,
                    now(),
                    suffix,
                    data.get("source_published_at"),
                ),
            )
            run_id = evidence_insert(cx, parsed, revision=revision)
            after = {
                "document_id": document_id,
                "document_revision_id": revision,
                "parse_run_id": run_id,
                "relative_path": relative,
                "parse_status": parsed["status"],
                "row_version": 1,
            }
            before = membership(cx, active(cx), document_id)
            change_id = None
            if parsed["status"] in {"parsed", "partial"}:
                if data.get("retain_missing_sections"):
                    after = retain_sections(cx, before, {**after, "retain_missing_sections": True})
                batch_change = cx.execute(
                    """SELECT b.change_set_id FROM import_batches b
                    JOIN change_sets c USING(change_set_id) WHERE b.batch_id=? AND c.status='pending'
                    AND c.base_snapshot_id=? AND c.applied_snapshot_id IS NULL""",
                    (entry["batch_id"], active(cx)),
                ).fetchone()
                change_id = proposal(
                    cx, "source", before, after, change_id=batch_change[0] if batch_change else None
                )
                for covered in data.get("covers", []):
                    old = cx.execute(
                        """SELECT d.document_id,d.relative_path,r.document_revision_id
                           FROM snapshot_documents m JOIN documents d USING(document_id)
                           JOIN document_revisions r USING(document_revision_id)
                           WHERE m.snapshot_id=? AND d.path_key=? AND r.sha256=?""",
                        (active(cx), covered["path"].casefold(), covered["sha256"]),
                    ).fetchone()
                    if old is not None and old["document_id"] != document_id:
                        proposal(
                            cx,
                            "source",
                            membership(cx, active(cx), old["document_id"]),
                            {
                                "document_id": old["document_id"],
                                "relative_path": old["relative_path"],
                                "replaced_by": document_id,
                                "replacement_revision": revision,
                                "covered_revision": old["document_revision_id"],
                                "reason": "Complete content preserved in a longer document.",
                            },
                            change_id=change_id,
                        )
                cx.execute(
                    "UPDATE import_batches SET change_set_id=? WHERE batch_id=?",
                    (change_id, entry["batch_id"]),
                )
            result = {**after, "change_set_id": change_id, "warning": parsed.get("warning")}
            cx.execute(
                "UPDATE import_items SET state=?,detail_json=? WHERE item_id=?",
                (parsed["status"], encode(result), entry["item_id"]),
            )

    def save_duplicate(self, lease: Lease, item_id: str, duplicate: sqlite3.Row) -> None:
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            cx.execute(
                "UPDATE import_items SET state='duplicate',detail_json=? WHERE item_id=?",
                (encode(dict(duplicate)), item_id),
            )

    def scan_entries(self, identifiers: list[str]) -> list[dict]:
        expected = set(identifiers)
        with self.db.connect() as cx:
            scans = list(cx.execute("SELECT items_json FROM scan_results ORDER BY observed_at DESC"))
        entries = []
        for scan_row in scans:
            for item in json.loads(scan_row[0]):
                if item["scan_item_id"] in expected and item["state"] in {"new", "changed"}:
                    entries.append({**item, "scan": True})
                    expected.remove(item["scan_item_id"])
        if expected:
            raise Problem("INVALID_SCAN_SELECTION", "Select files marked new or changed.", 409)
        return entries


def _valid_name(name: str) -> bool:
    try:
        safe_name(name)
        return True
    except Problem:
        return False
