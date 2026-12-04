import { Check, ClipboardCheck, Clock3, ShieldCheck, X } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { items, object, str, timeLabel, words, type Approval, type Data } from "./api";
import { useSession } from "./session";
import { Busy, DataView, Dialog, Empty, Notice, Section, Status } from "./ui";

export const actionLabels: Record<string, string> = {
  attach_source: "Watch log file", attach_port: "Watch local port", combine: "Combine log source",
  detach: "Stop watching", demo: "Start demo", reset: "Clear current run", ingest: "Add log line",
  live_brief: "Change live brief", analyze: "Analyze repository", understand: "Generate project brief",
  build_code_graph: "Build code graph", mark_purpose: "Draft purpose steps", save_purpose: "Save purpose steps",
  suppress: "Change template suppression", record_outcome: "Record incident outcome",
  draft_fix: "Draft a fix", retry_fix: "Reset fix attempt limit", apply_fix: "Apply patch",
  revert_fix: "Revert patch", provider_add: "Add connector", provider_check: "Check connector",
  provider_services: "Discover services", provider_stream: "Change watched connector",
  provider_remove: "Remove connector", wipe_project: "Delete project data",
};
const impacts: Record<string, string> = {
  attach_source: "Switches the watched source for this workspace.",
  attach_port: "Reads the selected local service using Aegis source discovery.",
  detach: "Stops the current source and clears the live view.",
  demo: "Replaces the current source with the bundled demo stream.",
  reset: "Clears the original runtime's current run and stops its live reader.",
  draft_fix: "May run repository code to check a candidate fix. Uses the configured model.",
  apply_fix: "Changes files in the selected repository. Aegis keeps a backup for revert.",
  revert_fix: "Restores the affected files from the recorded backup.",
  mark_purpose: "Uses the model to suggest which steps are critical.",
  save_purpose: "Changes how future runs are judged.",
  build_code_graph: "Runs CodeGraph in the selected repository to build its index.",
  provider_remove: "Removes the connector configuration and stops it if active.",
  wipe_project: "Permanently deletes stored analysis for this project. The source log stays on disk.",
};
const fieldLabels: Record<string, string> = {
  repo_id: "Repository", source_id: "Source", profile_id: "Connector profile",
  incident_id: "Incident", draft_action_id: "Purpose draft", applied_action_id: "Applied patch record",
  confirm_name: "Type the exact project name", fast_only: "Run the focused tests",
  run_tests: "Run the project tests", live_brief: "Live brief", enabled: "Enable live brief",
  undo: "Remove suppression", force: "Regenerate even if a brief is saved",
};
const friendly = (key: string) => fieldLabels[key] || words(key).replace(/^./, (first) => first.toUpperCase());

