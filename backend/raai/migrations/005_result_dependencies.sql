-- Preserves all evidence shown to the model for current privacy enforcement.
CREATE TABLE result_dependencies (
  result_revision_id TEXT NOT NULL REFERENCES result_revisions,
  evidence_id TEXT NOT NULL REFERENCES evidence,
  PRIMARY KEY(result_revision_id,evidence_id)
);
INSERT OR IGNORE INTO result_dependencies SELECT result_revision_id,evidence_id FROM result_evidence;
