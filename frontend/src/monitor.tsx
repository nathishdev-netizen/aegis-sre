import { Activity, ArrowUpRight, CircleAlert, FileText, GitBranch, Radio, Search, Sparkles, Waypoints } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { count, items, object, str, words, type Data, type Incident, type LogLine, type Run } from "./api";
import { useSession } from "./session";
import { Busy, DataView, Empty, Evidence, LogsTable, Notice, Section, Status } from "./ui";
import { Diff } from "./reviews";
import { VerifyReport } from "./fixview";
import { Outcome, RunStrip } from "./blocks";
import { FlowMap, IncidentLine } from "./sre";
import { PinButton } from "./casefile";
import { usePageFilters } from "./workspace";

export type Ask = (prompt: string, label?: string) => void;

/** One wording for run outcomes everywhere they are listed. */
export const outcomeLabel = (name: string) =>
  name === "hollow" ? "completed, step skipped" : name === "achieved" ? "completed" : name;

function incidentTitle(incident: Incident) {
  const signal = incident.signals?.find((entry) => entry.id === incident.ranked_cause) || incident.signals?.[0];
  return str(items<string>(signal?.evidence)[0]) || str(signal?.metric) || incident.evidence?.[0] || "Incident " + incident.id;
}

function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (value: string) => void; placeholder: string }) {
  return <label className="search"><Search size={16} /><input value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} aria-label={placeholder} /></label>;
}

function Contains({ children }: { children: React.ReactNode }) { return <div className="table-wrap">{children}</div>; }

export function IncidentTable({ rows }: { rows: Incident[] }) {
  return rows.length ? <Contains><table className="incident-table"><thead><tr><th>Finding</th><th>Severity</th><th>Status</th><th>Observed</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.id}><td><Link className="entity-link" to={`/incidents/${encodeURIComponent(row.id)}`}>
      <span>{incidentTitle(row)}</span><small>{row.id}</small></Link></td><td><Status value={row.severity} /></td>
      <td><Status value={row.status} /></td><td className="mono">{row.opened_at || "—"}</td></tr>)}</tbody></table></Contains>
    : <Empty title="No incidents to show">Findings appear here when a signal is detected.</Empty>;
}

export function Overview({ canManageSources }: { canManageSources: boolean }) {
  const { api, connection, snapshot } = useSession();
  const { atandra, runtime } = snapshot;
  const incidents = atandra.incidents || [];
  const runs = atandra.verdicts || [];
  const logs = atandra.events || runtime.log_lines || [];
  const active = incidents.filter((row) => row.status !== "resolved").length;
  const hollow = runs.filter((row) => row.verdict === "hollow").length;
  const source = atandra.source?.label || (runtime.source?.type && runtime.source.type !== "idle" ? runtime.source.label : "");
  const metrics = [
    { label: "Active incidents", value: active, icon: CircleAlert, link: "/incidents", attention: active > 0 },
    { label: "Recent runs", value: runs.length, icon: GitBranch, link: "/runs" },
    { label: "Completed, step skipped", value: hollow, icon: Waypoints, link: "/runs?verdict=hollow" },
    { label: "Events observed", value: Number(atandra.stats?.events ?? logs.length), icon: Activity, link: "/logs" },
  ];
  return <>
    <section className="source-banner" aria-labelledby="overview-source-title">
      <span className="source-icon"><Radio size={21} /></span>
      <div><div className="source-heading"><h2 id="overview-source-title">{source ? "Current source" : canManageSources ? "Watch a source" : "No source selected"}</h2>
        {source && <Status value={atandra.source?.healthy === false ? "error" : connection} />}</div>
        <p title={atandra.source?.detail}>{source ? <><strong>{source}</strong>{atandra.source?.healthy === false && atandra.source.detail && ` · ${atandra.source.detail}`}</>
          : canManageSources ? "Choose a log file, local port, or connector to start observing runs." : "Live telemetry appears when a source is connected."}</p></div>
      {api && canManageSources && (source ? <Link className="button" to="/sources">Manage sources</Link>
        : <Link className="button primary" to="/sources">Choose source</Link>)}
    </section>
    <div className="metrics card" role="group" aria-label="Workspace metrics">{metrics.map(({ label, value, icon: Icon, link, attention }) =>
      <Link key={label} to={link} className="metric" data-attention={attention || undefined}>
        <span className="metric-label"><Icon size={16} /> {label}</span><strong>{api ? count(value) : "—"}</strong>
        <ArrowUpRight className="metric-arrow" size={15} aria-hidden="true" />
      </Link>)}</div>
    <div className="overview-grid">
      <Section title="Recent incidents" action={<Link className="text-button" to="/incidents">All incidents</Link>}>
        <IncidentTable rows={[...incidents].reverse().slice(0, 5)} />
      </Section>
      <div className="overview-secondary">
        <Section title="Run verdicts" action={<Link className="text-button" to="/runs">View runs</Link>}>
          {runs.length ? <div className="verdict-bars">{["achieved", "degraded", "failed", "hollow", "unknown"].map((name) => {
            const total = runs.filter((run) => run.verdict === name).length;
            return <Link to={`/runs?verdict=${name}`} className="bar-row" key={name}><span>{outcomeLabel(name)}</span><span className="bar"><i style={{ width: `${total / runs.length * 100}%` }} /></span><b>{total}</b></Link>;
          })}</div> : <Empty title="No verdicts yet">Run evidence appears after the source has enough activity.</Empty>}
        </Section>
        <Section title="Live activity" action={<Link className="text-button" to="/logs">View logs</Link>}>
          {logs.length ? <ul className="activity-list">{logs.slice(-4).reverse().map((row, index) => <li key={index}>
            <span className="mono muted">{row.ts || row.timestamp || "—"}</span><code>{row.text || row.message || row.line}</code></li>)}</ul>
            : <Empty title="Waiting for events">The stream starts when a source is attached.</Empty>}
        </Section>
      </div>
    </div>
  </>;
}

