# Searches evidence inside a pinned source and attachment scope.
import json
import re
import sqlite3

from raai.db import Problem, active, require

SOURCE_COLUMNS = """e.evidence_id,e.locator_json AS locator,e.source_text AS excerpt,e.typed_data,
    u.state AS unit_state,u.warning,u.kind,u.section_key,r.format,r.document_revision_id,r.source_published_at,r.observed_at,
    d.document_id,d.display_name,d.distribution,d.relative_path,a.attachment_id,a.role,
    coalesce(d.display_name,a.filename) AS source_name"""
SOURCE_JOIN = """JOIN parse_units u USING(parse_unit_id) JOIN parse_runs p USING(parse_run_id)
    LEFT JOIN document_revisions r USING(document_revision_id) LEFT JOIN documents d USING(document_id)
    LEFT JOIN task_attachments a ON p.attachment_id=a.attachment_id"""
GLOSSARY = {
    "تمويل": "funding finance",
    "مقابلات": "interview interviews",
    "تكلفة": "cost costs",
    "سعر": "price pricing",
    "سوق": "market TAM",
    "نموذج": "model canvas",
    "تحقق": "validation",
    "ايرادات": "revenue",
    "إيرادات": "revenue",
    "تقني": "technical architecture",
    "عملاء": "customers customer",
    "حاضنة": "incubator accelerator",
    "تجارب": "experiments",
    "أثر": "impact",
    "مشروع": "project",
    "حجم السوق": "market sizing TAM SAM SOM",
    "market size": "TAM SAM SOM",
    "traction": "validation interviews pilot",
    "راعي": "raai raa'i raay ra3y livestock",
    "raay": "raai raa'i livestock",
    "ra3y": "raai raa'i livestock",
    "raa'i": "raai raay livestock",
    "cow boys": "raai cowboy cowboys",
    "اشتراك": "subscription license saas pricing",
    "استدلال": "inference latency runtime",
    "زمن الاستدلال": "inference latency milliseconds",
    "إسماعيلية": "ismailia pilot interviews",
    "حجم العينة": "sample size cohort participants",
    "فريق": "team roles responsibilities",
}
# Phrases disambiguate a question before unrelated individual words dominate BM25.
CONTEXT_PHRASES = {
    "recorded video": ("recorded video", "الفيديو المسجل"),
    "inference": ("inference", "الاستدلال"),
    "site survey": ("site survey", "مسح الموقع"),
    "usability": ("usability",),
    "pro forma": ("pro forma",),
    "recurring saas": ("recurring saas",),
    "impact baseline": ("impact baseline",),
    "non invasive monitoring": ("non invasive monitoring",),
    "post processing": ("post processing",),
}

STOP_WORDS = set(
    (
        "a an the of to what how is it in and for about with data project قول كام كم ايه هل ما "
        "في عن على من هل اعمل جهز"
    ).split()
)


def terms(query: str) -> str:
    lowered = query.casefold()
    expansions = " ".join(value for key, value in GLOSSARY.items() if key in lowered)
    words = re.findall(r"[^\W_]+", f"{lowered} {expansions}", re.UNICODE)
    selected = list(dict.fromkeys(word for word in words if len(word) >= 2 and word not in STOP_WORDS))[:24]
    return " OR ".join('"' + word + '"' for word in selected)


