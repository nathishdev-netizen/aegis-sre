import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { ApiError, emptySnapshot, makeApi, readSnapshots, type Api, type Approval, type Data, type Snapshot } from "./api";

type Connection = "connecting" | "live" | "reconnecting";
type Session = {
  api: Api | null;
  snapshot: Snapshot;
  connection: Connection;
  error: string;
  approvals: Approval[];
  refresh: () => void;
  refreshApprovals: () => void;
  rememberApproval: (approval: Approval) => void;
  action: (operation: string, defaults?: Data) => void;
  review: (id: string) => void;
};
export const SessionContext = createContext<Session | null>(null);
export function useSession(): Session {
  const context = useContext(SessionContext);
  if (!context) throw new Error("Missing Aegis session");
  return context;
}

function wait(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve) => {
    if (signal.aborted) { resolve(); return; }
    const finish = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      resolve();
    };
    const timer = setTimeout(finish, ms);
    signal.addEventListener("abort", finish, { once: true });
  });
}

const client = makeApi();

export function useConnection() {
  const [authorized, setAuthorized] = useState(false);
  const [snapshot, setSnapshot] = useState(emptySnapshot);
  const [connection, setConnection] = useState<Connection>("connecting");
  const [error, setError] = useState("");
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [streamKey, setStreamKey] = useState(0);
  const [ledgerKey, setLedgerKey] = useState(0);
  const refresh = useCallback(() => setStreamKey((value) => value + 1), []);
  const refreshApprovals = useCallback(() => setLedgerKey((value) => value + 1), []);
  const rememberApproval = useCallback((approval: Approval) => {
    setApprovals((current) => [approval, ...current.filter((item) => item.id !== approval.id)]);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    let retry = 1000;
    setConnection("connecting");
    async function stream() {
      while (!signal.aborted) {
        try {
          const initial = await client.state(signal);
          if (signal.aborted) return;
          setSnapshot(initial);
          const response = await client.events(signal);
          if (signal.aborted) return;
          setAuthorized(true);
          setConnection("live");
          setError("");
          retry = 1000;
          await readSnapshots(response, (next) => { if (!signal.aborted) setSnapshot(next); });
          if (!signal.aborted) throw new Error("The live feed closed. Reconnecting…");
        } catch (cause) {
          if (signal.aborted) return;
          const unauthorized = cause instanceof ApiError && (cause.status === 401 || cause.status === 403);
          if (unauthorized) {
            setAuthorized(false);
            setSnapshot(emptySnapshot);
            setApprovals([]);
          }
          setConnection("reconnecting");
          setError(unauthorized ? "The workspace could not authenticate. Check the operator token on the server."
            : cause instanceof ApiError && cause.status >= 500 ? "The gateway is unavailable. Retrying…"
            : cause instanceof Error ? cause.message : "The gateway is unavailable.");
          await wait(retry, signal);
          retry = Math.min(retry * 2, 12_000);
        }
      }
    }
    void stream();
    return () => controller.abort();
  }, [streamKey]);

  useEffect(() => {
    if (!authorized) return;
    const controller = new AbortController();
    const signal = controller.signal;
    async function poll() {
      while (!signal.aborted) {
        let delay = 6000;
        try {
          const next = await client.approvals(signal);
          if (signal.aborted) return;
          setApprovals(next);
          if (next.some((row) => row.status === "executing")) delay = 1000;
        } catch (cause) {
          if (cause instanceof ApiError && (cause.status === 401 || cause.status === 403) && !signal.aborted) {
            refresh();
            return;
          }
        }
        await wait(delay, signal);
      }
    }
    void poll();
    return () => controller.abort();
  }, [authorized, ledgerKey, refresh]);

  return { api: authorized ? client : null, snapshot, connection, error, approvals, refresh, refreshApprovals, rememberApproval };
}

export function SessionProvider({ value, children }: { value: Session; children: ReactNode }) {
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
