// Shows proposals and publishes only the changes explicitly accepted by the owner.
import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ApiError, errorText, label, request } from "./api";
import type { Change, Evidence, Page, Workspace } from "./api";
import { useText } from "./locale";

interface Props { version: number; workspace?: Workspace; onEvidence: (id: string) => void; onChanged: () => void }

export default function Review({ version, workspace, onEvidence, onChanged }: Props) {
  const t = useText();
  const [changes, setChanges] = useState<Page<Change>>();
  const [mode, setMode] = useState("pending");
  const [confirmed, setConfirmed] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [stale, setStale] = useState<string>();
  const query = mode === "history" ? "/changes?status=applied" : "/changes?status=pending";

  useEffect(() => {
    const control = new AbortController();
    request<Page<Change>>(query, "GET", undefined, control.signal).then(setChanges,
      (problem: unknown) => { if (!control.signal.aborted) setError(errorText(problem)); });
    return () => control.abort();
  }, [version, query]);

  const submit = async (action: () => Promise<void>, current?: string) => {
    setError(""); setNotice(""); setBusy(true);
    try { await action(); onChanged(); }
    catch (problem) {
      if (problem instanceof ApiError && problem.code === "STALE_BASE") setStale(current);
      setError(errorText(problem));
    } finally { setBusy(false); }
  };
  const decide = (change: Change, item: Change["items"][number], decision: string) => void submit(async () => {
    await request(`/changes/${change.change_set_id}/items/${item.item_id}`, "PATCH",
      { decision, expected_row_version: item.row_version });
    setConfirmed(undefined);
  }, change.change_set_id);
  const apply = (change: Change) => void submit(async () => {
    await request(`/changes/${change.change_set_id}/apply`, "POST", {
      selected_ids: change.items.filter(item => item.decision === "approve" && !item.applied).map(item => item.item_id),
      expected_snapshot_id: workspace?.active_snapshot_id ?? change.base_snapshot_id, plan_version: change.plan_version,
    });
    setConfirmed(undefined);
    setNotice(t("Changes published to a new knowledge version.", "التغييرات اتنشرت في نسخة معرفة جديدة."));
  }, change.change_set_id);
  const approveParsed = (change: Change, items: Change["items"]) => void submit(async () => {
    await request(`/changes/${change.change_set_id}/approve-selection`, "POST", {
      item_versions: Object.fromEntries(items.map(item => [item.item_id, item.row_version])),
      expected_snapshot_id: change.base_snapshot_id,
      plan_version: change.plan_version,
    });
    setConfirmed(undefined);
    setNotice(t("Read files selected for review. Check the selection before publishing.",
      "اتحددّت الملفات المقروءة للمراجعة. راجع التحديد قبل النشر."));
  }, change.change_set_id);
  const rebase = (id: string) => void submit(async () => {
    await request(`/changes/${id}/rebase`, "POST", {});
    setConfirmed(undefined); setStale(undefined);
    setNotice(t("Review the refreshed proposal and reselect your items.", "راجع المقترح بعد تحديثه وحدد البنود من جديد."));
  });
  const undo = (id: string) => void submit(async () => {
    await request("/changes", "POST", { operation: "undo", values: { change_set_id: id } });
    setMode("pending");
    setNotice(t("Undo proposal created.", "مقترح التراجع اتعمل."));
  });
  const loadMore = async () => {
    if (!changes?.next_cursor) return;
    try {
      const next = await request<Page<Change>>(query + "&cursor=" + changes.next_cursor);
      setChanges({ items: [...changes.items, ...next.items], next_cursor: next.next_cursor });
    } catch (problem) { setError(errorText(problem)); }
  };

  const visible = (changes?.items ?? []).filter(change => {
    if (mode === "facts") return change.items.some(item => item.entity === "fact");
    if (mode === "conflicts") return change.items.some(item => item.entity === "fact" &&
      item.before.value !== undefined && item.before.value !== item.after.value);
    if (mode === "files") return change.items.some(item => item.entity !== "fact");
    return true;
  });
  return <section className="page stack" aria-labelledby="review-heading">
    <div className="section-heading"><div><h1 id="review-heading">{t("Review changes", "راجع التغييرات")}</h1>
      <p>{t("Compare proposals before publishing a new knowledge version.", "قارن المقترحات قبل ما تنشر نسخة معرفة جديدة.")}</p></div></div>
    <div className="tabs">{([
      ["pending", "Pending", "قيد المراجعة"], ["files", "Files", "الملفات"], ["facts", "Facts", "الحقائق"],
      ["conflicts", "Conflicts", "التعارضات"], ["history", "History", "السجل"],
    ] as const).map(([key, en, ar]) => <button type="button" key={key} aria-pressed={mode === key}
      onClick={() => setMode(key)}>{t(en, ar)}</button>)}</div>
    {error && <p className="alert" role="alert">{error}</p>}
    {notice && <p className="status-message" role="status">{notice}</p>}
    {!visible.length && <div className="empty-state">
      <h2>{t("No changes in this view", "مفيش تغييرات في العرض ده")}</h2>
      <p>{t("Imported files and proposed facts appear here for approval.", "الملفات المستوردة والحقائق المقترحة بتظهر هنا للاعتماد.")}</p>
    </div>}
    {visible.map(change => {
      const ready = change.items.filter(item => item.decision === "approve" && !item.applied);
      const parsed = change.items.filter(item => item.entity === "source" && !item.applied &&
        item.decision === "pending" && item.after.parse_status === "parsed");
      const isStale = stale === change.change_set_id || (change.status === "pending" && workspace &&
        change.base_snapshot_id !== workspace.active_snapshot_id);
      return <article className="card stack" key={change.change_set_id}>
        <div className="section-heading">
          <h2>{change.items[0]?.after.relative_path ? <bdi>{String(change.items[0].after.relative_path)}</bdi> :
            t("Knowledge proposal", "مقترح معرفة")}</h2>
          <span className="tag">{label(change.status)}</span>
        </div>
        {!isStale && parsed.length > 1 && <button className="button" type="button" disabled={busy}
          onClick={() => approveParsed(change, parsed)}>
          {t("Approve fully read files for review", "وافق مبدئيًا على الملفات المقروءة بالكامل")} ({parsed.length})
        </button>}
        {change.items.map(item => <div className="review-item stack" key={item.item_id}>
          <div className="diff">
            <DiffSide title={t("Before", "قبل")} value={item.before} onEvidence={onEvidence} />
            <DiffSide title={t("Proposed", "المقترح")} value={item.after} onEvidence={onEvidence} />
          </div>
          {typeof item.after.replacement_revision === "string" && <p>
            {t("Archive this version once the covering source is published.", "أرشف النسخة دي بعد نشر المصدر الأشمل.")}
          </p>}
          {typeof item.after.parse_run_id === "string" && typeof item.after.document_id === "string" &&
            <SourceSamples documentId={item.after.document_id} revisionId={item.after.parse_run_id} onEvidence={onEvidence} />}
          {typeof item.before.parse_run_id === "string" && typeof item.after.parse_run_id === "string" &&
            <RevisionDiff changeId={change.change_set_id} itemId={item.item_id} />}
          {item.entity === "fact" && item.before.value !== undefined && item.before.value !== item.after.value &&
            <p className="alert">{t("Conflicting values for the same fact and scope. Check both sources.", "فيه قيم متعارضة لنفس الحقيقة والنطاق. راجع المصدرين.")}</p>}
          {!item.applied && change.status === "pending" && <div className="actions">
            <button type="button" className="button" disabled={busy} aria-pressed={item.decision === "approve"}
              onClick={() => decide(change, item, "approve")}>{t("Approve", "وافق")}</button>
            <button type="button" className="button" disabled={busy} aria-pressed={item.decision === "defer"}
              onClick={() => decide(change, item, "defer")}>{t("Defer", "أجّل")}</button>
            <button type="button" className="button" disabled={busy} aria-pressed={item.decision === "reject"}
              onClick={() => decide(change, item, "reject")}>{t("Reject", "ارفض")}</button>
            {item.entity === "fact" && <FactForm initial={item.after} onEvidence={onEvidence}
              onSave={values => submit(async () => {
                await request(`/changes/${change.change_set_id}/items/${item.item_id}`, "PATCH",
                  { decision: "edit", expected_row_version: item.row_version, edit: values });
                setNotice(t("Edited fact approved for review.", "الحقيقة المعدّلة جاهزة للمراجعة."));
              }, change.change_set_id)} />}
          </div>}
        </div>)}
        {isStale && <button type="button" className="button" disabled={busy} onClick={() => rebase(change.change_set_id)}>
          {t("Refresh against current knowledge", "حدّث المقترح على المعرفة الحالية")}</button>}
        {!isStale && !!ready.length && change.status === "pending" && <div className="actions">
          {confirmed === change.change_set_id ?
            <button className="button primary" type="button" disabled={busy} onClick={() => apply(change)}>
              {t("Apply selected", "طبّق المحدد")} ({ready.length})</button> :
            <button className="button primary" type="button" onClick={() => setConfirmed(change.change_set_id)}>
              {t("Review selected", "راجع المحدد")} ({ready.length})</button>}
        </div>}
        {mode === "history" && workspace?.active_snapshot_id === change.applied_snapshot_id &&
          <button className="button" type="button" disabled={busy} onClick={() => undo(change.change_set_id)}>{t("Propose undo", "اقترح التراجع")}</button>}
      </article>;
    })}
    {changes?.next_cursor && <button type="button" className="button" onClick={() => void loadMore()}>{t("Load more", "اعرض المزيد")}</button>}
    <FactForm onEvidence={onEvidence} onSave={values => submit(async () => {
      await request("/changes", "POST", { operation: "edit_fact", values });
      setMode("facts"); setNotice(t("Fact proposal saved.", "مقترح الحقيقة اتحفظ."));
    })} />
  </section>;
}

