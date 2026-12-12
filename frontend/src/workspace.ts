import { useSyncExternalStore } from "react";
import { object, type Data } from "./api";

export type Page = "/logs" | "/incidents" | "/runs";
type Filters = Record<string, string>;
const defaults: Record<Page, Filters> = {
  "/logs": { text: "", level: "", service: "" },
  "/incidents": { search: "", status: "", severity: "" },
  "/runs": { search: "", verdict: "" },
};
type Workspace = { project: string; revision: number; pages: Record<Page, Filters> };
let state: Workspace = { project: "", revision: 0, pages: structuredClone(defaults) };
const listeners = new Set<() => void>();
const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
const publish = (next: Workspace) => { state = next; listeners.forEach((listener) => listener()); };

export function useWorkspace() { return useSyncExternalStore(subscribe, () => state); }

export function setWorkspaceProject(project: string) {
  if (project !== state.project) publish({ project, revision: state.revision + 1, pages: structuredClone(defaults) });
}

/** The manual controls and backend display updates share the same state. No prompt parsing lives here. */
export function setPageFilters(page: Page, patch: Filters) {
  const current = state.pages[page];
  const next = { ...current, ...patch };
  if (Object.keys(next).some((key) => next[key] !== current[key]))
    publish({ ...state, revision: state.revision + 1, pages: { ...state.pages, [page]: next } });
}

export function usePageFilters(page: Page) {
  const workspace = useWorkspace();
  return [workspace.pages[page], (patch: Filters) => setPageFilters(page, patch)] as const;
}

export type UpdateStatus = "applied" | "stale" | "invalid";

/** Display-only allowlist. Late answers may not overwrite manual changes, navigation or a source switch. */
export function applyViewUpdate(update: Data, path: string, viewKey: string): UpdateStatus {
  const page = update.path as Page;
  if (!Object.hasOwn(defaults, page)) return "invalid";
  const filters = object(update.filters);
  const keys = Object.keys(defaults[page]);
  if (Object.keys(filters).length !== keys.length || !keys.every((key) => typeof filters[key] === "string" && filters[key].length <= 200)) return "invalid";
  if (page !== path || update.view_key !== viewKey || update.project !== state.project || update.revision !== state.revision) return "stale";
  const values = filters as Filters;
  if (page === "/incidents" && (!['', 'P1', 'P2', 'P3', 'P4'].includes(values.severity)
      || !['', 'active', 'open', 'forming', 'resolved'].includes(values.status))) return "invalid";
  if (page === "/runs" && !['', 'achieved', 'hollow', 'failed', 'incomplete', 'degraded', 'unknown'].includes(values.verdict)) return "invalid";
  setPageFilters(page, values);
  return "applied";
}
