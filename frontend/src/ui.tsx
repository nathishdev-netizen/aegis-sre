import { Activity, CircleAlert, CircleHelp, LoaderCircle, Sparkles, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { items, object, str, words, type LogLine } from "./api";
import { useBrand } from "./brand";
import { bindu, letterA } from "./brands/atandra/mark";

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

export function Typing() {
  const { name } = useBrand();
  return <div className="working" role="status"><span className="dots" aria-hidden="true"><i /><i /><i /></span>{name} is working…</div>;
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
