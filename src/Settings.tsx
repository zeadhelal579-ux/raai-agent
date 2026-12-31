// Controls local model validation, language, durable jobs and backups.
import { useEffect, useRef, useState } from "react";
import { errorText, isTerminal, label, request, trackJob } from "./api";
import type { Backup, Job, Language, ModelProfile, Page, Preferences, Workspace } from "./api";
import { useText } from "./locale";

interface Props { preferences?: Preferences; workspace?: Workspace; onChanged: () => void; onSignOut: () => void }

export default function Settings({ preferences, workspace, onChanged, onSignOut }: Props) {
  const t = useText();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [backups, setBackups] = useState<Backup[]>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [jobCursor, setJobCursor] = useState<string | null>(null);
  const cancellation = useRef(new AbortController());

  useEffect(() => {
    const controller = cancellation.current;
    const tick = async () => {
      try {
        const [jobPage, backupPage] = await Promise.all([
          request<Page<Job>>("/jobs?limit=25", "GET", undefined, controller.signal),
          request<Page<Backup>>("/backups", "GET", undefined, controller.signal),
        ]);
        setJobs(current => [...jobPage.items, ...current.filter(item =>
          !jobPage.items.some(next => next.job_id === item.job_id)).slice(0, Math.max(0, current.length - 25))]);
        setJobCursor(current => current ?? jobPage.next_cursor);
        setBackups(backupPage.items);
      } catch (problem) { if (!controller.signal.aborted) setError(errorText(problem)); }
    };
    void tick();
    const timer = window.setInterval(() => { if (!document.hidden) void tick(); }, 3500);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, []);
  const operation = async (run: () => Promise<void>) => {
    setError(""); setMessage(""); setBusy(true);
    try { await run(); onChanged(); }
    catch (problem) { setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  const update = (field: "ui_language" | "output_language", value: Language) => void operation(async () => {
    await request("/settings", "PATCH", { [field]: value });
  });
  const jobAction = (job: Job) => void operation(async () => {
    const action = isTerminal(job.state) ? "retry" : "cancel";
    await request(`/jobs/${job.job_id}/${action}`, "POST", {});
    setMessage(t("Job updated.", "الشغلانة اتحدّثت."));
  });
  const moreJobs = () => void operation(async () => {
    if (!jobCursor) return;
    const more = await request<Page<Job>>(`/jobs?limit=25&cursor=${jobCursor}`);
    setJobs(items => [...items, ...more.items]);
    setJobCursor(more.next_cursor);
  });

  return <section className="page stack" aria-labelledby="settings-heading">
    <div className="section-heading"><div><h1 id="settings-heading">{t("Settings", "الإعدادات")}</h1>
      <p>{t("Local runtime, language, backups and background work.", "التشغيل المحلي واللغة والنسخ الاحتياطية والشغل في الخلفية.")}</p></div>
      <button type="button" className="button" onClick={onSignOut}>{t("Sign out", "سجّل الخروج")}</button>
    </div>
    {error && <p className="alert" role="alert">{error}</p>}
    {message && <p className="status-message" role="status">{message}</p>}
    <section className="card stack">
      <h2>{t("Workspace", "مساحة العمل")}</h2>
      <p className="path" dir="ltr">{preferences?.workspace_root}</p>
      <dl className="metadata">
        <dt>{t("Worker", "العامل")}</dt><dd>{label(workspace?.worker_status ?? "checking")}</dd>
        <dt>{t("Knowledge version", "نسخة المعرفة")}</dt><dd dir="ltr" className="monospace">{workspace?.active_snapshot_id}</dd>
        <dt>{t("OCR", "قراءة الصور")}</dt><dd>{preferences?.ocr_installed ? t("Available", "متاح") : t("Tesseract not installed", "Tesseract غير مثبّت")}</dd>
        <dt>{t("Import limits", "حدود الاستيراد")}</dt><dd><bdi dir="ltr">{preferences?.max_file_mib} MiB / {preferences?.max_batch_mib} MiB</bdi></dd>
      </dl>
    </section>
    {preferences && <ModelSettings key={JSON.stringify(preferences.profile)} profile={preferences.profile} onChanged={onChanged} />}
    {preferences && <section className="card stack"><h2>{t("Language", "اللغة")}</h2>
      <div className="field-grid">
        <label>{t("Interface language", "لغة الواجهة")}<select value={preferences.ui_language} disabled={busy}
          onChange={event => update("ui_language", event.target.value as Language)}>
          <option value="en">English</option><option value="ar">العربية</option>
        </select></label>
        <label>{t("Default answer language", "لغة الإجابة الافتراضية")}<select value={preferences.output_language} disabled={busy}
          onChange={event => update("output_language", event.target.value as Language)}>
          <option value="en">English</option><option value="ar">العربية</option>
        </select></label>
      </div></section>}
    <section className="card stack">
      <div className="section-heading"><h2>{t("Backups", "النسخ الاحتياطية")}</h2>
        <button type="button" className="button" disabled={busy} onClick={() => void operation(async () => {
          await request("/backups", "POST", {}); setMessage(t("Backup queued.", "النسخة الاحتياطية في الطابور."));
        })}>{t("Create backup", "أنشئ نسخة")}</button></div>
      {!backups.length && <p>{t("No backup has been created yet.", "لسه مفيش نسخة احتياطية.")}</p>}
      <ul className="compact-list">{backups.map(item => <li key={item.backup_id}>
        <time>{new Date(item.created_at).toLocaleString()}</time> <span className="tag">{label(item.state)}</span>
        <bdi className="monospace"> backups/{item.backup_id}</bdi>
      </li>)}</ul>
    </section>
    <section className="card stack"><h2>{t("Background jobs", "شغل الخلفية")}</h2>
      {!jobs.length && <p>{t("No jobs have run yet.", "لسه مفيش شغلانات.")}</p>}
      <ul className="compact-list">{jobs.map(item => <li key={item.job_id} className="job-list-row">
        <strong>{label(item.job_type)}</strong><span className="tag">{label(item.state)}</span>
        <span>{label(item.error_code ?? item.stage)}</span>
        {item.state !== "completed" && <button className="button" type="button" disabled={busy}
          onClick={() => jobAction(item)}>{isTerminal(item.state) ? t("Retry", "أعد المحاولة") : t("Stop", "أوقف")}</button>}
      </li>)}</ul>
      {jobCursor && <button type="button" className="button" disabled={busy} onClick={moreJobs}>{t("Older jobs", "شغلانات أقدم")}</button>}
    </section>
  </section>;
}

function ModelSettings({ profile, onChanged }: { profile: ModelProfile; onChanged: () => void }) {
  const t = useText();
  const [draft, setDraft] = useState(profile);
  const [verified, setVerified] = useState<string>();
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const controller = useRef(new AbortController());
  useEffect(() => () => controller.current.abort(), []);
  const field = <K extends keyof ModelProfile>(key: K, value: ModelProfile[K]) => {
    setVerified(undefined); setStatus("");
    setDraft(current => ({ ...current, [key]: value,
      model_digest: key === "model_tag" || key === "runtime_base_url" ? "" : current.model_digest }));
  };
  const test = async () => {
    setError(""); setStatus(t("Queued model test", "اختبار الموديل في الطابور")); setBusy(true);
    try {
      const started = await request<{ job_id: string }>("/settings/model-test", "POST", draft);
      const job = await trackJob(started.job_id, controller.current.signal, item => setStatus(label(item.stage)));
      if (job.state !== "completed" || !job.model?.model_digest) throw new Error(label(job.error_code ?? job.state));
      setVerified(job.job_id);
      setStatus(t("Simulated model check completed.", "تمت محاكاة اختبار الموديل."));
    } catch (problem) { if (!controller.current.signal.aborted) setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  const save = async () => {
    setError(""); setBusy(true);
    try {
      await request("/settings", "PATCH", { profile: draft, model_test_job_id: verified });
      setStatus(t("Model settings saved.", "إعدادات الموديل اتحفظت.")); onChanged();
    } catch (problem) { setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  return <section className="card stack">
    <h2>{t("Local model settings (demo)", "إعدادات الموديل المحلي (عرض)")}</h2>
    <div className="field-grid">
      <label>{t("Ollama address", "عنوان Ollama")}<input type="url" dir="ltr" disabled={busy}
        value={draft.runtime_base_url} onChange={event => field("runtime_base_url", event.target.value)} /></label>
      <label>{t("Installed model tag", "اسم الموديل المثبّت")}<input dir="ltr" disabled={busy}
        value={draft.model_tag} onChange={event => field("model_tag", event.target.value)} /></label>
      <label>{t("Context tokens", "حجم السياق")}<input type="number" min={2048} max={32768} disabled={busy}
        value={draft.context_tokens || ""} onChange={event => field("context_tokens", Number(event.target.value))} /></label>
      <label>{t("Timeout in seconds", "مهلة الرد بالثواني")}<input type="number" min={5} max={1800} disabled={busy}
        value={draft.model_timeout_seconds || ""} onChange={event => field("model_timeout_seconds", Number(event.target.value))} /></label>
    </div>
    <label className="check"><input type="checkbox" disabled={busy} checked={draft.thinking_mode}
      onChange={event => field("thinking_mode", event.target.checked)} />{t("Enable thinking", "شغّل التفكير")}</label>
    {profile.model_digest && <p className="monospace" dir="ltr">{profile.model_digest}</p>}
    {error && <p className="alert" role="alert">{error}</p>}
    {status && <p role="status">{status}</p>}
    <div className="actions">
      <button type="button" className="button" disabled={busy || !draft.model_tag.trim()} onClick={() => void test()}>
        {t("Test model", "اختبر الموديل")}</button>
      <button type="button" className="button primary" disabled={!verified || busy} onClick={() => void save()}>{t("Save model", "احفظ الموديل")}</button>
    </div>
  </section>;
}

