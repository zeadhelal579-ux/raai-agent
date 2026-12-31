// Browses sources and knowledge, scans owner folders and prepares selected imports.
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { errorText, label, request, trackJob } from "./api";
import type { Batch, DocumentDetails, DocumentRow, Evidence, Folder, Knowledge, Page, Scan } from "./api";
import { useText } from "./locale";
import { demoSourceUrl } from "./demo-api";
import Calculations from "./Calculations";

interface IntakePlan {
  plan_token: string;
  items: { input_path: string; destination: string; action: "organize" | "duplicate" | "covered"; covers?: { path: string; sha256: string }[] }[];
}

interface Props {
  version: number; onEvidence: (id: string) => void; onImport: () => void;
  onChanged: () => void; onReview: () => void;
}

export default function Library({ version, onEvidence, onImport, onChanged, onReview }: Props) {
  const t = useText();
  const [folders, setFolders] = useState<Folder[]>([]);
  const [documents, setDocuments] = useState<Page<DocumentRow>>();
  const [scope, setScope] = useState("");
  const [filter, setFilter] = useState("all");
  const [kind, setKind] = useState("");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<Evidence[]>();
  const [detail, setDetail] = useState<DocumentDetails>();
  const [scan, setScan] = useState<Scan>();
  const [intake, setIntake] = useState<IntakePlan>();
  const [selection, setSelection] = useState<string[]>([]);
  const [batch, setBatch] = useState<Batch>();
  const [tab, setTab] = useState<"sources" | "knowledge">("sources");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const work = useRef<AbortController | null>(null);
  const queryString = new URLSearchParams({ status: filter });
  if (scope) queryString.set("folder_id", scope);
  if (kind) queryString.set("type", kind);
  const listPath = "/documents?" + queryString.toString();

  useEffect(() => () => work.current?.abort(), []);
  useEffect(() => {
    const ctrl = new AbortController();
    void Promise.all([
      request<Page<Folder>>("/folders", "GET", undefined, ctrl.signal),
      request<Page<DocumentRow>>(listPath, "GET", undefined, ctrl.signal),
    ]).then(([foldersPage, documentPage]) => {
      setFolders(foldersPage.items);
      setDocuments(documentPage);
    }, (problem: unknown) => { if (!ctrl.signal.aborted) setError(errorText(problem)); });
    return () => ctrl.abort();
  }, [version, listPath]);

  const execute = async (operation: (signal: AbortSignal) => Promise<void>) => {
    work.current?.abort();
    const controller = new AbortController();
    work.current = controller;
    setBusy(true); setError(""); setMessage("");
    try { await operation(controller.signal); }
    catch (problem) { if (!controller.signal.aborted) setError(errorText(problem)); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  };
  const inspectInbox = () => void execute(async signal => {
    setIntake(await request<IntakePlan>("/intake", "GET", undefined, signal));
    setScan(undefined); setBatch(undefined);
  });
  const applyInbox = () => void execute(async signal => {
    if (!intake) return;
    const started = await request<Partial<Batch> & { receipt: string }>("/intake", "POST", {
      plan_token: intake.plan_token,
    }, signal);
    setIntake(undefined);
    if (started.job_id && started.batch_id) {
      const job = await trackJob(started.job_id, signal, next => setMessage(label(next.stage)));
      setBatch(await request<Batch>(`/imports/${started.batch_id}`));
      if (job.error_code) setError(label(job.error_code));
    } else {
      setMessage(t("Inbox organized.", "تم ترتيب الـinput."));
    }
    onChanged();
  });
  const startScan = () => void execute(async signal => {
    setScan(undefined); setBatch(undefined); setSelection([]);
    const started = await request<Scan>("/scans", "POST", { folder_id: scope || null }, signal);
    const job = await trackJob(started.job_id, signal, next => setMessage(label(next.stage)));
    if (job.error_code) throw new Error(label(job.error_code));
    const discovered = await request<Scan>(`/scans/${started.scan_id}`);
    setScan(discovered);
    setSelection(discovered.items.filter(item => ["new", "changed"].includes(item.state)).map(item => item.scan_item_id));
    onChanged();
  });
  const importSelection = () => void execute(async signal => {
    const form = new FormData();
    form.append("manifest", JSON.stringify({ scan_item_ids: selection }));
    const started = await request<Batch>("/imports", "POST", form, signal);
    const job = await trackJob(started.job_id, signal, next => setMessage(label(next.stage)));
    setBatch(await request<Batch>(`/imports/${started.batch_id}`));
    setSelection([]);
    setScan(undefined);
    if (job.error_code) setError(label(job.error_code));
    onChanged();
  });
  const search = (event: FormEvent) => {
    event.preventDefault();
    void execute(async signal => {
      if (!query.trim()) { setResults(undefined); return; }
      const filters = new URLSearchParams({ query, historical: String(filter === "archived") });
      if (scope) filters.set("folder_id", scope);
      setResults((await request<Page<Evidence>>("/search?" + filters, "GET", undefined, signal)).items);
    });
  };
  const openDetails = (id: string) => void execute(async signal => {
    setDetail(await request<DocumentDetails>(`/documents/${id}`, "GET", undefined, signal));
  });
  const loadMore = () => void execute(async signal => {
    if (!documents?.next_cursor) return;
    const next = await request<Page<DocumentRow>>(listPath + "&cursor=" + documents.next_cursor, "GET", undefined, signal);
    setDocuments({ items: [...documents.items, ...next.items], next_cursor: next.next_cursor });
  });

  return <section className="page stack" aria-labelledby="library-heading">
    <div className="section-heading">
      <div><h1 id="library-heading">{t("Project library", "مكتبة المشروع")}</h1>
        <p>{t("Manage source files and open the evidence the agent can use.", "رتّب ملفات المشروع وافتح الأدلة اللي الإيجنت يقدر يستخدمها.")}</p></div>
      <div className="actions"><button className="button" type="button" disabled={busy} onClick={inspectInbox}>
        {t("Check inbox", "افحص الـinput")}</button>
      <button className="button" type="button" disabled={busy} onClick={startScan}>
        {t("Scan folders", "افحص الفولدرات")}</button>
      <button className="button primary" type="button" onClick={onImport}>{t("Add files", "أضف ملفات")}</button></div>
    </div>
    <div className="tabs">
      <button type="button" aria-pressed={tab === "sources"} onClick={() => setTab("sources")}>{t("Sources", "المصادر")}</button>
      <button type="button" aria-pressed={tab === "knowledge"} onClick={() => setTab("knowledge")}>{t("Knowledge", "المعرفة")}</button>
    </div>
    {error && <p role="alert" className="alert">{error}</p>}
    {(busy || message) && <p role="status">{message || t("Working…", "جاري التنفيذ…")}</p>}
    {intake && <section className="card stack">
      <h2>{t("Inbox preview", "معاينة ترتيب الـinput")}</h2>
      {!intake.items.length && <p>{t("The inbox is empty.", "فولدر الـinput فاضي.")}</p>}
      <ul className="compact-list">{intake.items.map(item => <li key={item.input_path}>
        <bdi>{item.input_path}</bdi> → <bdi>{item.destination}</bdi>
        <span className="tag">{item.action === "duplicate" ? t("Exact copy", "نسخة مطابقة") :
          item.action === "covered" ? t("Already covered", "المحتوى موجود في نسخة أشمل") :
          t("Organize", "ترتيب")}</span>
        {item.covers?.length ? <p className="muted">{t("Covers existing sources", "يشمل مصادر موجودة")}
          {" "}<bdi>{item.covers.map(source => source.path).join(", ")}</bdi></p> : null}
      </li>)}</ul>
      <div className="actions">
        <button className="button primary" type="button" disabled={busy || !intake.items.length} onClick={applyInbox}>
          {t("Organize and import", "رتّب واستورد")}</button>
        <button className="button" type="button" disabled={busy} onClick={() => setIntake(undefined)}>
          {t("Close preview", "اغلق المعاينة")}</button>
      </div>
    </section>}
    {scan && <section className="card stack">
      <h2>{t("Detected changes", "التغييرات المكتشفة")}</h2>
      {!scan.items.length && <p>{t("There are no new or changed files.", "مفيش ملفات جديدة أو متغيرة.")}</p>}
      <ul className="compact-list">{scan.items.map(item => <li key={item.scan_item_id}>
        <label className="check"><input type="checkbox" disabled={!["new", "changed"].includes(item.state) || busy}
          checked={selection.includes(item.scan_item_id)} onChange={event => setSelection(ids => event.target.checked ?
            [...ids, item.scan_item_id] : ids.filter(id => id !== item.scan_item_id))} />
          <bdi>{item.relative_path}</bdi> <span className="tag">{label(item.state)}</span></label>
        {item.suggested_folder && !item.relative_path.includes("/") && <p className="muted">
          {t("Suggested folder", "الفولدر المقترح")} <bdi>{item.suggested_folder.relative_path}</bdi>
        </p>}
      </li>)}</ul>
      <div className="actions">
        <button type="button" className="button primary" disabled={!selection.length || busy} onClick={importSelection}>
          {t("Import selected", "استورد المحدد")} {selection.length}</button>
        <button type="button" className="button" onClick={() => setScan(undefined)}>{t("Close results", "أغلق النتائج")}</button>
      </div>
    </section>}
    {batch && <section className="card stack">
      <h2>{t("Import results", "نتائج الاستيراد")}</h2>
      <ul className="compact-list">{batch.items.map(item => <li key={item.item_id}>
        <bdi>{item.relative_path}</bdi> <span className="tag">{label(item.warning ?? item.state)}</span>
      </li>)}</ul>
      <button type="button" className="button primary" onClick={onReview}>{t("Open review", "افتح المراجعة")}</button>
    </section>}
    {tab === "knowledge" ? <>
      <KnowledgeView version={version} onEvidence={onEvidence} />
      <Calculations onEvidence={onEvidence} />
    </> :
      <div className="library-grid">
        <div className="folder-rail" aria-label={t("Source folders", "فولدرات المصادر")}>
          <button type="button" aria-pressed={!scope} onClick={() => { setScope(""); setResults(undefined); }}>{t("All folders", "كل الفولدرات")}</button>
          {folders.filter(folder => folder.relative_path).map(folder =>
            <button type="button" key={folder.folder_id} dir="auto" aria-pressed={scope === folder.folder_id}
              onClick={() => { setScope(folder.folder_id); setResults(undefined); }}>{folder.relative_path}</button>)}
        </div>
        <div className="stack library-results">
          <form className="inline-form" onSubmit={search}>
            <label>{t("Search approved evidence", "ابحث في الأدلة المعتمدة")}
              <input type="search" value={query} onChange={event => setQuery(event.target.value)}
                placeholder={t("Try pricing or validation", "جرّب الأسعار أو التحقق")} dir="auto" />
            </label>
            <button type="submit" className="button primary" disabled={busy}>{t("Search", "ابحث")}</button>
          </form>
          <div className="actions filters">
            <label>{t("Source status", "حالة المصدر")}<select value={filter} onChange={event => {
              setFilter(event.target.value); setResults(undefined);
            }}>
              <option value="all">{t("All", "الكل")}</option>
              <option value="current">{t("Current", "الحالي")}</option>
              <option value="pending">{t("Pending approval", "مستني الاعتماد")}</option>
              <option value="archived">{t("Archived", "الأرشيف")}</option>
            </select></label>
            <label>{t("File type", "نوع الملف")}<select value={kind} onChange={event => setKind(event.target.value)}>
              <option value="">{t("All types", "كل الأنواع")}</option>
              {["pdf", "xlsx", "pptx", "docx", "csv", "md", "txt", "png", "jpg"].map(type =>
                <option key={type} value={`.${type}`}>{type.toUpperCase()}</option>)}</select></label>
            <button type="button" className="button" onClick={() => {
              setFilter("all"); setScope(""); setKind(""); setQuery(""); setResults(undefined);
            }}>{t("Reset", "امسح الفلاتر")}</button>
          </div>
          {results ? <div className="stack">{!results.length && <p>{t("No matching evidence.", "مفيش أدلة مطابقة.")}</p>}
            {results.map(item => <button type="button" className="source-row" key={item.evidence_id} onClick={() => onEvidence(item.evidence_id)}>
              <strong dir="auto">{item.source_name}</strong><span className="tag">{item.locator}</span>
              <p dir="auto">{item.excerpt}</p></button>)}</div> :
            <div className="stack">
              {!documents && <p role="status">{t("Loading sources…", "جاري تحميل المصادر…")}</p>}
              {documents?.items.length === 0 && <div className="empty-state">
                <h2>{t("No sources here yet", "مفيش مصادر هنا لسه")}</h2>
                <p>{t("Add files or scan the folders you filled in Windows.", "أضف ملفات أو افحص الفولدرات اللي مليتها من Windows.")}</p>
              </div>}
              {documents?.items.map(item => <button type="button" className="source-row" key={item.document_id}
                onClick={() => openDetails(item.document_id)}>
                <strong dir="auto">{item.display_name}</strong><span className="tag">{label(item.status)}</span>
                <span className="muted" dir="auto">{item.relative_path}</span>
              </button>)}
              {documents?.next_cursor && <button type="button" className="button" disabled={busy} onClick={loadMore}>
                {t("Load more", "اعرض المزيد")}</button>}
            </div>}
        </div>
      </div>}
    {detail && <DocumentCard key={detail.document_id} detail={detail} folders={folders} onEvidence={onEvidence}
      onClose={() => setDetail(undefined)} onReview={onReview} />}
  </section>;
}

function DocumentCard({ detail, folders, onEvidence, onClose, onReview }: {
  detail: DocumentDetails; folders: Folder[]; onEvidence: (id: string) => void; onClose: () => void; onReview: () => void;
}) {
  const t = useText();
  const [folder, setFolder] = useState(detail.folder_id);
  const [name, setName] = useState(detail.display_name);
  const [privacy, setPrivacy] = useState(detail.distribution);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  const propose = async (operation: string, more: Record<string, string> = {}) => {
    setWorking(true); setError("");
    try {
      await request("/changes", "POST", { operation, values: { document_id: detail.document_id, ...more } });
      setNotice(t("Proposal saved for review.", "المقترح اتحفظ للمراجعة."));
    } catch (problem) { setError(errorText(problem)); }
    finally { setWorking(false); }
  };
  const reprocess = async (revisionId: string) => {
    try {
      await request("/maintenance/reprocess", "POST", { document_revision_id: revisionId });
      setNotice(t("Reprocessing queued. Check Settings for progress.", "إعادة القراءة في الطابور. تابعها من الإعدادات."));
    } catch (problem) { setError(errorText(problem)); }
  };
  return <section className="card stack" aria-labelledby="document-details">
    <div className="section-heading">
      <div><h2 id="document-details" dir="auto">{detail.display_name}</h2><p dir="auto">{detail.relative_path}</p></div>
      <button type="button" className="button" onClick={onClose}>{t("Close details", "أغلق التفاصيل")}</button>
    </div>
    {detail.relationships?.length ? <details>
      <summary>{t("Related sources", "الملفات المرتبطة")}</summary>
      <ul className="compact-list">{detail.relationships.map(item => <li key={item.document_id + item.relation}>
        <bdi>{item.display_name}</bdi> <span className="tag">{label(item.relation)}</span>
        <p className="muted">{item.note}</p>
      </li>)}</ul>
    </details> : null}
    <details><summary>{t("Propose a change", "اقترح تغيير")}</summary>
      <div className="stack">
        <div className="inline-form">
          <label>{t("Name", "الاسم")}<input value={name} onChange={event => setName(event.target.value)} /></label>
          <label>{t("Folder", "الفولدر")}<select value={folder} onChange={event => setFolder(event.target.value)}>
            {folders.map(item => <option key={item.folder_id} value={item.folder_id}>
              {item.relative_path || t("Sources", "المصادر")}</option>)}</select></label>
          <button className="button" type="button" disabled={working || !name.trim()}
            onClick={() => void propose("move", { folder_id: folder, name })}>{t("Propose move or rename", "اقترح النقل أو تغيير الاسم")}</button>
        </div>
        <div className="inline-form">
          <label>{t("Distribution", "سياسة المشاركة")}<select value={privacy} onChange={event => setPrivacy(event.target.value)}>
            {["normal", "restricted", "blocked"].map(item => <option key={item}>{item}</option>)}
          </select></label>
          <button className="button" type="button" disabled={working || detail.distribution === privacy}
            onClick={() => void propose("distribution", { distribution: privacy })}>{t("Propose privacy change", "اقترح تغيير الخصوصية")}</button>
          <button className="button" type="button" disabled={working}
            onClick={() => void propose("archive")}>{t("Propose archive", "اقترح الأرشفة")}</button>
        </div>
      </div>
    </details>
    {detail.revisions.map((revision, index) => <details key={revision.parse_run_id ?? revision.document_revision_id} open={index === 0}>
      <summary><bdi>{revision.original_path}</bdi> · {label(revision.status ?? "queued")} · {revision.coverage.expected ?? 0} {t("units", "وحدة")}</summary>
      <div className="actions">
        {detail.distribution !== "blocked" && <a className="button" download
          href={demoSourceUrl(revision.samples?.map(x => x.excerpt).join("\n\n") || detail.display_name)}>
          {t("Download original", "نزّل الأصل")}</a>}
        <button type="button" className="button" onClick={() => void reprocess(revision.document_revision_id)}>{t("Reprocess", "أعد القراءة")}</button>
        <button type="button" className="button" disabled={working} onClick={() => void propose("restore", {
          document_revision_id: revision.document_revision_id,
        })}>{t("Propose this revision", "اقترح اعتماد النسخة")}</button>
      </div>
      {!!revision.warnings?.length && <ul className="compact-list">{revision.warnings.map(item =>
        <li key={item.locator}>{item.locator} · {label(item.warning)}</li>)}</ul>}
      <ul className="compact-list">{revision.samples?.map(item => <li key={item.evidence_id}>
        <button className="text-button" type="button" onClick={() => onEvidence(item.evidence_id)} dir="auto">
          {item.locator} · {item.excerpt}</button></li>)}</ul>
    </details>)}
    {notice && <p role="status">{notice} <button className="text-button" type="button" onClick={onReview}>{t("Open review", "افتح المراجعة")}</button></p>}
    {error && <p role="alert" className="alert">{error}</p>}
  </section>;
}

function KnowledgeView({ version, onEvidence }: { version: number; onEvidence: (id: string) => void }) {
  const t = useText();
  const [knowledge, setKnowledge] = useState<Knowledge>();
  const [master, setMaster] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    request<Knowledge>("/knowledge", "GET", undefined, controller.signal).then(setKnowledge,
      (problem: unknown) => { if (!controller.signal.aborted) setError(errorText(problem)); });
    return () => controller.abort();
  }, [version]);
  const loadMaster = async (id: string) => {
    try { setMaster((await request<{ markdown: string }>(`/knowledge/${id}`)).markdown); }
    catch (problem) { setError(errorText(problem)); }
  };
  const rebuild = async () => {
    try {
      await request("/maintenance/rebuild", "POST", {});
      setNotice(t("Rebuild queued. Check Settings for progress.", "إعادة البناء في الطابور. تابعها من الإعدادات."));
    } catch (problem) { setError(errorText(problem)); }
  };
  return <div className="card stack">
    <div className="section-heading"><h2>{t("Approved facts", "الحقائق المعتمدة")}</h2>
      <button className="button" type="button" onClick={() => void rebuild()}>{t("Rebuild summaries", "أعد بناء الملخصات")}</button></div>
    {error && <p className="alert" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {!!knowledge?.facts.length ? knowledge.facts.map(fact => <button type="button" className="source-row"
      key={fact.fact_revision_id} onClick={() => onEvidence(fact.evidence_id)}>
      <strong dir="auto">{fact.fact_key}</strong><bdi>{fact.value} {fact.unit}</bdi>
      <span className="muted" dir="auto">{fact.scope_key} · {fact.period} · {fact.effective_date} · {fact.locator_json}</span>
    </button>) : <p>{t("No approved facts yet. Add and review a fact in Review.", "مفيش حقائق معتمدة لسه. أضف حقيقة واعتمدها من المراجعة.")}</p>}
    <h3>{t("Knowledge summaries", "ملخصات المعرفة")}</h3>
    <div className="actions">{knowledge?.masters.map(item => <button className="button" type="button"
      key={item.master_id} onClick={() => void loadMaster(item.master_id)}>{item.category_id}</button>)}</div>
    {master && <pre className="master-preview" dir="auto">{master}</pre>}
  </div>;
}

