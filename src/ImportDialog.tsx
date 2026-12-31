// Stages explicit uploads into owner-selected folders and tracks each file's reading status.
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { errorText, label, request, trackJob } from "./api";
import type { Batch, DocumentRow, Folder, Page } from "./api";
import { useText } from "./locale";

interface Props { onClose: () => void; onChanged: () => void; onReview: () => void }

export default function ImportDialog({ onClose, onChanged, onReview }: Props) {
  const t = useText();
  const dialog = useRef<HTMLDialogElement>(null);
  const controller = useRef(new AbortController());
  const [files, setFiles] = useState<File[]>([]);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [folder, setFolder] = useState("");
  const [lineage, setLineage] = useState("");
  const [newFolder, setNewFolder] = useState("");
  const [published, setPublished] = useState("");
  const [retainSections, setRetainSections] = useState(false);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState("");
  const [batch, setBatch] = useState<Batch>();
  const [busy, setBusy] = useState(false);
  const [suggestion, setSuggestion] = useState<{ relative_path: string; matched_term: string }>();
  const candidateName = files.length === 1 ? files[0].name : "";

  useEffect(() => {
    const element = dialog.current;
    const opener = document.activeElement;
    const signal = controller.current.signal;
    element?.showModal();
    void Promise.all([
      request<Page<Folder>>("/folders", "GET", undefined, signal),
      request<Page<DocumentRow>>("/documents?limit=100", "GET", undefined, signal),
    ]).then(([foldersPage, documentPage]) => {
      setFolders(foldersPage.items);
      setFolder(foldersPage.items[0]?.folder_id ?? "");
      setDocuments(documentPage.items);
    }, (problem: unknown) => { if (!signal.aborted) setError(errorText(problem)); });
    return () => {
      controller.current.abort();
      element?.close();
      if (opener instanceof HTMLElement) opener.focus();
    };
  }, []);

  useEffect(() => {
    setSuggestion(undefined);
    if (!candidateName) return;
    const scan = new AbortController();
    request<{ suggestion: { relative_path: string; matched_term: string } | null }>(
      "/folder-suggestion?filename=" + encodeURIComponent(candidateName), "GET", undefined, scan.signal
    ).then(result => setSuggestion(result.suggestion ?? undefined), (problem: unknown) => {
      if (!scan.signal.aborted) setError(errorText(problem));
    });
    return () => scan.abort();
  }, [candidateName]);

  const addFolder = async () => {
    try {
      const created = await request<Folder>("/folders", "POST", { parent_id: folder, name: newFolder });
      setFolders(items => [...items, created]);
      setFolder(created.folder_id);
      setNewFolder("");
      setError("");
    } catch (problem) { setError(errorText(problem)); }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!files.length || !folder) return;
    setError(""); setBusy(true);
    try {
      const form = new FormData();
      for (const file of files) form.append("files", file);
      form.append("manifest", JSON.stringify({ files: files.map(file => ({
        folder_id: folder, relative_name: file.webkitRelativePath || file.name, document_id: lineage || null,
        source_published_at: published || null,
        retain_missing_sections: !!lineage && retainSections,
      })) }));
      const pending = await request<Batch>("/imports", "POST", form);
      setBatch({ ...pending, items: [], state: "queued" });
      const job = await trackJob(pending.job_id, controller.current.signal, next => setProgress(label(next.stage)));
      setBatch(await request<Batch>(`/imports/${pending.batch_id}`));
      if (job.error_code) setError(label(job.error_code));
      onChanged();
    } catch (problem) { if (!controller.current.signal.aborted) setError(errorText(problem)); }
    finally { setBusy(false); }
  };

  return <dialog ref={dialog} className="modal" aria-labelledby="import-title" onCancel={event => {
    event.preventDefault(); onClose();
  }}>
    <header className="dialog-header"><h2 id="import-title">{t("Add files", "أضف ملفات")}</h2>
      <button type="button" className="icon-button" aria-label={t("Close import", "أغلق الاستيراد")} onClick={onClose}>×</button>
    </header>
    <form className="stack" onSubmit={submit}>
      <label>{t("Destination folder", "فولدر الوجهة")}<select value={folder}
        onChange={event => setFolder(event.target.value)} disabled={busy}>
        {folders.map(item => <option key={item.folder_id} value={item.folder_id}>
          {item.relative_path || t("Sources", "المصادر")}</option>)}
      </select></label>
      <div className="inline-form">
        <label>{t("New subfolder", "فولدر فرعي جديد")}<input value={newFolder}
          onChange={event => setNewFolder(event.target.value)} disabled={busy} /></label>
        <button type="button" className="button" onClick={() => void addFolder()} disabled={!newFolder.trim() || busy}>
          {t("Create", "أنشئ")}
        </button>
      </div>
      <label className="upload" onDragOver={event => event.preventDefault()} onDrop={event => {
        event.preventDefault();
        if (!busy) setFiles(Array.from(event.dataTransfer.files));
      }}>{t("Choose or drop files", "اختار الملفات أو اسحبها")}
        <input type="file" multiple disabled={busy} onChange={event => {
          setFiles(Array.from(event.target.files ?? [])); setBatch(undefined); setLineage("");
        }} />
      </label>
      {suggestion && folders.some(item => item.relative_path === suggestion.relative_path) &&
        <div className="actions">
          <span className="muted">{t("Suggested folder", "الفولدر المقترح")} <bdi>{suggestion.relative_path}</bdi></span>
          <button type="button" className="button" disabled={busy} onClick={() => {
            const proposed = folders.find(item => item.relative_path === suggestion.relative_path);
            if (proposed) setFolder(proposed.folder_id);
          }}>{t("Use suggested folder", "استخدم الفولدر المقترح")}</button>
        </div>}
      {files.length === 1 && <label>{t("Import as", "طريقة الاستيراد")}
        <select value={lineage} disabled={busy} onChange={event => setLineage(event.target.value)}>
          <option value="">{t("New document", "ملف جديد")}</option>
          {documents.map(doc => <option key={doc.document_id} value={doc.document_id}>{doc.relative_path}</option>)}
        </select></label>}
      {files.length === 1 && <label>{t("Source publication date (if known)", "تاريخ نشر المصدر لو معروف")}
        <input type="date" value={published} onChange={event => setPublished(event.target.value)} disabled={busy} />
      </label>}
      {lineage && /\.(docx|md)$/i.test(candidateName) && <label className="check">
        <input type="checkbox" checked={retainSections} disabled={busy}
          onChange={event => setRetainSections(event.target.checked)} />
        {t("Keep approved sections missing from this revision", "احتفظ بالأقسام المعتمدة غير الموجودة في النسخة دي")}
      </label>}
      {!!files.length && !batch && <ul className="compact-list">{files.map((file, position) =>
        <li key={position} dir="auto">{file.webkitRelativePath || file.name} <small>{Math.ceil(file.size / 1024)} KB</small></li>)}</ul>}
      {error && <p className="alert" role="alert">{error}</p>}
      {busy && <p role="status">{progress || t("Preparing files…", "جاري تجهيز الملفات…")}</p>}
      {batch && !busy && <ul className="compact-list">{batch.items.map(item =>
        <li key={item.item_id} dir="auto">{item.relative_path} <strong>{label(item.warning ?? item.state)}</strong></li>)}</ul>}
      <div className="actions">
        <button className="button primary" disabled={!files.length || !folder || busy || !!batch}>{t("Import files", "استورد الملفات")}</button>
        {batch && !busy && <button type="button" className="button" onClick={onReview}>{t("Open review", "افتح المراجعة")}</button>}
      </div>
    </form>
  </dialog>;
}