export function ActionDialog({ operation, defaults, close }: { operation: string; defaults: Data; close: () => void }) {
  const { api, snapshot, approvals, review, rememberApproval, refreshApprovals } = useSession();
  const schema = snapshot.actions[operation];
  const fields = Object.entries(schema?.properties || {});
  const [values, setValues] = useState<Data>(() => Object.fromEntries(fields.map(([key, property]) =>
    [key, defaults[key] ?? property.default ?? (property.type === "boolean" ? false : "")])));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const options: Record<string, string[]> = {
    source_id: snapshot.sources, repo_id: snapshot.repositories, profile_id: snapshot.provider_profiles,
    outcome: ["worked", "did_not_work", "wrong_diagnosis"],
  };
  if (["provider_stream", "provider_check", "provider_services", "provider_remove"].includes(operation)) {
    options.name = snapshot.providers.providers.map((item) => item.name);
  }
  const discovered = operation === "provider_stream" && approvals.find((row) =>
    row.operation === "provider_services" && row.status === "succeeded" && row.review.parameters?.name === values.name);
  const services = discovered ? items<Data>(discovered.result?.services) : [];
  const label = actionLabels[operation] || friendly(operation);

  async function prepare(event: FormEvent) {
    event.preventDefault();
    if (!api || !schema || saving) return;
    setError(""); setSaving(true);
    try {
      const body = Object.fromEntries(fields
        .filter(([key, property]) => values[key] !== "" || property.default !== undefined)
        .map(([key, property]) => [key, property.type === "integer" || property.type === "number" ? Number(values[key]) : values[key]]));
      const record = await api.prepare(operation, body);
      rememberApproval(record);
      refreshApprovals();
      review(record.id);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not prepare the operation."); }
    finally { setSaving(false); }
  }

  return <Dialog title={label} close={close}><form onSubmit={prepare} className="dialog-body">
    <p className="muted">{impacts[operation] || "Confirm the parameters before opening the review."}</p>
    {!schema && <Notice error>This action is unavailable in the connected backend.</Notice>}
    {fields.map(([key, property]) => {
      const required = schema?.required?.includes(key);
      const update = (value: unknown) => setValues((previous) => ({ ...previous, [key]: value }));
      if (property.type === "boolean") return <label className="checkbox" key={key}><input type="checkbox" checked={Boolean(values[key])} onChange={(e) => update(e.target.checked)} />{friendly(key)}</label>;
      const choices = options[key];
      return <label className="field" key={key}>{friendly(key)}
        {choices ? <select required={required} value={str(values[key])} onChange={(e) => update(e.target.value)}>
          <option value="">{key === "name" && operation === "provider_stream" ? "Stop watching connector" : choices.length ? "Select an option" : "No options configured"}</option>
          {choices.map((choice) => <option key={choice}>{choice}</option>)}
        </select> : ["line", "note", "reason"].includes(key) ? <textarea rows={key === "line" ? 4 : 2} required={required} value={str(values[key])} onChange={(e) => update(e.target.value)} />
          : <input required={required} readOnly={["draft_action_id", "applied_action_id"].includes(key) && Boolean(defaults[key])}
              list={key === "service" && services.length ? "discovered-services" : undefined}
              type={property.type === "integer" || property.type === "number" ? "number" : "text"}
              value={str(values[key])} onChange={(e) => update(e.target.value)} />}
      </label>;
    })}
    {!!services.length && <datalist id="discovered-services">{services.map((row) =>
      <option key={str(row.name)} value={str(row.name)}>{str(row.env)}</option>)}</datalist>}
    {error && <Notice error>{error}</Notice>}
    <div className="dialog-actions"><button type="button" className="button" onClick={close}>Cancel</button>
      <button className="button primary" disabled={!schema || saving || !api}>{saving ? <Busy label="Preparing…" /> : <><ShieldCheck size={16} /> Review action</>}</button></div>
  </form></Dialog>;
}

export function Diff({ patch }: { patch: string }) {
  return <pre className="diff">{patch.split("\n").map((line, index) => <span key={index}
    className={line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@") ? "diff-meta" : line.startsWith("+") ? "diff-add" : line.startsWith("-") ? "diff-del" : ""}>{line || " "}{"\n"}</span>)}</pre>;
}

function PurposeDiff({ before, after }: { before: unknown; after: unknown }) {
  const old = new Map(items<Data>(object(before).steps).map((step) => [str(step.template_id), step.critical]));
  const changes = items<Data>(object(after).steps).filter((step) => old.get(str(step.template_id)) !== step.critical);
  return changes.length ? <ul className="key-list">{changes.map((step) => <li key={str(step.template_id)}>
    <span>{str(step.label)}</span><Status value={step.critical ? "Critical" : "Optional"} /></li>)}</ul> : null;
}

export function ReviewDialog({ id, close }: { id: string; close: () => void }) {
  const { api, action, rememberApproval, refreshApprovals, refresh } = useSession();
  const [record, setRecord] = useState<Approval>();
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [pollKey, setPollKey] = useState(0);

  useEffect(() => {
    if (!api) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const pull = async () => {
      try {
        const next = await api.approval(id, controller.signal);
        if (controller.signal.aborted) return;
        setRecord(next); setError(""); rememberApproval(next);
        if (next.status === "executing" || next.status === "pending") {
          timer = setTimeout(pull, next.status === "executing" ? 900 : 3500);
        }
      } catch (cause) {
        if (!controller.signal.aborted) {
          setError(cause instanceof Error ? cause.message : "Could not load the review.");
          timer = setTimeout(pull, 3500);
        }
      }
    };
    void pull();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, id, pollKey, rememberApproval]);

  const operation = record?.operation || "";
  const title = actionLabels[operation] || "Action review";
  const args = record?.review.parameters || {};
  const patch = str(record?.review.patch || record?.result?.patch);
  const before = record?.review.before || record?.result?.before;
  const after = record?.review.after || record?.result?.after;
  const pending = record?.status === "pending";
  const done = record?.status === "succeeded";

  async function decide(decision: "approve" | "reject") {
    if (!api || !pending || submitting) return;
    setSubmitting(true); setError("");
    try {
      const next = await api.decide(id, decision);
      setRecord(next); rememberApproval(next); refreshApprovals();
      if (next.status === "succeeded") refresh();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not submit the decision."); }
    finally { setSubmitting(false); setPollKey((value) => value + 1); }
  }

  return <Dialog title={title} close={close}><div className="dialog-body">
    {!record && !error && <Busy label="Loading server review…" />}
    {error && <Notice error>{error}</Notice>}
    {record && <>
      <div className="review-meta"><Status value={record.status} /><span>{record.project || "Local workspace"}</span>
        {pending && <span><Clock3 size={14} /> Expires {timeLabel(record.expires_at)}</span>}</div>
      {impacts[operation] && <p className="muted">{impacts[operation]}</p>}
      {!!Object.keys(args).length && <dl className="details">{Object.entries(args).map(([key, value]) => <div key={key}>
        <dt>{friendly(key)}</dt><dd>{typeof value === "boolean" ? value ? "Yes" : "No" : str(value) || (value === "" ? "—" : JSON.stringify(value))}</dd></div>)}</dl>}
      {Array.isArray(record.review.files) && <p className="muted">Affected files: {record.review.files.join(", ")}</p>}
      {patch && <Diff patch={patch} />}
      {!!after && <PurposeDiff before={before} after={after} />}
      {record.status === "executing" && <Busy label="Action is running on the backend…" />}
      {record.status === "interrupted" && <Notice error>Check the affected source or files before retrying. The worker stopped during execution.</Notice>}
      {record.result && <details open={!done}><summary>{str(record.result.detail) || "Operation result"}</summary>
        <DataView value={Object.fromEntries(Object.entries(record.result).filter(([key]) => !["patch", "before", "after", "fingerprint", "backup_fingerprint", "backup_path"].includes(key)))} />
      </details>}
      <div className="dialog-actions">
        {pending ? <><button className="button" disabled={submitting || !!error} onClick={() => void decide("reject")}><X size={15} /> Reject</button>
          <button className={`button ${operation === "wipe_project" ? "danger" : "primary"}`} disabled={submitting || !!error} onClick={() => void decide("approve")}><Check size={16} /> Approve</button></>
          : <button className="button" onClick={close}>Close</button>}
        {done && operation === "mark_purpose" && <button className="button primary" onClick={() => action("save_purpose", { draft_action_id: id })}>Review purpose change</button>}
        {done && operation === "apply_fix" && <button className="button" onClick={() => action("revert_fix", { applied_action_id: id })}>Review revert</button>}
        {done && operation === "provider_services" && <button className="button primary" onClick={() => action("provider_stream", { name: args.name })}>Choose service to watch</button>}
        {["expired", "stale"].includes(record.status) && <button className="button primary" onClick={() => action(operation, args)}>Prepare again</button>}
      </div>
    </>}
  </div></Dialog>;
}

export function ReviewsPage() {
  const { approvals, review, refreshApprovals } = useSession();
  const [filter, setFilter] = useState("all");
  const rows = filter === "all" ? approvals : approvals.filter((row) => row.status === filter);
  return <Section title="Action history" hint="Review requests and recorded decisions." action={<button className="button compact" onClick={refreshApprovals}>Refresh</button>}>
    <div className="toolbar"><label className="sr-only" htmlFor="review-filter">Review status</label>
      <select id="review-filter" value={filter} onChange={(event) => setFilter(event.target.value)}>
        {["all", "pending", "executing", "succeeded", "rejected", "failed", "stale", "expired", "interrupted"].map((value) => <option key={value} value={value}>{value === "all" ? "All statuses" : friendly(value)}</option>)}
      </select></div>
    {rows.length ? <div className="table-wrap"><table><thead><tr><th>Operation</th><th>Project</th><th>Status</th><th>Decision time</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.id}><td><button className="text-button" onClick={() => review(row.id)}><ClipboardCheck size={15} /> {actionLabels[row.operation] || friendly(row.operation)}</button></td>
        <td>{row.project || "Workspace"}</td><td><Status value={row.status} /></td><td className="mono">{timeLabel(row.decided_at)}</td></tr>)}</tbody></table></div>
      : <Empty title={filter === "all" ? "No action requests yet" : "No reviews match this status"}>Requests from chat and dashboard controls appear here.</Empty>}
  </Section>;
}
