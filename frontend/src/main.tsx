import { lazy, StrictMode, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { Activity, Braces, ChevronDown, ChevronRight, ClipboardCheck, Database, FileSearch, FileText, FolderPlus, GitBranch, LayoutGrid, LogOut, Menu, MessageSquareText, Moon, Palette, Radio, Search, Sun, Terminal, TriangleAlert, Users, X } from "lucide-react";
import { AgentSurface, type AgentMode } from "./agent-ui";
import { isWorkspaceTurn, useAgentStore } from "./agent-store";
import { AppearanceDialog } from "./appearance";
import { loadBrand, reportName, useBrand } from "./brand";
import { CaseFile, ReportPage, type Insight } from "./casefile";
import { useReport } from "./report";
import { sourceLabel, type Data, type Snapshot } from "./api";
import { Audit, Project, Sources } from "./manage";
import { IncidentDetail, Incidents, Logs, Overview, RunDetail, Runs } from "./monitor";
import { ActionDialog, ReviewDialog, ReviewsPage } from "./reviews";
import { PageAnswer } from "./page-answer";
import { setWorkspaceProject } from "./workspace";
import { SessionProvider, useConnection, useSession } from "./session";
import { AuthBoundary, UserAdminPage, type AuthUser } from "./auth";
import { ConnectionLoading, Dialog, Empty, Mark, Notice, Splash, Status } from "./ui";
import "@fontsource-variable/figtree";
import "@fontsource-variable/jetbrains-mono";
import "./styles.css";
import "./brands/atandra/atandra.css";

const ConnectedAgent = lazy(() => import("./agent"));
const agentOverlay = window.matchMedia("(max-width: 1150px)");
const prefersDark = window.matchMedia("(prefers-color-scheme: dark)");

const views = [
  { path: "/", label: "Ask", icon: MessageSquareText, hint: "" },
  { path: "/report", label: "Report", icon: FileText, hint: "" },
  { path: "/overview", label: "Overview", icon: LayoutGrid, hint: "Live telemetry, incidents, and run outcomes." },
  { path: "/incidents", label: "Incidents", icon: TriangleAlert, hint: "Follow signals back to the runs and evidence behind them." },
  { path: "/runs", label: "Runs", icon: GitBranch, hint: "See what happened and whether each run achieved its purpose." },
  { path: "/logs", label: "Logs", icon: Terminal, hint: "Follow and filter the latest events from the current source." },
  { path: "/project", label: "Project", icon: Braces, hint: "Understand the system and define what a successful run looks like." },
  { path: "/reviews", label: "Reviews", icon: ClipboardCheck, hint: "Inspect requested changes and make an operator decision." },
  { path: "/sources", label: "Sources", icon: Database, hint: "Choose the files, services, and connectors to watch." },
  { path: "/audit", label: "Audit", icon: FileSearch, hint: "Review recorded decisions and download run reports." },
];

type Modal = { kind: "search" } | { kind: "appearance" } | { kind: "projects" } | { kind: "review"; id: string } | { kind: "action"; operation: string; defaults: Data };

/** Pick the project to watch. Opening one is reviewed like any other source change. */
function ProjectSwitcher({ close }: { close: () => void }) {
  const { snapshot, action } = useSession();
  const projects = snapshot.projects ?? [];
  const current = snapshot.atandra.project || "";
  return <Dialog title="Projects" close={close}><div className="dialog-body">
    {projects.length ? <ul className="key-list project-picks">{projects.map((project) => <li key={project.id}>
      <span className="project-pick"><strong>{project.name}</strong>
        <small className="muted">{project.sources.length ? project.sources.map(sourceLabel).join(", ") : "No sources yet"}</small></span>
      {project.id === current ? <Status value="live" />
        : <button type="button" className="button compact primary" disabled={!project.sources.length}
          onClick={() => action("project_open", { project_id: project.id })}>Open</button>}
    </li>)}</ul> : <Empty title="No projects yet">A project groups the log files or connector you watch with the code they come from.</Empty>}
    <div className="dialog-actions">
      <Link className="button" to="/sources" onClick={close}>Manage projects</Link>
      <button type="button" className="button primary" onClick={() => action("project_create")}><FolderPlus size={16} /> New project</button>
    </div>
  </div></Dialog>;
}

function SearchDialog({ close }: { close: () => void }) {
  const { snapshot } = useSession();
  const [text, setText] = useState("");
  const results = [...views.map((view) => ({ path: view.path, label: view.label, kind: "Workspace" })),
    ...(snapshot.atandra.incidents || []).map((row) => ({ path: `/incidents/${encodeURIComponent(row.id)}`, label: row.id, kind: "Incident" })),
    ...(snapshot.atandra.verdicts || []).map((row) => ({ path: `/runs/${encodeURIComponent(row.trace_id)}`, label: row.trace_id, kind: row.verdict }))];
  return <Dialog title="Find in workspace" close={close} variant="search"><div className="dialog-body">
    <label className="search"><Search size={17} /><input aria-label="Search workspace" placeholder="Page, incident, or run ID" value={text} onChange={(event) => setText(event.target.value)} autoFocus /></label>
    <ul className="key-list">{results.filter((row) => `${row.label} ${row.kind}`.toLowerCase().includes(text.toLowerCase())).slice(0, 14)
      .map((row) => <li key={row.path}><Link to={row.path} onClick={close}>{row.label}</Link><span className="muted">{row.kind}</span></li>)}</ul>
  </div></Dialog>;
}

function ThemeToggle() {
  const [dark, setDark] = useState(() => (document.documentElement.dataset.theme || (prefersDark.matches ? "dark" : "light")) === "dark");
  function toggle() {
    const theme = dark ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("atandra.theme", theme); } catch { /* the choice still applies to this visit */ }
    setDark(!dark);
  }
  return <button className="icon-btn" aria-label={dark ? "Use light theme" : "Use dark theme"} title={dark ? "Light theme" : "Dark theme"} onClick={toggle}>
    {dark ? <Sun size={18} /> : <Moon size={18} />}</button>;
}

