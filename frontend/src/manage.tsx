import { Database, FileDown, FolderPlus, GitBranch, Plug, Radio, RefreshCw, Server, ShieldCheck, WandSparkles } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, items, object, sourceLabel, str, timeLabel, words, type Data, type ProjectSource } from "./api";
import { useSession } from "./session";
import { ProjectAccess, useAuth } from "./auth";
import { actionLabels } from "./reviews";
import { Busy, DataView, Empty, Notice, Section, Status } from "./ui";
import { Brief } from "./brief";
import { affectedRoutes, CodeFlow, SimulationReport, type Entry } from "./codeflow";

/** Each project with what it reads and the code it comes from. */
function Projects() {
  const { api, snapshot, action } = useSession();
  const auth = useAuth();
  const managesPeople = auth.enabled && auth.user?.role === "admin";
  const projects = snapshot.projects ?? [];
  const current = snapshot.atandra.project || "";
  const fileRef = (source: ProjectSource) => source.kind === "file"
    ? { kind: "file", source_id: source.ref } : { kind: "connector", connector: source.ref, service: source.service };
  return <Section title="Projects" hint="A project reads its sources together and drafts fixes in its linked repository."
    action={<button className="button compact primary" disabled={!api} onClick={() => action("project_create")}><FolderPlus size={15} /> New project</button>}>
    {projects.length ? <ul className="project-list">{projects.map((project) => {
      const live = project.id === current;
      return <li key={project.id} className="project-row">
        <div className="project-row-head">
          <div><strong>{project.name}</strong>{project.name !== project.id && <small className="mono muted"> {project.id}</small>}</div>
          <div className="stack-inline">
            {live ? <Status value="live" /> : <button className="button compact primary" disabled={!api || !project.sources.length}
              onClick={() => action("project_open", { project_id: project.id })}>Open</button>}
            <button className="button compact" disabled={!api} onClick={() => action("project_rename", { project_id: project.id, name: project.name })}>Rename</button>
            <button className="button compact danger-quiet" disabled={!api} onClick={() => action("project_remove", { project_id: project.id })}>Forget</button>
          </div>
        </div>
        <div className="project-parts">
          <div><p className="part-label">Sources</p>
            {project.sources.length ? <ul className="key-list">{project.sources.map((source) => <li key={`${source.kind}:${source.ref}:${source.service}`}>
              <span className="stack-inline">{source.kind === "file" ? <Database size={16} /> : <Plug size={16} />}{sourceLabel(source)}</span>
              <button className="button compact" onClick={() => action("project_source_remove", { project_id: project.id, ...fileRef(source) })}>Remove</button>
            </li>)}</ul> : <p className="muted">No sources yet. Add a log file or a connector to start reading.</p>}
            <button className="text-button" disabled={!api} onClick={() => action("project_source_add", { project_id: project.id })}>Add source</button>
          </div>
          <div><p className="part-label">Repositories</p>
            {project.repositories.length ? <ul className="key-list">{project.repositories.map((repo) => <li key={repo.repo_id}>
              <span className="stack-inline"><GitBranch size={16} />{repo.repo_id}{repo.default && <small className="muted">used for fixes</small>}</span>
              <div className="stack-inline">
                {!repo.default && <button className="button compact" onClick={() => action("project_repo_link", { project_id: project.id, repo_id: repo.repo_id, default: true })}>Use for fixes</button>}
                <button className="button compact" onClick={() => action("project_repo_unlink", { project_id: project.id, repo_id: repo.repo_id })}>Unlink</button>
              </div>
            </li>)}</ul> : <p className="muted">No repository linked. Fixes will ask which repository to use.</p>}
            <button className="text-button" disabled={!api || !snapshot.repositories.length}
              onClick={() => action("project_repo_link", { project_id: project.id })}>Link repository</button>
          </div>
          {managesPeople && <ProjectAccess project={project.id} />}
        </div>
      </li>;
    })}</ul> : <Empty title="No projects yet">Create a project, or watch a log file below to start one named after it.</Empty>}
  </Section>;
}

