// Owns dashboard navigation, owner authentication and the evidence panel.
import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import type { FormEvent, MouseEvent } from "react";
import { errorText, openSession, request } from "./api";
import type { ChatRecord, Page, Preferences, Workspace } from "./api";
import { LanguageContext, useText } from "./locale";
import EvidencePanel from "./EvidencePanel";
import ImportDialog from "./ImportDialog";

const Chat = lazy(() => import("./Chat"));
const Library = lazy(() => import("./Library"));
const Review = lazy(() => import("./Review"));
const Settings = lazy(() => import("./Settings"));

const pages = [
  { path: "/chat", en: "Chat", ar: "المحادثة", icon: "≋" },
  { path: "/library", en: "Library", ar: "المكتبة", icon: "▤" },
  { path: "/review", en: "Review", ar: "المراجعة", icon: "◇" },
  { path: "/settings", en: "Settings", ar: "الإعدادات", icon: "⚙" },
] as const;

export default function App() {
  const [session, setSession] = useState<"checking" | "locked" | "open">("checking");
  const [prefs, setPrefs] = useState<Preferences>();
  const [workspace, setWorkspace] = useState<Workspace>();
  const [chats, setChats] = useState<ChatRecord[]>([]);
  const [route, setRoute] = useState(() => window.location.pathname);
  const [evidence, setEvidence] = useState<string>();
  const [showImport, setShowImport] = useState(false);
  const [notice, setNotice] = useState("");
  const [version, setVersion] = useState(0);
  const [menu, setMenu] = useState(false);
  const [initialAttachment, setInitialAttachment] = useState<{ chat: string; id: string }>();
  const refresh = useCallback(async () => {
    const [nextWorkspace, nextPrefs, chatPage] = await Promise.all([
      request<Workspace>("/workspace"), request<Preferences>("/settings"), request<Page<ChatRecord>>("/chats"),
    ]);
    setWorkspace(nextWorkspace);
    setPrefs(nextPrefs);
    setChats(chatPage.items);
  }, []);

  const navigate = useCallback((path: string, replace = false) => {
    if (window.location.pathname !== path) {
      if (replace) window.history.replaceState(null, "", path);
      else window.history.pushState(null, "", path);
    }
    setRoute(path);
    if (!replace) setMenu(false);
  }, []);

  useEffect(() => {
    const update = () => setRoute(window.location.pathname);
    const expired = () => setSession("locked");
    window.addEventListener("popstate", update);
    window.addEventListener("raai-session-expired", expired);
    openSession().then(() => setSession("open"), () => setSession("locked"));
    return () => {
      window.removeEventListener("popstate", update);
      window.removeEventListener("raai-session-expired", expired);
    };
  }, []);

  useEffect(() => {
    if (session !== "open") return;
    void refresh().catch((error: unknown) => setNotice(errorText(error)));
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh().catch((error: unknown) => setNotice(errorText(error)));
    }, 9000);
    return () => window.clearInterval(timer);
  }, [session, refresh]);

  const language = prefs?.ui_language ?? "en";
  useEffect(() => {
    document.documentElement.lang = language;
    document.documentElement.dir = language === "ar" ? "rtl" : "ltr";
  }, [language]);

  useEffect(() => {
    if (session === "open" && (route === "/" || route === "/chat") && chats.length) {
      navigate(`/chat/${chats[0].chat_id}`, true);
    }
  }, [session, route, chats, navigate]);

  const changed = () => {
    setVersion(value => value + 1);
    void refresh().catch((error: unknown) => setNotice(errorText(error)));
  };
  const newChat = async (open = true) => {
    try {
      const chat = await request<ChatRecord>("/chats", "POST", {});
      if (open) {
        navigate(`/chat/${chat.chat_id}`);
        changed();
      }
      return chat.chat_id;
    } catch (error) {
      setNotice(errorText(error));
      throw error;
    }
  };
  const selectedPage = pages.find(page => route.startsWith(page.path)) ?? pages[0];
  const chatId = route.startsWith("/chat/") ? route.split("/")[2] : undefined;
  const follow = (event: MouseEvent<HTMLAnchorElement>, path: string) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    navigate(path);
  };
  const signOut = async () => {
    try {
      await request("/session", "DELETE");
      setSession("locked");
    } catch (error) { setNotice(errorText(error)); }
  };

  return <LanguageContext.Provider value={language}>
    {session === "checking" && <main className="session"><p>Opening local workspace…</p></main>}
    {session === "locked" && <Login onOpen={() => setSession("open")} />}
    {session === "open" && <div className="shell">
      <a className="skip" href="#main-content">Skip to content</a>
      <aside className={menu ? "sidebar sidebar--open" : "sidebar"} aria-label="Workspace navigation">
        <div className="brand"><span className="brand__mark" aria-hidden="true">R</span><span>RAAI <small>Agent</small></span></div>
        <button type="button" className="new-chat" onClick={() => void newChat().catch(() => undefined)}>
          <span aria-hidden="true">+</span> {language === "ar" ? "محادثة جديدة" : "New chat"}
        </button>
        <nav aria-label="Pages">{pages.map(page => <a key={page.path} href={page.path}
          aria-current={page.path === selectedPage.path ? "page" : undefined}
          onClick={event => follow(event, page.path)}>
          <span aria-hidden="true" className="nav-icon">{page.icon}</span> {page[language]}
          {page.path === "/review" && !!workspace?.pending_changes && <span className="nav-count">{workspace.pending_changes}</span>}
        </a>)}</nav>
        <div className="recent">
          <p>{language === "ar" ? "المحادثات الأخيرة" : "Recent chats"}</p>
          {!chats.length && <small>{language === "ar" ? "لا توجد محادثات" : "No conversations yet"}</small>}
          {chats.map(chat => <a key={chat.chat_id} dir="auto" href={`/chat/${chat.chat_id}`}
            aria-current={chatId === chat.chat_id ? "page" : undefined}
            onClick={event => follow(event, `/chat/${chat.chat_id}`)}>{chat.title}</a>)}
        </div>
        <div className="sidebar__status"><span className="status-dot" />{language === "ar" ? "مساحة عرض" : "Demo workspace"}</div>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <button type="button" className="menu-toggle" onClick={() => setMenu(!menu)} aria-expanded={menu}
            aria-label={language === "ar" ? "التنقل" : "Navigation"}>☰</button>
          <span className="breadcrumb">RAAI <span aria-hidden="true">/</span> <strong>{selectedPage[language]}</strong></span>
          <div className="topbar__status">
            <span className="tag accent">{language === "ar" ? "بيانات تجريبية" : "Demo data"}</span>
            <span className="topbar__count">{workspace?.documents ?? 0} {language === "ar" ? "مصدر معتمد" : "approved sources"}</span>
            <button type="button" className="button subtle" onClick={() => setShowImport(true)}>{language === "ar" ? "أضف ملفات" : "Add files"}</button>
          </div>
        </header>
        {notice && <div className="alert global-alert" role="alert">{notice}
          <button type="button" onClick={() => setNotice("")} aria-label="Dismiss">×</button>
        </div>}
        <main id="main-content" className="content" tabIndex={-1}>
          <Suspense fallback={<p className="loading" role="status">{language === "ar" ? "جاري التحميل…" : "Loading…"}</p>}>
            {selectedPage.path === "/chat" && <Chat key={chatId ?? "empty"} chatId={chatId} preferences={prefs}
              initialAttachment={initialAttachment?.chat === chatId ? initialAttachment?.id : undefined}
              workspace={workspace} createChat={() => newChat(false)} onChatReady={(id, attachment) => {
                if (attachment) setInitialAttachment({ chat: id, id: attachment });
                navigate(`/chat/${id}`);
              }}
              onChanged={changed} onEvidence={setEvidence} onImport={() => setShowImport(true)} />}
            {selectedPage.path === "/library" && <Library version={version} onEvidence={setEvidence}
              onImport={() => setShowImport(true)} onChanged={changed} onReview={() => navigate("/review")} />}
            {selectedPage.path === "/review" && <Review version={version} workspace={workspace}
              onEvidence={setEvidence} onChanged={changed} />}
            {selectedPage.path === "/settings" && <Settings preferences={prefs} workspace={workspace}
              onChanged={changed} onSignOut={() => void signOut()} />}
          </Suspense>
        </main>
      </div>
      {evidence && <EvidencePanel key={evidence} evidenceId={evidence} onClose={() => setEvidence(undefined)} />}
      {showImport && <ImportDialog onClose={() => setShowImport(false)} onChanged={changed}
        onReview={() => { setShowImport(false); navigate("/review"); }} />}
    </div>}
  </LanguageContext.Provider>;
}

