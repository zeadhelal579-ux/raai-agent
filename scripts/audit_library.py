"""Refresh a local document feature catalog without changing the approved snapshot."""

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from raai.config import load_config
from raai.db import Database, active, encode
from raai.storage import Storage

TOPIC_TERMS = {
    "problem": ("problem", "pain point", "food security"),
    "solution": ("solution", "early warning", "precision livestock"),
    "market": ("market size", "customer segment", "competitor", "tam", "som"),
    "pricing": ("pricing", "saas", "cash flow", "business model"),
    "traction": ("traction", "validation", "pilot", "interview", "prototype evidence"),
    "tech": ("architecture", "inference", "edge", "dataset", "pipeline"),
    "impact": ("impact", "emission", "sustainability"),
    "risks": ("risk", "constraint", "limitation"),
}
VERSION_RELATIONS = {"superseded_by", "alternate_format", "same_content"}


def version_families(documents: list[dict], links: list[dict]) -> dict[str, str]:
    roots = {document["document_id"]: document["document_id"] for document in documents}

    def find(identifier: str) -> str:
        while roots[identifier] != identifier:
            identifier = roots[identifier]
        return identifier

    for link in links:
        if link["relation"] not in VERSION_RELATIONS:
            continue
        one, two = sorted((find(link["document_id"]), find(link["related_document_id"])))
        roots[two] = one
    return {key: find(key) for key in roots}


def date_hint(record: dict, path: Path) -> dict:
    if record["source_published_at"]:
        return {
            "date": record["source_published_at"],
            "source": "explicit_document_date",
            "confidence": "verified",
        }
    if match := re.search(r"(?<!\d)(20\d{2}-\d{2}-\d{2})(?!\d)", record["relative_path"]):
        try:
            date = datetime.fromisoformat(match[1]).date().isoformat()
        except ValueError:
            pass
        else:
            return {"date": date, "source": "path_hint", "confidence": "unverified"}
    if path.is_file():
        return {
            "date": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).date().isoformat(),
            "source": "filesystem_mtime",
            "confidence": "low",
        }
    return {"date": None, "source": "unknown", "confidence": "unknown"}


def main() -> None:
    config = load_config()
    storage = Storage(config.workspace_root)
    db = Database(storage.root)
    with db.connect() as cx:
        current = active(cx)
        records = [
            dict(row)
            for row in cx.execute(
                """SELECT d.document_id,d.relative_path,d.display_name,d.distribution,r.sha256,r.format,o.size,
                   r.source_published_at,p.status,p.coverage,p.parse_run_id,
                   CASE WHEN EXISTS(SELECT 1 FROM snapshot_documents cur
                                    WHERE cur.snapshot_id=? AND cur.document_id=d.document_id)
                        THEN 'current'
                        WHEN EXISTS(SELECT 1 FROM snapshot_documents past WHERE past.document_id=d.document_id)
                        THEN 'archive' ELSE 'available_original' END AS memory
                   FROM documents d JOIN document_revisions r USING(document_id)
                   JOIN objects o USING(sha256)
                   JOIN parse_runs p ON p.rowid=(SELECT max(q.rowid) FROM parse_runs q
                       JOIN document_revisions v USING(document_revision_id) WHERE v.document_id=d.document_id)
                   WHERE p.document_revision_id=r.document_revision_id ORDER BY d.relative_path""",
                (current,),
            )
        ]
        links = [
            dict(row)
            for row in cx.execute(
                """SELECT s.*,d.relative_path AS related_path FROM source_relationships s
               JOIN documents d ON d.document_id=s.related_document_id"""
            )
        ]
        families = version_families(records, links)
        for record in records:
            identifier = record["document_id"]
            path = storage.source(record["relative_path"])
            folder = record["relative_path"].split("/")
            evidence = list(
                cx.execute(
                    """SELECT e.source_text,u.section_key,u.warning FROM evidence e
                   JOIN parse_units u USING(parse_unit_id) WHERE u.parse_run_id=?""",
                    (record.pop("parse_run_id"),),
                )
            )
            excerpt = " ".join(
                [record["display_name"], *[row["source_text"] for row in evidence[:180]]]
            ).casefold()
            record.update(
                category=folder[0],
                event=folder[1]
                if folder[0] == "11-competitions-and-incubators" and len(folder) > 2
                else None,
                version_family_id=families[identifier],
                topic_tags=[
                    tag
                    for tag, names in TOPIC_TERMS.items()
                    if any(re.search(r"\b" + re.escape(term) + r"\b", excerpt) for term in names)
                ],
                coverage=json.loads(record["coverage"]),
                structured_section_count=len({row["section_key"] for row in evidence if row["section_key"]}),
                evidence_count=len(evidence),
                quality_flags=sorted({row["warning"] for row in evidence if row["warning"]}),
                date_hint=date_hint(record, path),
                working_file_present=path.is_file(),
                links=[link for link in links if link["document_id"] == identifier],
            )
        stats = {
            "snapshot_id": current,
            "cataloged_documents": len(records),
            "by_memory": dict(Counter(row["memory"] for row in records)),
            "current_evidence": cx.execute("SELECT count(*) FROM current_evidence_fts").fetchone()[0],
            "long_evidence": cx.execute("SELECT count(*) FROM evidence_fts").fetchone()[0],
            "statuses": dict(Counter(row["status"] for row in records)),
            "by_format": dict(Counter(row["format"] for row in records)),
            "relations": len(links),
            "knowledge_integrity": cx.execute("PRAGMA quick_check").fetchone()[0],
        }
    storage.write_text("knowledge/SOURCE_FEATURES.jsonl", "\n".join(map(encode, records)) + "\n")
    storage.write_text("knowledge/INTAKE_STATS.json", json.dumps(stats, ensure_ascii=False, indent=2) + "\n")
    print(encode(stats))


if __name__ == "__main__":
    main()