/** Problems that appear in the live stream after the page has loaded, raised without being asked. */
// Called from App, which provides the session, so it takes the snapshot rather than reading the context.
/** The client's logo, with its dark-theme version when it has one. A wordmark carries the name, so it is the link text. */
function BrandLogo() {
  const brand = useBrand();
  const alt = brand.wordmark ? brand.name : "";
  if (!brand.logoDark) return <img className="brand-logo" src={brand.logo} alt={alt} />;
  return <><img className="brand-logo on-light" src={brand.logo} alt={alt} /><img className="brand-logo on-dark" src={brand.logoDark} alt={alt} /></>;
}

function useLiveNotices(snapshot: Snapshot) {
  const seen = useRef<{ project: string; ids: Set<string> } | null>(null);
  const [notices, setNotices] = useState<Insight[]>([]);
  useEffect(() => {
    const project = snapshot.atandra.project || "";
    const current = new Map<string, Insight>();
    for (const run of Object.values(snapshot.atandra.run_strips || {})) {
      const prompt = `Why did ${run.trace_id} turn out this way?`;
      if (run.outcome === "hollow") current.set(run.trace_id, { id: run.trace_id, tone: "warn", prompt,
        text: `${run.trace_id} completed without ${run.missing.join(", ")}.` });
      if (run.outcome === "failed") current.set(run.trace_id, { id: run.trace_id, tone: "bad", prompt, text: `${run.trace_id} failed.` });
    }
    for (const row of snapshot.atandra.incidents || []) if (row.status !== "resolved") current.set(row.id, { id: row.id, tone: "bad",
      prompt: `incident ${row.id}`, text: `${row.id} opened, ${row.severity || "unrated"}.` });
    if (!seen.current || seen.current.project !== project) {
      seen.current = { project, ids: new Set(current.keys()) };
      setNotices([]);
      return;
    }
    const known = seen.current.ids;
    const fresh = [...current.values()].filter((insight) => !known.has(insight.id));
    fresh.forEach((insight) => known.add(insight.id));
    if (fresh.length) setNotices((list) => [...fresh.reverse(), ...list].slice(0, 3));
  }, [snapshot]);
  return { notices, dismiss: (id: string) => setNotices((list) => list.filter((item) => item.id !== id)) };
}

