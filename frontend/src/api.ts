export type Data = Record<string, unknown>;

export interface ActionSchema {
  properties?: Record<string, { type?: string; default?: unknown; enum?: string[]; format?: string; writeOnly?: boolean }>;
  required?: string[];
}

export interface LogLine {
  ts?: string;
  timestamp?: string;
  service?: string;
  level?: string;
  text?: string;
  message?: string;
  line?: string;
}

export interface Incident {
  id: string;
  severity?: string;
  status?: string;
  opened_at?: string;
  ranked_cause?: string;
  basis?: string;
  evidence?: string[];
  signals?: Data[];
  timeline?: Data[];
  precedents?: Data[];
  hypothesis?: Data;
  outcome?: string;
}

export interface Run {
  trace_id: string;
  service?: string;
  verdict: string;
  reason?: string;
  duration_s?: number;
  opened_at?: string;
  events?: number;
  steps?: LogLine[];
  expected?: { label: string; ran: boolean; critical: boolean }[];
  evidence?: string[];
  deviations?: unknown[];
}

export interface RunStripData {
  trace_id: string;
  outcome: string;
  derived: boolean;
  missing: string[];
  opened_at: string;
  marks: { event: string; service: string; state: "ran" | "missing" | "error" | "extra"; critical?: boolean }[];
}

export interface Approval {
  id: string;
  operation: string;
  current?: boolean;
  project?: string;
  review: Data & { parameters?: Data; patch?: string; before?: Data; after?: Data };
  status: string;
  expires_at: number;
  decided_at?: number;
  decision?: string;
  requested_by?: string;
  decided_by?: string;
  result?: Data;
}

export interface ProjectSource { kind: "file" | "connector"; ref: string; service: string }

export interface ProjectInfo {
  id: string;
  name: string;
  organization_id: string;
  created_at: number;
  sources: ProjectSource[];
  repositories: { repo_id: string; default: boolean }[];
}

export const sourceLabel = (source: ProjectSource) => source.kind === "file" ? source.ref
  : `${source.ref} · ${source.service ? source.service.replaceAll(",", ", ") : "every service"}`;

export interface Snapshot {
  suggestions?: {
    default: { label: string; prompt: string }[];
    runs: Record<string, { label: string; prompt: string }[]>;
    incidents: Record<string, { label: string; prompt: string }[]>;
  };
  atandra: {
    attached: boolean;
    project?: string;
    source?: { kind?: string; label?: string; detail?: string; healthy?: boolean };
    stats?: Data;
    funnel?: [string, number][];
    incidents?: Incident[];
    verdicts?: Run[];
    events?: LogLine[];
    templates?: Data[];
    patterns?: Data[];
    accuracy?: Data;
    understanding?: string;
    project_summary?: { text?: string; generated_at?: string; dropped?: string[] };
    project_flow?: Data;
    updated_at?: string;
    model?: { available?: boolean; route?: string; calls_made?: number; budget?: number };
    spec?: { exists?: boolean; purpose_marked?: boolean; steps?: Data[] };
    run_strips?: Record<string, RunStripData>;
  };
  runtime: {
    dev_mode?: boolean;
    summary?: string;
    status?: string;
    log_lines?: LogLine[];
    source?: { label?: string; type?: string };
    baselines?: Data;
  };
  sources: string[];
  projects: ProjectInfo[];
  /** The repository fixes and analysis use when none is chosen. */
  project_repository?: string;
  repositories: string[];
  repository_details?: { name: string; kind: string; target: string; branch?: string; writable: boolean; has_token: boolean; present: boolean; python?: string; push_to?: string; push_as?: string; push_accounts?: string[] }[];
  providers: {
    providers: { name: string; kind: string; status: string; target?: string; has_key?: boolean }[];
    presets?: { id: string; label: string; env_hint: string }[];
    streaming_from?: string;
  };
  provider_profiles: string[];
  actions: Record<string, ActionSchema>;
  queries: string[];
}

