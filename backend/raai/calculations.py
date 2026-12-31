# Performs deterministic scoped calculations from explicitly selected spreadsheet cells or CSV records.
from decimal import Decimal, InvalidOperation, localcontext
from sqlite3 import Connection

from raai.contracts import CalculationRequest
from raai.db import Problem, active, require
from raai.retrieval import get_evidence


def calculate(cx: Connection, request: CalculationRequest) -> dict:
    snapshot = request.snapshot_id or active(cx)
    require(cx.execute("SELECT 1 FROM snapshots WHERE snapshot_id=?", (snapshot,)).fetchone())
    rows = []
    for identifier in request.evidence_ids:
        source = get_evidence(cx, identifier)
        scoped = cx.execute(
            """SELECT 1 FROM evidence e JOIN parse_units u USING(parse_unit_id)
            JOIN snapshot_documents d USING(parse_run_id) WHERE e.evidence_id=? AND d.snapshot_id=?""",
            (identifier, snapshot),
        ).fetchone()
        if not scoped or source["kind"] not in {"sheet", "csv"}:
            raise Problem(
                "CALCULATION_SCOPE", "Use accepted spreadsheet cells or CSV records in this version."
            )
        typed = source["typed_data"]
        if typed.get("hidden"):
            raise Problem("CALCULATION_HIDDEN", "Review hidden cells before using them in a calculation.")
        record = typed.get("record")
        value = record.get(request.record_field or "") if isinstance(record, dict) else typed.get("value")
        if value is None or not str(value).strip():
            raise Problem("CALCULATION_MISSING_VALUE", "A selected input is blank or has no cached value.")
        rows.append((source, str(value).strip()))
    if request.operation == "count_distinct":
        result = decimal_text(Decimal(len({value for _, value in rows})))
    else:
        result = numeric_operation(request.operation, rows)
    return {
        "snapshot_id": snapshot,
        "operation": request.operation,
        "value": result,
        "unit": request.unit,
        "scope": request.scope,
        "input_count": len(rows),
        "inputs": [
            {
                "evidence_id": item["evidence_id"],
                "locator": item["locator"],
                "source_name": item["source_name"],
            }
            for item, _ in rows
        ],
    }


def numeric_operation(operation: str, rows: list[tuple[dict, str]]) -> str:
    if operation == "sum":
        columns = {
            (
                item["document_id"],
                item["locator"].rpartition("!")[0],
                item["typed_data"].get("column"),
                item["typed_data"].get("number_format"),
            )
            for item, _ in rows
        }
        if len(columns) != 1:
            raise Problem(
                "CALCULATION_MIXED_COLUMNS", "Sum inputs must share the same source, column, and format."
            )
    try:
        values = [Decimal(value.replace(",", "") if _grouped_integer(value) else value) for _, value in rows]
        if any(
            not value.is_finite() or abs(value.adjusted()) > 50 or len(value.as_tuple().digits) > 80
            for value in values
        ):
            raise InvalidOperation
    except InvalidOperation as error:
        raise Problem(
            "CALCULATION_INVALID_NUMBER", "One or more selected inputs are not plain decimal numbers."
        ) from error
    with localcontext() as context:
        context.prec = 140
        if operation == "sum":
            return decimal_text(sum(values, Decimal(0)))
        if len(values) != 2 or values[1].is_zero():
            raise Problem(
                "CALCULATION_INVALID_RATIO", "Select a numerator and a nonzero denominator, in order."
            )
        context.prec = 28
        return decimal_text(values[0] / values[1])


def _grouped_integer(value: str) -> bool:
    import re

    return re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", value) is not None


def decimal_text(value: Decimal) -> str:
    output = format(value, "f")
    return output.rstrip("0").rstrip(".") if "." in output else output
