import { Activity, CircleAlert, CircleHelp, LoaderCircle, X } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";
import { items, object, str, words, type LogLine } from "./api";

export function Status({ value }: { value?: string }) {
  const text = value || "unknown";
  const tone = /^(live|ok|succeeded|resolved|achieved|ready|observed)$/i.test(text) ? "good"
    : /^(open|forming|pending|executing|degraded|hollow|stale|expired|reconnecting|P2|P3)$/i.test(text) ? "warn"
    : /^(failed|rejected|interrupted|P1|error)$/i.test(text) ? "bad" : "neutral";
  return <span className={`status ${tone}`}><i />{words(text)}</span>;
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="empty"><span className="empty-icon"><Activity size={21} /></span>
    <strong>{title}</strong>{children && <p>{children}</p>}{action}</div>;
}

export function Notice({ children, error = false }: { children: ReactNode; error?: boolean }) {
  const Icon = error ? CircleAlert : CircleHelp;
  return <div role={error ? "alert" : undefined} className={`notice ${error ? "alert" : ""}`}><Icon size={17} /><span>{children}</span></div>;
}

export function Busy({ label = "Loading…" }: { label?: string }) {
  return <span className="busy" role="status"><LoaderCircle size={16} />{label}</span>;
}

export function Section({ title, hint, action, children, className = "" }: {
  title: string; hint?: string; action?: ReactNode; children: ReactNode; className?: string;
}) {
  return <section className={`card ${className}`}><header className="card-head"><div><h2>{title}</h2>{hint && <p>{hint}</p>}</div>{action}</header>{children}</section>;
}

export function Dialog({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    el?.showModal();
    return () => el?.close();
  }, []);
  return <dialog ref={ref} aria-labelledby="dialog-title" onCancel={(event) => { event.preventDefault(); close(); }}>
    <header className="dialog-head"><h2 id="dialog-title">{title}</h2><button className="icon-btn" aria-label="Close dialog" onClick={close}><X size={18} /></button></header>
    {children}
  </dialog>;
}

export function DataView({ value }: { value: unknown }) {
  if (value === undefined || value === null) return null;
  return <pre className="data-view">{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre>;
}

export function Evidence({ lines }: { lines?: unknown }) {
  const rows = items<unknown>(lines).map((line) => str(line) || str(object(line).text || object(line).line));
  return rows.filter(Boolean).length ? <ol className="evidence-list">{rows.filter(Boolean).map((line, index) =>
    <li key={index}><code>{line}</code></li>)}</ol> : <p className="muted inset">No evidence was retained for this result.</p>;
}

export function LogsTable({ lines }: { lines: LogLine[] }) {
  if (!lines.length) return <Empty title="No matching events">Attach a source or change the filters.</Empty>;
  return <div className="table-wrap"><table className="logs-table"><thead><tr><th>Time</th><th>Level</th><th>Service</th><th>Message</th></tr></thead>
    <tbody>{lines.map((line, index) => <tr key={index}><td className="mono">{line.ts || line.timestamp || "—"}</td>
      <td><span className={`level ${(line.level || "").toLowerCase()}`}>{line.level || "—"}</span></td><td>{line.service || "—"}</td>
      <td><code>{line.text || line.message || line.line || "—"}</code></td></tr>)}</tbody></table></div>;
}
