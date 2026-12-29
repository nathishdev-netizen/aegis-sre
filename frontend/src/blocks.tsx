import { BookmarkCheck, BookmarkPlus, Check, ClipboardCheck, FileText } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { useAgentStore, type Block } from "./agent-store";
import { items, object, str, words, type Data } from "./api";
import { useReport, type Pin } from "./report";
import { actionLabels } from "./reviews";
import { useSession } from "./session";
import { FlowMap, IncidentLine } from "./sre";
import { reportName, useBrand } from "./brand";
import { DataView, Status } from "./ui";

type Mark = { event: string; service: string; state: "ran" | "missing" | "error" | "extra"; critical?: boolean };
const markLabel = { ran: "ran", missing: "missing", error: "error", extra: "unexpected" };

/** A run drawn as its steps: solid when a step ran, an empty outline when it was skipped. */
export function RunStrip({ marks }: { marks: unknown }) {
  const rows = items<Mark>(marks);
  if (!rows.length) return null;
  const summary = rows.map((mark) => `${mark.event} ${markLabel[mark.state]}`).join(", ");
  return <span className="run-strip" role="img" aria-label={summary}>
    {rows.map((mark, index) => <span key={index} className={`mark ${mark.state}`} title={`${mark.event} · ${markLabel[mark.state]}`} />)}
  </span>;
}

const outcomeLabel: Record<string, string> = {
  hollow: "completed, step skipped", failed: "failed", achieved: "completed", incomplete: "not finished", degraded: "degraded",
};
export function Outcome({ value }: { value: unknown }) {
  const outcome = str(value) || "unknown";
  return <span className={`outcome ${outcome}`}>{outcomeLabel[outcome] || words(outcome)}</span>;
}

function Ask({ prompt, children }: { prompt: string; children: ReactNode }) {
  const agent = useAgentStore();
  return <button type="button" className="ask-link" disabled={!agent.ready || agent.running} onClick={() => agent.send(prompt)}>{children}</button>;
}

/** What Atandra actually did to reach the answer, step by step. */
export function Activity({ block, live = false }: { block: Block; live?: boolean }) {
  const steps = items<Data>(block.steps);
  return <details className="trail">
    <summary><Check size={13} />{live ? "Checking the details…" : "How I checked this"}
      <span className="chip-aside">{steps.length} {steps.length === 1 ? "step" : "steps"}</span></summary>
    <ol>{steps.map((step, index) => <li key={index} style={{ animationDelay: `${index * 110}ms` }}>
      <span className="tick" aria-hidden="true"><Check size={11} strokeWidth={3} /></span>
      <span>{str(step.label)}{str(step.detail) && <small>{str(step.detail)}</small>}</span>
    </li>)}</ol>
  </details>;
}

function Finding({ block }: { block: Block }) {
  return <div className={`finding ${str(block.tone)}`}><p className="finding-title">{str(block.title)}</p>
    {str(block.detail) && <p className="finding-detail">{str(block.detail)}</p>}</div>;
}

function Stats({ block }: { block: Block }) {
  return <dl className="figures">{items<Data>(block.items).map((item) => {
    const body = <><dd className={str(item.tone)}>{str(item.value)}</dd><dt>{str(item.label)}</dt></>;
    return <div key={str(item.label)}>{str(item.link) ? <Link to={str(item.link)}>{body}</Link>
      : str(item.prompt) ? <Ask prompt={str(item.prompt)}>{body}</Ask> : body}</div>;
  })}</dl>;
}

function Runs({ block }: { block: Block }) {
  const runs = items<Data>(block.runs);
  return <>
    <h3>{str(block.title)}</h3>
    <ul className="run-rows">{runs.map((run) => <li key={str(run.trace_id)}>
      <Link className="mono" to={`/runs/${encodeURIComponent(str(run.trace_id))}`}>{str(run.trace_id)}</Link>
      <RunStrip marks={run.marks} />
      <Outcome value={run.outcome} />
      <span className="mono muted">{str(run.opened_at)}</span>
    </li>)}</ul>
    {items(block.expected).length > 0 && <p className="strip-key">
      <span><span className="mark ran" /> step ran</span><span><span className="mark missing" /> usual step skipped</span>
      <span><span className="mark error" /> error</span></p>}
  </>;
}

function Steps({ run }: { run: Data }) {
  const lines = items<Data>(run.lines);
  return <ol className="steps">{items<Mark>(run.marks).map((mark, index) => {
    const line = lines.find((row) => str(row.text).includes(mark.event));
    return <li key={index} className={mark.state}><span className={`mark ${mark.state}`} />
      <span className="step-name">{mark.event}<small>{mark.service}</small></span>
      <span className="mono muted">{mark.state === "missing" ? "skipped" : str(line?.ts)}</span></li>;
  })}</ol>;
}

