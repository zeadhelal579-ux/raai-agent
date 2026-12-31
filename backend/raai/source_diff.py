# Compares bounded excerpts from the two immutable parse runs in a source proposal.
import sqlite3
from difflib import unified_diff
from itertools import islice

from raai.db import Problem, require

MAX_EXCERPTS = 36
MAX_LINES = 180


def compare(cx: sqlite3.Connection, before: str, after: str) -> dict:
    first, first_limit = excerpt_lines(cx, before)
    second, second_limit = excerpt_lines(cx, after)
    changes = unified_diff(first, second, fromfile="Before", tofile="Proposed", lineterm="", n=2)
    visible = list(islice(changes, MAX_LINES + 1))
    return {
        "lines": visible[:MAX_LINES],
        "truncated": first_limit or second_limit or len(visible) > MAX_LINES,
    }


def excerpt_lines(cx: sqlite3.Connection, parse_run: str) -> tuple[list[str], bool]:
    document = require(
        cx.execute(
            """SELECT d.distribution FROM parse_runs p
        JOIN document_revisions r USING(document_revision_id) JOIN documents d USING(document_id)
        WHERE parse_run_id=?""",
            (parse_run,),
        ).fetchone()
    )
    if document[0] == "blocked":
        raise Problem("SOURCE_BLOCKED", "The owner blocked this source.", 410)
    rows = list(
        cx.execute(
            """SELECT e.locator_json,substr(e.source_text,1,650) FROM evidence e
        JOIN parse_units u USING(parse_unit_id) WHERE u.parse_run_id=? ORDER BY e.rowid LIMIT ?""",
            (parse_run, MAX_EXCERPTS + 1),
        )
    )
    lines = []
    for locator, excerpt in rows[:MAX_EXCERPTS]:
        lines.extend([f"[{locator}]", *excerpt.splitlines()])
    return lines, len(rows) > MAX_EXCERPTS or any(len(excerpt) == 650 for _, excerpt in rows)