function App({ auth }: { auth: { enabled: boolean; user: AuthUser | null; logout: () => Promise<void> } }) {
  const [modal, setModal] = useState<Modal | null>(null);
  const [agentMode, setAgentMode] = useState<AgentMode>("closed");
  const [overlay, setOverlay] = useState(agentOverlay.matches);
  const [navOpen, setNavOpen] = useState(false);
  const location = useLocation();
  const scroll = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setModal(null), []);
  const isAdmin = !auth.enabled || auth.user?.role === "admin";
  const status = useConnection(isAdmin);
  const { api, snapshot, connection, error, approvals } = status;
  const sourceScope = snapshot.atandra.project || snapshot.atandra.source?.label || "";
  const projectName = (snapshot.projects ?? []).find((row) => row.id === snapshot.atandra.project)?.name || snapshot.atandra.project;
  const view = views.find((row) => row.path !== "/" && location.pathname.startsWith(row.path)) || views[0];
  const agent = useAgentStore();
  const showAnswer = location.pathname === "/";
  const docked = !showAnswer;
  const latestTurn = agent.turns.at(-1);
  const workingOnPage = agent.running && latestTurn?.origin?.path === location.pathname
    && latestTurn.origin.project === (snapshot.atandra.project ?? "") && isWorkspaceTurn(latestTurn, agent.detailRequest?.turnId);
  useLayoutEffect(() => { setWorkspaceProject(snapshot.atandra.project ?? ""); }, [snapshot.atandra.project]);
  const report = useReport(snapshot.atandra.project || "");
  const live = useLiveNotices(snapshot);
  const chatApprovals = useRef(new Set<string>());
  const [followUp, setFollowUp] = useState("");
  const pending = approvals.filter((row) => row.status === "pending").length;
  const brand = useBrand();

  const value = {
    ...status,
    action: (operation: string, defaults: Data = {}) => {
      if (api) setModal({ kind: "action", operation, defaults });
    },
    review: (id: string) => setModal({ kind: "review", id }),
  };
  const agentView = { mode: agentMode, overlay, setMode: setAgentMode, scope: sourceScope };
  // The agent augments the page the operator is using, including requests from manual controls.
  const ask = (prompt: string) => {
    if (docked) setAgentMode((mode) => mode === "closed" ? "composer" : mode);
    agent.send(prompt);
  };
  // When an operator approves a request the agent made, the agent carries on without being asked again.
  useEffect(() => { if (agent.approvalId) chatApprovals.current.add(agent.approvalId); }, [agent.approvalId]);
  useEffect(() => {
    for (const row of approvals) {
      if (!chatApprovals.current.has(row.id) || !["succeeded", "failed", "rejected", "expired", "stale"].includes(row.status)) continue;
      chatApprovals.current.delete(row.id);
      if (row.status === "succeeded" && row.operation === "attach_source") setFollowUp("I'm watching it now. What's going on?");
    }
  }, [approvals]);
  useEffect(() => {
    if (!followUp || !agent.ready || agent.running || !snapshot.atandra.attached) return;
    // Give the pipeline a moment to read the first runs before summarising them.
    const timer = setTimeout(() => {
      agent.send(followUp);
      setFollowUp("");
    }, 2500);
    return () => clearTimeout(timer);
  }, [followUp, agent, snapshot.atandra.attached, docked]);
  useEffect(() => {
    const resize = (event: MediaQueryListEvent) => setOverlay(event.matches);
    agentOverlay.addEventListener("change", resize);
    return () => agentOverlay.removeEventListener("change", resize);
  }, []);
  useLayoutEffect(() => {
    const viewport = scroll.current;
    viewport?.scrollTo(0, 0);
    if (agentOverlay.matches) setAgentMode((mode) => mode === "conversation" ? "composer" : mode);
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const entrance = viewport?.firstElementChild?.animate?.(
      reducedMotion ? [{ opacity: .7 }, { opacity: 1 }]
        : [{ opacity: .45, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }],
      { duration: reducedMotion ? 120 : 240, easing: "cubic-bezier(.23, 1, .32, 1)" },
    );
    return () => entrance?.cancel();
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
    <div className="agent-welcome">{error ? <Notice error>{error}</Notice> : <Splash label={label} />}</div>
  </AgentSurface>;
  const agentModal = docked && agentMode === "conversation" && overlay;
  const agentClass = !docked ? " case-route" : agentMode === "conversation" ? " with-agent" : agentMode === "composer" ? " with-composer" : "";
  return <SessionProvider value={value}>
    <div className={`workspace${agentClass}`}>
      <a className="skip-link" href="#workspace-main" inert={agentModal}>Skip to content</a>
      {navOpen && <button className="nav-scrim" aria-label="Close navigation" inert={agentModal} onClick={() => setNavOpen(false)} />}
      <aside id="workspace-nav" className={`sidebar ${navOpen ? "nav-open" : ""}`} inert={agentModal}>
        <Link className="brand" to="/" onClick={() => setNavOpen(false)}>{brand.wordmark && brand.logo
          ? <span className="brand-wordmark"><BrandLogo />{brand.tagline && <small>{brand.tagline}</small>}</span>
          : <>{brand.logo ? <BrandLogo /> : <span className="orb brand-orb" aria-hidden="true"><Mark size={19} /></span>}
            <span><strong>{brand.name}</strong>{brand.tagline && <small>{brand.tagline}</small>}</span></>}</Link>
        {(() => {
          const picker = <><span className="workspace-glyph"><Radio size={17} /></span><span><strong>{projectName || (!api && !error ? "Preparing workspace" : "No project open")}</strong>
            <small>{!api ? error ? "Connection unavailable" : connection === "setting-up" ? "Restoring sources…" : "Connecting…"
              : snapshot.atandra.attached ? "Watching" : "Choose a project"}</small></span><ChevronDown size={15} /></>;
          return isAdmin
            ? <button type="button" className="workspace-picker" aria-label="Switch project" aria-haspopup="dialog" disabled={!api}
              onClick={() => { setNavOpen(false); setModal({ kind: "projects" }); }}>{picker}</button>
            : <Link className="workspace-picker" to="/overview" aria-label="View project overview" onClick={() => setNavOpen(false)}>{picker}</Link>;
        })()}
        <nav aria-label="Workspace">
          {views.slice(0, 2).map(({ path, label, icon: Icon }) => <NavLink key={path} to={path} end={path === "/"} onClick={() => setNavOpen(false)}><Icon size={18} />{path === "/" ? `Ask ${brand.name}` : path === "/report" ? reportName(brand) : label}
            {path === "/report" && report.pins.length > 0 && <span className="nav-count">{report.pins.length}</span>}</NavLink>)}
          <p className="nav-label">Monitor</p>
          {views.slice(2, 6).map(({ path, label, icon: Icon }) => <NavLink key={path} to={path} onClick={() => setNavOpen(false)}><Icon size={18} />{label}</NavLink>)}
          {isAdmin && <p className="nav-label">Operate</p>}
          {views.slice(6).filter(({ path }) => isAdmin || !["/project", "/reviews", "/sources", "/audit"].includes(path)).map(({ path, label, icon: Icon }) => <NavLink key={path} to={path} onClick={() => setNavOpen(false)}><Icon size={18} />{label}
            {path === "/reviews" && pending > 0 && <span className="nav-count">{pending}</span>}</NavLink>)}
          {auth.enabled && auth.user?.role === "admin" && <NavLink to="/users" onClick={() => setNavOpen(false)}><Users size={18} />Users</NavLink>}
        </nav>
        <div className="sidebar-bottom"><div className="connection-icon"><Activity size={17} /></div>
          <div><strong>Backend</strong><small>{error ? "Connection needs attention" : connection === "live" ? "Connected" : connection === "setting-up" ? "Setting up…" : connection === "syncing" ? "Syncing…" : connection === "connecting" ? "Connecting…" : "Reconnecting…"}</small></div>
          <span className={`connection-dot ${connection === "live" ? "online" : ""}`} /></div>
      </aside>
      <div className="workarea" inert={agentModal}>
        <header className="topbar">
          <button className="icon-btn menu-toggle" aria-label={navOpen ? "Close navigation" : "Open navigation"} aria-expanded={navOpen} aria-controls="workspace-nav" onClick={() => setNavOpen((value) => !value)}><Menu size={21} /></button>
          <div className="top-crumb"><span>Workspace</span><ChevronRight size={14} aria-hidden="true" /><strong>{showAnswer ? `Ask ${brand.name}` : view.path === "/report" ? reportName(brand) : view.label}</strong></div>
          <button className="quick-search" aria-label="Find in workspace" onClick={() => setModal({ kind: "search" })}><Search size={16} /><span>Find in workspace</span><kbd>⌘ K</kbd></button>
          <button className="icon-btn" aria-label="Appearance" title="Appearance" onClick={() => setModal({ kind: "appearance" })}><Palette size={18} /></button>
          <ThemeToggle />
          {auth.enabled && <button className="icon-btn" aria-label="Sign out" title={`Sign out ${auth.user?.name || ""}`} onClick={() => void auth.logout()}><LogOut size={18} /></button>}
        </header>
        <div className="main-scroll" ref={scroll}>
          <main id="workspace-main" className="main" tabIndex={-1} data-agent-working={workingOnPage || undefined} aria-busy={connection !== "live" && !error}>
            {api && !showAnswer && view.hint && <div className="page-head"><h1>{view.label}</h1><p>{view.hint}</p></div>}
            {error && <Notice error>{error} <button className="text-button" onClick={status.refresh}>Retry</button></Notice>}
            {api && connection !== "live" && !error && <ConnectionLoading phase={connection} compact />}
            {api && !showAnswer && <PageAnswer />}
            {!api ? error ? <Empty title="We couldn't connect your workspace">Use Retry above to connect again.</Empty>
              : <ConnectionLoading phase={connection} /> : showAnswer ? <CaseFile /> : <Routes>
              <Route path="/" element={<CaseFile />} />
              <Route path="/report" element={<ReportPage />} />
              <Route path="/overview" element={<Overview canManageSources={isAdmin} />} />
              <Route path="/incidents" element={<Incidents />} />
              <Route path="/incidents/:id" element={<IncidentDetail key={sourceScope + location.pathname} ask={ask} isAdmin={isAdmin} />} />
              <Route path="/runs" element={<Runs key={location.search} verdict={new URLSearchParams(location.search).get("verdict") || ""} />} />
              <Route path="/runs/:id" element={<RunDetail key={sourceScope + location.pathname} ask={ask} />} />
              <Route path="/logs" element={<Logs key={sourceScope} isAdmin={isAdmin} />} />
              <Route path="/project" element={isAdmin ? <Project key={sourceScope} /> : <Navigate to="/" replace />} />
              <Route path="/reviews" element={isAdmin ? <ReviewsPage /> : <Navigate to="/" replace />} />
              <Route path="/sources" element={isAdmin ? <Sources /> : <Navigate to="/" replace />} />
              <Route path="/audit" element={isAdmin ? <Audit /> : <Navigate to="/" replace />} />
              {auth.enabled && auth.user?.role === "admin" && <Route path="/users" element={<UserAdminPage />} />}
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>}
          </main>
        </div>
      </div>
      <div className="agent-scrim" data-open={agentModal || undefined} aria-hidden="true" onClick={() => setAgentMode("composer")} />
      {api ? <Suspense fallback={docked && agentShell("Loading the agent…")}>
        <ConnectedAgent key={sourceScope} {...agentView} docked={docked} />
      </Suspense> : docked && agentShell(error ? "Waiting for the backend…" : `Starting ${brand.name}…`)}
      {live.notices.length > 0 && <aside className="live-notices" aria-live="polite" aria-label={`${brand.name} noticed`} inert={agentModal}>
        {live.notices.map((notice) => <div key={notice.id} className={`live-notice ${notice.tone}`}>
          <span className="orb" aria-hidden="true"><Mark size={13} /></span>
          <p><strong>{brand.name} noticed</strong>{notice.text}</p>
          <div className="stack-inline">
            <button type="button" className="button compact primary" disabled={!agent.ready || agent.running}
              onClick={() => { ask(notice.prompt); live.dismiss(notice.id); }}>Look into it</button>
            <button type="button" className="icon-btn" aria-label="Dismiss" onClick={() => live.dismiss(notice.id)}><X size={15} /></button>
          </div>
        </div>)}
      </aside>}
      {modal?.kind === "search" && <SearchDialog close={close} />}
      {modal?.kind === "appearance" && <AppearanceDialog close={close} />}
      {modal?.kind === "projects" && <ProjectSwitcher close={close} />}
      {modal?.kind === "action" && <ActionDialog key={modal.operation} operation={modal.operation} defaults={modal.defaults} close={close} />}
      {modal?.kind === "review" && <ReviewDialog key={modal.id} id={modal.id} close={close} />}
    </div>
  </SessionProvider>;
}

loadBrand();
createRoot(document.getElementById("root")!).render(<StrictMode><BrowserRouter><AuthBoundary>{(auth) => <App auth={auth} />}</AuthBoundary></BrowserRouter></StrictMode>);