def phrase_tokens(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def as_evidence(row: sqlite3.Row) -> dict:
    result = dict(row)
    result["typed_data"] = json.loads(result["typed_data"])
    result["preview_url"] = f"/api/v1/evidence/{result['evidence_id']}/preview"
    return result


def get_evidence(cx: sqlite3.Connection, identifier: str) -> dict:
    row = require(
        cx.execute(
            f"SELECT {SOURCE_COLUMNS} FROM evidence e {SOURCE_JOIN} WHERE evidence_id=?", (identifier,)
        ).fetchone()
    )
    if row["distribution"] == "blocked":
        raise Problem("SOURCE_BLOCKED", "This evidence was blocked by the owner.", 410)
    return as_evidence(row)


def conflict_peers(cx: sqlite3.Connection, snapshot: str, evidence_ids: list[str]) -> dict[str, list[dict]]:
    """Keep explicitly linked observations together in a general workspace task."""
    if not evidence_ids:
        return {}
    placeholders = ",".join("?" for _ in evidence_ids)
    rows = cx.execute(
        f"""WITH links AS (
            SELECT evidence_id AS anchor,related_evidence_id AS peer,note FROM evidence_conflicts
            UNION
            SELECT related_evidence_id,evidence_id,note FROM evidence_conflicts
        )
        SELECT DISTINCT links.anchor,{SOURCE_COLUMNS},links.note AS conflict_note
        FROM links JOIN evidence e ON e.evidence_id=links.peer
        {SOURCE_JOIN}
        JOIN snapshot_units s ON s.parse_unit_id=e.parse_unit_id AND s.snapshot_id=?
        WHERE links.anchor IN ({placeholders}) AND d.distribution<>'blocked'
          AND d.relative_path NOT LIKE '99-other/external-references/%'
        ORDER BY links.anchor,e.evidence_id""",
        (snapshot, *evidence_ids),
    )
    peers = {}
    for row in rows:
        item = as_evidence(row)
        anchor = item.pop("anchor")
        peers.setdefault(anchor, []).append({**item, "current_source": True, "open_conflict": True})
    return peers


def refresh_current_index(cx: sqlite3.Connection, snapshot: str) -> None:
    cx.execute("DELETE FROM current_evidence_fts")
    cx.execute(
        """INSERT INTO current_evidence_fts(rowid, search_text, keywords)
           SELECT DISTINCT e.rowid,e.source_text,
                replace(replace(d.display_name,'_',' '),'-',' ') || ' ' || e.locator_json ||
                ' ' || coalesce(u.section_key,'') || ' ' || coalesce(ledger.keywords,'')
           FROM snapshot_units s JOIN documents d USING(document_id) JOIN evidence e USING(parse_unit_id)
           JOIN parse_units u USING(parse_unit_id)
           LEFT JOIN (
                SELECT r.evidence_id,group_concat(replace(f.fact_key,'_',' ') || ' ' || f.scope_key,' ') AS keywords
                FROM snapshot_facts sf JOIN fact_revisions r USING(fact_revision_id)
                JOIN facts f ON f.fact_id=sf.fact_id WHERE sf.snapshot_id=? GROUP BY r.evidence_id
           ) ledger USING(evidence_id)
           WHERE s.snapshot_id=? AND d.distribution<>'blocked'""",
        (snapshot, snapshot),
    )


def search(
    cx: sqlite3.Connection,
    query: str,
    snapshot: str,
    *,
    folder: str | None = None,
    document: str | None = None,
    attachments: tuple[str, ...] = (),
    historical: bool = False,
    as_of_date: str | None = None,
    limit: int = 10,
) -> list[dict]:
    require(cx.execute("SELECT 1 FROM snapshots WHERE snapshot_id=?", (snapshot,)).fetchone())
    normalized_query = f" {phrase_tokens(query)} "
    phrases = [
        phrase
        for phrase, aliases in CONTEXT_PHRASES.items()
        if any(f" {alias} " in normalized_query for alias in aliases)
    ]
    match = terms(" ".join([query, *phrases]))
    if not match:
        return []
    use_current_index = not historical and not attachments and snapshot == active(cx)
    index = "current_evidence_fts" if use_current_index else "evidence_fts"
    candidate_limit = max(limit, 40) if phrases else limit
    placeholders = ",".join("?" for _ in attachments) or "NULL"
    rows = cx.execute(
        f"""SELECT {SOURCE_COLUMNS},e.text_hash,
        EXISTS(SELECT 1 FROM snapshot_units cur
          WHERE cur.snapshot_id=? AND cur.parse_unit_id=e.parse_unit_id) AS current_source,
        EXISTS(SELECT 1 FROM snapshot_facts sf JOIN fact_revisions fr USING(fact_revision_id)
          WHERE sf.snapshot_id=? AND fr.evidence_id=e.evidence_id) AS approved_fact,
        (SELECT json_group_array(json_object(
             'metric', f.fact_key, 'scope', f.scope_key, 'value', r.value,
             'unit', r.unit, 'period', r.period, 'effective_date', r.effective_date))
         FROM snapshot_facts sf JOIN fact_revisions r USING(fact_revision_id)
         JOIN facts f ON f.fact_id=sf.fact_id
         WHERE sf.snapshot_id=? AND r.evidence_id=e.evidence_id) AS ledger_facts,
        EXISTS(SELECT 1 FROM snapshot_facts sf JOIN fact_revisions fr USING(fact_revision_id)
          JOIN change_items ci ON json_extract(ci.before_json,'$.fact_revision_id')=fr.fact_revision_id
          WHERE sf.snapshot_id=? AND fr.evidence_id=e.evidence_id AND ci.entity='fact' AND ci.applied=0
          AND ci.decision<>'reject' AND json_extract(ci.after_json,'$.value')<>fr.value
          AND EXISTS(SELECT 1 FROM evidence other JOIN parse_units ou ON other.parse_unit_id=ou.parse_unit_id
            JOIN snapshot_units od ON od.snapshot_id=sf.snapshot_id AND od.parse_unit_id=ou.parse_unit_id
            JOIN documents visible ON visible.document_id=od.document_id
            WHERE other.evidence_id=json_extract(ci.after_json,'$.evidence_id')
              AND visible.distribution<>'blocked')) AS approved_open_conflict,
        (SELECT ec.note FROM evidence_conflicts ec
         JOIN evidence peer ON peer.evidence_id=CASE WHEN ec.evidence_id=e.evidence_id
             THEN ec.related_evidence_id ELSE ec.evidence_id END
         JOIN snapshot_units candidate ON candidate.parse_unit_id=peer.parse_unit_id AND candidate.snapshot_id=?
         JOIN documents visible ON visible.document_id=candidate.document_id
         WHERE (ec.evidence_id=e.evidence_id OR ec.related_evidence_id=e.evidence_id)
           AND visible.distribution<>'blocked'
           AND visible.relative_path NOT LIKE '99-other/external-references/%'
           AND coalesce(?,?,?) IS NULL
         LIMIT 1) AS conflict_note,
        bm25({index},1.0,0.4) AS rank
        FROM {index} JOIN evidence e ON e.rowid={index}.rowid {SOURCE_JOIN}
        WHERE {index} MATCH ? AND (
          (d.distribution IS NOT NULL AND d.distribution<>'blocked'
           AND (? IS NOT NULL OR (? IS NOT NULL AND EXISTS(
             SELECT 1 FROM folders targeted WHERE targeted.folder_id=?
               AND targeted.relative_path LIKE '99-other/external-references%'))
             OR d.relative_path NOT LIKE '99-other/external-references/%')
           AND (? IS NULL OR (r.source_published_at IS NOT NULL AND r.source_published_at<=?))
           AND (? IS NULL OR d.document_id=?) AND
           (? IS NULL OR d.folder_id IN (
            SELECT child.folder_id FROM folders child JOIN folders parent ON parent.folder_id=?
            WHERE parent.relative_path='' OR child.relative_path=parent.relative_path
              OR substr(child.relative_path,1,length(parent.relative_path)+1)=parent.relative_path||'/'))
           AND EXISTS(SELECT 1 FROM snapshot_units s JOIN snapshots known ON known.snapshot_id=s.snapshot_id
             WHERE s.parse_unit_id=e.parse_unit_id AND (s.snapshot_id=? OR (? AND
               known.published_at<=(SELECT pinned.published_at FROM snapshots pinned WHERE pinned.snapshot_id=?)))))
          OR (a.attachment_id IN ({placeholders}) AND a.role='task_evidence' AND a.parse_run_id=p.parse_run_id))
        ORDER BY approved_fact DESC,rank,e.evidence_id LIMIT ?""",
        (
            snapshot,
            snapshot,
            snapshot,
            snapshot,
            snapshot,
            folder,
            document,
            as_of_date,
            match,
            document,
            folder,
            folder,
            as_of_date,
            as_of_date,
            document,
            document,
            folder,
            folder,
            snapshot,
            historical,
            snapshot,
            *attachments,
            candidate_limit * 4,
        ),
    )
    output, seen = [], set()
    for row in rows:
        key = (
            row["document_id"] if historical else (row["attachment_id"] or ""),
            row["text_hash"],
        )
        if key in seen:
            continue
        seen.add(key)
        item = as_evidence(row)
        item["open_conflict"] = bool(item.pop("approved_open_conflict") or item["conflict_note"])
        item["ledger_facts"] = json.loads(item["ledger_facts"])
        output.append(item)
        if len(output) == candidate_limit:
            break
    # A concurrent publish may replace the current index after the initial active-pointer read.
    # Re-read the pinned revision through the complete index if that happened.
    if use_current_index and snapshot != active(cx):
        return search(
            cx,
            query,
            snapshot,
            folder=folder,
            document=document,
            attachments=attachments,
            historical=historical,
            as_of_date=as_of_date,
            limit=limit,
        )
    if phrases:

        def priority(candidate: tuple[int, dict]) -> tuple[bool, float, int]:
            rank, item = candidate
            excerpt = f" {phrase_tokens(item['excerpt'])} "
            confirmed = sum(f" {phrase} " in excerpt for phrase in phrases)
            return bool(item["approved_fact"]), 0.045 * confirmed + 1 / (21 + rank), -rank

        output = [item for _, item in sorted(enumerate(output, 1), key=priority, reverse=True)]
    return output[:limit]
