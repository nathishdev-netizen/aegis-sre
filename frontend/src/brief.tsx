import { useState, type ReactNode } from "react";

/** The project brief from Generate brief, laid out as what it is: six fixed sections,
 * numbered steps and lists. The model writes it as text and often runs a heading onto
 * the previous sentence and a whole list onto one line, so the structure is recovered
 * here rather than printed as one block. */

const HEADS = ["WHAT IT IS", "HOW A REQUEST FLOWS", "WHAT RUNS IN THE BACKGROUND",
  "WHAT IT LEANS ON", "WHAT IS MEASURED", "WHAT IS NOT KNOWABLE"];
const TITLES: Record<string, string> = {
  "WHAT IT IS": "What it is", "HOW A REQUEST FLOWS": "How a request flows",
  "WHAT RUNS IN THE BACKGROUND": "What runs in the background", "WHAT IT LEANS ON": "What it leans on",
  "WHAT IS MEASURED": "What is measured", "WHAT IS NOT KNOWABLE": "What the brief cannot know",
};
const LONG_LIST = 6;

type Block = { kind: "text"; text: string } | { kind: "steps" | "items"; items: string[] };

function sections(raw: string) {
  let text = raw.replace(/ | /g, " ");
  // Put every heading on its own line, however it is decorated or glued on.
  for (const head of HEADS) {
    text = text.replace(new RegExp(`[ \\t]*(?:#+\\s*|\\*\\*)?${head}(?:\\*\\*)?:?[ \\t]*\\n?`, "g"), `\n@@${head}\n`);
  }
  const out: { head: string; body: string }[] = [];
  let current = { head: "", body: "" };
  for (const line of text.split("\n")) {
    const head = line.startsWith("@@") ? line.slice(2) : "";
    if (head) { if (current.head || current.body.trim()) out.push(current); current = { head, body: "" }; }
    else current.body += line + "\n";
  }
  if (current.head || current.body.trim()) out.push(current);
  return out.map((s) => ({ head: s.head, blocks: blocks(s.body.trim()) })).filter((s) => s.blocks.length);
}

function blocks(body: string): Block[] {
  if (!body) return [];
  const flat = body.replace(/\s*\n\s*/g, " ").trim();
  // "1. … 2. … 3. …" on one line: numbered steps.
  if (/^1\.\s/.test(flat) && /\s2\.\s/.test(flat)) {
    const steps = flat.split(/(?:^|\s)\d{1,2}\.\s+(?=\D)/).map((s) => s.trim()).filter(Boolean);
    return [{ kind: "steps", items: steps }];
  }
  // "- … - …": a list, split where a new item starts after the previous one ended.
  if (/^[-*•]\s/.test(flat)) {
    const items = flat.replace(/^[-*•]\s+/, "").split(/(?<=[.)])\s+[-*•]\s+/).map((s) => s.trim()).filter(Boolean);
    // A closing remark often rides on the last item; give it its own paragraph.
    const last = items[items.length - 1];
    const tail = items.length > 1 && items.slice(0, -1).every((i) => !/[.)]\s+[A-Z]/.test(i))
      ? /^(.+?[.)])\s+([A-Z].+)$/.exec(last) : null;
    if (tail) items[items.length - 1] = tail[1];
    return [{ kind: "items", items }, ...(tail ? [{ kind: "text" as const, text: tail[2] }] : [])];
  }
  return [{ kind: "text", text: flat }];
}

/** **bold**, `code` and URLs; a bold path or identifier reads better as code. */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|https?:\/\/[^\s)]+)/g).filter(Boolean).map((part, i) => {
    const bold = /^\*\*(.+)\*\*$/.exec(part)?.[1];
    const code = /^`(.+)`$/.exec(part)?.[1];
    if (code) return <code key={i}>{code}</code>;
    if (/^https?:\/\//.test(part)) return <code key={i}>{part.replace(/[.,;]+$/, "")}</code>;
    if (bold) return /[/_.()]/.test(bold) && !/\s/.test(bold) ? <code key={i}>{bold}</code> : <strong key={i}>{bold}</strong>;
    return part;
  });
}

/** "name – what it is (unguarded)." as a term, a description and a tag. */
function Item({ text }: { text: string }) {
  const parts = /^(.+?)\s+[–—]\s+(.+)$/.exec(text);
  if (!parts) return <li>{inline(text)}</li>;
  const guard = /\((unguarded|guarded)\)\.?$/.exec(parts[2]);
  const rest = guard ? parts[2].slice(0, guard.index).trim().replace(/[,;]$/, "") : parts[2].replace(/\.$/, "");
  return <li className="brief-item">
    <span className="brief-term">{inline(parts[1])}</span>
    <span className="brief-desc">{inline(rest)}</span>
    {guard && <span className={`brief-tag ${guard[1]}`}>{guard[1] === "unguarded" ? "no error handling" : "guarded"}</span>}
  </li>;
}

function List({ items, head }: { items: string[]; head: string }) {
  const [open, setOpen] = useState(false);
  const shown = open ? items : items.slice(0, LONG_LIST);
  const risky = head === "WHAT IT LEANS ON" ? items.filter((i) => /\(unguarded\)\.?$/.test(i)).length : 0;
  return <>
    {!!risky && <p className="brief-note">{risky} of {items.length} have no error handling or timeout.</p>}
    <ul className="brief-list">{shown.map((item, i) => <Item key={i} text={item} />)}</ul>
    {items.length > LONG_LIST && <button type="button" className="text-button brief-more" onClick={() => setOpen(!open)}>
      {open ? "Show fewer" : `Show all ${items.length}`}</button>}
  </>;
}

export function Brief({ text }: { text: string }) {
  const parts = sections(text);
  if (!parts.length) return null;
  return <div className="brief">
    {parts.map(({ head, blocks: content }, i) => <section key={i} className={`brief-section${head === "WHAT IS NOT KNOWABLE" ? " quiet" : ""}`}>
      {head && <h4>{TITLES[head] || head}</h4>}
      {content.map((block, j) => block.kind === "text" ? <p key={j}>{inline(block.text)}</p>
        : block.kind === "steps" ? <ol key={j} className="brief-steps">{block.items.map((s, k) => <li key={k}>{inline(s)}</li>)}</ol>
        : <List key={j} items={block.items} head={head} />)}
    </section>)}
  </div>;
}
