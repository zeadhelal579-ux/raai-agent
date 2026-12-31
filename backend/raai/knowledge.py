# Applies reviewed changes atomically and materializes versioned knowledge documents.
import json
import re
import sqlite3
from decimal import Decimal, InvalidOperation

from raai.db import Database, Problem, active, encode, now, require, uid
from raai.file_operations import FileOperations
from raai.jobs import Lease, enqueue
from raai.library import proposal
from raai.retrieval import refresh_current_index
from raai.snapshots import MEMBERSHIP, membership, retain_sections
from raai.storage import Storage, safe_name


def change_details(cx: sqlite3.Connection, change_id: str) -> dict:
    change = dict(
        require(cx.execute("SELECT * FROM change_sets WHERE change_set_id=?", (change_id,)).fetchone())
    )
    change["items"] = []
    for row in cx.execute("SELECT * FROM change_items WHERE change_set_id=? ORDER BY rowid", (change_id,)):
        item = dict(row)
        item["before"] = json.loads(item.pop("before_json"))
        item["after"] = json.loads(item.pop("after_json"))
        change["items"].append(item)
    return change


def fact_value(value: dict) -> dict:
    required = (
        "fact_key",
        "scope_key",
        "value",
        "unit",
        "period",
        "effective_date",
        "evidence_id",
        "category",
    )
    if any(
        not isinstance(value.get(key), str) or not value[key].strip() or len(value[key]) > 300
        for key in required
    ):
        raise Problem("INVALID_FACT", "Provide a value, unit, scope, period, date, category and evidence.")
    try:
        number = Decimal(value["value"])
        from datetime import date

        date.fromisoformat(value["effective_date"])
        if not number.is_finite() or abs(number.adjusted()) > 50:
            raise InvalidOperation
    except (InvalidOperation, ValueError) as error:
        raise Problem("INVALID_FACT", "Use a finite Decimal value and an ISO date.") from error
    normalized = {key: value[key].strip() for key in required}
    if not re.fullmatch(r"[\w-]{1,80}", normalized["category"]):
        raise Problem("INVALID_FACT", "Use a category key with letters, digits or hyphens.")
    canonical = format(number, "f")
    normalized["value"] = canonical.rstrip("0").rstrip(".") if "." in canonical else canonical
    if number.is_zero():
        normalized["value"] = "0"
    normalized["fact_key"] = normalized["fact_key"].casefold()
    normalized["scope_key"] = normalized["scope_key"].casefold()
    return normalized


