# Serves chat history, scoped attachments, task drafts and exports.
import json
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, Header, Query, UploadFile
from fastapi.responses import PlainTextResponse

from raai.api_support import Services, page, replay
from raai.contracts import (
    ChatPatch,
    ChatRequest,
    EditResult,
    ExportRequest,
    FinalizeResult,
    RequirementsPatch,
    TaskRequest,
)
from raai.db import Problem, active, encode, now, require, uid
from raai.exports import download, register_export
from raai.jobs import enqueue
from raai.storage import safe_name
from raai.tasks import get_task, schedule

Key = Annotated[str | None, Header(max_length=128)]
Limit = Annotated[int, Query(ge=1, le=100)]


def router(services: Services) -> APIRouter:
    routes = APIRouter()
    db, tasks, storage = services.db, services.tasks, services.storage

    @routes.get("/chats")
    def chats(archived: bool = False, limit: Limit = 50, cursor: str | None = None) -> dict:
        with db.connect() as cx:
            rows = [
                dict(row)
                for row in cx.execute(
                    """SELECT * FROM chats WHERE archived=?
                    ORDER BY created_at DESC,chat_id""",
                    (archived,),
                )
            ]
        return page(rows, "chat_id", limit, cursor)

    @routes.post("/chats", status_code=201)
    def create_chat(body: ChatRequest, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:

            def create() -> dict:
                chat = {"chat_id": uid(), "title": body.title, "created_at": now(), "snapshot_id": active(cx)}
                cx.execute(
                    """INSERT INTO chats(chat_id,title,created_at,snapshot_id) VALUES
                              (:chat_id,:title,:created_at,:snapshot_id)""",
                    chat,
                )
                return chat

            return replay(cx, idempotency_key, "chat", body.model_dump(), create)

    @routes.get("/chats/{chat_id}")
    def chat_details(chat_id: str, limit: Limit = 50, cursor: str | None = None) -> dict:
        with db.connect() as cx:
            chat = dict(require(cx.execute("SELECT * FROM chats WHERE chat_id=?", (chat_id,)).fetchone()))
            messages = [
                dict(row)
                for row in cx.execute(
                    "SELECT * FROM messages WHERE chat_id=? ORDER BY created_at DESC,message_id", (chat_id,)
                )
            ]
            paged = page(messages, "message_id", limit, cursor)
            for message in paged["items"]:
                message["task"] = tasks.details(cx, message["task_id"])
            chat["messages"] = list(reversed(paged["items"]))
            chat["next_cursor"] = paged["next_cursor"]
            chat["attachments"] = [
                dict(row)
                for row in cx.execute(
                    """SELECT attachment_id,filename,role,status,job_id FROM task_attachments WHERE chat_id=?
                   ORDER BY rowid DESC LIMIT 100""",
                    (chat_id,),
                )
            ]
        return chat

    @routes.patch("/chats/{chat_id}")
    def edit_chat(chat_id: str, body: ChatPatch) -> dict:
        with db.connect(write=True) as cx:
            require(cx.execute("SELECT 1 FROM chats WHERE chat_id=?", (chat_id,)).fetchone())
            cx.execute(
                "UPDATE chats SET title=coalesce(?,title),archived=coalesce(?,archived) WHERE chat_id=?",
                (body.title, body.archived, chat_id),
            )
            return dict(require(cx.execute("SELECT * FROM chats WHERE chat_id=?", (chat_id,)).fetchone()))

    @routes.post("/chats/{chat_id}/attachments", status_code=202)
    def add_attachment(
        chat_id: str,
        file: Annotated[UploadFile, File()],
        role: Annotated[Literal["task_template", "task_evidence"], Form()],
        idempotency_key: Key = None,
    ) -> dict:
        filename = safe_name(file.filename or "")
        with db.connect() as cx:
            require(cx.execute("SELECT 1 FROM chats WHERE chat_id=?", (chat_id,)).fetchone())
        checksum, size = storage.store(file.file, services.config.max_file_mib * 1024**2)
        with db.connect(write=True) as cx:

            def create() -> dict:
                identifier = uid()
                job = enqueue(cx, "attachment", {"attachment_id": identifier}, 4)
                cx.execute("INSERT OR IGNORE INTO objects VALUES (?,?,?)", (checksum, size, now()))
                cx.execute(
                    "INSERT INTO task_attachments VALUES (?,?,?,?,?,'queued',?,NULL)",
                    (identifier, chat_id, checksum, filename, role, job),
                )
                return {"attachment_id": identifier, "job_id": job}

            return replay(
                cx,
                idempotency_key,
                "attachment:" + chat_id,
                {"checksum": checksum, "role": role, "filename": filename},
                create,
            )

    @routes.post("/chats/{chat_id}/tasks", status_code=202)
    def create_task(chat_id: str, body: TaskRequest, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:
            return replay(
                cx,
                idempotency_key,
                "task:" + chat_id,
                body.model_dump(),
                lambda: tasks.create(cx, chat_id, body, services.profile(cx)),
            )

    @routes.get("/tasks/{task_id}")
    def task_details(task_id: str) -> dict:
        with db.connect() as cx:
            return tasks.details(cx, task_id)

    @routes.patch("/tasks/{task_id}/requirements")
    def edit_requirements(task_id: str, request: RequirementsPatch) -> dict:
        with db.connect(write=True) as cx:
            task = get_task(cx, task_id)
            if task["state"] != "awaiting_task_review" or task["row_version"] != request.expected_row_version:
                raise Problem("STALE_TASK", "Refresh the task requirements before editing.", 409)
            spec = json.loads(task["spec_json"])
            spec.update(request.model_dump(exclude={"expected_row_version"}))
            TaskRequest.model_validate(
                {key: value for key, value in spec.items() if key in TaskRequest.model_fields}
            )
            cx.execute(
                "UPDATE tasks SET spec_json=?,row_version=row_version+1 WHERE task_id=?",
                (encode(spec), task_id),
            )
            return tasks.details(cx, task_id)

    @routes.post("/tasks/{task_id}/run", status_code=202)
    def run_task(task_id: str, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:

            def create() -> dict:
                task = get_task(cx, task_id)
                if task["latest_run_id"]:
                    run = require(
                        cx.execute(
                            "SELECT * FROM task_runs WHERE run_id=?", (task["latest_run_id"],)
                        ).fetchone()
                    )
                    return {"task_id": task_id, "job_id": run["job_id"], "run_id": run["run_id"]}
                return schedule(cx, task)

            return replay(cx, idempotency_key, "run:" + task_id, {}, create)

    @routes.patch("/tasks/{task_id}/result")
    def edit_result(task_id: str, body: EditResult, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:
            return replay(
                cx,
                idempotency_key,
                "edit-result:" + task_id,
                body.model_dump(),
                lambda: tasks.edit(cx, task_id, body.expected_result_revision, body.markdown),
            )

    @routes.post("/tasks/{task_id}/result/finalize")
    def finalize(task_id: str, body: FinalizeResult) -> dict:
        with db.connect(write=True) as cx:
            return tasks.finalize(cx, task_id, body.expected_result_revision, body.acknowledge_paraphrases)

    @routes.post("/exports", status_code=201)
    def create_export(body: ExportRequest, idempotency_key: Key = None) -> dict:
        with db.connect(write=True) as cx:
            return replay(cx, idempotency_key, "export", body.model_dump(), lambda: register_export(cx, body))

    @routes.get("/exports/{export_id}/download")
    def download_export(export_id: str) -> PlainTextResponse:
        with db.connect() as cx:
            text, extension = download(cx, export_id)
        return PlainTextResponse(
            text, headers={"Content-Disposition": f'attachment; filename="RAAI.{extension}"'}
        )

    return routes
