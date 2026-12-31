# Checks exact evidence references, numeric tokens and per-requirement coverage.
import re
import unicodedata
from decimal import Decimal, InvalidOperation

from raai.model import Draft

REFERENCE = re.compile(r"\[evidence:([a-f0-9]{32})\]")
NORMAL_NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:e[+-]?\d+)?"
NUMERIC_CONTEXT = re.compile(
    r"(?<![\w.])(?:(?P<prefix>[$€£]|egp\b|usd\b|eur\b|gbp\b)\s*)?"
    rf"(?P<number>{NORMAL_NUMBER})(?P<scale>[kmb]\b|\s+(?:thousand|million|billion)\b)?"
    r"(?:\s*(?P<suffix>%|egp\b|usd\b|eur\b|gbp\b|kg\b|mg\b|ha\b|ms\b|fps\b|gb\b|mb\b))?"
)
SCALES = {
    "k": 1_000,
    "thousand": 1_000,
    "m": 1_000_000,
    "million": 1_000_000,
    "b": 1_000_000_000,
    "billion": 1_000_000_000,
}
CURRENCIES = {"$": "usd", "€": "eur", "£": "gbp"}
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬−٪", "01234567890123456789.,-%")


def normal(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def contains_quote(text: str, quote: str) -> bool:
    needle = normal(quote).strip()
    if not needle:
        return False
    pattern = r"(?<![\w])" + re.escape(needle) + r"(?![\w])"
    return re.search(pattern, normal(text)) is not None


def numbers(value: str) -> set[Decimal]:
    return {amount for amount, _ in number_contexts(value)}


def number_contexts(value: str) -> set[tuple[Decimal, str]]:
    text = normal(value).translate(DIGITS)
    text = re.sub(r"جنيه(?:ًا)?\s+مصري(?:ًا)?", "egp", text)
    text = re.sub(r"دولار(?:ًا)?\s+أمريكي(?:ًا)?", "usd", text)
    found = set()
    for match in NUMERIC_CONTEXT.finditer(text):
        prefix = CURRENCIES.get(match["prefix"], match["prefix"])
        suffix = match["suffix"]
        unit = suffix or prefix or ""
        if prefix and suffix and prefix != suffix:
            unit = f"{prefix}:{suffix}"
        try:
            number = Decimal(match["number"].replace(",", "")) * SCALES.get((match["scale"] or "").strip(), 1)
        except InvalidOperation:
            continue
        if number.is_finite():
            found.add((number, unit))
    return found


def verify_draft(draft: Draft, evidence: list[dict], requirement: dict) -> dict:
    allowed = {item["evidence_id"]: item for item in evidence}
    claims, references, issues = [], [], []
    for claim in draft.claims:
        source = allowed.get(claim.evidence_id)
        if source is None or not contains_quote(source["excerpt"], claim.quote):
            issues.append("REFERENCE_OR_QUOTE_MISMATCH")
            continue
        claimed = numbers(claim.answer)
        if not claimed <= (numbers(claim.quote) & numbers(source["excerpt"])):
            issues.append("UNSUPPORTED_NUMBER")
            continue
        source_context = number_contexts(claim.quote)
        answer_context = number_contexts(claim.answer)
        if not answer_context <= source_context:
            issues.append("NUMERIC_CONTEXT_UNVERIFIED")
            continue
        if source["typed_data"].get("ocr_confidence") is not None:
            issues.append("OCR_REQUIRES_SOURCE_REVIEW")
            continue
        if source["typed_data"].get("formula") and source["typed_data"].get("value") is None:
            issues.append("FORMULA_VALUE_UNAVAILABLE")
            continue
        if "[evidence:" in claim.answer:
            issues.append("INLINE_REFERENCE_INVALID")
            continue
        if not contains_quote(claim.quote, claim.answer.strip().rstrip(".")):
            issues.append("PARAPHRASE_REQUIRES_REVIEW")
        claims.append(f"{claim.answer} [evidence:{claim.evidence_id}]")
        references.append(claim.evidence_id)
    if draft.unknowns:
        issues.append("MODEL_REPORTED_GAPS")
    conflicting_sources = [item for item in evidence if item.get("open_conflict")]
    has_known_conflict = bool(conflicting_sources)
    if has_known_conflict:
        issues.append("UNRESOLVED_FACT_CONFLICT")
        references.extend(item["evidence_id"] for item in conflicting_sources)
    coverage = "covered" if claims and not issues else ("partial" if claims else "missing")
    if has_known_conflict or any(
        "conflict" in unknown.casefold() or "تعارض" in unknown for unknown in draft.unknowns
    ):
        coverage = "conflicting"
    return {
        "requirement_id": requirement["requirement_id"],
        "label": requirement["label"],
        "required": requirement["required"],
        "state": coverage,
        "issues": sorted(set(issues)),
        "answer": "\n\n".join(claims),
        "evidence_ids": list(dict.fromkeys(references)),
        "conflict_notes": list(
            dict.fromkeys(item["conflict_note"] for item in conflicting_sources if item.get("conflict_note"))
        ),
    }


def review_edit(text: str, evidence: dict[str, dict], allowed_headings: set[str]) -> list[str]:
    issues = []
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph or paragraph in allowed_headings:
            continue
        identifiers = REFERENCE.findall(paragraph)
        if not identifiers or any(identifier not in evidence for identifier in identifiers):
            issues.append("REFERENCE_OR_QUOTE_MISMATCH")
            continue
        body = REFERENCE.sub("", paragraph).strip().removeprefix("- ").strip()
        excerpts = [
            item["excerpt"]
            for identifier in identifiers
            if (item := evidence[identifier])["typed_data"].get("ocr_confidence") is None
        ]
        numeric = number_contexts(body)
        if not any(
            numbers(body) <= numbers(excerpt) and numeric <= number_contexts(excerpt) for excerpt in excerpts
        ):
            issues.append("UNSUPPORTED_NUMBER")
        if not any(contains_quote(excerpt, body.rstrip(".")) for excerpt in excerpts):
            issues.append("EDIT_REQUIRES_REVIEW")
    return sorted(set(issues))
