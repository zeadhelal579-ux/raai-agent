// Displays persistent chats, requirements, evidence-grounded answers and exports.
import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import Markdown from "react-markdown";
import { errorText, isTerminal, label, request } from "./api";
import type { ChatDetails, Folder, Page, Preferences, Requirement, Result, Task, Workspace } from "./api";
import { useText } from "./locale";

interface Props {
  chatId?: string; preferences?: Preferences; workspace?: Workspace; initialAttachment?: string;
  onChatReady: (id: string, attachment?: string) => void;
  createChat: () => Promise<string>; onChanged: () => void; onEvidence: (id: string) => void; onImport: () => void;
}

export default function Chat({ chatId, preferences, workspace, createChat, onChanged, onEvidence,
  onImport, onChatReady, initialAttachment }: Props) {
  const t = useText();
  const [chat, setChat] = useState<ChatDetails>();
  const [message, setMessage] = useState("");
  const [manual, setManual] = useState(false);
  const [latest, setLatest] = useState(false);
  const [wordLimit, setWordLimit] = useState("");
  const [folder, setFolder] = useState("");
  const [asOf, setAsOf] = useState("");
  const [history, setHistory] = useState(false);
  const [answerLanguage, setAnswerLanguage] = useState<"en" | "ar" | "">("");
  const [folders, setFolders] = useState<Folder[]>([]);
  const [attachmentIds, setAttachmentIds] = useState<string[]>(initialAttachment ? [initialAttachment] : []);
  const [attachmentRole, setAttachmentRole] = useState("task_template");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [attaching, setAttaching] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const thread = useRef<HTMLDivElement>(null);
  const latestMessage = chat?.messages.at(-1)?.message_id;
  useEffect(() => {
    if (thread.current) thread.current.scrollTop = thread.current.scrollHeight;
  }, [latestMessage]);

  async function refresh(id = chatId, signal?: AbortSignal) {
    if (id) setChat(await request<ChatDetails>(`/chats/${id}`, "GET", undefined, signal));
  }

  useEffect(() => {
    input.current?.focus({ preventScroll: true });
    if (!chatId) return;
    const controller = new AbortController();
    let timer: number;
    const tick = async () => {
      let delay = 5500;
      try {
        const next = await request<ChatDetails>(`/chats/${chatId}`, "GET", undefined, controller.signal);
        setChat(current => current && current.messages.length > next.messages.length ?
          { ...next, messages: [...current.messages.slice(0, -next.messages.length), ...next.messages],
            next_cursor: current.next_cursor } : next);
        if (next.messages.some(message => message.task.job_status && !isTerminal(message.task.job_status.state)) ||
            next.attachments.some(item => item.status === "queued")) delay = 1300;
      } catch (problem) { if (!controller.signal.aborted) setError(errorText(problem)); }
      if (!controller.signal.aborted) timer = window.setTimeout(tick, document.hidden ? 7000 : delay);
    };
    void tick();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [chatId]);

  useEffect(() => {
    const controller = new AbortController();
    request<Page<Folder>>("/folders", "GET", undefined, controller.signal).then(
      result => setFolders(result.items), (problem: unknown) => {
        if (!controller.signal.aborted) setError(errorText(problem));
      });
    return () => controller.abort();
  }, []);

  const send = async (event: FormEvent) => {
    event.preventDefault();
    if (!message.trim() || sending) return;
    setSending(true); setError("");
    try {
      const id = chatId ?? await createChat();
      await request(`/chats/${id}/tasks`, "POST", {
        message: message.trim(), review_requirements: manual, attachment_ids: attachmentIds,
        output_language: answerLanguage || preferences?.output_language || "en",
        snapshot_id: latest ? workspace?.active_snapshot_id : undefined,
        word_limit: wordLimit ? Number(wordLimit) : undefined,
        scope: { folder_id: folder || null, as_of_date: asOf || null, historical: history || Boolean(asOf) },
      });
      setMessage(""); setAttachmentIds([]); setLatest(false);
      if (chatId) await refresh(id);
      else onChatReady(id);
      onChanged();
    } catch (problem) { setError(errorText(problem)); }
    finally { setSending(false); input.current?.focus({ preventScroll: true }); }
  };

  const attach = async (file: File) => {
    setError(""); setAttaching(true);
    try {
      const id = chatId ?? await createChat();
      const body = new FormData();
      body.append("file", file);
      body.append("role", attachmentRole);
      const added = await request<{ attachment_id: string }>(`/chats/${id}/attachments`, "POST", body);
      if (chatId) {
        setAttachmentIds(items => [...items, added.attachment_id]);
        await refresh(id);
      } else onChatReady(id, added.attachment_id);
      onChanged();
    } catch (problem) { setError(errorText(problem)); }
    finally { setAttaching(false); }
  };
  const loadOlder = async () => {
    if (!chatId || !chat?.next_cursor) return;
    try {
      const history = await request<ChatDetails>(`/chats/${chatId}?cursor=${chat.next_cursor}`);
      setChat({ ...chat, next_cursor: history.next_cursor, messages: [...history.messages, ...chat.messages] });
    } catch (problem) { setError(errorText(problem)); }
  };

  const [chatTitle, setChatTitle] = useState("");
  return <section className="chat-layout" aria-labelledby="chat-heading">
    {!chat?.messages.length && <div className="chat-intro">
      <div className="agent-glyph" aria-hidden="true"><span /><span /><span /></div>
      <h1 id="chat-heading">{t("Ask about RAAI", "اسأل عن راعي")}</h1>
      <p>{t("Ask a project question or attach an application template. Open the cited source as you read.",
        "اسأل عن المشروع أو ارفق نموذج تقديم. تقدر تفتح الدليل من نفس الرد.")}</p>
      {!workspace?.documents && <button type="button" className="button" onClick={onImport}>{t("Add project sources", "أضف مصادر المشروع")}</button>}
    </div>}
    {!!chat?.messages.length && <div className="chat-thread" ref={thread}>
      <div className="section-heading">
        <h1 id="chat-heading" dir="auto">{chat.title}</h1>
        <details><summary>{t("Chat options", "خيارات المحادثة")}</summary>
          <div className="inline-form">
            <label>{t("Chat title", "عنوان المحادثة")}<input value={chatTitle} placeholder={chat.title}
              onChange={event => setChatTitle(event.target.value)} /></label>
            <button type="button" className="button" disabled={!chatTitle.trim()} onClick={() => {
              void request(`/chats/${chatId}`, "PATCH", { title: chatTitle }).then(() => {
                setChatTitle(""); void refresh(); onChanged();
              }, (problem: unknown) => setError(errorText(problem)));
            }}>{t("Rename", "غيّر الاسم")}</button>
          </div>
        </details>
      </div>
      {chat.next_cursor && <button type="button" className="button" onClick={() => void loadOlder()}>{t("Older messages", "رسائل أقدم")}</button>}
      {chat.messages.map(entry => <article className="exchange" key={entry.message_id}>
        <p className="user-message" dir="auto">{entry.body}</p>
        <TaskView task={entry.task} onEvidence={onEvidence} onChanged={() => void refresh()} />
      </article>)}
    </div>}
    <form className="composer" onSubmit={send} ref={form}>
      {error && <p role="alert" className="alert">{error}</p>}
      {chat && workspace && chat.snapshot_id !== workspace.active_snapshot_id && <label className="check">
        <input type="checkbox" checked={latest} onChange={event => setLatest(event.target.checked)} />
        {t("Use latest knowledge", "استخدم أحدث نسخة معرفة")}</label>}
      {chat?.attachments.length ? <div className="attachment-list">{chat.attachments.map(item =>
        <label key={item.attachment_id} className="check">
          <input type="checkbox" disabled={!["parsed", "partial"].includes(item.status) &&
              !attachmentIds.includes(item.attachment_id)}
            checked={attachmentIds.includes(item.attachment_id)}
            onChange={event => setAttachmentIds(ids => event.target.checked ?
              [...ids, item.attachment_id] : ids.filter(id => id !== item.attachment_id))} />
          <bdi>{item.filename}</bdi> <small>{label(item.status)}</small>
        </label>)}</div> : null}
      <label className="composer__label">{t("Your message", "رسالتك")}
        <textarea ref={input} rows={3} dir="auto" maxLength={6000} value={message}
          placeholder={t("Ask the agent…", "اسأل الإيجنت…")} onChange={event => setMessage(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault(); form.current?.requestSubmit();
            }
          }} />
      </label>
      <div className="composer__actions">
        <label className="button attach-button">{attaching ? t("Attaching…", "جاري الإرفاق…") : t("Attach", "أرفق")}
          <input type="file" disabled={attaching} aria-label={t("Attach a file", "أرفق ملف")} onChange={event => {
            const file = event.target.files?.[0];
            if (file) void attach(file);
            event.target.value = "";
          }} /></label>
        <details className="composer-options">
          <summary>{t("Task options", "خيارات التاسك")}</summary>
          <div className="options-panel">
            <label className="check"><input type="checkbox" checked={manual} onChange={event => setManual(event.target.checked)} />
              {t("Review requirements first", "راجع البنود أولًا")}</label>
            <label>{t("Maximum words", "الحد الأقصى للكلمات")}<input type="number" min={1} max={5000}
              value={wordLimit} onChange={event => setWordLimit(event.target.value)} /></label>
            <label>{t("Source folder", "فولدر المصادر")}<select value={folder} onChange={event => setFolder(event.target.value)}>
              <option value="">{t("All approved sources", "كل المصادر المعتمدة")}</option>
              {folders.filter(item => item.relative_path).map(item =>
                <option key={item.folder_id} value={item.folder_id}>{item.relative_path}</option>)}</select></label>
            <label>{t("Attachment role", "نوع المرفق")}<select value={attachmentRole} onChange={event => setAttachmentRole(event.target.value)}>
              <option value="task_template">{t("Task template", "قالب التاسك")}</option>
              <option value="task_evidence">{t("Task evidence", "دليل للتاسك")}</option>
            </select></label>
            <label className="check"><input type="checkbox" checked={history}
              onChange={event => setHistory(event.target.checked)} />
              {t("Search current sources and archive", "ابحث في المصادر الحالية والأرشيف")}</label>
            <label>{t("Published by date", "نُشر لحد تاريخ")}<input type="date" value={asOf}
              onChange={event => setAsOf(event.target.value)} /></label>
            <label>{t("Answer language", "لغة الإجابة")}<select value={answerLanguage}
              onChange={event => setAnswerLanguage(event.target.value as "en" | "ar" | "")}>
              <option value="">{t("Use default", "استخدم الافتراضي")}</option>
              <option value="en">English</option><option value="ar">العربية</option>
            </select></label>
          </div>
        </details>
        <button className="button primary send" disabled={!message.trim() || sending || attaching ||
          attachmentIds.some(id => !chat?.attachments.some(item => item.attachment_id === id &&
            ["parsed", "partial"].includes(item.status)))}>{sending ? t("Sending…", "جاري الإرسال…") : t("Send", "أرسل")}</button>
      </div>
    </form>
  </section>;
}