function RunBlock({ block }: { block: Block }) {
  return <>
    <header className="block-head-row"><h3><Link className="mono" to={`/runs/${encodeURIComponent(str(block.trace_id))}`}>{str(block.trace_id)}</Link></h3>
      <Outcome value={block.outcome} /></header>
    <FlowMap marks={block.marks} />
    <Steps run={block} />
    <details><summary>All {items(block.lines).length} log lines</summary>
      <pre className="log-lines">{items<Data>(block.lines).map((line) => str(line.text)).join("\n")}</pre></details>
  </>;
}

function Compare({ block }: { block: Block }) {
  const left = object(block.left), right = object(block.right);
  return <>
    <h3>{str(left.trace_id)} next to a run that completed</h3>
    <div className="compare">{[left, right].map((run) => <div key={str(run.trace_id)}>
      <p className="compare-head"><Link className="mono" to={`/runs/${encodeURIComponent(str(run.trace_id))}`}>{str(run.trace_id)}</Link> <Outcome value={run.outcome} /></p>
      <Steps run={run} /></div>)}</div>
  </>;
}

function Pattern({ block }: { block: Block }) {
  return <>
    <h3>{str(block.title)}</h3>
    <table className="plain-table"><thead><tr><th>Value</th><th>Affected runs</th><th>Healthy runs</th></tr></thead>
      <tbody>{items<Data>(block.rows).map((row) => <tr key={`${str(row.field)}=${str(row.value)}`}>
        <td className="mono">{str(row.field)}={str(row.value)}</td><td>all {str(row.affected)}</td>
        <td>{str(row.others)} of {str(row.others_total)}</td></tr>)}</tbody></table>
  </>;
}

function EvidenceBlock({ block }: { block: Block }) {
  return <>
    <h3>{str(block.title) || "Evidence"}</h3>
    <details className="technical-details"><summary>View supporting log entries</summary>
      <ol className="cited">{items<string>(block.lines).map((line, index) => <li key={index}><code>{str(line)}</code></li>)}</ol>
    </details>
  </>;
}

function Solution({ block }: { block: Block }) {
  const { action, api } = useSession();
  return <>
    <h3>{str(block.title) || "What to do"}</h3>
    <ol className="plan-steps">{items<Data>(block.steps).map((step, index) => {
      const act = object(step.action);
      return <li key={index}><div><strong>{str(step.title)}</strong>{str(step.text) && <p>{str(step.text)}</p>}</div>
        <div className="step-actions">
          {str(act.operation) && <button type="button" className="button compact primary" disabled={!api}
            onClick={() => action(str(act.operation), object(act.args))}>{str(act.label) || actionLabels[str(act.operation)] || "Review action"}</button>}
          {str(step.prompt) && <Ask prompt={str(step.prompt)}>{str(step.title)}</Ask>}
          {str(step.link) && <Link className="button compact" to={str(step.link)}>{str(step.link_label) || "Open"}</Link>}
        </div></li>;
    })}</ol>
  </>;
}

function Incidents({ block }: { block: Block }) {
  return <>
    <h3>Incidents</h3>
    <ul className="incident-rows">{items<Data>(block.items).map((row) => <li key={str(row.id)}>
      <Link to={`/incidents/${encodeURIComponent(str(row.id))}`}><span className="mono">{str(row.id)}</span>{str(row.title)}</Link>
      <Status value={str(row.severity)} /><Status value={str(row.status)} /></li>)}</ul>
  </>;
}

function IncidentBlock({ block }: { block: Block }) {
  const radius = object(block.blast_radius);
  return <>
    <header className="block-head-row"><h3><Link to={`/incidents/${encodeURIComponent(str(block.id))}`}>
      <span className="mono">{str(block.id)}</span> {str(block.title)}</Link></h3>
      <span className="stack-inline"><Status value={str(block.severity)} /><Status value={str(block.status)} /></span></header>
    {items(block.cause_why).length > 0 && <ul className="reasons">{items<string>(block.cause_why).map((line) => <li key={line}>{line}</li>)}</ul>}
    {Object.keys(radius).length > 0 && <p className="muted">Reach: {Object.entries(radius).map(([name, value]) => `${str(value)} ${name}`).join(", ")}</p>}
    <IncidentLine rows={block.timeline} />
  </>;
}

