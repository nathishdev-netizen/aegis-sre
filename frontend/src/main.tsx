import { lazy, StrictMode, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Activity, Braces, ChevronDown, ChevronRight, ClipboardCheck, Database, FileSearch, GitBranch, LayoutGrid, Menu, Radio, Search, Shield, Terminal, TriangleAlert } from "lucide-react";
import type { AgentDraft } from "./agent";
import { AgentSurface, type AgentMode } from "./agent-ui";
import type { Data } from "./api";
import { Audit, Project, Sources } from "./manage";
import { IncidentDetail, Incidents, Logs, Overview, RunDetail, Runs } from "./monitor";
import { ActionDialog, ReviewDialog, ReviewsPage } from "./reviews";
import { SessionProvider, useConnection, useSession } from "./session";
import { Busy, Dialog, Notice } from "./ui";
import "./styles.css";

const ConnectedAgent = lazy(() => import("./agent"));
const agentOverlay = window.matchMedia("(max-width: 1150px)");

const views = [
  { path: "/", label: "Overview", icon: LayoutGrid, hint: "Live telemetry, incidents, and run outcomes." },
  { path: "/incidents", label: "Incidents", icon: TriangleAlert, hint: "Follow signals back to the runs and evidence behind them." },
  { path: "/runs", label: "Runs", icon: GitBranch, hint: "See what happened and whether each run achieved its purpose." },
  { path: "/logs", label: "Logs", icon: Terminal, hint: "Follow and filter the latest events from the current source." },
  { path: "/project", label: "Project", icon: Braces, hint: "Understand the system and define what a successful run looks like." },
  { path: "/reviews", label: "Reviews", icon: ClipboardCheck, hint: "Inspect requested changes and make an operator decision." },
  { path: "/sources", label: "Sources", icon: Database, hint: "Choose the files, services, and connectors Aegis watches." },
  { path: "/audit", label: "Audit", icon: FileSearch, hint: "Review recorded decisions and download run reports." },
];

type Modal = { kind: "search" } | { kind: "review"; id: string } | { kind: "action"; operation: string; defaults: Data };

function SearchDialog({ close }: { close: () => void }) {
  const { snapshot } = useSession();
  const [text, setText] = useState("");
  const results = [...views.map((view) => ({ path: view.path, label: view.label, kind: "Workspace" })),
    ...(snapshot.aegis.incidents || []).map((row) => ({ path: `/incidents/${encodeURIComponent(row.id)}`, label: row.id, kind: "Incident" })),
    ...(snapshot.aegis.verdicts || []).map((row) => ({ path: `/runs/${encodeURIComponent(row.trace_id)}`, label: row.trace_id, kind: row.verdict }))];
  return <Dialog title="Find in workspace" close={close}><div className="dialog-body">
    <label className="search"><Search size={17} /><input aria-label="Search workspace" placeholder="Page, incident, or run ID" value={text} onChange={(event) => setText(event.target.value)} autoFocus /></label>
    <ul className="key-list">{results.filter((row) => `${row.label} ${row.kind}`.toLowerCase().includes(text.toLowerCase())).slice(0, 14)
      .map((row) => <li key={row.path}><Link to={row.path} onClick={close}>{row.label}</Link><span className="muted">{row.kind}</span></li>)}</ul>
  </div></Dialog>;
}

