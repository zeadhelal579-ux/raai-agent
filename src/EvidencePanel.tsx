// Opens citations with their exact location, original excerpt and safe preview.
import { useEffect, useRef, useState } from "react";
import { errorText, label, request } from "./api";
import type { Evidence } from "./api";
import { useText } from "./locale";

interface Props { evidenceId: string; onClose: () => void }

export default function EvidencePanel({ evidenceId, onClose }: Props) {
  const t = useText();
  const dialog = useRef<HTMLDialogElement>(null);
  const [source, setSource] = useState<Evidence>();
  const [error, setError] = useState("");
  const [preview, setPreview] = useState(false);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    const element = dialog.current;
    const opener = document.activeElement;
    element?.showModal();
    return () => { element?.close(); if (opener instanceof HTMLElement) opener.focus(); };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    request<Evidence>(`/evidence/${evidenceId}`, "GET", undefined, controller.signal)
      .then(setSource, (problem: unknown) => { if (!controller.signal.aborted) setError(errorText(problem)); });
    return () => controller.abort();
  }, [evidenceId]);
  return <dialog className="drawer" ref={dialog} aria-labelledby="evidence-title" onCancel={event => {
    event.preventDefault(); onClose();
  }}>
    <header className="dialog-header">
      <h2 id="evidence-title">{t("Source evidence", "دليل المصدر")}</h2>
      <button type="button" className="icon-button" aria-label={t("Close evidence", "أغلق الدليل")} onClick={onClose}>×</button>
    </header>
    {error && <p role="alert" className="alert">{error}</p>}
    {!source && !error && <p role="status">{t("Opening source…", "جاري فتح المصدر…")}</p>}
    {source && <>
      <h3 dir="auto">{source.source_name}</h3>
      <p className="tag" dir="auto">{source.locator}</p>
      <p className="muted">{t("Original excerpt", "المقتطف الأصلي")}</p>
      <blockquote dir="auto">{source.excerpt}</blockquote>
      <dl className="metadata">
        <dt>{t("Reading status", "حالة القراءة")}</dt><dd>{label(source.warning ?? source.unit_state)}</dd>
        {source.source_published_at && <><dt>{t("Published", "تاريخ النشر")}</dt><dd dir="ltr">{source.source_published_at}</dd></>}
        {source.observed_at && <><dt>{t("Imported", "تاريخ الاستيراد")}</dt><dd dir="ltr">{new Date(source.observed_at).toLocaleString()}</dd></>}
        <dt>{t("Revision", "الإصدار")}</dt><dd className="monospace" dir="ltr">{source.document_revision_id ?? source.evidence_id}</dd>
        {source.typed_data.formula && <><dt>{t("Formula", "الصيغة")}</dt><dd dir="ltr">{source.typed_data.formula}</dd></>}
      </dl>
      <div className="actions">
        <button type="button" className="button" onClick={() => {
          void navigator.clipboard.writeText(source.evidence_id).then(() => setCopied(true),
            () => setError(t("Clipboard unavailable.", "الحافظة غير متاحة.")));
        }}>{copied ? t("Copied evidence ID", "اتنسخ معرّف الدليل") : t("Copy evidence ID", "انسخ معرّف الدليل")}</button>
        {source.kind === "pdf" && <button type="button" className="button" onClick={() => setPreview(!preview)}>
          {preview ? t("Hide page", "أخفِ الصفحة") : t("View PDF page", "اعرض صفحة PDF")}</button>}
        {source.document_id && <a className="button" download
          href={`/api/v1/documents/${source.document_id}/download?revision_id=${source.document_revision_id}`}>
          {t("Download original", "نزّل الأصل")}</a>}
      </div>
      {preview && <img className="source-image" src={source.preview_url + "?image=true"} alt={source.locator}
        onError={() => { setPreview(false); setError(t("Page preview unavailable.", "صورة الصفحة غير متاحة.")); }} />}
    </>}
  </dialog>;
}