function RevisionDiff({ changeId, itemId }: { changeId: string; itemId: string }) {
  const t = useText();
  const [diff, setDiff] = useState<{ lines: string[]; truncated: boolean }>();
  const [error, setError] = useState("");
  const load = async () => {
    try { setDiff(await request(`/changes/${changeId}/items/${itemId}/diff`)); }
    catch (problem) { setError(errorText(problem)); }
  };
  return <details onToggle={event => { if (event.currentTarget.open && !diff) void load(); }}>
    <summary>{t("Compare revision excerpts", "قارن مقتطفات النسختين")}</summary>
    {error && <p className="alert" role="alert">{error}</p>}
    {diff && <>
      {diff.truncated && <p className="muted">{t("Excerpt comparison. Open the source for the full version.",
        "المقارنة بتعرض مقتطفات. افتح المصدر لمراجعة النسخة كاملة.")}</p>}
      {diff.lines.length ? <pre className="master-preview" dir="ltr">{diff.lines.join("\n")}</pre> :
        <p>{t("The selected excerpts match.", "المقتطفات المختارة متطابقة.")}</p>}
    </>}
  </details>;
}

function DiffSide({ title, value, onEvidence }: {
  title: string; value: Record<string, unknown>; onEvidence: (id: string) => void;
}) {
  const t = useText();
  const fields = ["relative_path", "parse_status", "fact_key", "value", "unit", "scope_key", "period",
    "effective_date", "distribution", "document_revision_id"];
  const entries = fields.filter(key => typeof value[key] === "string");
  return <section><h3>{title}</h3>{entries.length ? <dl className="metadata">
    {entries.map(key => <div key={key}><dt>{label(key)}</dt><dd dir="auto">{String(value[key])}</dd></div>)}
  </dl> : <p>{t("No active revision or value", "مفيش إصدار أو قيمة حالية")}</p>}
    {Array.isArray(value.retained_sections) && value.retained_sections.length > 0 &&
      <p>{t("Retained sections", "الأقسام المحتفظ بها")} · <bdi>{value.retained_sections.join(" · ")}</bdi></p>}
    {typeof value.evidence_id === "string" && <button type="button" className="text-button"
      onClick={() => onEvidence(String(value.evidence_id))}>{t("Open evidence", "افتح الدليل")}</button>}
  </section>;
}

