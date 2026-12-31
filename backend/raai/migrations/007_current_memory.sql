-- The current index contains only evidence included in the published snapshot.
-- Historical and task-attachment queries use the complete index and their existing scope filters.
CREATE VIRTUAL TABLE current_evidence_fts USING fts5(
    search_text, keywords, tokenize='unicode61 remove_diacritics 2'
);
INSERT INTO current_evidence_fts(rowid, search_text, keywords)
SELECT DISTINCT e.rowid, e.source_text,
       replace(d.display_name, '_', ' ') || ' ' || e.locator_json
FROM workspace_settings w
JOIN snapshot_units s ON s.snapshot_id=w.active_snapshot_id
JOIN documents d USING(document_id)
JOIN evidence e USING(parse_unit_id)
WHERE d.distribution<>'blocked';
