import { useSyncExternalStore } from "react";
import type { Block } from "./agent-store";
import { items, object, str, type Data } from "./api";

// What the operator added to the report, from chat or by hand. Kept per project in this
// browser; the report itself is assembled and exported on the page.

export type Pin = { id: string; block: Block; source: "chat" | "dashboard"; at: number };

const key = (project: string) => `atandra.report.${project || "local"}`;
const listeners = new Set<() => void>();
const cache = new Map<string, Pin[]>();
const empty: Pin[] = [];

function read(project: string): Pin[] {
  if (!cache.has(project)) {
    let pins: Pin[] = [];
    try { pins = JSON.parse(localStorage.getItem(key(project)) || "[]") as Pin[]; } catch { /* starts empty */ }
    cache.set(project, Array.isArray(pins) ? pins : []);
  }
  return cache.get(project) ?? empty;
}

function write(project: string, pins: Pin[]) {
  cache.set(project, pins);
  try { localStorage.setItem(key(project), JSON.stringify(pins)); } catch { /* kept for this visit */ }
  listeners.forEach((listener) => listener());
}

export function useReport(project: string) {
  const pins = useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  }, () => read(project));
  return {
    pins,
    has: (id: string) => pins.some((pin) => pin.id === id),
    toggle: (block: Block, source: Pin["source"]) => write(project, pins.some((pin) => pin.id === block.id)
      ? pins.filter((pin) => pin.id !== block.id)
      : [...pins, { id: block.id, block, source, at: Date.now() }]),
    remove: (id: string) => write(project, pins.filter((pin) => pin.id !== id)),
    clear: () => write(project, []),
  };
}

const bullet = (text: unknown) => `- ${str(text)}`;

/** Plain Markdown for one block, for pasting into a ticket or a channel. */
export function toMarkdown(block: Block): string {
  const runs = items<Data>(block.runs);
  switch (block.kind) {
    case "finding": return `**${str(block.title)}**${block.detail ? `\n\n${str(block.detail)}` : ""}`;
    case "stats": return items<Data>(block.items).map((item) => bullet(`${str(item.label)}: ${str(item.value)}`)).join("\n");
    case "runs": return `### ${str(block.title)}\n\n${runs.map((run) => bullet(`${str(run.trace_id)} (${str(run.outcome)})${
      items(run.missing).length ? `, missing ${items<string>(run.missing).join(", ")}` : ""}`)).join("\n")}`;
    case "run": return `### ${str(block.trace_id)}: ${str(block.outcome)}\n\n\`\`\`\n${items<Data>(block.lines).map((line) => str(line.text)).join("\n")}\n\`\`\``;
    case "compare": return `### ${str(object(block.left).trace_id)} compared with ${str(object(block.right).trace_id)}\n\nMissing: ${
      items<string>(object(block.left).missing).join(", ") || "nothing"}`;
    case "pattern": return `### ${str(block.title)}\n\n${items<Data>(block.rows).map((row) =>
      bullet(`${str(row.field)}=${str(row.value)}: all ${str(row.affected)} affected runs, ${str(row.others)} of ${str(row.others_total)} healthy runs`)).join("\n")}`;
    case "evidence": return `### ${str(block.title)}\n\n\`\`\`\n${items<string>(block.lines).join("\n")}\n\`\`\``;
    case "solution": return `### ${str(block.title)}\n\n${items<Data>(block.steps).map((step, index) =>
      `${index + 1}. **${str(step.title)}** ${str(step.text)}`).join("\n")}`;
    case "incidents": return `### Incidents\n\n${items<Data>(block.items).map((row) =>
      bullet(`${str(row.id)} (${str(row.severity)}, ${str(row.status)}): ${str(row.title)}`)).join("\n")}`;
    case "incident": return `### ${str(block.id)}: ${str(block.title)}\n\n${str(block.severity)}, ${str(block.status)}, opened ${str(block.opened_at)}\n\n${
      items<string>(block.cause_why).map(bullet).join("\n")}`;
    case "answer": return `${str(block.text)}${items(block.evidence).length ? `\n\n\`\`\`\n${items<string>(block.evidence).join("\n")}\n\`\`\`` : ""}`;
    case "report": return `## ${str(block.title)}\n\n_${str(block.generated_at)}_\n\n${items<Data>(block.sections).map((section) =>
      `### ${str(section.heading)}\n\n${[str(section.body), ...items(section.bullets).map(bullet)].filter(Boolean).join("\n")}`).join("\n\n")}`;
    default: return "";
  }
}