export const emptySnapshot: Snapshot = {
  atandra: { attached: false }, runtime: {}, sources: [], projects: [], repositories: [],
  providers: { providers: [] }, provider_profiles: [], actions: {}, queries: [],
};

export const object = (value: unknown): Data =>
  value && typeof value === "object" && !Array.isArray(value) ? value as Data : {};
export const items = <T = Data>(value: unknown): T[] => Array.isArray(value) ? value as T[] : [];
export const str = (value: unknown): string =>
  typeof value === "string" || typeof value === "number" ? String(value) : "";
export const words = (value: string) => value.replaceAll("_", " ").replaceAll("-", " ");
export const count = (value?: number) => Number(value ?? 0).toLocaleString();
export const timeLabel = (seconds?: number) => seconds
  ? new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—";

export class ApiError extends Error {
  constructor(public status: number, detail: string) { super(detail); }
}

function errorDetail(detail: unknown): string {
  if (Array.isArray(detail)) return detail.map((row) =>
    [str(object(row).field) || items<string>(object(row).loc).join("."), str(object(row).message || object(row).msg)]
      .filter(Boolean).join(": ")).join("; ");
  return str(detail);
}

export function makeApi() {
  async function fetchApi(path: string, init: RequestInit = {}) {
    const response = await fetch("/api/v1" + path, {
      ...init,
      cache: "no-store",
    });
    if (!response.ok) {
      const body: unknown = await response.json().catch(() => ({}));
      throw new ApiError(response.status, errorDetail(object(body).detail) || `Request failed (${response.status})`);
    }
    return response;
  }

  async function json<T>(path: string, args?: Data, signal?: AbortSignal): Promise<T> {
    const response = await fetchApi(path, args === undefined ? { signal } : {
      method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(args),
    });
    return await response.json() as T;
  }

  async function putJson<T>(path: string, args: Data): Promise<T> {
    const response = await fetchApi(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(args) });
    return await response.json() as T;
  }

  return {
    state: (signal?: AbortSignal) => json<Snapshot>("/agent/state", undefined, signal),
    events: (signal: AbortSignal) => fetchApi("/events", { signal }),
    query: <T = unknown>(name: string, args: Data = {}, signal?: AbortSignal) =>
      json<T>(`/queries/${name}`, args, signal),
    prepare: (name: string, args: Data) => json<Approval>(`/actions/${name}`, args),
    approvals: (signal?: AbortSignal) => json<Approval[]>("/approvals", undefined, signal),
    approval: (id: string, signal?: AbortSignal) => json<Approval>(`/approvals/${encodeURIComponent(id)}`, undefined, signal),
    decide: (id: string, decision: "approve" | "reject") =>
      json<Approval>(`/approvals/${encodeURIComponent(id)}/decision`, { decision }),
    download: (window: string) => fetchApi(`/audit/download?window=${encodeURIComponent(window)}`),
    incidentAssignment: (incidentId: string, openedAt = "") => json<Data>(`/incident-assignment?incident_id=${encodeURIComponent(incidentId)}&opened_at=${encodeURIComponent(openedAt)}`),
    setIncidentAssignment: (args: Data) => putJson<Data>("/incident-assignment", args),
  };
}

export type Api = ReturnType<typeof makeApi>;

export async function readSnapshots(response: Response, receive: (snapshot: Snapshot) => void) {
  const reader = response.body?.pipeThrough(new TextDecoderStream()).getReader();
  if (!reader || !response.headers.get("content-type")?.includes("text/event-stream")) {
    throw new Error("The gateway did not return a live event stream.");
  }
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += value;
      let boundary = /\r?\n\r?\n/.exec(buffer);
      while (boundary) {
        const fields = buffer.slice(0, boundary.index).split(/\r?\n/);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        if (fields.includes("event: state")) {
          const data = fields.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart());
          receive(JSON.parse(data.join("\n")) as Snapshot);
        }
        boundary = /\r?\n\r?\n/.exec(buffer);
      }
      if (buffer.length > 8_000_000) throw new Error("An incomplete event exceeded the size limit.");
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
