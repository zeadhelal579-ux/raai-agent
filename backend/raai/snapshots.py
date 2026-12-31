# Keeps source membership and explicitly retained sections immutable in each knowledge snapshot.
import sqlite3

from raai.db import Problem

MEMBERSHIP = "document_id,document_revision_id,parse_run_id"


def membership(cx: sqlite3.Connection, snapshot: str, document: str) -> dict:
    row = cx.execute(
        f"SELECT {MEMBERSHIP} FROM snapshot_documents WHERE snapshot_id=? AND document_id=?",
        (snapshot, document),
    ).fetchone()
    if row is None:
        return {"document_id": document}
    retained = list(
        cx.execute(
            """SELECT f.parse_unit_id,u.section_key FROM snapshot_fallback_units f
        JOIN parse_units u USING(parse_unit_id) WHERE f.snapshot_id=? AND f.document_id=?
        ORDER BY u.section_key,f.parse_unit_id""",
            (snapshot, document),
        )
    )
    return {
        **dict(row),
        "fallback_unit_ids": [unit["parse_unit_id"] for unit in retained],
        "retained_sections": sorted({unit["section_key"] for unit in retained}),
    }


def retain_sections(cx: sqlite3.Connection, before: dict, after: dict) -> dict:
    if not before.get("parse_run_id"):
        raise Problem("RETAIN_SECTIONS_NEEDS_CURRENT", "Select a document with an approved current revision.")
    latest = {
        row[0]
        for row in cx.execute(
            """SELECT DISTINCT section_key FROM parse_units
                                             WHERE parse_run_id=? AND section_key IS NOT NULL""",
            (after["parse_run_id"],),
        )
    }
    older = {
        row["parse_unit_id"]: row["section_key"]
        for row in cx.execute(
            "SELECT parse_unit_id,section_key FROM parse_units WHERE parse_run_id=? AND section_key IS NOT NULL",
            (before["parse_run_id"],),
        )
    }
    for identifier in before.get("fallback_unit_ids", []):
        row = cx.execute(
            "SELECT section_key FROM parse_units WHERE parse_unit_id=?", (identifier,)
        ).fetchone()
        if row and row[0] is not None:
            older[identifier] = row[0]
    if not latest or not older:
        raise Problem(
            "RETAIN_SECTIONS_UNAVAILABLE", "Both revisions need recognized Markdown or Word headings."
        )
    retained = {identifier: heading for identifier, heading in older.items() if heading not in latest}
    return {
        **after,
        "fallback_unit_ids": sorted(retained),
        "retained_sections": sorted(set(retained.values())),
    }