function SourceSamples({ documentId, revisionId, onEvidence }: {
  documentId: string; revisionId: string; onEvidence: (id: string) => void;
}) {
  const t = useText();
  const [samples, setSamples] = useState<Pick<Evidence, "evidence_id" | "locator" | "excerpt">[]>();
  const [error, setError] = useState("");
  const load = async () => {
    try {
      const result = await request<import("./api").DocumentDetails>(`/documents/${documentId}`);
      setSamples(result.revisions.find(revision => revision.parse_run_id === revisionId)?.samples ?? []);
    } catch (problem) { setError(errorText(problem)); }
  };
  return <details onToggle={event => { if (event.currentTarget.open && samples === undefined) void load(); }}>
    <summary>{t("Preview source evidence", "اعرض أدلة المصدر")}</summary>
    {error && <p className="alert" role="alert">{error}</p>}
    <ul className="compact-list">{samples?.slice(0, 8).map(item => <li key={item.evidence_id}>
      <button className="text-button" type="button" onClick={() => onEvidence(item.evidence_id)} dir="auto">
        {item.locator} · {item.excerpt}</button>
    </li>)}</ul>
  </details>;
}

function FactForm({ onSave, initial, onEvidence }: {
  onSave: (values: Record<string, string>) => void;
  initial?: Record<string, unknown>; onEvidence: (id: string) => void;
}) {
  const t = useText();
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(
    Object.entries(initial ?? {}).map(([key, value]) => [key, String(value)])));
  const [q, setQ] = useState("");
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [error, setError] = useState("");
  const fields = [
    ["fact_key", "Fact name", "اسم الحقيقة"], ["value", "Numeric value", "القيمة الرقمية"],
    ["unit", "Unit", "الوحدة"], ["scope_key", "Scope", "النطاق"], ["period", "Period", "الفترة"],
    ["effective_date", "Effective date", "تاريخ السريان"], ["category", "Category key", "مفتاح القسم"],
  ];
  const searchEvidence = async () => {
    try { setEvidence((await request<Page<Evidence>>("/search?query=" + encodeURIComponent(q))).items); setError(""); }
    catch (problem) { setError(errorText(problem)); }
  };
  const save = (event: FormEvent) => { event.preventDefault(); onSave(values); };
  return <details className={initial ? "" : "card"}>
    <summary>{initial ? t("Edit fact proposal", "عدّل مقترح الحقيقة") : t("Propose a numeric fact", "اقترح حقيقة رقمية")}</summary>
    <form className="stack fact-form" onSubmit={save}>
      <div className="field-grid">{fields.map(([key, en, ar]) => <label key={key}>{t(en, ar)}
        <input type={key === "effective_date" ? "date" : "text"} disabled={!!initial && ["fact_key", "scope_key"].includes(key)}
          value={values[key] ?? ""} required dir="auto" onChange={event =>
            setValues(data => ({ ...data, [key]: event.target.value }))} /></label>)}</div>
      <div className="inline-form"><label>{t("Find supporting evidence", "ابحث عن دليل داعم")}
        <input type="search" value={q} onChange={event => setQ(event.target.value)} /></label>
        <button type="button" className="button" disabled={!q.trim()} onClick={() => void searchEvidence()}>{t("Search", "ابحث")}</button></div>
      {error && <p className="alert" role="alert">{error}</p>}
      {evidence.map(item => <div className="inline-form" key={item.evidence_id}>
        <button className="text-button" type="button" onClick={() => onEvidence(item.evidence_id)} dir="auto">
          {item.source_name} · {item.locator}</button>
        <label className="check"><input type="radio" name="fact-evidence" checked={values.evidence_id === item.evidence_id}
          onChange={() => setValues(data => ({ ...data, evidence_id: item.evidence_id }))} />{t("Use evidence", "استخدم الدليل")}</label>
      </div>)}
      <label>{t("Evidence ID", "معرّف الدليل")}<input value={values.evidence_id ?? ""} required
        onChange={event => setValues(data => ({ ...data, evidence_id: event.target.value }))} /></label>
      <button className="button primary">{t("Save proposal", "احفظ المقترح")}</button>
    </form>
  </details>;
}