function TaskView({ task, onEvidence, onChanged }: { task: Task; onEvidence: (id: string) => void; onChanged: () => void }) {
  const t = useText();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const job = task.job_status;
  const action = async (path: string) => {
    setBusy(true); setError("");
    try { await request(path, "POST", {}); onChanged(); }
    catch (problem) { setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  const guide = task.spec.writing_guide;
  return <div className="answer">
    {guide && <p className="muted">
      {t("Writing guide", "دليل الكتابة")} · {t(guide.title_en, guide.title_ar)}
    </p>}
    {task.state === "awaiting_task_review" && <Requirements task={task} onChanged={onChanged} />}
    {error && <p className="alert" role="alert">{error}</p>}
    {job && job.state !== "completed" && <div className="job-banner" aria-live="polite">
      <span className="tag">{label(job.state)}</span> {label(job.error_code ?? job.stage)}
      {job.error_code?.startsWith("MODEL_") && <p>{t("Check the local model in Settings, then retry.", "راجع الموديل المحلي في الإعدادات ثم أعد المحاولة.")}</p>}
      {task.job_id && <button type="button" className="button" disabled={busy} onClick={() => void action(
        `/jobs/${task.job_id}/${isTerminal(job.state) ? "retry" : "cancel"}`)}>
        {isTerminal(job.state) ? t("Retry", "أعد المحاولة") : t("Stop", "أوقف")}
      </button>}
    </div>}
    {task.result && (task.result.result_status === "source_blocked" ?
      <p role="status">{t("A source used in this answer is blocked.", "أحد مصادر الإجابة اتحجب.")}</p> :
      <Answer taskId={task.task_id} result={task.result} onEvidence={onEvidence} onChanged={onChanged} />)}
  </div>;
}

function Requirements({ task, onChanged }: { task: Task; onChanged: () => void }) {
  const t = useText();
  const [requirements, setRequirements] = useState<Requirement[]>(task.spec.requirements);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async (event: FormEvent) => {
    event.preventDefault(); setError(""); setBusy(true);
    try {
      await request(`/tasks/${task.task_id}/requirements`, "PATCH", {
        expected_row_version: task.row_version, requirements, word_limit: task.spec.word_limit,
      });
      await request(`/tasks/${task.task_id}/run`, "POST", {});
      onChanged();
    } catch (problem) { setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  return <form className="answer stack" onSubmit={save}>
    <h2>{t("Review task requirements", "راجع بنود التاسك")}</h2>
    {requirements.map((item, index) => <div key={item.requirement_id} className="inline-form">
      <label>{t("Requirement", "البند")} {index + 1}
        <input value={item.label} required maxLength={700} onChange={event => setRequirements(items =>
          items.map(current => current.requirement_id === item.requirement_id ? { ...current, label: event.target.value } : current))} />
      </label>
      <label className="check"><input type="checkbox" checked={item.required} onChange={event => setRequirements(items =>
        items.map(current => current.requirement_id === item.requirement_id ? { ...current, required: event.target.checked } : current))} />
      {t("Required", "إلزامي")}</label>
      <button type="button" className="button" disabled={requirements.length < 2}
        onClick={() => setRequirements(items => items.filter(current => current.requirement_id !== item.requirement_id))}>
        {t("Remove", "احذف")}
      </button>
    </div>)}
    {error && <p role="alert" className="alert">{error}</p>}
    <div className="actions">
      <button type="button" className="button" disabled={requirements.length >= 24} onClick={() => setRequirements(items =>
        [...items, { requirement_id: crypto.randomUUID(), label: "", required: true }])}>{t("Add requirement", "أضف بند")}</button>
      <button className="button primary" disabled={busy}>{t("Run task", "شغّل التاسك")}</button>
    </div>
  </form>;
}

function Answer({ taskId, result, onEvidence, onChanged }: {
  taskId: string; result: Result; onEvidence: (id: string) => void; onChanged: () => void;
}) {
  const t = useText();
  const [editor, setEditor] = useState<string>();
  const [sources, setSources] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [acknowledge, setAcknowledge] = useState(false);
  const final = result.review_state === "final";
  const ids = [...new Set(result.coverage.sections.flatMap(item => item.evidence_ids))];
  const evidenceNumber = (id: string) => ids.indexOf(id) + 1;
  const markdown = result.markdown.replace(/\[evidence:([a-f0-9]{32})\]/g,
    (_match, id: string) => ids.includes(id) ? `[${evidenceNumber(id)}](/evidence/${id})` : "[unverified source]");
  const action = async (operation: () => Promise<void>) => {
    setBusy(true); setError(""); setNotice("");
    try { await operation(); }
    catch (problem) { setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  const exportAnswer = (format: "md" | "txt", copy = false) => void action(async () => {
    const saved = await request<{ download_url: string }>("/exports", "POST", {
      result_revision_id: result.result_revision_id, format, with_sources: sources, draft: !final,
    });
    if (copy) {
      const response = await fetch(saved.download_url, { credentials: "same-origin" });
      if (!response.ok) throw new Error(t("This answer can no longer be copied.", "النسخ غير متاح للإجابة دي."));
      await navigator.clipboard.writeText(await response.text());
      setNotice(t("Copied", "اتنسخت"));
    } else {
      const link = document.createElement("a");
      link.href = saved.download_url;
      link.download = `RAAI.${format}`;
      link.click();
    }
  });
  const edit = () => void action(async () => {
    await request(`/tasks/${taskId}/result`, "PATCH", {
      expected_result_revision: result.result_revision_id, markdown: editor,
    });
    setEditor(undefined);
    onChanged();
  });
  const finalize = () => void action(async () => {
    await request(`/tasks/${taskId}/result/finalize`, "POST", {
      expected_result_revision: result.result_revision_id, acknowledge_paraphrases: acknowledge,
    });
    onChanged();
  });
  const renderLink = ({ children, href }: { children?: ReactNode; href?: string }) => {
    const id = href?.match(/^\/evidence\/([a-f0-9]{32})$/)?.[1];
    return id && ids.includes(id) ? <button type="button" className="citation" onClick={() => onEvidence(id)}>{children}</button> :
      <span>{children}</span>;
  };
  return <div className="answer-content">
    <div className="result-heading"><span className={final ? "tag accent" : "tag"}>
      {final ? t("Ready to copy", "جاهزة للنسخ") : result.result_status === "ready" ?
        t("Verified draft", "مسودة متحققة") : label(result.result_status)}
    </span></div>
    {editor !== undefined ? <div className="stack">
      <label>{t("Edit answer", "عدّل الإجابة")}<textarea rows={8} dir="auto" value={editor}
        maxLength={60000} onChange={event => setEditor(event.target.value)} /></label>
      <div className="actions">
        <button className="button primary" type="button" disabled={!editor.trim() || busy} onClick={edit}>{t("Save and verify", "احفظ وراجع")}</button>
        <button className="button" type="button" onClick={() => setEditor(undefined)}>{t("Cancel edit", "ألغِ التعديل")}</button>
      </div>
    </div> : <div className="answer-text" dir="auto">
      {markdown ? <Markdown skipHtml disallowedElements={["img"]} components={{ a: renderLink }}>{markdown}</Markdown> :
        <p>{t("The selected knowledge version did not provide enough evidence.", "نسخة المعرفة المحددة مفيهاش أدلة كافية.")}</p>}
    </div>}
    <details className="coverage">
      <summary>{t("Task coverage", "تغطية التاسك")} · {result.coverage.word_count} {t("words", "كلمة")}</summary>
      <ul>{result.coverage.sections.map(item => <li key={item.requirement_id}>
        <bdi>{item.label}</bdi> <span className="tag">{label(item.state)}</span>
        {!!item.issues.length && <p className="muted">{item.issues.map(label).join(" · ")}</p>}
        {item.conflict_notes?.map(note => <p className="muted" dir="auto" key={note}>{note}</p>)}
        {item.state === "conflicting" && item.evidence_ids.length > 0 && <p>
          {t("Section evidence", "أدلة البند")}{" "}
          {item.evidence_ids.map(id => <button key={id} type="button" className="citation"
            onClick={() => onEvidence(id)}>{evidenceNumber(id)}</button>)}
        </p>}
      </li>)}</ul>
      {!!result.coverage.issues.length && <p className="muted">{result.coverage.issues.map(label).join(" · ")}</p>}
    </details>
    {result.markdown && editor === undefined && <>
      <label className="check"><input type="checkbox" checked={sources} onChange={event => setSources(event.target.checked)} />
        {t("Include sources", "أضف المصادر")}</label>
      {!final && result.result_status === "needs_review" && <label className="check">
        <input type="checkbox" checked={acknowledge} onChange={event => setAcknowledge(event.target.checked)} />
        {t("I checked wording against the cited sources", "راجعت الصياغة مع المصادر")}</label>}
      <div className="actions">
        <button type="button" className="button" disabled={busy} onClick={() => exportAnswer("txt", true)}>
          {final ? t("Copy answer", "انسخ الإجابة") : t("Copy draft", "انسخ المسودة")}</button>
        <button type="button" className="button" disabled={busy} onClick={() => exportAnswer("md")}>Markdown</button>
        <button type="button" className="button" disabled={busy} onClick={() => exportAnswer("txt")}>TXT</button>
        <button type="button" className="button" disabled={busy} onClick={() => setEditor(result.markdown)}>{t("Edit answer", "عدّل الإجابة")}</button>
        {!final && <button type="button" className="button primary"
          disabled={busy || result.result_status !== "ready" && !acknowledge} onClick={finalize}>{t("Finalize", "اعتمد الإجابة")}</button>}
      </div>
    </>}
    {error && <p className="alert" role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </div>;
}

