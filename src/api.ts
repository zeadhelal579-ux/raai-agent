// Handles the local owner session, typed API requests and cancellable job polling.
export interface Page<T> { items: T[]; next_cursor: string | null }
export interface Workspace {
  active_snapshot_id: string;
  documents: number;
  pending_changes: number;
  worker_status: string;
  model_tag: string;
}
export interface Folder { folder_id: string; display_name: string; relative_path: string }
export interface Evidence {
  evidence_id: string; locator: string; excerpt: string; source_name: string;
  preview_url: string; document_id: string | null; document_revision_id: string | null; kind: string;
  source_published_at: string | null; observed_at: string | null; unit_state: string;
  warning: string | null; distribution: string | null;
  typed_data: { formula?: string; value?: string; number_format?: string; ocr_confidence?: number };
}
export interface DocumentRow {
  document_id: string; display_name: string; relative_path: string; status: string; format: string;
  distribution: string; observed_at: string; folder_id: string;
}
export interface Revision {
  document_revision_id: string; parse_run_id: string; original_path: string;
  status: string; coverage: Record<string, number | string | null>;
  samples?: Pick<Evidence, "evidence_id" | "locator" | "excerpt">[];
  warnings?: { locator: string; warning: string }[];
}
export interface DocumentDetails extends DocumentRow {
  revisions: Revision[];
  relationships?: { relation: string; note: string; display_name: string; document_id: string }[];
}
export interface ScanItem {
  scan_item_id: string; relative_path: string; state: string; size?: number; document_id?: string;
  suggested_folder?: { relative_path: string; matched_term: string } | null;
}
export interface Scan { scan_id: string; job_id: string; items: ScanItem[]; state: string }
export interface Batch {
  batch_id: string; job_id: string; state: string;
  items: { item_id: string; relative_path: string; state: string; warning?: string; change_set_id?: string }[];
}
export interface Fact {
  fact_revision_id: string; fact_key: string; scope_key: string; value: string; unit: string;
  period: string; effective_date: string; category: string; evidence_id: string; locator_json: string;
}
export interface Knowledge {
  snapshot_id: string; facts: Fact[]; masters: { master_id: string; category_id: string; build_status: string }[];
}
export interface ChangeItem {
  item_id: string; entity: string; decision: string; row_version: number; applied: number;
  before: Record<string, unknown>; after: Record<string, unknown>;
}
export interface Change {
  change_set_id: string; base_snapshot_id: string; status: string; plan_version: number; created_at: string;
  applied_snapshot_id: string | null; items: ChangeItem[];
}
export interface Job {
  job_id: string; job_type: string; state: string; stage: string; error_code: string | null; cancel_requested: number;
  events?: { stage: string; current: number | null; total: number | null }[];
  model?: { model_digest?: string; runtime_version?: string };
}
export interface ChatRecord { chat_id: string; title: string; snapshot_id: string; created_at: string }
export interface Attachment { attachment_id: string; filename: string; status: string; role: string; job_id: string }
export interface Requirement { requirement_id: string; label: string; required: boolean; locator?: string }
export interface Coverage extends Requirement {
  state: string; issues: string[]; evidence_ids: string[]; conflict_notes?: string[];
}
export interface Result {
  result_status: string; markdown: string; result_revision_id: string; review_state: string;
  coverage: { sections: Coverage[]; issues: string[]; word_count: number; word_limit: number | null };
}
export interface Task {
  task_id: string; state: string; job_id: string | null; row_version: number; snapshot_id: string;
  spec: {
    requirements: Requirement[]; word_limit: number | null;
    writing_guide?: { title_en: string; title_ar: string };
  };
  job_status?: { state: string; stage: string; error_code: string | null };
  result: Result | null;
}
export interface Message { message_id: string; body: string; task: Task }
export interface ChatDetails extends ChatRecord { messages: Message[]; attachments: Attachment[]; next_cursor: string | null }
export interface ModelProfile {
  runtime_base_url: string; model_tag: string; model_digest: string; context_tokens: number;
  thinking_mode: boolean; model_timeout_seconds: number;
}
export type Language = "en" | "ar";
export interface Preferences {
  workspace_root: string; profile: ModelProfile; ui_language: Language; output_language: Language;
  max_file_mib: number; max_batch_mib: number; ocr_installed: boolean;
}
export interface Backup { backup_id: string; job_id: string; state: string; snapshot_id: string; created_at: string }

const BASE = "/api/v1";
let csrf = "";

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number) { super(message); }
}

export async function request<T>(path: string, method = "GET", data?: object, signal?: AbortSignal): Promise<T> {
  const headers = new Headers();
  const body = data instanceof FormData ? data : data === undefined ? undefined : JSON.stringify(data);
  if (typeof body === "string") headers.set("Content-Type", "application/json");
  if (method !== "GET" && method !== "HEAD") {
    headers.set("X-CSRF-Token", csrf);
    headers.set("Idempotency-Key", crypto.randomUUID());
  }
  const response = await fetch(BASE + path, { method, headers, body, credentials: "same-origin", signal });
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    if (response.status === 401 && path !== "/session") window.dispatchEvent(new Event("raai-session-expired"));
    throw new ApiError(result?.error?.code ?? "REQUEST_FAILED",
      result?.error?.message ?? "The local server could not complete the request.", response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export async function openSession(secret?: string) {
  const result = await request<{ csrf_token: string }>("/session", secret ? "POST" : "GET",
    secret ? { launch_secret: secret } : undefined);
  csrf = result.csrf_token;
}

export function label(value: string) { return value.replaceAll("_", " "); }

export function errorText(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export const isTerminal = (state: string) => ["completed", "failed", "stopped", "interrupted"].includes(state);

export async function trackJob(id: string, signal: AbortSignal, update?: (job: Job) => void): Promise<Job> {
  while (!signal.aborted) {
    const job = await request<Job>(`/jobs/${id}`, "GET", undefined, signal);
    update?.(job);
    if (isTerminal(job.state)) return job;
    await new Promise<void>((resolve, reject) => {
      const delay = window.setTimeout(() => {
        signal.removeEventListener("abort", cancel);
        resolve();
      }, document.hidden ? 5000 : 1100);
      function cancel() { window.clearTimeout(delay); reject(signal.reason); }
      signal.addEventListener("abort", cancel, { once: true });
    });
  }
  throw signal.reason;
}

