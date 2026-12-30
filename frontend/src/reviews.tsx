import { Check, ClipboardCheck, Clock3, ShieldCheck, X } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { items, object, str, timeLabel, words, type Approval, type Data } from "./api";
import { useSession } from "./session";
import { Busy, DataView, Dialog, Empty, Notice, Section, Status } from "./ui";
import { FixChanges } from "./fixview";

export const actionLabels: Record<string, string> = {
  attach_source: "Watch log file", attach_port: "Watch local port", combine: "Combine log source",
  detach: "Stop watching", demo: "Start demo", reset: "Clear current run", ingest: "Add log line",
  live_brief: "Change live brief", analyze: "Analyze repository", understand: "Generate project brief",
  build_code_graph: "Build code graph", mark_purpose: "Draft purpose steps", save_purpose: "Save purpose steps",
  suppress: "Change template suppression", record_outcome: "Record incident outcome",
  draft_fix: "Draft a fix", retry_fix: "Reset fix attempt limit", apply_fix: "Apply patch",
  revert_fix: "Revert patch", repo_add: "Add repository", repo_update: "Update repository",
  repo_remove: "Remove repository", repo_settings: "Repository settings", connector_add: "Add connector", provider_add: "Add connector from profile",
  provider_check: "Check connector",
  provider_services: "Discover services", provider_stream: "Change watched connector",
  provider_remove: "Remove connector", wipe_project: "Delete project data",
  project_open: "Open project", project_create: "Create project", project_rename: "Rename project",
  project_source_add: "Add source to project", project_source_remove: "Remove source from project",
  project_repo_link: "Link repository", project_repo_unlink: "Unlink repository", project_remove: "Forget project",
};
const impacts: Record<string, string> = {
  attach_source: "Switches the watched source for this workspace.",
  attach_port: "Reads the selected local service using source discovery.",
  detach: "Stops the current source and clears the live view.",
  demo: "Replaces the current source with the bundled demo stream.",
  reset: "Clears the original runtime's current run and stops its live reader.",
  draft_fix: "May run repository code to check a candidate fix. Uses the configured model.",
  apply_fix: "Changes files in the selected repository. A backup is kept for revert.",
  revert_fix: "Restores the affected files from the recorded backup.",
  mark_purpose: "Uses the model to suggest which steps are critical.",
  save_purpose: "Changes how future runs are judged.",
  build_code_graph: "Runs CodeGraph in the selected repository to build its index.",
  provider_remove: "Removes the connector configuration and stops it if active.",
  repo_add: "A local folder is read where it is. A git URL is cloned into Atandra's own folder, so your copies are never touched. Read-only unless you allow writing.",
  repo_update: "Pulls the latest commits into Atandra's clone. A local folder is always read as it is.",
  repo_remove: "Forgets the repository. Atandra deletes only its own clone, never a folder you added.",
  repo_settings: "Which Python runs this repository's code when a fix is checked, and whether Apply patch may write into it. Leave Python blank to find a virtualenv inside the repository.",
  connector_add: "Saves the connector on the server. Its secret is kept in an owner-only file and is never shown again. An MCP connector runs the command shown in the review.",
  wipe_project: "Permanently deletes stored analysis for this project. The source log stays on disk.",
  project_open: "Stops what is watched now and reads every source of this project.",
  project_create: "Creates an empty project, or one that starts with the chosen log file.",
  project_source_add: "A project reads several log files together, or one connector on its own.",
  project_source_remove: "The project stops reading this source the next time it is opened.",
  project_repo_link: "Analysis and fix drafts for this project use the repository you mark as used for fixes.",
  project_remove: "Forgets the project and its sources. Its stored analysis stays on disk.",
};
const fieldLabels: Record<string, string> = {
  repo_id: "Repository", source_id: "Source", profile_id: "Connector profile",
  incident_id: "Incident", draft_action_id: "Purpose draft", applied_action_id: "Applied patch record",
  confirm_name: "Type the exact project name", fast_only: "Run the focused tests",
  run_tests: "Run the project tests", live_brief: "Live brief", enabled: "Enable live brief",
  undo: "Remove suppression", force: "Regenerate even if a brief is saved",
  kind: "Type", preset: "MCP preset", logs_tool: "Tool that returns logs",
  environment: "Environment (NAME=value, comma separated, not secret)",
  secret_env: "Secret goes in variable", service_names: "Rename services (TraceName=service, …)",
  project_id: "Project", default: "Use this repository for fixes",
};
const projectLabels: Record<string, Record<string, string>> = {
  project_create: { source_id: "First log file (optional)" },
  project_remove: { confirm_name: "Type the project id to confirm" },
  project_source_add: { service: "Services (comma separated; blank for every service)" },
};
// Which project source fields apply to each kind.
const projectSourceFields: Record<string, string[]> = {
  file: ["project_id", "kind", "source_id"],
  connector: ["project_id", "kind", "connector", "service"],
};
// Which repository fields apply to each kind.
const repoFields: Record<string, string[]> = {
  local: ["name", "kind", "path", "python", "writable"],
  git: ["name", "kind", "url", "branch", "secret", "python", "writable"],
};
const repoLabels: Record<string, string> = {
  name: "Name (e.g. the project it belongs to)", path: "Folder (full path)", url: "Git URL",
  branch: "Branch (blank for the default)", secret: "Access token (private repositories only)",
  writable: "Allow Apply patch to write into this repository",
  python: "Python environment (optional: a venv folder or its python; needed for a git clone)",
};
// Which connector fields apply to each type; the rest are left out of the request.
const connectorFields: Record<string, string[]> = {
  opik: ["name", "kind", "url", "workspace", "project", "service_names", "secret"],
  signoz: ["name", "kind", "url", "secret"],
  mcp: ["name", "kind", "preset", "workspace", "project", "command", "logs_tool", "environment", "secret_env", "secret"],
};
// With a preset the server's command, tool and variables are already known.
const presetFields = ["name", "kind", "preset", "workspace", "project", "service_names", "secret"];
const connectorLabels: Record<string, Record<string, string>> = {
  opik: { url: "Opik URL (leave blank for Opik Cloud)", secret: "API key (blank for self-hosted)", name: "Connector name (becomes the project name)",
    project: "Opik project (leave blank for every project)" },
  signoz: { url: "SigNoz URL", secret: "API key", name: "Connector name (becomes the project name)" },
  mcp: { command: "Command that starts the MCP server", secret: "Secret (optional)", name: "Connector name (becomes the project name)",
    workspace: "Workspace (if the server uses one)", project: "Project (for Opik: leave blank for every project)" },
};
const friendly = (key: string) => fieldLabels[key] || words(key).replace(/^./, (first) => first.toUpperCase());

