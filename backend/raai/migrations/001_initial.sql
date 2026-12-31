-- Stores immutable evidence and knowledge membership alongside owner decisions and durable jobs.
CREATE TABLE snapshots (
  snapshot_id TEXT PRIMARY KEY, parent_id TEXT REFERENCES snapshots, change_set_id TEXT,
  published_at TEXT NOT NULL
);
CREATE TABLE workspace_settings (
  workspace_id TEXT PRIMARY KEY, active_snapshot_id TEXT NOT NULL REFERENCES snapshots,
  options_json TEXT NOT NULL DEFAULT '{}', row_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE folders (
  folder_id TEXT PRIMARY KEY, parent_id TEXT REFERENCES folders, display_name TEXT NOT NULL,
  relative_path TEXT NOT NULL, path_key TEXT NOT NULL UNIQUE
);
CREATE TABLE objects (
  sha256 TEXT PRIMARY KEY, size INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE documents (
  document_id TEXT PRIMARY KEY, folder_id TEXT NOT NULL REFERENCES folders, display_name TEXT NOT NULL,
  relative_path TEXT NOT NULL, path_key TEXT NOT NULL UNIQUE,
  distribution TEXT NOT NULL DEFAULT 'normal' CHECK(distribution IN ('normal','restricted','blocked')),
  row_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE document_revisions (
  document_revision_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents,
  sha256 TEXT NOT NULL REFERENCES objects, parent_revision_id TEXT REFERENCES document_revisions,
  original_path TEXT NOT NULL, source_published_at TEXT, observed_at TEXT NOT NULL, format TEXT NOT NULL,
  UNIQUE(document_id, sha256)
);
CREATE TABLE chats (
  chat_id TEXT PRIMARY KEY, title TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, snapshot_id TEXT NOT NULL REFERENCES snapshots
);
CREATE TABLE task_attachments (
  attachment_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats,
  object_sha TEXT NOT NULL REFERENCES objects, filename TEXT NOT NULL,
  role TEXT NOT NULL, status TEXT NOT NULL, job_id TEXT, parse_run_id TEXT
);
CREATE TABLE parse_runs (
  parse_run_id TEXT PRIMARY KEY, document_revision_id TEXT REFERENCES document_revisions,
  attachment_id TEXT REFERENCES task_attachments, pipeline_version TEXT NOT NULL,
  status TEXT NOT NULL, coverage TEXT NOT NULL, created_at TEXT NOT NULL,
  CHECK ((document_revision_id IS NULL) <> (attachment_id IS NULL))
);
CREATE TABLE parse_units (
  parse_unit_id TEXT PRIMARY KEY, parse_run_id TEXT NOT NULL REFERENCES parse_runs,
  kind TEXT NOT NULL, locator TEXT NOT NULL, state TEXT NOT NULL, warning TEXT
);
CREATE TABLE evidence (
  evidence_id TEXT PRIMARY KEY, parse_unit_id TEXT NOT NULL REFERENCES parse_units,
  locator_json TEXT NOT NULL, source_text TEXT NOT NULL, typed_data TEXT NOT NULL, text_hash TEXT NOT NULL
);
CREATE INDEX evidence_unit ON evidence(parse_unit_id);
CREATE INDEX units_run ON parse_units(parse_run_id);
CREATE VIRTUAL TABLE evidence_fts USING fts5(search_text, keywords, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE snapshot_documents (
  snapshot_id TEXT NOT NULL REFERENCES snapshots, document_id TEXT NOT NULL REFERENCES documents,
  document_revision_id TEXT NOT NULL REFERENCES document_revisions, parse_run_id TEXT NOT NULL REFERENCES parse_runs,
  PRIMARY KEY(snapshot_id, document_id)
);
CREATE INDEX snapshot_runs ON snapshot_documents(snapshot_id, parse_run_id);
CREATE TABLE scan_results (
  scan_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, folder_id TEXT NOT NULL REFERENCES folders,
  items_json TEXT NOT NULL DEFAULT '[]', observed_at TEXT NOT NULL
);
CREATE TABLE import_batches (
  batch_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, requested_at TEXT NOT NULL
);
CREATE TABLE import_items (
  item_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES import_batches,
  manifest_json TEXT NOT NULL, state TEXT NOT NULL, detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE facts (
  fact_id TEXT PRIMARY KEY, fact_key TEXT NOT NULL, scope_key TEXT NOT NULL, UNIQUE(fact_key, scope_key)
);
CREATE TABLE fact_revisions (
  fact_revision_id TEXT PRIMARY KEY, fact_id TEXT NOT NULL REFERENCES facts,
  value TEXT NOT NULL, unit TEXT NOT NULL, period TEXT NOT NULL, effective_date TEXT NOT NULL,
  category TEXT NOT NULL, scope_json TEXT NOT NULL, evidence_id TEXT NOT NULL REFERENCES evidence
);
CREATE TABLE snapshot_facts (
  snapshot_id TEXT NOT NULL REFERENCES snapshots, fact_id TEXT NOT NULL REFERENCES facts,
  fact_revision_id TEXT NOT NULL REFERENCES fact_revisions, PRIMARY KEY(snapshot_id,fact_id)
);
CREATE TABLE change_sets (
  change_set_id TEXT PRIMARY KEY, base_snapshot_id TEXT NOT NULL REFERENCES snapshots,
  status TEXT NOT NULL DEFAULT 'pending', plan_version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, applied_snapshot_id TEXT REFERENCES snapshots
);
CREATE TABLE change_items (
  item_id TEXT PRIMARY KEY, change_set_id TEXT NOT NULL REFERENCES change_sets,
  entity TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
  decision TEXT NOT NULL DEFAULT 'pending', row_version INTEGER NOT NULL DEFAULT 1, applied INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX change_items_set ON change_items(change_set_id);
CREATE TABLE masters (
  master_id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL REFERENCES snapshots,
  category_id TEXT NOT NULL, artifact_key TEXT, build_status TEXT NOT NULL DEFAULT 'pending',
  UNIQUE(snapshot_id,category_id)
);
CREATE TABLE audit_events (
  event_id TEXT PRIMARY KEY, entity_id TEXT NOT NULL, action TEXT NOT NULL, diff_summary TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE file_operations (
  operation_id TEXT PRIMARY KEY, change_set_id TEXT REFERENCES change_sets,
  from_key TEXT NOT NULL, to_key TEXT NOT NULL, expected_hash TEXT NOT NULL, state TEXT NOT NULL
);
CREATE TABLE messages (
  message_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats, role TEXT NOT NULL,
  body TEXT NOT NULL, created_at TEXT NOT NULL, task_id TEXT
);
CREATE INDEX messages_chat ON messages(chat_id,created_at);
CREATE TABLE tasks (
  task_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chats, spec_json TEXT NOT NULL,
  row_version INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL, snapshot_id TEXT NOT NULL REFERENCES snapshots,
  model_profile TEXT NOT NULL, latest_run_id TEXT
);
CREATE TABLE task_runs (
  run_id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks, job_id TEXT NOT NULL UNIQUE,
  snapshot_id TEXT NOT NULL REFERENCES snapshots, model_profile TEXT NOT NULL,
  prompt_version TEXT NOT NULL, runtime_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE result_revisions (
  result_revision_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES task_runs, markdown TEXT NOT NULL,
  coverage_json TEXT NOT NULL, result_status TEXT NOT NULL, supersedes_id TEXT REFERENCES result_revisions,
  review_state TEXT NOT NULL DEFAULT 'draft', created_at TEXT NOT NULL
);
CREATE TABLE result_evidence (
  result_revision_id TEXT NOT NULL REFERENCES result_revisions, evidence_id TEXT NOT NULL REFERENCES evidence,
  requirement_id TEXT NOT NULL, PRIMARY KEY(result_revision_id,evidence_id,requirement_id)
);
CREATE TABLE jobs (
  job_id TEXT PRIMARY KEY, job_type TEXT NOT NULL, payload_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
  stage TEXT NOT NULL DEFAULT 'queued', priority INTEGER NOT NULL, lease_until REAL, lease_token TEXT,
  attempt INTEGER NOT NULL DEFAULT 0, cancel_requested INTEGER NOT NULL DEFAULT 0,
  checkpoint_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  error_code TEXT, retry_of TEXT REFERENCES jobs
);
CREATE INDEX jobs_queue ON jobs(state,priority,created_at);
CREATE TABLE job_events (
  job_id TEXT NOT NULL REFERENCES jobs, seq INTEGER NOT NULL, stage TEXT NOT NULL, safe_message TEXT NOT NULL,
  current INTEGER, total INTEGER, created_at TEXT NOT NULL, PRIMARY KEY(job_id,seq)
);
CREATE TABLE exports (
  export_id TEXT PRIMARY KEY, result_revision_id TEXT NOT NULL REFERENCES result_revisions,
  format TEXT NOT NULL, with_sources INTEGER NOT NULL, draft INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE backup_runs (
  backup_id TEXT PRIMARY KEY, snapshot_id TEXT REFERENCES snapshots, job_id TEXT NOT NULL,
  state TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE idempotency_keys (
  request_key TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, response_json TEXT NOT NULL, created_at TEXT NOT NULL
);

