import { items, object, str, type Data } from "./api";
import { DataView } from "./ui";

// A patch the way a person reads a change: per file, per place, the line as it
// was and the line as it will be - wrapped, never one long scrolling row - with
// the characters that actually differ highlighted.

type Row = { kind: "del" | "add" | "same"; text: string; mark?: [number, number] };
type Hunk = { line: number; rows: Row[] };
type FileChange = { path: string; hunks: Hunk[] };

export function parsePatch(patch: string): FileChange[] {
  const files: FileChange[] = [];
  let file: FileChange | undefined;
  let hunk: Hunk | undefined;
  for (const raw of patch.split("\n")) {
    if (raw.startsWith("--- ")) continue;
    if (raw.startsWith("+++ ")) {
      file = { path: raw.slice(4).replace(/^b\//, "").trim(), hunks: [] };
      files.push(file); hunk = undefined; continue;
    }
    if (raw.startsWith("@@")) {
      const start = /-(\d+)/.exec(raw);
      hunk = { line: start ? Number(start[1]) : 0, rows: [] };
      if (!file) { file = { path: "", hunks: [] }; files.push(file); }
      file.hunks.push(hunk); continue;
    }
    // "" is the patch's trailing newline; a real blank context line is " ".
    if (!hunk || raw === "" || raw.startsWith("\\")) continue;
    const kind = raw.startsWith("-") ? "del" : raw.startsWith("+") ? "add" : "same";
    hunk.rows.push({ kind, text: raw.slice(1) });
  }
  for (const f of files) for (const h of f.hunks) markPairs(h.rows);
  return files.filter((f) => f.hunks.some((h) => h.rows.length));
}

// For a run of removed lines followed by the same number of added lines, mark
// the span that differs in each pair (common prefix and suffix left plain).
function markPairs(rows: Row[]) {
  for (let i = 0; i < rows.length; i++) {
    if (rows[i].kind !== "del") continue;
    let dels = 0; while (rows[i + dels]?.kind === "del") dels++;
    let adds = 0; while (rows[i + dels + adds]?.kind === "add") adds++;
    if (dels === adds) for (let k = 0; k < dels; k++) {
      const a = rows[i + k], b = rows[i + dels + k];
      let p = 0; while (p < a.text.length && p < b.text.length && a.text[p] === b.text[p]) p++;
      let s = 0; while (s < a.text.length - p && s < b.text.length - p
        && a.text[a.text.length - 1 - s] === b.text[b.text.length - 1 - s]) s++;
      a.mark = [p, a.text.length - s]; b.mark = [p, b.text.length - s];
    }
    i += dels + adds - 1;
  }
}

function Code({ row }: { row: Row }) {
  const text = row.text.replace(/^\s+/, (lead) => lead.replace(/\t/g, "  "));
  const shift = text.length - row.text.length;
  if (!row.mark || row.mark[0] >= row.mark[1]) return <code>{text || " "}</code>;
  const [from, to] = [row.mark[0] + shift, row.mark[1] + shift];
  return <code>{text.slice(0, from)}<mark>{text.slice(from, to)}</mark>{text.slice(to)}</code>;
}

const label = { del: "Before", add: "After", same: "" } as const;

export function FixChanges({ patch }: { patch: string }) {
  const files = parsePatch(patch);
  if (!files.length) return <pre className="data-view">{patch}</pre>;
  const changed = files.reduce((n, f) => n + f.hunks.reduce((m, h) => m + h.rows.filter((r) => r.kind !== "same").length, 0), 0);
  return <div className="fix-changes">
    <p className="fix-summary">{files.length === 1 ? "1 file" : `${files.length} files`} · {changed} changed line{changed === 1 ? "" : "s"}</p>
    {files.map((file, fi) => <section key={fi} className="fix-file">
      <header className="fix-path">{file.path || "change"}</header>
      {file.hunks.map((hunk, hi) => <div key={hi} className="fix-hunk">
        {hunk.line > 0 && <div className="fix-where">Line {hunk.line}</div>}
        {hunk.rows.map((row, ri) => <div key={ri} className={`fix-row ${row.kind}`}>
          <span className="fix-tag">{label[row.kind]}</span><Code row={row} /></div>)}
      </div>)}
    </section>)}
  </div>;
}

// Verify fix: the answer first, in words; the numbers after; raw data folded.

const verdicts: Record<string, [string, string]> = {
  held: ["good", "The fix is holding"],
  recurred: ["bad", "The error came back"],
  worse: ["bad", "Worse than before the fix"],
  unchanged: ["warn", "No change since the fix"],
  "too-early": ["warn", "Too early to tell"],
  gone: ["warn", "That operation has not run since"],
  unknown: ["warn", "Nothing to measure yet"],
};

export function VerifyReport({ value }: { value: unknown }) {
  const data = object(value);
  const headline = str(data.headline) || "unknown";
  const [tone, title] = verdicts[headline] || ["warn", headline];
  const recur = object(data.recurrence);
  const templates = items<Data>(recur.templates);
  const operations = items<Data>(data.operations).filter((row) => row.verdict !== "unknown");
  return <div className="verify-report">
    <div className={`verify-head ${tone}`}><strong>{title}</strong>
      {!!data.measured_at && <span>since the fix was marked at {str(data.measured_at)}</span>}</div>
    {!!recur.detail && <p>{str(recur.detail)}</p>}
    {!!templates.length && <table className="verify-table"><thead><tr><th>Error being watched</th><th>Before the fix</th><th>Since the fix</th></tr></thead>
      <tbody>{templates.map((row, index) => <tr key={index}><td className="mono">{str(row.template_id)}</td>
        <td>{str(row.before)}</td><td className={Number(row.since) > 0 ? "bad" : "good"}>{str(row.since)}</td></tr>)}</tbody></table>}
    {!!operations.length && <ul className="verify-ops">{operations.map((row, index) =>
      <li key={index}><strong>{str(row.operation)}</strong> — {(verdicts[str(row.verdict)] || ["", str(row.verdict)])[1].toLowerCase()}{row.detail ? `: ${str(row.detail)}` : ""}</li>)}</ul>}
    <details><summary>Details</summary><DataView value={value} /></details>
  </div>;
}