function App() {
  const [modal, setModal] = useState<Modal | null>(null);
  const [agentMode, setAgentMode] = useState<AgentMode>("closed");
  const [overlay, setOverlay] = useState(agentOverlay.matches);
  const [navOpen, setNavOpen] = useState(false);
  const [draft, setDraft] = useState<AgentDraft>();
  const location = useLocation();
  const scroll = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setModal(null), []);
  const status = useConnection();
  const { api, snapshot, connection, error, approvals } = status;
  const sourceScope = snapshot.aegis.project || snapshot.aegis.source?.label || "";
  const view = views.find((row) => row.path !== "/" && location.pathname.startsWith(row.path)) || views[0];
  const pending = approvals.filter((row) => row.status === "pending").length;

  const value = {
    ...status,
    action: (operation: string, defaults: Data = {}) => {
      if (api) setModal({ kind: "action", operation, defaults });
    },
    review: (id: string) => setModal({ kind: "review", id }),
  };
  const agentView = { mode: agentMode, overlay, setMode: setAgentMode, scope: sourceScope };
  const ask = (prompt: string, label = prompt) => {
    setAgentMode((mode) => mode === "closed" ? "composer" : mode);
    setDraft({ prompt, label, key: crypto.randomUUID() });
  };

  useEffect(() => { setDraft(undefined); }, [sourceScope]);
  useEffect(() => {
    const resize = (event: MediaQueryListEvent) => setOverlay(event.matches);
    agentOverlay.addEventListener("change", resize);
    return () => agentOverlay.removeEventListener("change", resize);
  }, []);
  useEffect(() => {
    scroll.current?.scrollTo(0, 0);
    if (agentOverlay.matches) setAgentMode((mode) => mode === "conversation" ? "composer" : mode);
  }, [location.pathname]);
  useEffect(() => {
    const listener = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault(); setModal({ kind: "search" });
      } else if (event.key === "Escape" && !document.querySelector("dialog[open]")) {
        setAgentMode((mode) => mode === "conversation" ? "composer" : "closed"); setNavOpen(false);
      }
    };
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  const agentShell = (label: string) => <AgentSurface {...agentView} placeholder={label}>
    <div className="agent-welcome">{error ? <Notice error>{error}</Notice> : <Busy label={label} />}</div>
  </AgentSurface>;
  const agentModal = agentMode === "conversation" && overlay;
  const agentClass = agentMode === "conversation" ? " with-agent" : agentMode === "composer" ? " with-composer" : "";
  return <SessionProvider value={value}>
    <div className={`workspace${agentClass}`}>
      <a className="skip-link" href="#workspace-main" inert={agentModal}>Skip to content</a>
      {navOpen && <button className="nav-scrim" aria-label="Close navigation" inert={agentModal} onClick={() => setNavOpen(false)} />}
      <aside id="workspace-nav" className={`sidebar ${navOpen ? "nav-open" : ""}`} inert={agentModal}>
        <Link className="brand" to="/" onClick={() => setNavOpen(false)}><span className="brand-icon"><Shield size={23} /></span>
          <span><strong>Aegis</strong><small>Operations workspace</small></span></Link>
        <Link className="workspace-picker" to="/sources" aria-label="Manage current source" onClick={() => setNavOpen(false)}>
          <span className="workspace-glyph"><Radio size={17} /></span><span><strong>{snapshot.aegis.project || "Local workspace"}</strong>
            <small>{snapshot.aegis.attached ? "Watching source" : "No source selected"}</small></span><ChevronDown size={15} />
        </Link>
        <nav aria-label="Workspace">
          <p className="nav-label">MONITOR</p>
          {views.slice(0, 4).map(({ path, label, icon: Icon }) => <NavLink key={path} to={path} end={path === "/"} onClick={() => setNavOpen(false)}><Icon size={18} />{label}</NavLink>)}
          <p className="nav-label">OPERATIONS</p>
          {views.slice(4).map(({ path, label, icon: Icon }) => <NavLink key={path} to={path} onClick={() => setNavOpen(false)}><Icon size={18} />{label}
            {path === "/reviews" && pending > 0 && <span className="nav-count">{pending}</span>}</NavLink>)}
        </nav>
        <div className="sidebar-bottom"><div className="connection-icon"><Activity size={17} /></div>
          <div><strong>Aegis backend</strong><small>{connection === "live" ? "Connected" : connection === "connecting" ? "Connecting…" : "Reconnecting…"}</small></div>
          <span className={`connection-dot ${connection === "live" ? "online" : ""}`} /></div>
      </aside>
      <div className="workarea" inert={agentModal}>
        <header className="topbar">
          <button className="icon-btn menu-toggle" aria-label={navOpen ? "Close navigation" : "Open navigation"} aria-expanded={navOpen} aria-controls="workspace-nav" onClick={() => setNavOpen((value) => !value)}><Menu size={21} /></button>
          <div className="top-crumb"><span>Workspace</span><ChevronRight size={14} aria-hidden="true" /><strong>{view.label}</strong></div>
          <button className="quick-search" aria-label="Find in workspace" onClick={() => setModal({ kind: "search" })}><Search size={16} /><span>Find in workspace</span><kbd>⌘ K</kbd></button>
        </header>
        <div className="main-scroll" ref={scroll}>
          <main id="workspace-main" className="main" tabIndex={-1}>
            <div className="page-head"><h1>{view.label}</h1><p>{view.hint}</p></div>
            {error && <Notice error>{error} <button className="text-button" onClick={status.refresh}>Retry</button></Notice>}
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/incidents" element={<Incidents />} />
              <Route path="/incidents/:id" element={<IncidentDetail key={sourceScope + location.pathname} ask={ask} />} />
              <Route path="/runs" element={<Runs key={location.search} verdict={new URLSearchParams(location.search).get("verdict") || ""} />} />
              <Route path="/runs/:id" element={<RunDetail key={sourceScope + location.pathname} ask={ask} />} />
              <Route path="/logs" element={<Logs key={sourceScope} />} />
              <Route path="/project" element={<Project key={sourceScope} />} />
              <Route path="/reviews" element={<ReviewsPage />} />
              <Route path="/sources" element={<Sources />} />
              <Route path="/audit" element={<Audit />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </main>
        </div>
      </div>
      {agentModal && <div className="agent-scrim" aria-hidden="true" onClick={() => setAgentMode("composer")} />}
      {api ? <Suspense fallback={agentShell("Loading the agent…")}>
        <ConnectedAgent key={sourceScope} {...agentView} draft={draft} />
      </Suspense> : agentShell(error ? "Waiting for the backend…" : "Starting Aegis…")}
      {modal?.kind === "search" && <SearchDialog close={close} />}
      {modal?.kind === "action" && <ActionDialog key={modal.operation} operation={modal.operation} defaults={modal.defaults} close={close} />}
      {modal?.kind === "review" && <ReviewDialog key={modal.id} id={modal.id} close={close} />}
    </div>
  </SessionProvider>;
}

createRoot(document.getElementById("root")!).render(<StrictMode><BrowserRouter><App /></BrowserRouter></StrictMode>);