function Login({ onOpen }: { onOpen: () => void }) {
  const t = useText();
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const signIn = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try { await openSession(secret); onOpen(); }
    catch (problem) { setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  return <main className="session">
    <form className="session__form" onSubmit={signIn}>
      <div className="brand"><span className="brand__mark" aria-hidden="true">R</span><span>RAAI <small>Agent</small></span></div>
      <h1>{t("Open your workspace", "افتح مساحة العمل")}</h1>
      <p>{t("Explore the complete workspace with sample project data.", "جرّب مساحة العمل بالكامل ببيانات تجريبية.")}</p>
      <label>{t("Launch code", "كود التشغيل")}<input required type="password" autoComplete="off" value={secret}
        onChange={event => setSecret(event.target.value)} /></label>
      {error && <p className="alert" role="alert">{error}</p>}
      <button className="button primary" disabled={busy}>{busy ? t("Opening…", "جاري الفتح…") : t("Open workspace", "افتح مساحة العمل")}</button>
      <button className="button" type="button" disabled={busy} onClick={() => { setSecret("12345"); void openSession("12345").then(onOpen, problem => setError(errorText(problem))); }}>زياد · Enter demo</button>
      <small>Demo launch code: 12345. Data stays in this browser.</small>
    </form>
  </main>;
}