function Answer({ block }: { block: Block }) {
  return <>
    {str(block.text) && <p className="answer-text">{str(block.text)}</p>}
    {items(block.evidence).length > 0 && <details className="technical-details"><summary>View supporting log entries</summary>
      <ol className="cited">{items<string>(block.evidence).map((line, index) => <li key={index}><code>{str(line)}</code></li>)}</ol>
    </details>}
    {str(block.source) === "model" && <p className="muted small">Written by the configured model from the lines above.</p>}
  </>;
}

function Explanation({ block }: { block: Block }) {
  const technical = object(block.technical);
  return <div className="answer-explanation">
    {str(block.text) && <p>{str(block.text)}</p>}
    {str(technical.text) && <details className="technical-details"><summary>{str(technical.title) || "Technical details"}</summary><p>{str(technical.text)}</p></details>}
  </div>;
}

function Review({ block }: { block: Block }) {
  const { review, approvals } = useSession();
  const record = approvals.find((row) => row.id === str(block.approval_id));
  return <button type="button" className="review-call" onClick={() => review(str(block.approval_id))}>
    <ClipboardCheck size={20} /><span><strong>{str(block.summary) || actionLabels[str(block.operation)]}</strong>
      <small>{record && record.status !== "pending" ? `Review ${record.status}` : "Waiting for your review. Nothing runs until you approve it."}</small></span>
  </button>;
}

function Report({ block }: { block: Block }) {
  return <article className="report-doc">
    <h3>{str(block.title)}</h3>
    <p className="muted small">Generated {str(block.generated_at)}</p>
    {items<Data>(block.sections).map((section) => <section key={str(section.heading)}>
      <h4>{str(section.heading)}</h4>
      {str(section.body) && <p>{str(section.body)}</p>}
      {items(section.bullets).length > 0 && <ul>{items<string>(section.bullets).map((line, index) => <li key={index}>{str(line)}</li>)}</ul>}
    </section>)}
    <Link className="button compact" to="/report"><FileText size={15} /> Open the {reportName(useBrand()).toLowerCase()}</Link>
  </article>;
}

function Sources({ block }: { block: Block }) {
  const sources = items<string>(block.sources);
  return sources.length ? <ul className="source-rows">{sources.map((name) => <li key={name}><span className="mono">{name}</span>
    <Ask prompt={`watch ${name}`}>Watch {name}</Ask></li>)}</ul>
    : <p>No sources are configured. Add one to <code>ATANDRA_AGENT_SOURCES</code> and restart the backend, or <Link to="/sources">open Sources</Link>.</p>;
}

function Followups({ block }: { block: Block }) {
  return <div className="followups" aria-label="Ask next">{items<Data>(block.items).map((item) =>
    <Ask key={str(item.prompt)} prompt={str(item.prompt)}>{str(item.label)}</Ask>)}</div>;
}

const renderers: Record<string, (props: { block: Block }) => ReactNode> = {
  finding: Finding, stats: Stats, runs: Runs, run: RunBlock, compare: Compare, pattern: Pattern,
  evidence: EvidenceBlock, solution: Solution, incidents: Incidents, incident: IncidentBlock,
  answer: Answer, explanation: Explanation, review: Review, activity: Activity, report: Report, sources: Sources, followups: Followups,
  data: ({ block }) => <><h3>{str(block.title)}</h3><DataView value={block.value} /></>,
};
const unpinned = new Set(["followups", "review", "sources", "data", "stats", "activity", "explanation"]);

/** One block, with Add to report. `source` says who produced it. */
export function BlockView({ block, source, index, summaryShown }: { block: Block; source: Pin["source"]; index?: number; summaryShown?: string }) {
  const { snapshot } = useSession();
  const report = useReport(snapshot.atandra.project || "");
  const doc = reportName(useBrand()).toLowerCase();
  const Render = renderers[block.kind];
  if (!Render) return null;
  const pinned = report.has(block.id);
  const pinnable = !unpinned.has(block.kind);
  return <section className={`block kind-${block.kind}`} data-step={index} data-block={block.id}>
    {index !== undefined && <span className="gutter mono" aria-hidden="true">{index}</span>}
    <div className="block-body"><Render block={block.kind === "answer" && block.text === summaryShown ? { ...block, text: "" } : block} /></div>
    {pinnable && <button type="button" className="pin" aria-pressed={pinned} onClick={() => report.toggle(block, source)}
      title={pinned ? `Remove from ${doc}` : `Add to ${doc}`}>
      {pinned ? <BookmarkCheck size={15} /> : <BookmarkPlus size={15} />}<span>{pinned ? `In ${doc}` : `Add to ${doc}`}</span>
    </button>}
  </section>;
}
