# Evaluates retrieval and optional real inference in a disposable copy of the workspace database.
import argparse
import json
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from raai.config import PROJECT, load_config
from raai.contracts import Scope, TaskRequest
from raai.db import Database, active, now, uid
from raai.knowledge import Knowledge, change_details
from raai.library import Library
from raai.retrieval import search
from raai.storage import Storage
from raai.tasks import Tasks
from raai.verification import numbers
from raai.worker import Worker


def stage_copy(db: Database, knowledge: Knowledge) -> None:
    with db.connect() as cx:
        identifiers = [
            row[0]
            for row in cx.execute(
                "SELECT change_set_id FROM change_sets WHERE status='pending' ORDER BY rowid"
            )
        ]
    for identifier in identifiers:
        with db.connect() as cx:
            original = change_details(cx, identifier)
            is_current = original["base_snapshot_id"] == active(cx)
        retained = {item["item_id"] for item in original["items"] if item["decision"] != "reject"}
        plan = original if is_current else knowledge.rebase(identifier)
        items = {}
        documents = set()
        for item in reversed(plan["items"]):
            if (
                item["entity"] == "source"
                and not item["applied"]
                and item["item_id"] in retained
                and item["after"].get("parse_run_id")
                and item["after"]["document_id"] not in documents
            ):
                items[item["item_id"]] = item["row_version"]
                documents.add(item["after"]["document_id"])
        if not items:
            continue
        approved = knowledge.approve_selection(
            identifier,
            {
                "item_versions": items,
                "plan_version": plan["plan_version"],
                "expected_snapshot_id": plan["base_snapshot_id"],
            },
        )
        knowledge.apply(
            identifier,
            {
                "selected_ids": list(items),
                "plan_version": approved["plan_version"],
                "expected_snapshot_id": approved["base_snapshot_id"],
            },
        )


def evaluate(config, services, case: dict, use_model: bool) -> dict:
    db, tasks, worker = services
    with db.connect(write=True) as cx:
        snapshot = active(cx)
        matches = list(
            cx.execute(
                "SELECT document_id,display_name FROM documents WHERE instr(lower(display_name),?)>0",
                (case["document_contains"].lower(),),
            )
        )
        if len(matches) != 1:
            raise ValueError(f"Case {case['id']} must identify one source, found {len(matches)}.")
        document_id = matches[0]["document_id"]
        evidence = search(
            cx,
            case["question"],
            snapshot,
            document=document_id if case.get("scope_document") else None,
            limit=10,
        )
        matched_indices = [
            index
            for index, row in enumerate(evidence, 1)
            if row["document_id"] == document_id and row["locator"] == case["locator"]
        ]
        metric = {
            "case_id": case["id"],
            "retrieval_rank": min(matched_indices, default=None),
            "snapshot": snapshot,
        }
        if not use_model or not case.get("run_model"):
            return metric
        chat = uid()
        cx.execute(
            "INSERT INTO chats(chat_id,title,created_at,snapshot_id) VALUES (?,?,?,?)",
            (chat, "Smoke evaluation", now(), snapshot),
        )
        request = TaskRequest(
            message=case["question"],
            scope=Scope(document_id=document_id),
            word_limit=case.get("word_limit"),
            output_language=case.get("language", "en"),
        )
        task = tasks.create(cx, chat, request, config.profile())
    start = time.monotonic()
    while worker.run_once():
        with db.connect() as cx:
            job = cx.execute("SELECT state FROM jobs WHERE job_id=?", (task["job_id"],)).fetchone()
        if job[0] in {"completed", "failed", "stopped", "interrupted"}:
            break
    with db.connect() as cx:
        details = tasks.details(cx, task["task_id"])
        result = details["result"]
        metric.update(
            model=details.get("model"),
            job=details.get("job_status"),
            latency_seconds=round(time.monotonic() - start, 2),
        )
        if not result:
            return metric
        refs = list(
            cx.execute(
                """SELECT e.locator_json,r.document_id FROM result_evidence ref
            JOIN evidence e USING(evidence_id) JOIN parse_units u USING(parse_unit_id)
            JOIN parse_runs p USING(parse_run_id) JOIN document_revisions r USING(document_revision_id)
            WHERE result_revision_id=?""",
                (result["result_revision_id"],),
            )
        )
        metric["result_status"] = result["result_status"]
        metric["citation_correct"] = any(
            ref["locator_json"] == case["locator"] and ref["document_id"] == document_id for ref in refs
        )
        if case.get("expected_number") is not None:
            metric["number_correct"] = Decimal(case["expected_number"]) in numbers(result["markdown"])
        metric["coverage"] = [section["state"] for section in result["coverage"]["sections"]]
    return metric


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", type=Path)
    parser.add_argument("--include-staged", action="store_true")
    parser.add_argument("--model", action="store_true")
    options = parser.parse_args()
    cases = json.loads(options.cases.read_text(encoding="utf-8"))
    config = load_config()
    live = Database(config.workspace_root)
    scratch = PROJECT / ".scratch"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="eval-", dir=scratch) as folder:
        storage = Storage(Path(folder))
        db = Database(storage.root)
        with live.connect() as cx, closing(sqlite3.connect(db.path)) as staged:
            cx.backup(staged)
        db.initialize(storage.root)
        with db.connect(write=True) as cx:
            cx.execute(
                "UPDATE jobs SET state='interrupted',lease_token=NULL WHERE state IN ('queued','running')"
            )
            cx.execute("DELETE FROM masters")
        knowledge, tasks = Knowledge(db, storage), Tasks(db)
        if options.include_staged:
            stage_copy(db, knowledge)
        worker = Worker(Library(db, storage, config), knowledge, tasks)
        for case in cases:
            result = evaluate(config, (db, tasks, worker), case, options.model)
            sys.stdout.write(json.dumps(result, ensure_ascii=True) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
