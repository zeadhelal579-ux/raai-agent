CREATE TABLE source_relationships (
  document_id TEXT NOT NULL REFERENCES documents,
  related_document_id TEXT NOT NULL REFERENCES documents,
  relation TEXT NOT NULL CHECK (relation IN ('superseded_by','complements','alternate_format','same_content')),
  note TEXT NOT NULL,
  PRIMARY KEY(document_id,related_document_id,relation),
  CHECK(document_id<>related_document_id)
);
