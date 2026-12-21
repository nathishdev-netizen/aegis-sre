import { Activity, CircleAlert, CircleHelp, LoaderCircle, Sparkles, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { items, object, str, words, type LogLine } from "./api";
import { useBrand } from "./brand";
import { bindu, letterA } from "./brands/atandra/mark";
import type { Connection } from "./session";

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
  // Where the brand has a bindu, it breathes in place of a spinner.
  const { mark } = useBrand();
  return <span className="busy" role="status">{mark === "bindu" ? <i className="busy-bindu" aria-hidden="true" /> : <LoaderCircle size={16} />}{label}</span>;
}

/** The brand's animated logo while the assistant starts, or the usual loading line. */
export function Splash({ label }: { label: string }) {
  const { splash, splashDark } = useBrand();
  if (!splash) return <Busy label={label} />;
  return <div className="splash" role="status">
    {splashDark ? <><img className="on-light" src={splash} alt="" /><img className="on-dark" src={splashDark} alt="" /></> : <img src={splash} alt="" />}
    <span>{label}</span>
  </div>;
}

/** Connection lifecycle is presented as progress; actual failures use Notice. */
export function ConnectionLoading({ phase, compact = false }: { phase: Connection; compact?: boolean }) {
  const { name } = useBrand();
  const title = phase === "setting-up" ? `${name} is setting up your workspace`
    : phase === "syncing" ? "Syncing your workspace"
    : phase === "reconnecting" ? "Reconnecting to your system" : "Connecting to your system";
  const detail = phase === "setting-up" ? "Restoring your sources and preparing the latest activity. This can take a moment."
    : phase === "syncing" ? "Keeping your current view while the latest activity loads."
    : "Your live activity will appear automatically when the connection is ready.";
  if (compact) return <div className="connection-progress" role="status" aria-live="polite">
    <span className="orb thinking" aria-hidden="true"><Mark size={15} /></span>
    <div><strong>{title}</strong><p>{detail}</p></div>
  </div>;
  return <section className="connection-loading" role="status" aria-live="polite" aria-busy="true">
    <div className="connection-beacon" aria-hidden="true"><span className="orb thinking"><Mark size={32} /></span></div>
    <h1>{title}</h1><p>{detail}</p>
    <span className="connection-dots" aria-hidden="true"><i /><i /><i /></span>
  </section>;
}

// One wavelength is 600 units; each path spans three so it can slide one length and loop seamlessly.
const wave = (y: number, amp: number) => `M0 ${y} ` + Array.from({ length: 6 }, (_, i) =>
  `Q ${i * 300 + 150} ${i % 2 ? y + amp : y - amp} ${(i + 1) * 300} ${y}`).join(" ") + " V160 H0 Z";

/** Soft waves drifting in the theme's accent, behind the question on the home page. */
export function Waves() {
  return <svg className="waves" viewBox="0 0 1200 160" preserveAspectRatio="none" aria-hidden="true">
    <path className="wave one" d={wave(70, 26)} /><path className="wave two" d={wave(88, 20)} /><path className="wave three" d={wave(104, 14)} />
  </svg>;
}

// Answers already written out once stay whole when they are shown again.
const revealed = new Set<string>();
const calm = window.matchMedia("(prefers-reduced-motion: reduce)");

/** Writes an answer out a few words at a time, the first time it is shown. */
export function Reveal({ id, text }: { id: string; text: string }) {
  const words = text.split(/(\s+)/);
  const [count, setCount] = useState(() => revealed.has(id) || calm.matches ? words.length : 0);
  useEffect(() => {
    if (count >= words.length) { revealed.add(id); return; }
    const timer = setTimeout(() => setCount((value) => value + 2), 26);
    return () => clearTimeout(timer);
  }, [count, words.length, id]);
  return <><span className="sr-only">{text}</span><span aria-hidden="true">{words.slice(0, count).join("")}
    {count < words.length && <span className="caret" />}</span></>;
}

/** The assistant's mark inside its tile: a sparkle, or Atandra's A with the bindu that breathes while it works. */
export function Mark({ size, force }: { size: number; force?: "bindu" }) {
  const mark = useBrand().mark;
  if ((force ?? mark) !== "bindu") return <Sparkles size={size} />;
  // The A fills about half its box, so it is drawn larger than the sparkle. Small cuts enlarge the bindu x1.45.
  const box = Math.round(size * 1.9);
  return <svg className="bindu-mark" width={box} height={box} viewBox="0 0 64 64" aria-hidden="true">
    <path d={letterA} fill="currentColor" />
    <circle className="bindu" cx={bindu.cx} cy={bindu.cy} r={box < 28 ? bindu.r * 1.45 : bindu.r} fill="currentColor" />
  </svg>;
}

