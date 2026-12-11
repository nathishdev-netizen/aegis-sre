import { Database, FileDown, GitBranch, Plug, Radio, RefreshCw, Server, ShieldCheck, WandSparkles } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { items, object, str, timeLabel, words, type Data } from "./api";
import { useSession } from "./session";
import { actionLabels } from "./reviews";
import { Busy, DataView, Empty, Notice, Section, Status } from "./ui";

export function Sources() {
  const { api, snapshot, action, approvals, review } = useSession();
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
    <Section title="Log files" hint="Files configured on the server." action={snapshot.aegis.attached
      ? <button className="button compact" onClick={() => action("detach")}>Stop watching</button> : undefined}>
      {snapshot.sources.length ? <ul className="key-list">{snapshot.sources.map((id) => <li key={id}><span className="stack-inline"><Database size={17} />{id}
        {snapshot.aegis.project === id && <Status value="live" />}</span><div className="stack-inline">
        {snapshot.aegis.attached && snapshot.aegis.project !== id && <button className="button compact" onClick={() => action("combine", { source_id: id })}>Combine</button>}
        <button className="button compact primary" onClick={() => action("attach_source", { source_id: id })}>Watch file</button></div></li>)}</ul>
        : <Empty title="No log files configured">Add a file to AEGIS_AGENT_SOURCES in the backend environment.</Empty>}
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
    <Section title="Repositories" hint="Code Aegis may read for analysis and fix drafts. Read-only unless you allow writing."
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
      </li>)}</ul> : <Empty title="No repositories yet">Use Add repository to point Aegis at a local folder or a git URL.</Empty>}
    </Section>
    <Section title="Workspace controls" hint="Manage the local runtime and stored project data."><div className="inset stack-inline">
      <button disabled={!api} className="button" onClick={() => action("demo")}><Radio size={16} /> Start demo</button>
      <button disabled={!api} className="button" onClick={() => action("reset")}>Clear current run</button>
      <button disabled={!api} className="button" onClick={() => action("live_brief", { enabled: !snapshot.runtime.dev_mode })}>{snapshot.runtime.dev_mode ? "Disable live brief" : "Enable live brief"}</button>
      <button disabled={!api} className="button danger-quiet" onClick={() => action("wipe_project", { project: snapshot.aegis.project || "" })}>Delete project data</button>
    </div></Section>
  </>;
}

export function Project() {
  const { api, snapshot, action, approvals, review } = useSession();
  const { aegis } = snapshot;
  const [target, setTarget] = useState("");
  const [result, setResult] = useState<unknown>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const draft = approvals.find((entry) => entry.operation === "mark_purpose" && entry.project === aegis.project && entry.status === "succeeded");
  const steps = aegis.spec?.steps || [];
  const flow = object(aegis.project_flow);
  const nodes = items<Data>(flow.nodes);

  async function simulate() {
    if (!api || !target.trim()) return;
    setLoading(true); setError(""); setResult(undefined);
    try {
      const value = await api.query("simulate", { target: target.trim() });
      if (object(value).ok === false) setError(str(object(value).detail) || "Simulation unavailable.");
      else setResult(value);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Simulation failed."); }
    finally { setLoading(false); }
  }
  return <>
    <Section title="Project analysis" hint={aegis.project || "Attach a source to analyze its project."}>
      <div className="inset stack-inline">
        <button className="button primary" disabled={!aegis.attached || !snapshot.repositories.length} onClick={() => action("analyze")}><GitBranch size={16} /> Analyze repository</button>
        <button className="button" disabled={!aegis.attached} onClick={() => action("understand")}><WandSparkles size={16} /> Generate brief</button>
        <button className="button" disabled={!aegis.attached || !snapshot.repositories.length} onClick={() => action("build_code_graph")}>Build code graph</button>
      </div>
      {!snapshot.repositories.length && <p className="inset muted">Add a repository under Sources to enable code analysis.</p>}
      {aegis.understanding && <div className="inset"><DataView value={aegis.understanding} /></div>}
      {!!nodes.length && <ul className="key-list">{nodes.map((node, index) => <li key={str(node.id) || index}>
        <span className="stack-inline"><GitBranch size={15} />{str(node.label || node.name || node.id)}</span><small>{str(node.kind || node.type)}</small></li>)}</ul>}
      {!!Object.keys(flow).length && <details className="inset"><summary>Project flow details</summary><DataView value={flow} /></details>}
    </Section>
    <Section title="Expected flow" hint="Critical steps define whether a completed run achieved its purpose."
      action={<Status value={aegis.spec?.purpose_marked ? "Purpose set" : "Purpose unset"} />}>
      {steps.length ? <ul className="key-list">{steps.map((step, index) => <li key={str(step.template_id) || index}><span>{str(step.label)}</span>
        <Status value={step.critical ? "Critical" : step.required ? "Required" : "Optional"} /></li>)}</ul>
        : <Empty title="No expected steps yet">The flow is derived from correlated runs.</Empty>}
      <div className="inset stack-inline"><button className="button" disabled={!steps.length} onClick={() => action("mark_purpose")}><ShieldCheck size={16} /> Draft purpose</button>
        {draft && <button className="button primary" onClick={() => review(draft.id)}>View latest purpose draft</button>}</div>
    </Section>
    <Section title="Failure simulation" hint="Estimate the effect of a service or dependency failing.">
      <form className="toolbar" onSubmit={(event) => { event.preventDefault(); void simulate(); }}><input value={target} onChange={(event) => setTarget(event.target.value)} placeholder="Service or dependency" aria-label="Simulation target" />
        <button className="button" disabled={!target.trim() || !aegis.attached || loading}>Simulate</button></form>
      {loading && <div className="inset"><Busy label="Simulating…" /></div>}
      {error && <div className="inset"><Notice error>{error}</Notice></div>}
      {result !== undefined && <div className="inset"><Notice>Simulated impact</Notice><DataView value={result} /></div>}
    </Section>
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
        link.href = url; link.download = "aegis-audit.html"; link.click();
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
