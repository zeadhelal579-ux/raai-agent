-- Tracks the bytes last seen at the managed path independently from the accepted revision.
ALTER TABLE documents ADD COLUMN working_source_sha TEXT REFERENCES objects;
UPDATE documents SET working_source_sha=(
  SELECT r.sha256 FROM document_revisions r WHERE r.document_id=documents.document_id ORDER BY r.rowid DESC LIMIT 1
);
