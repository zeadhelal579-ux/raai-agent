# Serves workspace settings, maintenance and job controls.
import json
import shutil
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query
from raai.api_support import Services, page, replay
from raai.config import ModelProfile
from raai.contracts import MaintenanceRequest, RequestBody
from raai.db import Problem, active, encode, now, require, uid
from raai.jobs import TERMINAL, enqueue
from raai.tasks import get_task, schedule

Key = Annotated[str | None, Header(max_length=128)]
Limit = Annotated[int, Query(ge=1, le=100)]


class SettingsPatch(RequestBody):
    profile: ModelProfile | None = None
    model_test_job_id: str | None = None
    ui_language: Literal["en", "ar"] | None = None
    output_language: Literal["en", "ar"] | None = None


def router(services: Services) -> APIRouter:
    routes = APIRouter()
    db, config = services.db, services.config

    @routes.get("/workspace")
    def workspace() -> dict:
        with db.connect() as cx:
            row = require(
                cx.execute("SELECT workspace_id,active_snapshot_id FROM workspace_settings").fetchone()
            )
            heartbeat = cx.execute("SELECT updated_at FROM worker_heartbeat WHERE id=1").fetchone()
            running = cx.execute(
                "SELECT 1 FROM jobs WHERE state='running' AND lease_until>?", (time.time(),)
            ).fetchone()
            count = require(
                cx.execute(
                    "SELECT count(*) FROM snapshot_documents WHERE snapshot_id=?", (row[1],)
                ).fetchone()
            )[0]
            pending = require(
                cx.execute("SELECT count(*) FROM change_sets WHERE status='pending'").fetchone()
            )[0]
            profile = services.profile(cx)
        return {
            **dict(row),
            "documents": count,
            "pending_changes": pending,
            "model_tag": profile.model_tag,
            "model_status": "verified" if profile.model_digest else "unverified",
            "worker_status": "working"
            if running
            else ("ready" if heartbeat and time.time() - heartbeat[0] < 8 else "offline"),
        }

    @routes.get("/settings")
    def settings() -> dict:
        with db.connect() as cx:
            options = services.options(cx)
            profile = services.profile(cx)
        return {
            "workspace_root": str(services.storage.root),
            "profile": profile.model_dump(),
            "ui_language": options.get("ui_language", config.ui_language),
            "output_language": options.get("output_language", config.output_language),
            "max_file_mib": config.max_file_mib,
            "max_batch_mib": config.max_batch_mib,
            "ocr_installed": shutil.which("tesseract") is not None,
        }

    @routes.patch("/settings")
    def save_settings(body: SettingsPatch) -> dict:
        with db.connect(write=True) as cx:
            options = services.options(cx)
            for key in ("ui_language", "output_language"):
                if value := getattr(body, key):
                    options[key] = value
            if body.profile is not None:
                row = require(
                    cx.execute(
                        "SELECT * FROM jobs WHERE job_id=? AND job_type='model_test'",
                        (body.model_test_job_id,),
                    ).fetchone()
                )
                payload = json.loads(row["payload_json"])["profile"]
                tested = json.loads(row["checkpoint_json"])
                clean = body.profile.model_dump()
                if row["state"] != "completed" or payload != clean or not tested.get("model_digest"):
                    raise Problem(
                        "MODEL_TEST_REQUIRED", "Run a successful test with this exact profile first.", 409
                    )
                clean["model_digest"] = tested["model_digest"]
                options["profile"] = ModelProfile.model_validate(clean).model_dump()
            cx.execute(
                "UPDATE workspace_settings SET options_json=?,row_version=row_version+1", (encode(options),)
            )
        return settings()

    @routes.post("/settings/model-test", status_code=202)
    def model_test(profile: ModelProfile, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:
            data = {"profile": profile.model_dump()}
            return replay(
                cx,
                idempotency_key,
                "model-test",
                data,
                lambda: {"job_id": enqueue(cx, "model_test", data, 6)},
            )

    @routes.get("/jobs")
    def jobs(state: str | None = None, limit: Limit = 50, cursor: str | None = None) -> dict:
        with db.connect() as cx:
            rows = [
                dict(row)
                for row in cx.execute(
                    """SELECT job_id,job_type,state,stage,attempt,updated_at,error_code,
                cancel_requested,retry_of FROM jobs WHERE ? IS NULL OR state=? ORDER BY created_at DESC,job_id""",
                    (state, state),
                )
            ]
        return page(rows, "job_id", limit, cursor)

    @routes.get("/jobs/{job_id}")
    def job(job_id: str) -> dict:
        with db.connect() as cx:
            row = dict(
                require(
                    cx.execute(
                        """SELECT job_id,job_type,state,stage,attempt,updated_at,error_code,
                         cancel_requested,retry_of,checkpoint_json FROM jobs WHERE job_id=?""",
                        (job_id,),
                    ).fetchone()
                )
            )
            row["events"] = [
                dict(event)
                for event in cx.execute(
                    "SELECT * FROM job_events WHERE job_id=? ORDER BY seq DESC LIMIT 30", (job_id,)
                )
            ]
            checkpoint = row.pop("checkpoint_json")
            if row["job_type"] == "model_test":
                row["model"] = json.loads(checkpoint)
        return row

    @routes.post("/jobs/{job_id}/cancel", status_code=202)
    def cancel(job_id: str) -> dict:
        with db.connect(write=True) as cx:
            row = require(cx.execute("SELECT state FROM jobs WHERE job_id=?", (job_id,)).fetchone())
            if row["state"] in TERMINAL:
                raise Problem("JOB_FINISHED", "This job has already stopped.", 409)
            cx.execute(
                """UPDATE jobs SET cancel_requested=1,updated_at=?,state=CASE WHEN state='queued'
                           THEN 'stopped' ELSE state END WHERE job_id=?""",
                (now(), job_id),
            )
        return job(job_id)

    @routes.post("/jobs/{job_id}/retry", status_code=202)
    def retry(job_id: str, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:

            def create() -> dict:
                old = require(cx.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone())
                if old["state"] not in {"stopped", "failed", "interrupted"}:
                    raise Problem(
                        "JOB_NOT_RETRYABLE", "Only stopped, failed or interrupted jobs can be retried.", 409
                    )
                existing = cx.execute("SELECT job_id FROM jobs WHERE retry_of=?", (job_id,)).fetchone()
                if existing:
                    return {"job_id": existing[0], "retry_of": job_id}
                data = json.loads(old["payload_json"])
                if old["job_type"] == "task":
                    task = get_task(cx, data["task_id"])
                    if task["latest_run_id"] != data["run_id"]:
                        raise Problem("STALE_TASK", "Retry the latest run for this task.", 409)
                    identifier = schedule(cx, task, job_id)["job_id"]
                    cx.execute(
                        "UPDATE jobs SET checkpoint_json=? WHERE job_id=?",
                        (old["checkpoint_json"], identifier),
                    )
                else:
                    identifier = enqueue(cx, old["job_type"], data, old["priority"], job_id)
                    links = {
                        "scan": ("scan_results", "scan_id"),
                        "import": ("import_batches", "batch_id"),
                        "backup": ("backup_runs", "backup_id"),
                        "attachment": ("task_attachments", "attachment_id"),
                    }
                    if old["job_type"] in links:
                        table, column = links[old["job_type"]]
                        cx.execute(
                            f"UPDATE {table} SET job_id=? WHERE {column}=?", (identifier, data[column])
                        )
                return {"job_id": identifier, "retry_of": job_id}

            return replay(cx, idempotency_key, "retry:" + job_id, {}, create)

    @routes.post("/backups", status_code=202)
    def backup(idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:

            def create() -> dict:
                identifier = uid()
                job_id = enqueue(cx, "backup", {"backup_id": identifier}, 60)
                cx.execute(
                    "INSERT INTO backup_runs VALUES (?,?,?,'queued',?)",
                    (identifier, active(cx), job_id, now()),
                )
                return {"backup_id": identifier, "job_id": job_id}

            return replay(cx, idempotency_key, "backup", {}, create)

    @routes.get("/backups")
    def backups(limit: Limit = 50, cursor: str | None = None) -> dict:
        with db.connect() as cx:
            rows = [dict(row) for row in cx.execute("SELECT * FROM backup_runs ORDER BY created_at DESC")]
        return page(rows, "backup_id", limit, cursor)

    @routes.post("/maintenance/reprocess", status_code=202)
    def reprocess(body: MaintenanceRequest, idempotency_key: Key = None) -> dict:
        if not body.document_revision_id:
            raise Problem("REVISION_REQUIRED", "Select a document revision to reprocess.")
        with db.connect(write=True) as cx:
            require(
                cx.execute(
                    "SELECT 1 FROM document_revisions WHERE document_revision_id=?",
                    (body.document_revision_id,),
                ).fetchone()
            )
            request = {"document_revision_id": body.document_revision_id}
            return replay(
                cx,
                idempotency_key,
                "reprocess",
                request,
                lambda: {"job_id": enqueue(cx, "reprocess", request, 45)},
            )

    @routes.post("/maintenance/rebuild", status_code=202)
    def rebuild(body: MaintenanceRequest, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:
            snapshot = body.snapshot_id or active(cx)
            require(cx.execute("SELECT 1 FROM snapshots WHERE snapshot_id=?", (snapshot,)).fetchone())
            request = {"snapshot_id": snapshot, "category": body.category}
            return replay(
                cx,
                idempotency_key,
                "rebuild",
                request,
                lambda: {"job_id": enqueue(cx, "master", request, 55)},
            )

    return routes