class Knowledge:
    def __init__(self, db: Database, storage: Storage) -> None:
        self.db = db
        self.storage = storage
        self.file_operations = FileOperations(db, storage)

    def propose(self, operation: str, values: dict) -> str:
        with self.db.connect(write=True) as cx:
            snapshot = active(cx)
            if operation == "edit_fact":
                after = fact_value(values)
                before = self.fact_current(cx, snapshot, after)
                return proposal(cx, "fact", before, after)
            if operation == "undo":
                return self.propose_undo(cx, str(values.get("change_set_id", "")))
            document_id = str(values.get("document_id", ""))
            doc = dict(
                require(cx.execute("SELECT * FROM documents WHERE document_id=?", (document_id,)).fetchone())
            )
            before = membership(cx, snapshot, document_id)
            if operation == "archive":
                return proposal(cx, "source", before, {"document_id": document_id})
            if operation in {"restore", "supersede"}:
                row = require(
                    cx.execute(
                        """SELECT r.document_id,r.document_revision_id,p.parse_run_id,p.status
                    FROM document_revisions r JOIN parse_runs p USING(document_revision_id)
                    WHERE r.document_id=? AND (? IS NULL OR r.document_revision_id=?)
                    AND p.status IN ('parsed','partial') ORDER BY p.rowid DESC LIMIT 1""",
                        (document_id, values.get("document_revision_id"), values.get("document_revision_id")),
                    ).fetchone()
                )
                return proposal(cx, "source", before, dict(row))
            if operation == "distribution":
                state = values.get("distribution")
                if state not in {"normal", "restricted", "blocked"}:
                    raise Problem("INVALID_DISTRIBUTION", "Select a valid distribution policy.")
                return proposal(cx, "distribution", doc, {**doc, "distribution": state})
            if operation in {"move", "rename"}:
                target_folder = require(
                    cx.execute(
                        "SELECT * FROM folders WHERE folder_id=?",
                        (values.get("folder_id", doc["folder_id"]),),
                    ).fetchone()
                )
                name = safe_name(str(values.get("name", doc["display_name"])))
                target = "/".join(filter(None, [target_folder["relative_path"], name]))
                if target.casefold() == doc["path_key"]:
                    raise Problem("SAME_PATH", "Choose a different destination.", 409)
                if self.storage.source(target).exists():
                    raise Problem("PATH_COLLISION", "Choose a destination that is free.", 409)
                return proposal(
                    cx,
                    "path",
                    doc,
                    {
                        **doc,
                        "relative_path": target,
                        "path_key": target.casefold(),
                        "display_name": name,
                        "folder_id": target_folder["folder_id"],
                    },
                )
            raise Problem("INVALID_CHANGE", "Unknown change type.")

    @staticmethod
    def fact_current(cx: sqlite3.Connection, snapshot: str, value: dict) -> dict:
        row = cx.execute(
            """SELECT f.*,r.* FROM snapshot_facts s JOIN facts f USING(fact_id)
            JOIN fact_revisions r USING(fact_revision_id) WHERE s.snapshot_id=? AND fact_key=? AND scope_key=?""",
            (snapshot, value["fact_key"], value["scope_key"]),
        ).fetchone()
        return dict(row) if row else {}

    def propose_undo(self, cx: sqlite3.Connection, change_id: str) -> str:
        original = change_details(cx, change_id)
        applied = [item for item in original["items"] if item["applied"]]
        if not applied or original["applied_snapshot_id"] != active(cx):
            raise Problem("STALE_BASE", "Undo is available for the latest applied change.", 409)
        updated = uid()
        cx.execute(
            "INSERT INTO change_sets(change_set_id,base_snapshot_id,created_at) VALUES (?,?,?)",
            (updated, active(cx), now()),
        )
        for item in applied:
            before, after = item["before"], item["after"]
            if item["entity"] in {"distribution", "path"}:
                live = require(
                    cx.execute(
                        "SELECT row_version FROM documents WHERE document_id=?", (after["document_id"],)
                    ).fetchone()
                )
                after["row_version"] = live[0]
            if item["entity"] == "fact" and not before:
                before = {"fact_key": after["fact_key"], "scope_key": after["scope_key"], "remove": True}
            cx.execute(
                "INSERT INTO change_items(item_id,change_set_id,entity,before_json,after_json) VALUES (?,?,?,?,?)",
                (uid(), updated, item["entity"], encode(after), encode(before)),
            )
        return updated

    def decide(self, change_id: str, item_id: str, decision: str, expected: int, edit: dict | None) -> dict:
        with self.db.connect(write=True) as cx:
            change = change_details(cx, change_id)
            item = next((item for item in change["items"] if item["item_id"] == item_id), None)
            if item is None:
                raise Problem("NOT_FOUND", "Change item not found.", 404)
            if item["applied"] or item["row_version"] != expected:
                raise Problem("STALE_ITEM", "Refresh this change before editing.", 409)
            if decision == "edit" and not (item["entity"] == "fact" and edit):
                raise Problem("INVALID_EDIT", "Only fact proposals support editing their values.")
            after = fact_value(edit) if decision == "edit" and edit is not None else item["after"]
            if decision == "edit" and any(
                after[key] != item["after"][key] for key in ("fact_key", "scope_key")
            ):
                raise Problem("INVALID_EDIT", "Create a new proposal to change the fact key or scope.")
            cx.execute(
                """UPDATE change_items SET decision=?,after_json=?,row_version=row_version+1
                          WHERE item_id=?""",
                ("approve" if decision == "edit" else decision, encode(after), item_id),
            )
            cx.execute(
                "UPDATE change_sets SET plan_version=plan_version+1 WHERE change_set_id=?", (change_id,)
            )
            return change_details(cx, change_id)

    def rebase(self, change_id: str) -> dict:
        with self.db.connect(write=True) as cx:
            plan = change_details(cx, change_id)
            snapshot = active(cx)
            for item in plan["items"]:
                if item["applied"]:
                    continue
                after = item["after"]
                if item["entity"] == "source":
                    before = membership(cx, snapshot, after["document_id"])
                    if after.get("retain_missing_sections"):
                        after = retain_sections(cx, before, after)
                elif item["entity"] == "fact":
                    before = self.fact_current(cx, snapshot, after)
                else:
                    before = dict(
                        require(
                            cx.execute(
                                "SELECT * FROM documents WHERE document_id=?", (after["document_id"],)
                            ).fetchone()
                        )
                    )
                cx.execute(
                    """UPDATE change_items SET before_json=?,after_json=?,decision='pending',row_version=row_version+1
                              WHERE item_id=?""",
                    (encode(before), encode(after), item["item_id"]),
                )
            cx.execute(
                "UPDATE change_sets SET base_snapshot_id=?,plan_version=plan_version+1 WHERE change_set_id=?",
                (snapshot, change_id),
            )
            return change_details(cx, change_id)

    def approve_selection(self, change_id: str, request: dict) -> dict:
        with self.db.connect(write=True) as cx:
            change = change_details(cx, change_id)
            current = active(cx)
            if request["expected_snapshot_id"] != current or change["base_snapshot_id"] != current:
                raise Problem("STALE_BASE", "Knowledge has changed. Refresh this review.", 409)
            versions = request["item_versions"]
            items = [item for item in change["items"] if item["item_id"] in versions]
            if (
                change["plan_version"] != request["plan_version"]
                or len(items) != len(versions)
                or any(item["applied"] or item["row_version"] != versions[item["item_id"]] for item in items)
            ):
                raise Problem("STALE_ITEM", "Refresh the reviewed selection before approving.", 409)
            cx.executemany(
                """UPDATE change_items SET decision='approve',row_version=row_version+1
                               WHERE item_id=?""",
                [(item["item_id"],) for item in items],
            )
            cx.execute(
                "UPDATE change_sets SET plan_version=plan_version+1 WHERE change_set_id=?", (change_id,)
            )
            return change_details(cx, change_id)

    def apply(self, change_id: str, request: dict) -> dict:
        operation_id = self.prepare_move(change_id, request)
        try:
            with self.db.connect(write=True) as cx:
                change = change_details(cx, change_id)
                selected = set(request["selected_ids"])
                items = [item for item in change["items"] if item["item_id"] in selected]
                if not selected or len(items) != len(selected):
                    raise Problem("INVALID_SELECTION", "Select existing change items.")
                if all(item["applied"] for item in items):
                    audit = cx.execute(
                        """SELECT diff_summary FROM audit_events
                                          WHERE entity_id=? AND action='apply' ORDER BY rowid""",
                        (change_id,),
                    )
                    for event in audit:
                        result = json.loads(event[0])
                        if set(result["item_ids"]) == selected:
                            return result
                    raise Problem("ALREADY_APPLIED", "Selection was already applied.", 409)
                parent = active(cx)
                if parent != request["expected_snapshot_id"] or parent != change["base_snapshot_id"]:
                    raise Problem(
                        "STALE_BASE", "Knowledge has changed. Refresh the review before applying.", 409
                    )
                if request["plan_version"] != change["plan_version"]:
                    raise Problem("STALE_ITEM", "Refresh the reviewed selection before applying.", 409)
                if any(item["applied"] or item["decision"] != "approve" for item in items):
                    raise Problem("UNAPPROVED_ITEMS", "Approve each selected item before applying.", 409)
                document_ids = [item["after"]["document_id"] for item in items if item["entity"] == "source"]
                if len(document_ids) != len(set(document_ids)):
                    raise Problem("COMPETING_REVISIONS", "Select one revision per source document.", 409)
                selected_revisions = {
                    item["after"]["document_revision_id"]
                    for item in items
                    if item["entity"] == "source" and item["after"].get("document_revision_id")
                }
                for item in items:
                    after = item["after"]
                    if item["entity"] != "source" or "replacement_revision" not in after:
                        continue
                    replacement = membership(cx, parent, after["replaced_by"]).get("document_revision_id")
                    if (
                        replacement != after["replacement_revision"]
                        and after["replacement_revision"] not in selected_revisions
                    ):
                        raise Problem(
                            "REPLACEMENT_NOT_CURRENT",
                            "Publish the covering source together with this archive action.",
                            409,
                        )
                    original = membership(cx, parent, after["document_id"]).get("document_revision_id")
                    if original != after["covered_revision"]:
                        raise Problem(
                            "STALE_ITEM", "The covered source has changed. Compare the files again.", 409
                        )
                snapshot = uid()
                cx.execute("INSERT INTO snapshots VALUES (?,?,?,?)", (snapshot, parent, change_id, now()))
                cx.execute(
                    f"""INSERT INTO snapshot_documents SELECT ?,{MEMBERSHIP}
                               FROM snapshot_documents WHERE snapshot_id=?""",
                    (snapshot, parent),
                )
                cx.execute(
                    """INSERT INTO snapshot_fallback_units SELECT ?,document_id,parse_unit_id
                              FROM snapshot_fallback_units WHERE snapshot_id=?""",
                    (snapshot, parent),
                )
                cx.execute(
                    """INSERT INTO snapshot_facts SELECT ?,fact_id,fact_revision_id
                              FROM snapshot_facts WHERE snapshot_id=?""",
                    (snapshot, parent),
                )
                for item in items:
                    if item["entity"] == "path":
                        if operation_id is None:
                            raise Problem("STALE_ITEM", "Refresh before applying a file move.", 409)
                        self.apply_path(cx, item)
                        self.file_operations.commit_link(cx, operation_id)
                    else:
                        self.apply_item(cx, snapshot, item)
                        if item["entity"] == "source" and item["after"].get("replacement_revision"):
                            after = item["after"]
                            cx.execute(
                                "INSERT OR IGNORE INTO source_relationships VALUES (?,?,'superseded_by',?)",
                                (after["document_id"], after["replaced_by"], after["reason"]),
                            )
                    cx.execute("UPDATE change_items SET applied=1 WHERE item_id=?", (item["item_id"],))
                refresh_current_index(cx, snapshot)
                cx.execute(
                    "UPDATE workspace_settings SET active_snapshot_id=?,row_version=row_version+1",
                    (snapshot,),
                )
                pending = cx.execute(
                    """SELECT 1 FROM change_items WHERE change_set_id=? AND applied=0
                                      AND decision<>'reject'""",
                    (change_id,),
                ).fetchone()
                cx.execute(
                    """UPDATE change_sets SET status=?,applied_snapshot_id=?,base_snapshot_id=?,
                              plan_version=plan_version+1 WHERE change_set_id=?""",
                    ("pending" if pending else "applied", snapshot, snapshot, change_id),
                )
                result = {"snapshot_id": snapshot, "change_set_id": change_id, "item_ids": sorted(selected)}
                cx.execute(
                    "INSERT INTO audit_events VALUES (?,?,'apply',?,?)",
                    (uid(), change_id, encode(result), now()),
                )
                enqueue(cx, "master", {"snapshot_id": snapshot}, 55)
                return result
        finally:
            if operation_id is not None:
                self.file_operations.reconcile(operation_id)

    def prepare_move(self, change_id: str, request: dict) -> str | None:
        with self.db.connect(write=True) as cx:
            change = change_details(cx, change_id)
            selected = set(request["selected_ids"])
            paths = [
                item
                for item in change["items"]
                if item["entity"] == "path"
                and not item["applied"]
                and item["item_id"] in selected
                and item["decision"] == "approve"
            ]
            if not paths:
                return None
            snapshot = active(cx)
            if change["base_snapshot_id"] != snapshot or request["expected_snapshot_id"] != snapshot:
                raise Problem("STALE_BASE", "Knowledge has changed. Refresh the review before applying.", 409)
            if change["plan_version"] != request["plan_version"] or len(selected) != 1:
                raise Problem("STALE_ITEM", "Review the file move before applying.", 409)
            return self.file_operations.prepare(cx, change_id, paths[0])

    def apply_path(self, cx: sqlite3.Connection, item: dict) -> None:
        before, after = item["before"], item["after"]
        if cx.execute("SELECT 1 FROM documents WHERE path_key=?", (after["path_key"],)).fetchone():
            raise Problem("PATH_COLLISION", "There is already a document with that path.", 409)
        result = cx.execute(
            """UPDATE documents SET relative_path=?,path_key=?,display_name=?,folder_id=?,
                               row_version=row_version+1 WHERE document_id=? AND row_version=?""",
            (
                after["relative_path"],
                after["path_key"],
                after["display_name"],
                after["folder_id"],
                after["document_id"],
                before["row_version"],
            ),
        )
        if not result.rowcount:
            raise Problem("STALE_ITEM", "This document already changed.", 409)

    def apply_item(self, cx: sqlite3.Connection, snapshot: str, item: dict) -> None:
        after = item["after"]
        if item["entity"] == "source":
            cx.execute(
                "DELETE FROM snapshot_documents WHERE snapshot_id=? AND document_id=?",
                (snapshot, after["document_id"]),
            )
            cx.execute(
                "DELETE FROM snapshot_fallback_units WHERE snapshot_id=? AND document_id=?",
                (snapshot, after["document_id"]),
            )
            if after.get("parse_run_id"):
                cx.execute(
                    "INSERT INTO snapshot_documents VALUES (?,?,?,?)",
                    (snapshot, after["document_id"], after["document_revision_id"], after["parse_run_id"]),
                )
                cx.executemany(
                    "INSERT INTO snapshot_fallback_units VALUES (?,?,?)",
                    [
                        (snapshot, after["document_id"], unit_id)
                        for unit_id in after.get("fallback_unit_ids", [])
                    ],
                )
            cx.execute(
                """DELETE FROM snapshot_facts WHERE snapshot_id=? AND fact_revision_id IN
                (SELECT f.fact_revision_id FROM fact_revisions f JOIN evidence e USING(evidence_id)
                 JOIN parse_units u USING(parse_unit_id) JOIN document_revisions r ON r.document_id=?
                 JOIN parse_runs p ON p.parse_run_id=u.parse_run_id AND p.document_revision_id=r.document_revision_id
                 WHERE NOT EXISTS(SELECT 1 FROM snapshot_units su WHERE su.snapshot_id=?
                   AND su.parse_unit_id=e.parse_unit_id))""",
                (snapshot, after["document_id"], snapshot),
            )
        elif item["entity"] == "distribution":
            updated = cx.execute(
                """UPDATE documents SET distribution=?,row_version=row_version+1
                WHERE document_id=? AND row_version=?""",
                (after["distribution"], after["document_id"], item["before"]["row_version"]),
            )
            if not updated.rowcount:
                raise Problem("STALE_ITEM", "This document already changed.", 409)
        else:
            self.apply_fact(cx, snapshot, after)

    def apply_fact(self, cx: sqlite3.Connection, snapshot: str, values: dict) -> None:
        if values.get("remove"):
            cx.execute(
                """DELETE FROM snapshot_facts WHERE snapshot_id=? AND fact_id=(
                          SELECT fact_id FROM facts WHERE fact_key=? AND scope_key=?)""",
                (snapshot, values["fact_key"], values["scope_key"]),
            )
            return
        after = fact_value(values)
        reference = cx.execute(
            """SELECT e.source_text,e.typed_data,u.state FROM evidence e
            JOIN parse_units u USING(parse_unit_id) JOIN snapshot_units s USING(parse_unit_id)
            JOIN documents d USING(document_id) WHERE snapshot_id=? AND evidence_id=? AND d.distribution<>'blocked'""",
            (snapshot, after["evidence_id"]),
        ).fetchone()
        if reference is None or json.loads(reference["typed_data"]).get("ocr_confidence") is not None:
            raise Problem("INVALID_EVIDENCE", "Choose evidence available in this knowledge version.", 409)
        from raai.verification import numbers

        if Decimal(after["value"]) not in numbers(reference["source_text"]):
            raise Problem("UNSUPPORTED_VALUE", "The approved value must be present in its evidence.")
        cx.execute(
            "INSERT OR IGNORE INTO facts VALUES (?,?,?)", (uid(), after["fact_key"], after["scope_key"])
        )
        fact = require(
            cx.execute(
                "SELECT fact_id FROM facts WHERE fact_key=? AND scope_key=?",
                (after["fact_key"], after["scope_key"]),
            ).fetchone()
        )[0]
        revision = uid()
        cx.execute(
            "INSERT INTO fact_revisions VALUES (?,?,?,?,?,?,?,?,?)",
            (
                revision,
                fact,
                after["value"],
                after["unit"],
                after["period"],
                after["effective_date"],
                after["category"],
                encode({"scope": after["scope_key"]}),
                after["evidence_id"],
            ),
        )
        cx.execute("INSERT OR REPLACE INTO snapshot_facts VALUES (?,?,?)", (snapshot, fact, revision))

    def facts(self, cx: sqlite3.Connection, snapshot: str) -> list[dict]:
        return [
            dict(row)
            for row in cx.execute(
                """SELECT f.fact_key,f.scope_key,r.*,e.locator_json,
            d.display_name,d.distribution FROM snapshot_facts sf JOIN fact_revisions r USING(fact_revision_id)
            JOIN facts f ON f.fact_id=sf.fact_id JOIN evidence e USING(evidence_id) JOIN parse_units u USING(parse_unit_id)
            JOIN snapshot_units s ON s.parse_unit_id=u.parse_unit_id AND s.snapshot_id=sf.snapshot_id
            JOIN documents d USING(document_id) WHERE sf.snapshot_id=? AND d.distribution='normal'
            ORDER BY r.category,f.fact_key,f.scope_key""",
                (snapshot,),
            )
        ]

    def build_masters(self, lease: Lease) -> None:
        snapshot = lease.payload["snapshot_id"]
        with self.db.connect(write=True) as cx:
            lease.check(cx)
            facts = self.facts(cx, snapshot)
            sources = [
                dict(row)
                for row in cx.execute(
                    """SELECT f.relative_path,d.display_name,d.document_id
                       FROM snapshot_documents s JOIN documents d USING(document_id) JOIN folders f USING(folder_id)
                       WHERE s.snapshot_id=? AND d.distribution='normal' ORDER BY f.relative_path,d.display_name""",
                    (snapshot,),
                )
            ]
            categories = (
                {"golden", "04-market-research"}
                | {fact["category"] for fact in facts}
                | {source["relative_path"].split("/")[0] for source in sources if source["relative_path"]}
            )
            for category in categories:
                if lease.payload.get("category") not in (None, category):
                    continue
                selected = [fact for fact in facts if category == "golden" or fact["category"] == category]
                filename = (
                    "GOLDEN_FACTS.md"
                    if category == "golden"
                    else ("MASTER_" + re.sub(r"^\d+-", "", category).upper().replace("-", "_") + ".md")
                )
                relative = f"knowledge/{snapshot}/{filename}"
                text = [
                    f"# {category.replace('-', ' ').title()}",
                    "",
                    f"Snapshot {snapshot}",
                    "",
                    "## Approved facts",
                    "",
                ]
                for fact in selected:
                    text.append(
                        f"- **{fact['fact_key']}** · {fact['value']} {fact['unit']} · "
                        f"{fact['scope_key']} · {fact['period']} · {fact['effective_date']} · "
                        f"{fact['display_name']} · {fact['locator_json']} · evidence {fact['evidence_id']}"
                    )
                if not selected:
                    text.append("No approved facts in this category.")
                text.extend(["", "## Accepted sources", ""])
                for source in sources:
                    if category == "golden" or source["relative_path"].split("/")[0] == category:
                        text.append(f"- {source['display_name']} ({source['document_id']})")
                self.storage.write_text(relative, "\n".join(text) + "\n")
                if category == "golden":
                    self.storage.write_text(
                        f"knowledge/{snapshot}/PROJECT_TRUTH_SHEET.md",
                        "\n".join(text[: text.index("## Accepted sources")])
                        .replace("# Golden", "# Project Truth Sheet", 1)
                        .rstrip()
                        + "\n",
                    )
                cx.execute(
                    """INSERT INTO masters VALUES (?,?,?,?,'ready') ON CONFLICT(snapshot_id,category_id)
                              DO UPDATE SET artifact_key=excluded.artifact_key,build_status='ready'""",
                    (uid(), snapshot, category, relative),
                )