export function Typing({ label }: { label?: string } = {}) {
  const { name } = useBrand();
  return <div className="working" role="status"><span className="dots" aria-hidden="true"><i /><i /><i /></span>{label || `${name} is working…`}</div>;
}

export function Section({ title, hint, action, children, className = "" }: {
  title: string; hint?: string; action?: ReactNode; children: ReactNode; className?: string;
}) {
  return <section className={`card ${className}`}><header className="card-head"><div><h2>{title}</h2>{hint && <p>{hint}</p>}</div>{action}</header>{children}</section>;
}

export function Dialog({ title, children, close, variant }: {
  title: string; children: ReactNode; close: () => void; variant?: "search";
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const exit = useRef<Animation | null>(null);
  useEffect(() => {
    const el = ref.current;
    el?.showModal();
    return () => {
      exit.current?.cancel();
      exit.current = null;
      el?.close();
    };
  }, []);

  function dismiss() {
    const element = ref.current;
    if (!element || exit.current) return;
    const finish = () => {
      element.close();
      close();
    };
    if (!element.animate) { finish(); return; }
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const current = getComputedStyle(element);
    const start = { opacity: current.opacity, transform: current.transform };
    const end = variant === "search" ? "scale(.96)" : "translateY(5px) scale(.985)";
    element.dataset.closing = "";
    const animation = element.animate([
      start,
      { opacity: 0, transform: reduced ? "none" : end },
    ], { duration: reduced ? 100 : 150, easing: "cubic-bezier(.23, 1, .32, 1)", fill: "forwards" });
    exit.current = animation;
    void animation.finished.then(finish, () => undefined);
  }

  return <dialog ref={ref} data-variant={variant} aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); dismiss(); }}>
    <header className="dialog-head"><h2 id={titleId}>{title}</h2><button type="button" className="icon-btn" aria-label="Close dialog" onClick={dismiss}><X size={18} /></button></header>
    {children}
  </dialog>;
}

const fieldLabels: Record<string, string> = { id: "ID", ts: "Time", trace_id: "Call ID", llm_calls: "Model calls",
  healthy: "Connection healthy", generated_at: "Generated", duration_s: "Duration (seconds)" };
const fieldLabel = (key: string) => fieldLabels[key] ?? words(key);

/** Format the supplied data; meaning and answer selection remain the backend's responsibility. */
function ReadableValue({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span className="muted">Not available</span>;
  if (typeof value === "boolean") return <span>{value ? "Yes" : "No"}</span>;
  if (typeof value === "number") return <span>{value.toLocaleString()}</span>;
  if (Array.isArray(value)) {
    if (!value.length) return <span className="muted">No items to show</span>;
    const records = value.every((item) => item && typeof item === "object" && !Array.isArray(item));
    const columns = records ? [...new Set(value.flatMap((item) => Object.keys(item)))]: [];
    const table = records && columns.length <= 8 && value.every((item) => Object.values(item).every((cell) => cell === null || typeof cell !== "object"));
    return table ? <div className="table-wrap"><table className="readable-table"><thead><tr>{columns.map((key) => <th key={key}>{fieldLabel(key)}</th>)}</tr></thead>
      <tbody>{value.map((item, index) => <tr key={index}>{columns.map((key) => <td key={key}><ReadableValue value={item[key]} /></td>)}</tr>)}</tbody></table></div>
      : <ul className="readable-list">{value.map((item, index) => <li key={index}><ReadableValue value={item} /></li>)}</ul>;
  }
  if (typeof value === "object") {
    const entries = Object.entries(value);
    return entries.length ? <dl className="readable-fields">{entries.map(([key, entry]) => <div key={key}>
      <dt>{fieldLabel(key)}</dt><dd><ReadableValue value={entry} /></dd></div>)}</dl> : <span className="muted">No details to show</span>;
  }
  return <span className="readable-text">{String(value) || "Not provided"}</span>;
}

export function DataView({ value }: { value: unknown }) {
  const [raw, setRaw] = useState(false);
  if (value === undefined || value === null) return null;
  let parsed = value;
  if (typeof value === "string" && /^[\[{]/.test(value.trim())) {
    try { parsed = JSON.parse(value); } catch { /* Plain prose is displayed as text. */ }
  }
  const structured = parsed !== null && typeof parsed === "object";
  return <div className="readable-data"><ReadableValue value={parsed} />
    {structured && <details className="technical-details" onToggle={(event) => { if (event.currentTarget.open) setRaw(true); }}><summary>View raw data</summary>
      {raw && <pre className="data-view">{JSON.stringify(parsed, null, 2)}</pre>}
    </details>}
  </div>;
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
