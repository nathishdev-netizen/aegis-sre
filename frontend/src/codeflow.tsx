import { GitBranch, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, items, object, str, type Data } from "./api";
import { useSession } from "./session";
import { Busy, Empty, Notice, Status } from "./ui";

/** One way in drawn as its real call path, from the CodeGraph index:
 * route → the functions it runs → the dependencies those functions call. */

export type FlowNode = {
  id: string; kind: "entry" | "function" | "dependency"; label: string; route?: string;
  file?: string; line?: number; depth?: number; measured?: boolean; observed?: boolean;
  median_ms?: number; p95_ms?: number; samples?: number; incidents?: string[];
  dep_kind?: string; unguarded?: number; running_here?: boolean;
};
type FlowEdge = { from: string; to: string; confidence?: number; guarded?: boolean; has_timeout?: boolean; line?: number };
export type Entry = {
  id: string; label: string; source: string; route_kind: string; handler: string; truncated: boolean;
  summary: { functions: number; dependencies: number; unguarded: number; incidents: string[] };
  nodes: FlowNode[]; edges: FlowEdge[];
};

const W = 172, H = 58, COL = 46, ROW = 12, PAD = 14;

const ms = (value?: number) => value == null ? "" : value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${Math.round(value)} ms`;

function layout(entry: Entry) {
  const parents = new Map<string, string[]>();
  entry.edges.forEach((e) => parents.set(e.to, [...(parents.get(e.to) || []), e.from]));
  const depth = new Map(entry.nodes.map((n) => [n.id, n.depth ?? 0]));
  // A dependency sits just after the deepest function that calls it, beside its caller.
  const column = (n: FlowNode) => n.kind !== "dependency" ? n.depth ?? 0
    : 1 + Math.max(0, ...(parents.get(n.id) || []).map((p) => depth.get(p) ?? 0));
  const columns: FlowNode[][] = [];
  entry.nodes.forEach((n) => { (columns[column(n)] ||= []).push(n); });
  const row = new Map<string, number>();
  // Order each column by where its callers sit, so lines cross as little as possible.
  columns.forEach((nodes, c) => {
    if (c) nodes.sort((a, b) => mean(a) - mean(b));
    nodes.forEach((n, i) => row.set(n.id, i));
    function mean(n: FlowNode) {
      const rows = (parents.get(n.id) || []).map((p) => row.get(p)).filter((v): v is number => v !== undefined);
      return rows.length ? rows.reduce((s, v) => s + v, 0) / rows.length : 999;
    }
  });
  const tallest = Math.max(1, ...columns.map((nodes) => nodes?.length || 0));
  const height = PAD * 2 + tallest * (H + ROW) - ROW;
  const at = new Map<string, { x: number; y: number }>();
  columns.forEach((nodes, c) => {
    const offset = (height - (nodes.length * (H + ROW) - ROW)) / 2;
    nodes.forEach((n, i) => at.set(n.id, { x: PAD + c * (W + COL), y: offset + i * (H + ROW) }));
  });
  return { at, width: PAD * 2 + columns.length * (W + COL) - COL, height };
}

export function CodeFlow({ down: downId = "", onFlow, onSimulate }: {
  /** The node the Failure simulation section is currently simulating, drawn red with all it breaks. */
  down?: string;
  onFlow?: (entries: Entry[]) => void;
  onSimulate?: (node: FlowNode) => void;
}) {
  const { api, snapshot, action } = useSession();
  const [flow, setFlow] = useState<Data>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [chosen, setChosen] = useState("");
  const [selected, setSelected] = useState("");

  // The backend answers 409 while a connector poll or another action holds it;
  // that is a moment to wait, not an error to show.
  async function ask(name: string, args: Data, alive = { current: true }) {
    for (let attempt = 0; ; attempt++) {
      try { return object(await api!.query(name, args)); }
      catch (cause) {
        if (alive.current && cause instanceof ApiError && cause.status === 409 && attempt < 15) {
          await new Promise((r) => setTimeout(r, 2000)); continue;
        }
        throw cause;
      }
    }
  }

  async function load(alive = { current: true }) {
    if (!api) return;
    setBusy(true); setError("");
    try {
      const value = await ask("code_flow", {}, alive);
      if (alive.current) { setFlow(value); onFlow?.(items<Entry>(value.entries)); }
    }
    catch (cause) { if (alive.current) setError(cause instanceof Error ? cause.message : "Code flow is unavailable."); }
    setBusy(false);
  }

  useEffect(() => {
    const alive = { current: true };
    void load(alive);
    return () => { alive.current = false; };
  }, [api, snapshot.atandra.project]); // eslint-disable-line react-hooks/exhaustive-deps

  const entries = items<Entry>(flow?.entries);
  const entry = entries.find((e) => e.id === chosen) || entries[0];
  const drawn = useMemo(() => entry ? layout(entry) : undefined, [entry]);
  const node = entry?.nodes.find((n) => n.id === selected);
  const down = entry && entry.nodes.some((n) => n.id === downId) ? downId : "";
  const impacted = useMemo(() => entry && down ? upstream(entry, down) : new Set<string>(), [entry, down]);

  if (busy && !flow) return <div className="inset"><Busy label="Reading the code graph…" /></div>;
  if (error) return <div className="inset"><Notice error>{error}</Notice></div>;
  if (!flow) return null;
  if (flow.ok === false) {
    const state = str(flow.state);
    return <div className="inset"><Empty title={state === "no_index" ? "No code graph yet" : state === "no_code" ? "No repository analyzed" : "Code graph unavailable"}
      action={state === "no_index" ? <button className="button" disabled={!flow.cli} onClick={() => action("build_code_graph")}><GitBranch size={16} /> Build code graph</button> : undefined}>
      {str(flow.detail)}{state === "no_index" && !flow.cli ? " The CodeGraph CLI is not installed on this machine." : ""}</Empty></div>;
  }
  if (!entry || !drawn) return <div className="inset"><Empty title="No ways in found">The analysis found no routes or entry scripts to trace.</Empty></div>;

  const routes = entries.filter((e) => e.route_kind === "http");
  const scripts = entries.filter((e) => e.route_kind !== "http");
  const option = (e: Entry) => <option key={e.id} value={e.id}>
    {e.label}{e.route_kind !== "http" ? ` (${e.source.split(":")[0]})` : ""} · {e.summary.functions} functions{e.summary.dependencies ? ` · ${e.summary.dependencies} dependencies` : ""}{e.summary.incidents.length ? " · incidents" : ""}
  </option>;

  return <div className="code-flow">
    <div className="toolbar">
      <select value={entry.id} onChange={(event) => { setChosen(event.target.value); setSelected(""); }} aria-label="Way in to trace">
        {!!routes.length && <optgroup label="Routes">{routes.map(option)}</optgroup>}
        {!!scripts.length && <optgroup label="Scripts">{scripts.map(option)}</optgroup>}
      </select>
      <button className="button compact" onClick={() => void load()} disabled={busy}><RefreshCw size={15} /> Refresh</button>
    </div>
    <p className="cf-summary">
      <b>{entry.label}</b> runs <b>{entry.handler}()</b> in <span className="mono">{entry.source}</span>: {entry.summary.functions} functions,
      {" "}{entry.summary.dependencies} {entry.summary.dependencies === 1 ? "dependency" : "dependencies"}
      {entry.summary.unguarded ? <>, <span className="cf-warn">{entry.summary.unguarded} without error handling</span></> : null}
      {entry.summary.incidents.length ? <>, incidents {entry.summary.incidents.map((id, i) => <span key={id}>{i ? ", " : " "}<Link to={`/incidents/${encodeURIComponent(id)}`}>{id}</Link></span>)}</> : null}.
      {entry.truncated && " Only the first part of this path is drawn."}
    </p>
    <div className="cf-canvas" role="group" aria-label={`Call path for ${entry.label}`}>
      <div className="cf-stage" style={{ width: drawn.width, height: drawn.height }}>
        <svg width={drawn.width} height={drawn.height} aria-hidden="true">
          {entry.edges.map((e, i) => {
            const a = drawn.at.get(e.from), b = drawn.at.get(e.to);
            if (!a || !b) return null;
            const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2;
            const bend = Math.max(28, Math.abs(x2 - x1) / 2);
            const risky = e.guarded === false;
            const guessed = (e.confidence ?? 1) < 0.8;
            const lit = selected && (e.from === selected || e.to === selected);
            const broken = impacted.has(e.from) && impacted.has(e.to);
            return <path key={i} d={`M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`}
              className={`cf-edge${risky ? " risky" : ""}${guessed ? " guessed" : ""}${lit ? " lit" : ""}${broken ? " impacted" : ""}`} />;
          })}
        </svg>
        {entry.nodes.map((n) => {
          const p = drawn.at.get(n.id)!;
          const incidents = n.incidents || [];
          const cls = ["cf-node", n.kind, n.kind === "dependency" && !n.observed ? "declared" : "", incidents.length ? "hot" : "",
            n.kind === "dependency" && n.unguarded ? "unguarded" : "", n.id === selected ? "selected" : "",
            n.id === down ? "down" : impacted.has(n.id) ? "impacted" : down ? "spared" : ""].filter(Boolean).join(" ");
          return <button key={n.id} type="button" className={cls} style={{ left: p.x, top: p.y, width: W, height: H }}
            onClick={() => setSelected(n.id === selected ? "" : n.id)} title={n.file ? `${n.file}:${n.line}` : n.label}>
            <span className="cf-name">{n.kind === "entry" ? n.route : n.label}</span>
            <small>{n.kind === "entry" ? `${n.label}()` : n.kind === "dependency" ? (n.dep_kind || "dependency").replace("-", " ")
              : n.file?.split("/").slice(-1)[0]}{n.median_ms != null ? ` · ${ms(n.median_ms)}` : ""}</small>
            {!!incidents.length && <em>{incidents.length === 1 ? incidents[0] : `${incidents.length} incidents`}</em>}
          </button>;
        })}
      </div>
    </div>
    <ul className="cf-legend" aria-label="Legend">
      <li><i className="box" />seen running or in the code</li>
      <li><i className="box declared" />dependency never seen in the logs</li>
      <li><i className="box hot" />has incidents</li>
      <li><i className="line risky" />call with no error handling or timeout</li>
      <li><i className="line guessed" />link the code graph is less sure of</li>
    </ul>
    {node && <NodeDetail node={node} entry={entry} simulating={node.id === downId}
      simulate={onSimulate ? () => onSimulate(node) : undefined} />}
    {!!items(flow.unlinked_dependencies).length && <details className="inset"><summary>Dependencies no traced path reaches ({items(flow.unlinked_dependencies).length})</summary>
      <p className="muted">Declared in config or scripts, or called only from code the graph could not connect to a way in: {items<string>(flow.unlinked_dependencies).join(", ")}.</p></details>}
  </div>;
}

/** Every node that reaches `target` in this entry: what fails with it. */
function upstream(entry: Entry, target: string) {
  const callers = new Map<string, string[]>();
  entry.edges.forEach((e) => callers.set(e.to, [...(callers.get(e.to) || []), e.from]));
  const seen = new Set([target]);
  const queue = [target];
  while (queue.length) for (const c of callers.get(queue.shift()!) || []) if (!seen.has(c)) { seen.add(c); queue.push(c); }
  return seen;
}

/** The shortest call path from an entry's route to `target`, as labels. */
export function pathTo(entry: Entry, target: string): string[] | undefined {
  const root = entry.nodes.find((n) => n.kind === "entry");
  if (!root) return undefined;
  const parent = new Map<string, string>([[root.id, ""]]);
  const queue = [root.id];
  while (queue.length && !parent.has(target)) {
    const at = queue.shift()!;
    for (const e of entry.edges) if (e.from === at && !parent.has(e.to)) { parent.set(e.to, at); queue.push(e.to); }
  }
  if (!parent.has(target)) return undefined;
  const ids: string[] = [];
  for (let at = target; at; at = parent.get(at) || "") ids.unshift(at);
  const nodes = ids.map((id) => entry.nodes.find((x) => x.id === id)!);
  // Two functions can share a name (a route handler and the helper it calls); the file tells them apart.
  const repeated = (n: FlowNode) => nodes.filter((m) => m.label === n.label).length > 1;
  return nodes.map((n) => n.kind === "dependency" ? n.label
    : `${n.label}()${repeated(n) && n.file ? ` [${n.file.split("/").slice(-1)[0]}]` : ""}`);
}

function NodeDetail({ node, entry, simulating, simulate }: {
  node: FlowNode; entry: Entry; simulating: boolean; simulate?: () => void;
}) {
  const callers = entry.edges.filter((e) => e.to === node.id).map((e) => entry.nodes.find((n) => n.id === e.from)?.label).filter(Boolean);
  const calls = entry.edges.filter((e) => e.from === node.id);
  const risky = calls.filter((e) => e.guarded === false);
  return <div className="cf-detail">
    <div className="cf-detail-head">
      <h4>{node.kind === "entry" ? `${node.route} → ${node.label}()` : node.label}</h4>
      {node.kind !== "entry" && simulate && <button className="button compact" onClick={simulate}>
        {simulating ? "Simulated below ↓" : "What if this goes down?"}</button>}
    </div>
    {node.file && <p>Source: <span className="mono">{node.file}:{node.line}</span></p>}
    {node.median_ms != null && <p>Normally <b>{ms(node.median_ms)}</b>, p95 <b>{ms(node.p95_ms)}</b> over {node.samples} runs (measured from the logs).</p>}
    {node.kind === "dependency" && <p>{node.observed ? "Seen in the logs." : "Found in the code, never seen in the logs: either it is not reached, or nothing logs when it is."}
      {node.running_here ? " Running on this machine." : ""}{node.unguarded ? ` ${node.unguarded} call site(s) have no try/except or no timeout.` : ""}</p>}
    {!!callers.length && <p>Called from: {callers.map((c) => `${c}()`).join(", ")}</p>}
    {!!risky.length && <p className="cf-warn">Calls {risky.map((e) => entry.nodes.find((n) => n.id === e.to)?.label).join(", ")} without error handling{risky.some((e) => e.line) ? ` (line ${risky.map((e) => e.line).filter(Boolean).join(", ")})` : ""}.</p>}
    {!!node.incidents?.length && <p>Incidents: {node.incidents.map((id, i) => <span key={id}>{i ? ", " : ""}<Link to={`/incidents/${encodeURIComponent(id)}`}>{id}</Link></span>)}</p>}
  </div>;
}

/** Every way in that reaches a target: by node identity when the chart named it,
 * otherwise by name, so a target typed into Failure simulation is traced too. */
export function affectedRoutes(entries: Entry[], target: string, nodeId = "") {
  return entries.flatMap((e) => {
    const ids = nodeId ? [nodeId] : e.nodes.filter((n) => n.kind !== "entry" && n.label === target).map((n) => n.id);
    const path = ids.map((id) => pathTo(e, id)).find(Boolean);
    return path ? [{ entry: e, path }] : [];
  });
}

/** The Failure simulation result: Atandra's runtime prediction when it has one,
 * and the ways in the code graph says would be affected. */
export function SimulationReport({ target, result, routes, refused }: {
  target: string; result?: Data; routes: ReturnType<typeof affectedRoutes>; refused?: string;
}) {
  const predictions = items<Data>(result?.predictions);
  const zone = items<unknown>(result?.impact_zone).map((z) => typeof z === "string" ? z : str(object(z).name || object(z).component || JSON.stringify(z)));
  return <div className="cf-report">
    <h4>If <span className="mono">{target}</span> goes down</h4>
    {predictions.map((p, i) => <p key={i}><Status value={str(p.outcome)} /> {str(p.because)}</p>)}
    {refused && <p className="muted">{refused}</p>}
    {!!zone.length && <p>Also affected at runtime: {zone.join(", ")}</p>}
    <p><b>{routes.length} {routes.length === 1 ? "way in reaches" : "ways in reach"} it in the code</b>{routes.length ? ", and would be affected:" : "."}</p>
    {!!routes.length && <ul>{routes.map(({ entry, path }) => <li key={entry.id}>
      <b>{entry.label}</b>{entry.summary.incidents.length ? <span className="cf-bad"> · {entry.summary.incidents.length} incident{entry.summary.incidents.length > 1 ? "s" : ""}</span> : null}
      <small className="mono">{path.join(" → ")}</small></li>)}</ul>}
    {!!items(result?.basis).length && <p className="muted">Based on: {items<string>(result?.basis).join("; ")}.</p>}
    {items<string>(result?.gaps).map((gap, i) => <p key={i} className="muted">Note: {gap}</p>)}
  </div>;
}