export function ActionDialog({ operation, defaults, close }: { operation: string; defaults: Data; close: () => void }) {
  const { api, snapshot, approvals, review, rememberApproval, refreshApprovals } = useSession();
  const schema = snapshot.actions[operation];
  const allFields = Object.entries(schema?.properties || {});
  const [values, setValues] = useState<Data>(() => Object.fromEntries(allFields.map(([key, property]) =>
    [key, defaults[key] ?? (key === "repo_id" && snapshot.project_repository ? snapshot.project_repository : undefined)
      ?? (key === "project_id" && snapshot.atandra.project ? snapshot.atandra.project : undefined)
      ?? property.default ?? (property.enum?.[0]) ?? (property.type === "boolean" ? false : "")])));
  // Apply: show where the fix will be pushed - the target given last time for
  // this repository, else its upstream remote - and let the operator change it.
  const repoRow = (repo: unknown) => (snapshot.repository_details || []).find((row) => row.name === str(repo));
  const pushTarget = (repo: unknown) => str(repoRow(repo)?.push_to);
  const [pushEdited, setPushEdited] = useState(false);
  useEffect(() => {
    if (operation !== "apply_fix" || pushEdited) return;
    const repo = values.repo_id || snapshot.repositories[0];
    setValues((previous) => ({ ...previous, push_to: pushTarget(repo), push_as: str(repoRow(repo)?.push_as) }));
  }, [operation, values.repo_id, pushEdited]);
  const shown = operation === "connector_add"
    ? (values.kind === "mcp" && values.preset ? presetFields : connectorFields[str(values.kind)])
    : operation === "repo_add" ? repoFields[str(values.kind)]
    : ["project_source_add", "project_source_remove"].includes(operation) ? projectSourceFields[str(values.kind)] : undefined;
  const repoLabelled = operation === "repo_add" || operation === "repo_settings";
  const fields = shown ? allFields.filter(([key]) => shown.includes(key)) : allFields;
  const labelFor = (key: string) => (operation === "connector_add" && connectorLabels[str(values.kind)]?.[key])
    || projectLabels[operation]?.[key]
    || (repoLabelled && repoLabels[key]) || friendly(key);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const options: Record<string, string[]> = {
    source_id: snapshot.sources, repo_id: snapshot.repositories, profile_id: snapshot.provider_profiles,
    outcome: ["worked", "did_not_work", "wrong_diagnosis"],
    project_id: (snapshot.projects ?? []).map((project) => project.id),
    connector: snapshot.providers.providers.map((item) => item.name),
  };
  if (operation === "connector_add") options.preset = (snapshot.providers.presets || []).map((item) => item.id);
  if (["repo_update", "repo_remove", "repo_settings"].includes(operation)) {
    options.name = (snapshot.repository_details || []).filter((row) => row.kind !== "environment").map((row) => row.name);
  }
  if (["provider_stream", "provider_check", "provider_services", "provider_remove"].includes(operation)) {
    options.name = snapshot.providers.providers.map((item) => item.name);
  }
  const discovered = operation === "provider_stream" && approvals.find((row) =>
    row.operation === "provider_services" && row.status === "succeeded" && row.review.parameters?.name === values.name);
  const services = discovered ? items<Data>(discovered.result?.services) : [];
  const label = actionLabels[operation] || friendly(operation);
  // Watching a connector: every service, or a chosen one or few.
  const [everyService, setEveryService] = useState(() => !str(defaults.service));
  const picked = str(values.service).split(",").map((part) => part.trim()).filter(Boolean);
  const togglePick = (name: string) => setValues((previous) => {
    const current = str(previous.service).split(",").map((part) => part.trim()).filter(Boolean);
    const next = current.includes(name) ? current.filter((item) => item !== name) : [...current, name];
    return { ...previous, service: next.join(",") };
  });

  async function prepare(event: FormEvent) {
    event.preventDefault();
    if (!api || !schema || saving) return;
    if (operation === "provider_stream" && values.name && !everyService && !picked.length) {
      setError("Choose at least one service, or watch every service."); return;
    }
    setError(""); setSaving(true);
    try {
      const body = Object.fromEntries(fields
        .filter(([key, property]) => values[key] !== "" || property.default !== undefined)
        .map(([key, property]) => [key, property.type === "integer" || property.type === "number" ? Number(values[key]) : values[key]]));
      if (operation === "provider_stream") body.service = everyService ? "" : picked.join(",");
      const record = await api.prepare(operation, body);
      // The server holds the secret now; the page does not keep a copy.
      if ("secret" in values) setValues((previous) => ({ ...previous, secret: "" }));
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
      if (operation === "provider_stream" && key === "service") {
        if (!values.name) return null;
        return <fieldset className="field" key={key}><legend>Services</legend>
          <label className="checkbox"><input type="radio" name="service-scope" checked={everyService}
            onChange={() => setEveryService(true)} />Every service{services.length ? ` (${services.length})` : ""}</label>
          <label className="checkbox"><input type="radio" name="service-scope" checked={!everyService}
            onChange={() => setEveryService(false)} />Choose services</label>
          {!everyService && (services.length
            ? services.map((row) => <label className="checkbox" key={str(row.name)}>
                <input type="checkbox" checked={picked.includes(str(row.name))} onChange={() => togglePick(str(row.name))} />
                {str(row.name)}{row.records !== undefined && <span className="muted"> · {str(row.records)} runs</span>}
                {str(row.env) && <span className="muted"> · {str(row.env)}</span>}</label>)
            : <><input value={str(values.service)} placeholder="service-a, service-b" onChange={(e) => update(e.target.value)} />
                <span className="muted">Run Discover services on this connector to choose from a list.</span></>)}
        </fieldset>;
      }
      if (operation === "apply_fix" && key === "push_as") {
        const accounts = repoRow(values.repo_id || snapshot.repositories[0])?.push_accounts || [];
        return <label className="field" key={key}>Push as (GitHub account)
          <select value={str(values[key])} onChange={(e) => { setPushEdited(true); update(e.target.value); }}>
            <option value="">gh's active account</option>
            {[...new Set([...accounts, str(values[key])].filter(Boolean))].map((name) => <option key={name}>{name}</option>)}
          </select>
          <span className="muted">Only this push uses it - your active gh account is not changed. Remembered for this repository.</span>
        </label>;
      }
      if (operation === "apply_fix" && key === "push_to") return <label className="field" key={key}>Push the fix to
        <input value={str(values[key])} spellCheck={false} placeholder="a remote name, or https://github.com/owner/repo.git"
          onChange={(e) => { setPushEdited(true); update(e.target.value); }} />
        <span className="muted">{pushTarget(values.repo_id || snapshot.repositories[0])
          ? "Pre-filled with this repository's last push target. Change it to push somewhere else."
          : "No push target yet - enter the repository to push the fix branch to."} Atandra remembers it for next time.</span>
      </label>;
      if (property.type === "boolean") return <label className="checkbox" key={key}><input type="checkbox" checked={Boolean(values[key])} onChange={(e) => update(e.target.checked)} />{labelFor(key)}</label>;
      const choices = options[key] || property.enum;
      const enumerated = !options[key] && Boolean(property.enum);
      return <label className="field" key={key}>{labelFor(key)}
        {choices ? <select required={required} value={str(values[key])} onChange={(e) => update(e.target.value)}>
          {!enumerated && <option value="">{key === "name" && operation === "provider_stream" ? "Stop watching connector" : key === "preset" ? "None (enter the command)" : choices.length ? "Select an option" : "No options configured"}</option>}
          {choices.map((choice) => <option key={choice}>{choice}</option>)}
        </select> : ["line", "note", "reason"].includes(key) ? <textarea rows={key === "line" ? 4 : 2} required={required} value={str(values[key])} onChange={(e) => update(e.target.value)} />
          : property.format === "password" ? <input type="password" autoComplete="new-password" spellCheck={false}
              value={str(values[key])} onChange={(e) => update(e.target.value)} />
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

// What a project change does, in the order a reviewer reads it.
const projectChangeLabels: [string, string][] = [
  ["project", "Project name"], ["new_name", "New name"], ["sources", "Reads"], ["adds", "Adds"], ["removes", "Removes"],
  ["links", "Links"], ["used_for_fixes", "Used for fixes"], ["unlinks", "Unlinks"], ["stops_watching", "Stops watching"],
  ["name", "Name"], ["source", "First source"], ["keeps_data", "Stored data"],
];

function ProjectChange({ review }: { review: Data }) {
  const rows = projectChangeLabels.filter(([key]) => review[key] !== undefined);
  if (!rows.length) return null;
  return <dl className="details">{rows.map(([key, label]) => {
    const value = review[key];
    return <div key={key}><dt>{label}</dt><dd>{Array.isArray(value) ? value.join(", ") || "none yet"
      : typeof value === "boolean" ? value ? "Yes" : "No" : str(value)}</dd></div>;
  })}</dl>;
}

function Published({ value }: { value: unknown }) {
  const p = object(value);
  if (!p.branch && !p.detail) return null;
  return <p className={p.ok ? "muted" : "fix-warning"}>{p.ok ? str(p.detail) || `Committed on ${str(p.branch)}`
    : `Not committed to the fix branch: ${str(p.detail)}`}</p>;
}

export function Diff({ patch }: { patch: string }) {
  return <FixChanges patch={patch} />;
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
      {(record.requested_by || record.decided_by) && <p className="muted">
        {record.requested_by && <>Requested by {record.requested_by}</>}{record.requested_by && record.decided_by && " · "}
        {record.decided_by && <>{record.decision === "reject" ? "Rejected" : "Decided"} by {record.decided_by}</>}</p>}
      {!!Object.keys(args).length && <dl className="details">{Object.entries(args).map(([key, value]) => <div key={key}>
        <dt>{friendly(key)}</dt><dd>{typeof value === "boolean" ? value ? "Yes" : "No" : str(value) || (value === "" ? "—" : JSON.stringify(value))}</dd></div>)}</dl>}
      {Array.isArray(record.review.files) && <p className="muted">Affected files: {record.review.files.join(", ")}</p>}
      {operation.startsWith("project_") && <ProjectChange review={record.review} />}
      {patch && <Diff patch={patch} />}
      {!!after && <PurposeDiff before={before} after={after} />}
      {record.status === "executing" && <Busy label="Action is running on the backend…" />}
      {record.status === "interrupted" && <Notice error>Check the affected source or files before retrying. The worker stopped during execution.</Notice>}
      {record.result && <details open={!done}><summary>{str(record.result.detail) || "Operation result"}</summary>
        <DataView value={Object.fromEntries(Object.entries(record.result).filter(([key]) => !["patch", "before", "after", "fingerprint", "backup_fingerprint", "backup_path", "suite_output", "published"].includes(key)))} />
        <Published value={record.result.published} />
        {!!record.result.suite_output && <details><summary>Test output</summary><pre className="data-view">{str(record.result.suite_output)}</pre></details>}
      </details>}
      <div className="dialog-actions">
        {pending ? <><button className="button" disabled={submitting || !!error} onClick={() => void decide("reject")}><X size={15} /> Reject</button>
          <button className={`button ${operation === "wipe_project" ? "danger" : "primary"}`} disabled={submitting || !!error} onClick={() => void decide("approve")}><Check size={16} /> Approve</button></>
          : <button className="button" onClick={close}>Close</button>}
        {done && operation === "mark_purpose" && <button className="button primary" onClick={() => action("save_purpose", { draft_action_id: id })}>Review purpose change</button>}
        {done && operation === "apply_fix" && <button className="button" onClick={() => action("revert_fix", { applied_action_id: id })}>Review revert</button>}
        {done && operation === "draft_fix" && record.result?.ok !== false && !!record.result?.patch &&
          <button className="button primary" onClick={() => action("apply_fix", { incident_id: args.incident_id, repo_id: args.repo_id })}>Review apply</button>}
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