export function Incidents() {
  const { snapshot } = useSession();
  const [{ search, status, severity }, setFilters] = usePageFilters("/incidents");
  const rows = [...(snapshot.atandra.incidents || [])].reverse().filter((item) =>
    (!status || (status === "active" ? item.status !== "resolved" : status === item.status)) && (!severity || severity === item.severity)
    && `${item.id} ${incidentTitle(item)}`.toLowerCase().includes(search.toLowerCase()));
  return <Section title="Incident queue" hint={`${rows.length} matching incidents`}>
    <div className="toolbar"><SearchBox value={search} onChange={(search) => setFilters({ search })} placeholder="Search incidents" />
      <select value={status} onChange={(e) => setFilters({ status: e.target.value })} aria-label="Incident status"><option value="">All statuses</option><option value="active">Unresolved</option>
        {["open", "forming", "resolved"].map((value) => <option key={value}>{value}</option>)}</select>
      <select value={severity} onChange={(e) => setFilters({ severity: e.target.value })} aria-label="Incident severity"><option value="">All severities</option>
        {["P1", "P2", "P3", "P4"].map((value) => <option key={value}>{value}</option>)}</select></div>
    <IncidentTable rows={rows} />
  </Section>;
}

function IncidentAssignmentControl({ incidentId, openedAt, isAdmin }: { incidentId: string; openedAt: string; isAdmin: boolean }) {
  const { api } = useSession();
  const [data, setData] = useState<Data>({});
  const [selection, setSelection] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  async function load() {
    if (!api) return;
    try {
      const result = await api.incidentAssignment(incidentId, openedAt);
      setData(result);
      const assignment = object(result.assignment);
      setSelection(assignment.assignee_type ? `${str(assignment.assignee_type)}:${str(assignment.assignee_id)}` : "");
      setError("");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not load assignment"); }
  }
  useEffect(() => { void load(); }, [api, incidentId, openedAt]);
  const assignment = object(data.assignment);
  const options = object(data.options);
  async function save() {
    if (!api) return;
    const [type, ...rest] = selection.split(":");
    setBusy(true);
    try {
      await api.setIncidentAssignment({ incident_id: incidentId, opened_at: openedAt,
        assignee_type: type || null, assignee_id: rest.join(":") || null });
      await load();
      setSaved(true);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not save assignment"); }
    finally { setBusy(false); }
  }
  return <div className="incident-assignment inset">
    <strong>Assigned to</strong>
    {isAdmin ? <>
      <select aria-label="Assign incident" value={selection} onChange={(event) => { setSelection(event.target.value); setSaved(false); }}>
        <option value="">Unassigned</option>
        {items<Data>(options.users).length > 0 && <optgroup label="Users">{items<Data>(options.users).map((user) =>
          <option key={str(user.id)} value={`user:${str(user.id)}`}>{str(user.name)} · {str(user.email)}</option>)}</optgroup>}
        {items<Data>(options.teams).length > 0 && <optgroup label="Teams">{items<Data>(options.teams).map((team) =>
          <option key={str(team.id)} value={`team:${str(team.id)}`}>{str(team.name)}</option>)}</optgroup>}
      </select>
      <button className="button compact" disabled={busy} onClick={() => void save()}>{busy ? "Saving…" : "Save assignment"}</button>
      {saved && <small className="muted" role="status">Saved</small>}
    </> : <span>{str(assignment.assignee_name) || "Unassigned"}</span>}
    {error && <small className="auth-error" role="alert">{error}</small>}
  </div>;
}

const failure = (value: unknown) => object(value).ok === false && str(object(value).detail || object(value).error);

export function IncidentDetail({ ask, isAdmin = false }: { ask: Ask; isAdmin?: boolean }) {
  const { id = "" } = useParams();
  const { snapshot, api, action, approvals, review } = useSession();
  const row = snapshot.atandra.incidents?.find((incident) => incident.id === id);
  const [tab, setTab] = useState("Evidence");
  const [output, setOutput] = useState<unknown>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState("");
  if (!row) return <Empty title="Incident is not in the current view" action={<Link className="button" to="/incidents">Back to incidents</Link>}>
    The source may have changed or the incident may no longer be retained.</Empty>;
  const signals = row.signals || [];
  const traces = [...new Set(signals.map((signal) => str(signal.trace_id)).filter(Boolean))];
  // Only this run's reviews: incident ids restart every run, so an older
  // "INC-6" review belongs to a different incident. They stay under Reviews.
  const fixes = approvals.filter((entry) => entry.project === snapshot.atandra.project && entry.current !== false
    && entry.review.parameters?.incident_id === id
    && ["draft_fix", "apply_fix", "record_outcome"].includes(entry.operation));
  async function query(name: string, params: Data = { incident_id: id }) {
    if (!api) return;
    setLoading(true); setOutput(undefined); setError("");
    try {
      const result = await api.query(name, params);
      const detail = failure(result);
      if (detail) setError(detail);
      else setOutput(result);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "The query failed."); }
    finally { setLoading(false); }
  }
  return <>
    <Link className="breadcrumb" to="/incidents">Incidents / {id}</Link>
    <Section title={incidentTitle(row)} hint={`Observed ${row.opened_at || "in this session"}`} action={<div className="stack-inline"><Status value={row.severity} /><Status value={row.status} /></div>}>
      <div className="inset stack-inline"><button className="button primary" onClick={() => ask(`investigate ${id}`, `Investigate ${id}`)}><Sparkles size={16} /> Investigate</button>
        <button className="button" onClick={() => ask(`explain ${id}`, `Explain ${id}`)}>Explain</button>
        {isAdmin && <button className="button" onClick={() => { setTab("Fix"); setOutput(undefined); setError(""); }}>Review fixes</button>}
        <PinButton kind="incident" target={id} /></div>
      <IncidentAssignmentControl incidentId={row.id} openedAt={row.opened_at || ""} isAdmin={isAdmin} />
      {snapshot.atandra.model?.available === false && <div className="inset"><Notice>Model reasoning is unavailable. Live evidence and run details are still available.</Notice></div>}
      <div className="tabs" aria-label="Incident view">{["Evidence", "Timeline", "History", ...(isAdmin ? ["Fix"] : [])].map((name) =>
        <button key={name} type="button" className={tab === name ? "selected" : ""} aria-pressed={tab === name}
          onClick={() => { setTab(name); setOutput(undefined); setError(""); }}>{name}</button>)}</div>
      <div className="incident-view" key={tab}>
        {tab === "Evidence" && <><Evidence lines={row.evidence} />
          {!!traces.length && <div className="inset stack-inline">{traces.map((trace) => <Link className="button compact" key={trace} to={`/runs/${encodeURIComponent(trace)}`}>Run {trace}</Link>)}</div>}
          {!!signals.length && <ul className="key-list">{signals.map((signal, index) => <li key={str(signal.id) || index}><span>
            <strong>{str(signal.detector) || "Signal"}</strong> <small>{str(signal.metric)}</small></span>
            {isAdmin && !!signal.template_id && <button className="button compact" onClick={() => action("suppress", { template_id: signal.template_id })}>Review suppression</button>}</li>)}</ul>}
          {!!row.hypothesis && <details className="inset"><summary>Recorded hypothesis</summary><DataView value={row.hypothesis} /></details>}</>}
        {tab === "Timeline" && (row.timeline?.length ? <div className="inset"><IncidentLine rows={row.timeline.map((event) => ({
          ts: str(event.ts || event.at || event.time), detail: str(event.text || event.label || event.event || event.detail) || JSON.stringify(event) }))} /></div>
          : <Empty title="No incident timeline retained" />)}
        {tab === "History" && <div className="inset stack">
          {row.precedents?.length ? <DataView value={row.precedents} /> : <p className="muted">No linked precedents.</p>}
          <form className="toolbar bare" onSubmit={(event) => { event.preventDefault(); void query("history", { query: history }); }}>
            <SearchBox value={history} onChange={setHistory} placeholder="Search past incidents" />
            <button className="button" disabled={!history.trim() || loading}>Search history</button></form></div>}
        {tab === "Fix" && isAdmin && <div className="inset stack">
          <div className="stack-inline"><button className="button primary" onClick={() => action("draft_fix", { incident_id: id })}>Draft fix</button>
            <button className="button" disabled={loading} onClick={() => void query("proposal")}>View proposal</button>
            <button className="button" onClick={() => action("apply_fix", { incident_id: id })}>Review apply</button>
            <button className="button" onClick={() => action("retry_fix", { incident_id: id })}>Reset attempt limit</button></div>
          <div className="stack-inline"><button className="button" onClick={() => action("record_outcome", { incident_id: id })}>Record outcome</button>
            <button className="button" disabled={loading} onClick={() => void query("verify_fix")}>Verify fix</button>
            {row.outcome && <Status value={row.outcome} />}</div>
          {!!fixes.length && <ul className="key-list">{fixes.map((entry) => <li key={entry.id}><button className="text-button" onClick={() => review(entry.id)}>{words(entry.operation)}</button><Status value={entry.status} /></li>)}</ul>}
        </div>}
      </div>
      {loading && <div className="inset"><Busy /></div>}
      {error && <div className="inset"><Notice error>{error}</Notice></div>}
      {output !== undefined && <div className="inset">{object(output).patch ? <>
        <Diff patch={str(object(output).patch)} />
        {object(output).proposal ? <details><summary>Full proposal</summary><DataView value={object(output).proposal} /></details> : null}
      </> : "headline" in object(output) ? <VerifyReport value={output} /> : <DataView value={output} />}</div>}
    </Section>
  </>;
}

export function Runs({ verdict = "" }: { verdict?: string }) {
  const { snapshot } = useSession();
  const [{ verdict: filter, search }, setFilters] = usePageFilters("/runs");
  useEffect(() => { if (verdict) setFilters({ verdict }); }, [verdict]);
  const strips = snapshot.atandra.run_strips || {};
  // Before a purpose is marked, the outcome derived from the usual steps stands in for "unknown".
  const outcome = (row: Run) => row.verdict === "unknown" && strips[row.trace_id]?.derived ? strips[row.trace_id].outcome : row.verdict;
  const rows = [...(snapshot.atandra.verdicts || [])].reverse().filter((row) =>
    (!filter || outcome(row) === filter) && `${row.trace_id} ${row.service || ""} ${row.reason || ""}`.toLowerCase().includes(search.toLowerCase()));
  return <Section title="Recent runs" hint="Each mark is a step. An empty mark is a step most runs take that this one skipped.">
    <div className="toolbar"><SearchBox value={search} onChange={(search) => setFilters({ search })} placeholder="Search runs" />
      <select aria-label="Run outcome" value={filter} onChange={(e) => setFilters({ verdict: e.target.value })}><option value="">All outcomes</option>
        {["achieved", "hollow", "failed", "incomplete", "degraded", "unknown"].map((name) => <option key={name} value={name}>
          {outcomeLabel(name)}</option>)}</select></div>
    {rows.length ? <Contains><table><thead><tr><th>Run</th><th>Steps</th><th>Outcome</th><th>Duration</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.trace_id}><td><Link className="entity-link" to={`/runs/${encodeURIComponent(row.trace_id)}`}>
        <span className="mono">{row.trace_id}</span><small>{strips[row.trace_id]?.missing.length ? `Skipped ${strips[row.trace_id].missing.join(", ")}` : row.service}</small></Link></td>
        <td><RunStrip marks={strips[row.trace_id]?.marks} /></td><td><Outcome value={outcome(row)} /></td>
        <td className="mono">{row.duration_s == null ? "—" : `${row.duration_s.toFixed(2)}s`}</td></tr>)}</tbody></table></Contains>
      : <Empty title="No matching runs">Attach a log with correlated events or change the filters.</Empty>}
  </Section>;
}

