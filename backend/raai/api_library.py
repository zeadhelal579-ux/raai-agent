# Serves library discovery, immutable sources and owner review operations.
import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Header, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import ValidationError

from raai.api_support import Services, page, replay
from raai.calculations import calculate
from raai.contracts import (
    ApplyRequest,
    ApproveSelection,
    CalculationRequest,
    ChangeRequest,
    DecisionRequest,
    FolderRequest,
    ImportManifest,
    ScanRequest,
)
from raai.db import Problem, active, encode, now, require, uid
from raai.intake import INTAKE_LOCK, execute, present_copies, preview as preview_inbox
from raai.jobs import enqueue
from raai.knowledge import change_details
from raai.parsers import render_pdf_isolated
from raai.retrieval import get_evidence, search
from raai.source_diff import compare
from raai.storage import safe_name
from raai.taxonomy import suggest_folder

Limit = Annotated[int, Query(ge=1, le=100)]


def router(services: Services) -> APIRouter:
    routes = APIRouter()
    db, library, knowledge, storage = services.db, services.library, services.knowledge, services.storage

    @routes.get("/folders")
    def folders(limit: Limit = 100, cursor: str | None = None) -> dict:
        return page(library.folders(), "folder_id", limit, cursor)

    @routes.post("/folders", status_code=201)
    def create_folder(request: FolderRequest) -> dict:
        return library.create_folder(request.parent_id, request.name)

    @routes.get("/folder-suggestion")
    def folder_suggestion(filename: Annotated[str, Query(min_length=1, max_length=500)]) -> dict:
        return {"suggestion": suggest_folder(filename)}

    def intake_preview() -> dict:
        with db.connect() as cx:
            catalog = {
                row["working_source_sha"]: row["relative_path"]
                for row in cx.execute(
                    "SELECT working_source_sha, relative_path FROM documents WHERE working_source_sha IS NOT NULL"
                )
            }
        items = preview_inbox(storage, present_copies(storage, catalog), catalog)
        return {"items": items, "plan_token": hashlib.sha256(encode(items).encode()).hexdigest()}

    @routes.get("/intake")
    def inspect_intake() -> dict:
        with INTAKE_LOCK:
            return intake_preview()

    @routes.post("/intake", status_code=202)
    def apply_intake(request: dict[str, str]) -> dict:
        with INTAKE_LOCK:
            plan = intake_preview()
            if plan["plan_token"] != request.get("plan_token") or not plan["items"]:
                raise Problem("STALE_INTAKE", "Refresh the inbox preview before applying.", 409)
            entries = [
                {
                    "relative_path": item["destination"],
                    "sha256": item["sha256"],
                    "size": item["size"],
                    "scan": True,
                    "covers": item.get("covers", []),
                }
                for item in plan["items"]
                if item["action"] == "organize" and item["size"] <= services.config.max_file_mib * 1024**2
            ]
            if sum(entry["size"] for entry in entries) > services.config.max_batch_mib * 1024**2:
                raise Problem(
                    "BATCH_TOO_LARGE", "Use a smaller inbox batch or raise the configured limit.", 413
                )
            receipt = execute(storage, plan["items"])
            batch = library.create_import(entries) if entries else {}
            return {"receipt": receipt, **batch}

    @routes.post("/scans", status_code=202)
    def start_scan(request: ScanRequest, idempotency_key: Annotated[str | None, Header()] = None) -> dict:
        with db.connect(write=True) as cx:
            parent = require(cx.execute("SELECT folder_id FROM folders WHERE relative_path=''").fetchone())[0]
            folder_id = request.folder_id or parent
            require(cx.execute("SELECT 1 FROM folders WHERE folder_id=?", (folder_id,)).fetchone())

            def create() -> dict:
                scan_id = uid()
                job_id = enqueue(cx, "scan", {"scan_id": scan_id})
                cx.execute(
                    "INSERT INTO scan_results(scan_id,job_id,folder_id,observed_at) VALUES (?,?,?,?)",
                    (scan_id, job_id, folder_id, now()),
                )
                return {"scan_id": scan_id, "job_id": job_id}

            return replay(cx, idempotency_key, "scan", {"folder_id": folder_id}, create)

    @routes.get("/scans/{scan_id}")
    def read_scan(scan_id: str) -> dict:
        with db.connect() as cx:
            row = dict(
                require(
                    cx.execute(
                        """SELECT s.*,j.state,j.error_code FROM scan_results s
                                              JOIN jobs j USING(job_id) WHERE scan_id=?""",
                        (scan_id,),
                    ).fetchone()
                )
            )
        row["items"] = json.loads(row.pop("items_json"))
        return row

    @routes.post("/imports", status_code=202)
    def create_import(
        manifest: Annotated[str, Form(max_length=300_000)],
        files: Annotated[list[UploadFile] | None, File()] = None,
        idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
    ) -> dict:
        try:
            request = ImportManifest.model_validate_json(manifest)
        except ValidationError as error:
            raise Problem("INVALID_IMPORT_MANIFEST", "Check the import destinations and lineage.") from error
        uploads = files or []
        if len(uploads) != len(request.files) or not (uploads or request.scan_item_ids):
            raise Problem(
                "INVALID_IMPORT_MANIFEST", "Choose files and provide a destination for each upload."
            )
        entries = library.scan_entries(request.scan_item_ids)
        bytes_left = services.config.max_batch_mib * 1024**2 - sum(entry["size"] for entry in entries)
        file_limit = services.config.max_file_mib * 1024**2
        if bytes_left < 0:
            raise Problem("BATCH_TOO_LARGE", "Select a smaller batch.", 413)
        with db.connect() as cx:
            for upload, entry in zip(uploads, request.files):
                if entry.retain_missing_sections and not entry.document_id:
                    raise Problem(
                        "RETAIN_SECTIONS_NEEDS_CURRENT", "Select an existing document for a scoped revision."
                    )
                destination = (
                    entry.folder_id
                    or require(cx.execute("SELECT folder_id FROM folders WHERE relative_path=''").fetchone())[
                        0
                    ]
                )
                folder = require(
                    cx.execute(
                        "SELECT relative_path FROM folders WHERE folder_id=?", (destination,)
                    ).fetchone()
                )[0]
                filename = entry.relative_name or upload.filename or ""
                for part in filename.split("/"):
                    safe_name(part)
                path = "/".join(filter(None, [folder, filename]))
                storage.source(path)
                sha, size = storage.store(upload.file, min(bytes_left, file_limit))
                bytes_left -= size
                entries.append(
                    {
                        "relative_path": path,
                        "sha256": sha,
                        "size": size,
                        "document_id": entry.document_id,
                        "source_published_at": entry.source_published_at,
                        "retain_missing_sections": entry.retain_missing_sections,
                    }
                )
        paths = [entry["relative_path"].casefold() for entry in entries]
        if len(set(paths)) != len(paths):
            raise Problem("PATH_COLLISION", "Each selected file needs a separate destination.", 409)
        return library.create_import(entries, f"import:{idempotency_key}" if idempotency_key else None)

    @routes.get("/imports/{batch_id}")
    def read_import(batch_id: str) -> dict:
        with db.connect() as cx:
            batch = dict(
                require(
                    cx.execute(
                        """SELECT b.*,j.state,j.error_code FROM import_batches b
                                                JOIN jobs j USING(job_id) WHERE batch_id=?""",
                        (batch_id,),
                    ).fetchone()
                )
            )
            batch["items"] = [
                {
                    "item_id": item["item_id"],
                    "state": item["state"],
                    "relative_path": json.loads(item["manifest_json"])["relative_path"],
                    **json.loads(item["detail_json"]),
                }
                for item in cx.execute(
                    "SELECT * FROM import_items WHERE batch_id=? ORDER BY rowid", (batch_id,)
                )
            ]
        return batch

    @routes.get("/documents")
    def documents(
        folder_id: str | None = None,
        snapshot_id: str | None = None,
        status: Literal["all", "current", "pending", "archived"] = "all",
        type: str | None = None,
        limit: Limit = 50,
        cursor: str | None = None,
    ) -> dict:
        with db.connect() as cx:
            snapshot = snapshot_id or active(cx)
            require(cx.execute("SELECT 1 FROM snapshots WHERE snapshot_id=?", (snapshot,)).fetchone())
            rows = cx.execute(
                """SELECT d.*,s.document_revision_id AS current_revision,r.format,r.observed_at,
              CASE WHEN s.document_id IS NOT NULL THEN 'current'
                   WHEN EXISTS(SELECT 1 FROM snapshot_documents history WHERE history.document_id=d.document_id)
                   THEN 'archived' ELSE 'pending' END AS status
              FROM documents d LEFT JOIN snapshot_documents s ON s.document_id=d.document_id AND s.snapshot_id=?
              JOIN document_revisions r ON r.document_revision_id=coalesce(s.document_revision_id,
                (SELECT rr.document_revision_id FROM document_revisions rr WHERE rr.document_id=d.document_id
                 ORDER BY rr.rowid DESC LIMIT 1))
              WHERE (? IS NULL OR d.folder_id IN (
                  SELECT child.folder_id FROM folders child JOIN folders parent ON parent.folder_id=?
                  WHERE parent.relative_path='' OR child.relative_path=parent.relative_path
                    OR substr(child.relative_path,1,length(parent.relative_path)+1)=parent.relative_path||'/'))
                AND (? IS NULL OR r.format=?) ORDER BY d.path_key,d.document_id""",
                (snapshot, folder_id, folder_id, type, type),
            )
            items = [dict(row) for row in rows if status in {"all", row["status"]}]
        return page(items, "document_id", limit, cursor)

    @routes.get("/documents/{document_id}")
    def document(document_id: str) -> dict:
        with db.connect() as cx:
            doc = dict(
                require(cx.execute("SELECT * FROM documents WHERE document_id=?", (document_id,)).fetchone())
            )
            doc["relationships"] = (
                [
                    dict(row)
                    for row in cx.execute(
                        """SELECT s.relation,s.note,d.display_name,d.document_id
                       FROM source_relationships s JOIN documents d ON d.document_id=s.related_document_id
                       WHERE s.document_id=? AND d.distribution<>'blocked'
                       ORDER BY s.relation,d.display_name""",
                        (document_id,),
                    )
                ]
                if doc["distribution"] != "blocked"
                else []
            )
            doc["revisions"] = []
            for row in cx.execute(
                """SELECT r.*,p.parse_run_id,p.status,p.coverage FROM document_revisions r
               LEFT JOIN parse_runs p ON p.document_revision_id=r.document_revision_id WHERE r.document_id=?
               ORDER BY r.rowid DESC,p.rowid DESC""",
                (document_id,),
            ):
                item = dict(row)
                item["coverage"] = json.loads(item["coverage"]) if item["coverage"] else {}
                if doc["distribution"] != "blocked":
                    item["samples"] = [
                        dict(sample)
                        for sample in cx.execute(
                            """SELECT e.evidence_id,
                        e.locator_json AS locator,substr(e.source_text,1,140) AS excerpt FROM evidence e
                        JOIN parse_units u USING(parse_unit_id) WHERE u.parse_run_id=? ORDER BY e.rowid LIMIT 40""",
                            (item["parse_run_id"],),
                        )
                    ]
                    item["warnings"] = [
                        dict(warning)
                        for warning in cx.execute(
                            """SELECT locator,state,warning
                        FROM parse_units WHERE parse_run_id=? AND warning IS NOT NULL LIMIT 100""",
                            (item["parse_run_id"],),
                        )
                    ]
                doc["revisions"].append(item)
        return doc

    @routes.get("/documents/{document_id}/download")
    def original(document_id: str, revision_id: str) -> FileResponse:
        with db.connect() as cx:
            row = require(
                cx.execute(
                    """SELECT r.*,d.distribution FROM document_revisions r JOIN documents d
                USING(document_id) WHERE r.document_id=? AND document_revision_id=?""",
                    (document_id, revision_id),
                ).fetchone()
            )
            if row["distribution"] == "blocked":
                raise Problem("SOURCE_BLOCKED", "Source blocked by the owner.", 410)
        return FileResponse(
            storage.object(row["sha256"]),
            filename=Path(row["original_path"]).name,
            media_type="application/octet-stream",
        )

    @routes.get("/search")
    def search_library(
        query: Annotated[str, Query(min_length=1, max_length=600)],
        snapshot_id: str | None = None,
        folder_id: str | None = None,
        document_id: str | None = None,
        historical: bool = False,
        limit: Limit = 10,
    ) -> dict:
        with db.connect() as cx:
            items = search(
                cx,
                query,
                snapshot_id or active(cx),
                folder=folder_id,
                document=document_id,
                historical=historical,
                limit=limit,
            )
        return {"items": items, "next_cursor": None}

    @routes.get("/evidence/{identifier}")
    def evidence(identifier: str) -> dict:
        with db.connect() as cx:
            return get_evidence(cx, identifier)

    @routes.get("/evidence/{identifier}/preview")
    def preview(identifier: str, image: bool = False):
        with db.connect() as cx:
            item = get_evidence(cx, identifier)
            if not image or item["kind"] != "pdf":
                return PlainTextResponse(item["excerpt"])
            query = """SELECT coalesce(r.sha256,a.object_sha) FROM evidence e JOIN parse_units u USING(parse_unit_id)
                      JOIN parse_runs p USING(parse_run_id) LEFT JOIN document_revisions r USING(document_revision_id)
                      LEFT JOIN task_attachments a ON p.attachment_id=a.attachment_id WHERE evidence_id=?"""
            sha = require(cx.execute(query, (identifier,)).fetchone())[0]
        target = storage.file(f".agent/previews/{identifier}.png")
        if not target.exists():
            staging = storage.file(f".agent/staging/{uid()}.png")
            try:
                render_pdf_isolated(storage.object(sha), int(item["locator"].split()[-1]) - 1, staging)
                staging.replace(target)
            finally:
                staging.unlink(missing_ok=True)
        return FileResponse(target, media_type="image/png")

    @routes.get("/knowledge")
    def read_knowledge(
        snapshot_id: str | None = None, category: str | None = None, fact_key: str | None = None
    ) -> dict:
        with db.connect() as cx:
            snapshot = snapshot_id or active(cx)
            require(cx.execute("SELECT 1 FROM snapshots WHERE snapshot_id=?", (snapshot,)).fetchone())
            facts = [
                fact
                for fact in knowledge.facts(cx, snapshot)
                if category in (None, fact["category"]) and fact_key in (None, fact["fact_key"])
            ]
            masters = [
                dict(row)
                for row in cx.execute(
                    """SELECT master_id,category_id,build_status FROM masters
                       WHERE snapshot_id=? AND (? IS NULL OR category_id=?) ORDER BY category_id""",
                    (snapshot, category, category),
                )
            ]
        return {
            "snapshot_id": snapshot,
            "facts": facts,
            "masters": masters,
            "build_status": "ready" if masters else "pending",
        }

    @routes.post("/knowledge/calculations")
    def calculations(request: CalculationRequest) -> dict:
        with db.connect() as cx:
            return calculate(cx, request)

    @routes.get("/knowledge/{master_id}")
    def read_master(master_id: str) -> dict:
        with db.connect() as cx:
            row = dict(
                require(cx.execute("SELECT * FROM masters WHERE master_id=?", (master_id,)).fetchone())
            )
            current = active(cx)
            restricted = cx.execute(
                """SELECT 1 FROM snapshot_documents s JOIN documents d USING(document_id)
                WHERE s.snapshot_id=? AND d.distribution<>'normal' LIMIT 1""",
                (row["snapshot_id"],),
            ).fetchone()
            if restricted:
                raise Problem(
                    "SOURCE_BLOCKED",
                    "This master includes a restricted source. Review the knowledge list.",
                    410,
                )
            return {
                **row,
                "is_current": current == row["snapshot_id"],
                "markdown": storage.file(row["artifact_key"]).read_text(encoding="utf-8")
                if row["artifact_key"]
                else None,
            }

    @routes.get("/changes")
    def changes(status: str | None = None, limit: Limit = 50, cursor: str | None = None) -> dict:
        with db.connect() as cx:
            ids = list(
                cx.execute(
                    """SELECT change_set_id FROM change_sets WHERE ? IS NULL OR status=?
                                      ORDER BY created_at DESC,change_set_id""",
                    (status, status),
                )
            )
            plans = [change_details(cx, row[0]) for row in ids]
        return page(plans, "change_set_id", limit, cursor)

    @routes.get("/changes/{change_id}")
    def read_change(change_id: str) -> dict:
        with db.connect() as cx:
            return change_details(cx, change_id)

    @routes.post("/changes", status_code=201)
    def create_change(request: ChangeRequest) -> dict:
        return {"change_set_id": knowledge.propose(request.operation, request.values)}

    @routes.get("/changes/{change_id}/items/{item_id}/diff")
    def change_diff(change_id: str, item_id: str) -> dict:
        with db.connect() as cx:
            change = change_details(cx, change_id)
            item = next((item for item in change["items"] if item["item_id"] == item_id), None)
            if item is None or not (item["before"].get("parse_run_id") and item["after"].get("parse_run_id")):
                raise Problem("DIFF_UNAVAILABLE", "Select a proposal with two processed revisions.", 404)
            return compare(cx, item["before"]["parse_run_id"], item["after"]["parse_run_id"])

    @routes.patch("/changes/{change_id}/items/{item_id}")
    def decide(change_id: str, item_id: str, request: DecisionRequest) -> dict:
        return knowledge.decide(
            change_id, item_id, request.decision, request.expected_row_version, request.edit
        )

    @routes.post("/changes/{change_id}/apply")
    def apply(change_id: str, request: ApplyRequest) -> dict:
        return knowledge.apply(change_id, request.model_dump())

    @routes.post("/changes/{change_id}/approve-selection")
    def approve_selection(change_id: str, request: ApproveSelection) -> dict:
        return knowledge.approve_selection(change_id, request.model_dump())

    @routes.post("/changes/{change_id}/rebase")
    def rebase(change_id: str) -> dict:
        return knowledge.rebase(change_id)

    return routes