export function Sources() {
  const { api, snapshot, action, approvals, review } = useSession();
  const reading = new Set((snapshot.projects ?? []).find((project) => project.id === snapshot.atandra.project)?.sources
    .filter((source) => source.kind === "file").map((source) => source.ref));
  const [ports, setPorts] = useState<Data[]>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  async function discover() {
    if (!api) return;
    setPending(true); setError("");
    try { setPorts(items(await api.query("ports"))); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Could not discover ports."); }
    finally { setPending(false); }
  }

  return <>
    {!api && <Notice>Source controls become available when the backend is online.</Notice>}
    <Projects />
    <Section title="Log files" hint="Files configured on the server. Watch file opens a project named after the file." action={snapshot.atandra.attached
      ? <button className="button compact" onClick={() => action("detach")}>Stop watching</button> : undefined}>
      {snapshot.sources.length ? <ul className="key-list">{snapshot.sources.map((id) => <li key={id}><span className="stack-inline"><Database size={17} />{id}
        {(snapshot.atandra.project === id || reading.has(id)) && <Status value="live" />}</span><div className="stack-inline">
        {snapshot.atandra.attached && snapshot.atandra.project !== id && !reading.has(id) && <button className="button compact" onClick={() => action("combine", { source_id: id })}>Combine</button>}
        <button className="button compact primary" onClick={() => action("attach_source", { source_id: id })}>Watch file</button></div></li>)}</ul>
        : <Empty title="No log files configured">Add a file to ATANDRA_AGENT_SOURCES in the backend environment.</Empty>}
    </Section>
    <Section title="Local ports" hint="Discover services listening on the server."
      action={<button className="button compact" disabled={!api || pending} onClick={() => void discover()}><RefreshCw size={15} /> Discover ports</button>}>
      {error && <div className="inset"><Notice error>{error}</Notice></div>}
      {pending ? <div className="inset"><Busy label="Discovering ports…" /></div> : ports?.length ? <ul className="key-list">
        {ports.map((row, index) => <li key={index}><span className="stack-inline"><Server size={17} /><code>{str(row.port)}</code>{str(row.process)}</span>
          <button className="button compact" onClick={() => action("attach_port", { port: row.port })}>Watch port</button></li>)}</ul>
        : <p className="inset muted">{ports ? "No listening services found." : "Run discovery to list available ports."}</p>}
    </Section>
    <Section title="Connectors" hint="Opik, SigNoz or any MCP server. Each connector is its own project, with its own credentials."
      action={<div className="stack-inline">
        {!!snapshot.provider_profiles.length && <button className="button compact" disabled={!api} onClick={() => action("provider_add")}>From profile</button>}
        <button className="button compact" disabled={!api} onClick={() => action("connector_add")}><Plug size={15} /> Add connector</button></div>}>
      {snapshot.providers.providers.length ? <ul className="key-list connector-list">{snapshot.providers.providers.map((provider) => <li key={provider.name}>
        <div className="stack-inline"><strong>{provider.name}</strong><span className="muted">{provider.kind}</span>
          {provider.target && <span className="muted">{provider.target}</span>}<Status value={provider.status} /></div>
        <div className="stack-inline"><button className="button compact" onClick={() => action("provider_check", { name: provider.name })}>Check</button>
          <button className="button compact" onClick={() => action("provider_services", { name: provider.name })}>Discover services</button>
          <button className="button compact primary" onClick={() => action("provider_stream", { name: snapshot.providers.streaming_from === provider.name ? "" : provider.name })}>
            {snapshot.providers.streaming_from === provider.name ? "Stop" : "Watch"}</button>
          <button className="button compact" onClick={() => action("provider_remove", { name: provider.name })}>Remove</button></div>
      </li>)}</ul> : <Empty title="No connectors yet">Use Add connector to connect Opik, SigNoz or an MCP server.</Empty>}
      {!!approvals.filter((entry) => entry.operation === "provider_services" && entry.status === "succeeded").length &&
        <div className="inset"><button className="text-button" onClick={() => {
          const latest = approvals.find((entry) => entry.operation === "provider_services" && entry.status === "succeeded");
          if (latest) review(latest.id);
        }}>View latest service discovery</button></div>}
    </Section>
    <Section title="Repositories" hint="Code Atandra may read for analysis and fix drafts. Read-only unless you allow writing."
      action={<button className="button compact" disabled={!api} onClick={() => action("repo_add")}><GitBranch size={15} /> Add repository</button>}>
      {(snapshot.repository_details || []).length ? <ul className="key-list connector-list">{(snapshot.repository_details || []).map((repo) => <li key={repo.name}>
        <div className="stack-inline"><strong>{repo.name}</strong><span className="muted">{repo.kind}</span>
          <span className="muted">{repo.target}{repo.branch ? ` @ ${repo.branch}` : ""}</span>
          {repo.python && <span className="muted">python: {repo.python}</span>}
          <Status value={!repo.present ? "missing" : repo.writable ? "writable" : "read-only"} /></div>
        {repo.kind !== "environment" && <div className="stack-inline">
          <button className="button compact" onClick={() => action("repo_settings", { name: repo.name, python: repo.python || "", writable: repo.writable })}>Settings</button>
          {repo.kind === "git" && <button className="button compact" onClick={() => action("repo_update", { name: repo.name })}>Update</button>}
          <button className="button compact" onClick={() => action("repo_remove", { name: repo.name })}>Remove</button></div>}
      </li>)}</ul> : <Empty title="No repositories yet">Use Add repository to point Atandra at a local folder or a git URL.</Empty>}
    </Section>
    <Section title="Workspace controls" hint="Manage the local runtime and stored project data."><div className="inset stack-inline">
      <button disabled={!api} className="button" onClick={() => action("demo")}><Radio size={16} /> Start demo</button>
      <button disabled={!api} className="button" onClick={() => action("reset")}>Clear current run</button>
      <button disabled={!api} className="button" onClick={() => action("live_brief", { enabled: !snapshot.runtime.dev_mode })}>{snapshot.runtime.dev_mode ? "Disable live brief" : "Enable live brief"}</button>
      <button disabled={!api} className="button danger-quiet" onClick={() => action("wipe_project", { project: snapshot.atandra.project || "" })}>Delete project data</button>
    </div></Section>
  </>;
}

export function Project() {
  const { api, snapshot, action, approvals, review } = useSession();
  const { atandra } = snapshot;
  const [target, setTarget] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [entries, setEntries] = useState<Entry[]>([]);
  // What was simulated: the target, the chart node it came from (if any), and what came back.
  const [run, setRun] = useState<{ target: string; node: string; result?: Data; refused?: string }>();
  const simulation = useRef<HTMLDivElement>(null);
  const draft = approvals.find((entry) => entry.operation === "mark_purpose" && entry.project === atandra.project && entry.status === "succeeded");
  const steps = atandra.spec?.steps || [];
  const flow = object(atandra.project_flow);
  const nodes = items<Data>(flow.nodes);

  async function simulate(name = target, node = "") {
    name = name.trim();
    if (!api || !name) return;
    setTarget(name); setLoading(true); setError(""); setRun(undefined);
    simulation.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    try {
      let value: Data = {};
      // The backend is busy for a moment while a connector polls; wait rather than fail.
      for (let attempt = 0; ; attempt++) {
        try { value = object(await api.query("simulate", { target: name })); break; }
        catch (cause) {
          if (cause instanceof ApiError && cause.status === 409 && attempt < 15) { await new Promise((r) => setTimeout(r, 2000)); continue; }
          throw cause;
        }
      }
      const routes = affectedRoutes(entries, name, node);
      if (value.ok === false && !routes.length) setError(str(value.detail) || "Simulation unavailable.");
      // Atandra predicts outcomes only for dependencies and operations it has seen;
      // for any other function the code graph still says what would break.
      else setRun({ target: name, node, result: value.ok === false ? undefined : value,
        refused: value.ok === false ? "Atandra has no runtime prediction for this one: it predicts outcomes only for dependencies and operations it has seen in the logs. The call paths below come from the code graph." : undefined });
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Simulation failed."); }
    finally { setLoading(false); }
  }
  return <>
    <Section title="Project analysis" hint={atandra.project || "Attach a source to analyze its project."}>
      <div className="inset stack-inline">
        <button className="button primary" disabled={!atandra.attached || !snapshot.repositories.length} onClick={() => action("analyze")}><GitBranch size={16} /> Analyze repository</button>
        <button className="button" disabled={!atandra.attached} onClick={() => action("understand")}><WandSparkles size={16} /> Generate brief</button>
        <button className="button" disabled={!atandra.attached || !snapshot.repositories.length} onClick={() => action("build_code_graph")}>Build code graph</button>
      </div>
      {!snapshot.repositories.length && <p className="inset muted">Add a repository under Sources to enable code analysis.</p>}
      {atandra.project_summary?.text
        ? <div className="inset project-summary">
            {atandra.project_summary.text.split(/\n\s*\n/).map((paragraph, i) => <p key={i}>{paragraph}</p>)}
            <small className="muted">Written by AI from Atandra's code and log facts{atandra.project_summary.generated_at ? ` · ${atandra.project_summary.generated_at}` : ""}. Generate brief rewrites it.</small>
          </div>
        : atandra.attached && <p className="inset muted">No summary yet. Press Generate brief to write one.</p>}
      {atandra.understanding && <details className="inset"><summary>Details</summary><Brief text={str(atandra.understanding)} /></details>}
      {!!Object.keys(flow).length && <details className="inset"><summary>Project flow details ({nodes.length} parts)</summary><DataView value={flow} /></details>}
    </Section>
    <Section title="How this project works" hint="Each way in traced through the real function calls, from the code graph. No model is used.">
      <CodeFlow down={run?.node} onFlow={setEntries} onSimulate={(node) => void simulate(node.label, node.id)} />
    </Section>
    <Section title="Expected flow" hint="Critical steps define whether a completed run achieved its purpose."
      action={<Status value={atandra.spec?.purpose_marked ? "Purpose set" : "Purpose unset"} />}>
      {steps.length ? <ul className="key-list">{steps.map((step, index) => <li key={str(step.template_id) || index}><span>{str(step.label)}</span>
        <Status value={step.critical ? "Critical" : step.required ? "Required" : "Optional"} /></li>)}</ul>
        : <Empty title="No expected steps yet">The flow is derived from correlated runs.</Empty>}
      <div className="inset stack-inline"><button className="button" disabled={!steps.length} onClick={() => action("mark_purpose")}><ShieldCheck size={16} /> Draft purpose</button>
        {draft && <button className="button primary" onClick={() => review(draft.id)}>View latest purpose draft</button>}</div>
    </Section>
    <div ref={simulation} className="scroll-anchor">
    <Section title="Failure simulation" hint="Estimate the effect of a service, dependency or function failing. Or click any box in the chart above and choose What if this goes down?">
      <form className="toolbar" onSubmit={(event) => { event.preventDefault(); void simulate(); }}><input value={target} onChange={(event) => setTarget(event.target.value)} placeholder="Service, dependency or function" aria-label="Simulation target" />
        <button className="button" disabled={!target.trim() || !atandra.attached || loading}>Simulate</button>
        {run && <button type="button" className="button" onClick={() => { setRun(undefined); setError(""); }}>Clear</button>}</form>
      {loading && <div className="inset"><Busy label="Simulating…" /></div>}
      {error && <div className="inset"><Notice error>{error}</Notice></div>}
      {run && <div className="inset"><SimulationReport target={run.target} result={run.result} refused={run.refused}
        routes={affectedRoutes(entries, run.target, run.node)} /></div>}
    </Section>
    </div>
  </>;
}

export function Audit() {
  const { api, approvals, review } = useSession();
  const [window, setWindow] = useState("24h");
  const [report, setReport] = useState<Data>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function load(download = false) {
    if (!api) return;
    setBusy(true); setError("");
    try {
      if (download) {
        const response = await api.download(window);
        const url = URL.createObjectURL(await response.blob());
        const link = document.createElement("a");
        link.href = url; link.download = "atandra-audit.html"; link.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } else setReport(object(await api.query("audit", { window })));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Audit is unavailable."); }
    finally { setBusy(false); }
  }
  return <>
    <Section title="Run report" hint="Export recorded runs, verdicts, and baseline findings.">
      <div className="toolbar"><select value={window} onChange={(event) => { setWindow(event.target.value); setReport(undefined); }} aria-label="Audit time window">
        <option value="1">Last hour</option><option value="24h">Last 24 hours</option><option value="week">Last week</option><option value="month">Last month</option></select>
        <button className="button" disabled={!api || busy} onClick={() => void load()}>Load report</button>
        <button className="button" disabled={!api || busy} onClick={() => void load(true)}><FileDown size={16} /> Download HTML</button></div>
      {busy && <div className="inset"><Busy /></div>}
      {error && <div className="inset"><Notice error>{error}</Notice></div>}
      {report && <div className="inset stack"><p>{str(report.summary) || `${str(report.total_runs) || "0"} recorded runs`}</p>
        {!!Object.keys(object(report.verdict_counts)).length && <dl className="details">
          {Object.entries(object(report.verdict_counts)).map(([verdict, total]) => <div key={verdict}><dt><Status value={verdict} /></dt><dd>{str(total)}</dd></div>)}
        </dl>}
        <details><summary>Report data</summary><DataView value={report} /></details></div>}
    </Section>
    <Section title="Recent decisions" hint="Operator decisions and their results." action={<Link className="text-button" to="/reviews">Review history</Link>}>
      {approvals.filter((item) => item.decided_at).length ? <ul className="key-list">{approvals.filter((item) => item.decided_at).slice(0, 10).map((item) =>
        <li key={item.id}><button className="text-button" onClick={() => review(item.id)}>{actionLabels[item.operation] || words(item.operation)}</button>
          <span className="stack-inline"><time className="mono muted">{timeLabel(item.decided_at)}</time><Status value={item.status} /></span></li>)}</ul>
        : <Empty title="No operator decisions recorded" />}
    </Section>
  </>;
}