function RunSteps({ run, lines }: { run?: Run; lines: LogLine[] }) {
  return <div>{run?.reason && <p className="inset muted">{run.reason}</p>}{!!run?.expected?.length &&
    <ul className="key-list">{run.expected.map((step, index) => <li key={index}>{step.label}<Status value={step.ran ? "Observed" : "Missing"} /></li>)}</ul>}
    <LogsTable lines={lines} /></div>;
}

export function RunDetail({ ask }: { ask: Ask }) {
  const { id = "" } = useParams();
  const { snapshot, api } = useSession();
  const row = snapshot.atandra.verdicts?.find((entry) => entry.trace_id === id);
  const [lines, setLines] = useState<LogLine[]>();
  const [note, setNote] = useState("");
  const [comparison, setComparison] = useState("");
  const peer = snapshot.atandra.verdicts?.find((entry) => entry.trace_id === comparison);
  const strip = snapshot.atandra.run_strips?.[id];
  useEffect(() => {
    if (!api) return;
    const controller = new AbortController();
    void api.query("run", { run_id: id }, controller.signal).then((data) => {
      if (controller.signal.aborted) return;
      if (Array.isArray(data)) setLines(data);
      else setNote(str(object(data).error || object(data).detail) || "This run is outside the recent event window.");
    }).catch((error: unknown) => { if (!controller.signal.aborted) setNote(error instanceof Error ? error.message : "Run details unavailable."); });
    return () => controller.abort();
  }, [api, id, snapshot.atandra.project]);
  return <>
    <Link className="breadcrumb" to="/runs">Runs / {id}</Link>
    <Section title={id} hint={row?.service || "Run detail"} action={<div className="stack-inline">
      {strip?.derived ? <Outcome value={strip.outcome} /> : <Status value={row?.verdict} />}
      <PinButton kind="run" target={id} />
      <button className="button compact" onClick={() => ask(`Why did ${id} turn out this way?`)}><Sparkles size={15} /> Ask about this run</button></div>}>
      {strip && <div className="inset"><FlowMap marks={strip.marks} /></div>}
      {note && <div className="inset"><Notice>{note}</Notice></div>}
      {!lines && !row && !note && api && <div className="inset"><Busy label="Loading run…" /></div>}
      <div className="toolbar"><label className="stack-inline">Compare with<select value={comparison} onChange={(e) => setComparison(e.target.value)}>
        <option value="">Choose a recent run</option>{(snapshot.atandra.verdicts || []).filter((entry) => entry.trace_id !== id).map((entry) =>
          <option value={entry.trace_id} key={entry.trace_id}>{entry.trace_id} · {entry.verdict}</option>)}</select></label></div>
      <div className={peer ? "columns run-comparison" : ""}><RunSteps run={row} lines={lines || row?.steps || []} />
      {peer && <div><div className="inset stack-inline"><strong>{peer.trace_id}</strong><Status value={peer.verdict} /></div><RunSteps run={peer} lines={peer.steps || []} /></div>}</div>
    </Section>
    {!!row?.evidence?.length && <Section title="Run evidence"><Evidence lines={row.evidence} /></Section>}
  </>;
}

