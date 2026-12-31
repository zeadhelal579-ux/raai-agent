# Builds immutable text downloads with evidence labels and a fresh privacy check.
import re
import sqlite3

from raai.contracts import ExportRequest
from raai.db import Problem, now, require, uid
from raai.retrieval import get_evidence
from raai.tasks import check_result_access
from raai.verification import REFERENCE


def register_export(cx: sqlite3.Connection, request: ExportRequest) -> dict:
    result = require(
        cx.execute(
            "SELECT * FROM result_revisions WHERE result_revision_id=?", (request.result_revision_id,)
        ).fetchone()
    )
    check_result_access(cx, request.result_revision_id, export=True)
    if not request.draft and result["review_state"] != "final":
        raise Problem("PENDING_VERIFICATION", "Finalize the answer or download it as a draft.", 409)
    identifier = uid()
    cx.execute(
        "INSERT INTO exports VALUES (?,?,?,?,?,?)",
        (identifier, request.result_revision_id, request.format, request.with_sources, request.draft, now()),
    )
    return {"export_id": identifier, "download_url": f"/api/v1/exports/{identifier}/download"}


def download(cx: sqlite3.Connection, export_id: str) -> tuple[str, str]:
    data = require(
        cx.execute(
            """SELECT x.*,r.markdown,r.result_status,t.snapshot_id,s.published_at
        FROM exports x JOIN result_revisions r USING(result_revision_id) JOIN task_runs t USING(run_id)
        JOIN snapshots s USING(snapshot_id) WHERE export_id=?""",
            (export_id,),
        ).fetchone()
    )
    check_result_access(cx, data["result_revision_id"], export=True)
    markdown = data["markdown"]
    permitted = {
        row[0]
        for row in cx.execute(
            "SELECT evidence_id FROM result_evidence WHERE result_revision_id=?",
            (data["result_revision_id"],),
        )
    }
    ordered = [
        identifier for identifier in dict.fromkeys(REFERENCE.findall(markdown)) if identifier in permitted
    ]
    mapping = {identifier: index for index, identifier in enumerate(ordered, 1)}
    text = REFERENCE.sub(
        lambda match: f"[{mapping[match[1]]}]" if data["with_sources"] and match[1] in mapping else "",
        markdown,
    )
    if data["with_sources"] and ordered:
        labels = []
        for identifier in ordered:
            source = get_evidence(cx, identifier)
            labels.append(
                f"[{mapping[identifier]}] {source['source_name']} · {source['locator']} · "
                f"/api/v1/evidence/{identifier}"
            )
        text += "\n\n## Sources\n\n" + "\n".join(labels)
    if data["format"] == "txt":
        text = re.sub(r"(?m)^#{1,6}\s+", "", text).replace("**", "")
    status = "Draft" if data["draft"] else "Final"
    return f"Status: {status}\nKnowledge: {data['snapshot_id']} · {data['published_at']}\n\n{text}\n", data[
        "format"
    ]
