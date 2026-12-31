-- Links specific observations requiring a scope decision without approving a value.
CREATE TABLE evidence_conflicts (
  evidence_id TEXT NOT NULL REFERENCES evidence,
  related_evidence_id TEXT NOT NULL REFERENCES evidence,
  note TEXT NOT NULL,
  PRIMARY KEY(evidence_id,related_evidence_id),
  CHECK(evidence_id<>related_evidence_id)
);