export function Logs({ isAdmin = false }: { isAdmin?: boolean }) {
  const { snapshot, action, api } = useSession();
  const live = snapshot.atandra.events ?? snapshot.runtime.log_lines ?? [];
  const [paused, setPaused] = useState<LogLine[] | null>(null);
  const [{ text, level, service }, setFilters] = usePageFilters("/logs");
  const visible = paused ?? live;
  const levels = useMemo(() => [...new Set(visible.map((row) => row.level).filter(Boolean))], [visible]);
  const services = useMemo(() => [...new Set(visible.map((row) => row.service).filter(Boolean))], [visible]);
  const rows = visible.filter((row) => (!level || row.level === level) && (!service || row.service === service)
    && (row.text || row.message || row.line || "").toLowerCase().includes(text.toLowerCase()));
  return <Section title="Event stream" hint={`${rows.length} events in the current window`}
    action={<div className="stack-inline"><button className="button compact" onClick={() => setPaused(paused ? null : [...live])}>{paused ? "Resume display" : "Pause display"}</button>
      {isAdmin && <button className="button compact" disabled={!api} onClick={() => action("ingest")}><FileText size={15} /> Add line</button>}</div>}>
    <div className="toolbar"><SearchBox value={text} onChange={(text) => setFilters({ text })} placeholder="Filter messages" />
      <select aria-label="Log level" value={level} onChange={(e) => setFilters({ level: e.target.value })}><option value="">All levels</option>{level && !levels.includes(level) && <option>{level}</option>}{levels.map((item) => <option key={item}>{item}</option>)}</select>
      <select aria-label="Log service" value={service} onChange={(e) => setFilters({ service: e.target.value })}><option value="">All services</option>{service && !services.includes(service) && <option>{service}</option>}{services.map((item) => <option key={item}>{item}</option>)}</select>
      {paused && <Status value="paused" />}</div>
    <LogsTable lines={[...rows].reverse()} />
  </Section>;
}
