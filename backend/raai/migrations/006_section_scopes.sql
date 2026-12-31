-- Associates omitted headings with the specific older parse units the owner accepted.
ALTER TABLE parse_units ADD COLUMN section_key TEXT;
CREATE TABLE snapshot_fallback_units (
  snapshot_id TEXT NOT NULL REFERENCES snapshots,
  document_id TEXT NOT NULL REFERENCES documents,
  parse_unit_id TEXT NOT NULL REFERENCES parse_units,
  PRIMARY KEY(snapshot_id,document_id,parse_unit_id)
);
CREATE INDEX retained_sources_by_unit ON snapshot_fallback_units(parse_unit_id,snapshot_id);
CREATE VIEW snapshot_units AS
  SELECT s.snapshot_id,s.document_id,u.parse_unit_id FROM snapshot_documents s
  JOIN parse_units u USING(parse_run_id)
  UNION ALL
  SELECT snapshot_id,document_id,parse_unit_id FROM snapshot_fallback_units;

