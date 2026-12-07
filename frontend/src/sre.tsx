import type { CSSProperties } from "react";
import type { Block } from "./agent-store";
import { items, str, type Data } from "./api";

// Production, drawn calmly: fine lines, few colours, and one clear finding per view. Everything here is drawn from
// the workspace's own data; nothing is sample data.

const traceCount = 17;
const width = 1200;

// A gentle, repeatable wobble: integer cycles across the width, so a trace can scroll and loop without a seam.
function wobble(seed: number, x: number) {
  return Math.sin((x / width) * Math.PI * 2 * (3 + seed % 4) + seed * 1.7) * .9
    + Math.sin((x / width) * Math.PI * 2 * (9 + seed % 5) + seed * .6) * .5
    + Math.sin((x / width) * Math.PI * 2 * (17 + seed % 3) + seed * 2.3) * .25;
}

function trace(y: number, seed: number, spike: number, span = width) {
  const points: string[] = [];
  for (let x = 0; x <= span; x += 6) {
    let offset = wobble(seed, x % width);
    // The spike sits mid-way in each width, so the loop carries one per pass.
    const from = (x % width) - width / 2;
    if (spike) offset += spike * Math.exp(-((from / 46) ** 2)) * Math.sin(from / 7.5);
    points.push(`${x} ${(y + offset).toFixed(1)}`);
  }
  return "M" + points.join(" L");
}

/** The seismograph: thousands of quiet lines, and one that moves. The moving trace stays calm until something is
 * noticed, then carries a spike; while the agent works it runs faster. */
export function Seismograph({ alert, running }: { alert: boolean; running: boolean }) {
  const live = Math.round(traceCount * .62);
  const spike = running ? 26 : alert ? 17 : 0;
  return <svg className={`seismograph${running ? " running" : ""}`} viewBox={`0 0 ${width} 150`} preserveAspectRatio="none" aria-hidden="true">
    {Array.from({ length: traceCount }, (_, index) => index === live ? null
      : <path key={index} className={`seis-line${Math.abs(index - live) > 4 ? " far" : ""}`} d={trace(8 + index * (134 / (traceCount - 1)), index + 1, 0)} />)}
    <path className="seis-live" d={trace(8 + live * (134 / (traceCount - 1)), 3, spike, width * 2)} />
  </svg>;
}

export const stages = ["Detect", "Impact", "Triage", "Handoff"] as const;
const stageOf: Record<string, number> = {
  finding: 0, stats: 0, incidents: 0,
  incident: 1, runs: 1, compare: 1,
  pattern: 2, evidence: 2, answer: 2, run: 2,
  solution: 3, review: 3, report: 3,
};

/** Where an answer sits in the loop, from the blocks it holds. Each lit stage jumps to its first block. */
export function StageRail({ blocks }: { blocks: Block[] }) {
  const first = stages.map((_, stage) => blocks.find((block) => stageOf[block.kind] === stage));
  const reached = first.reduce((last, block, stage) => block ? stage : last, -1);
  if (first.filter(Boolean).length < 2) return null;
  const jump = (block: Block) => document.querySelector(`[data-block="${CSS.escape(block.id)}"]`)
    ?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  return <ol className="stage-rail" aria-label="Stages this answer covers">
    {stages.map((name, stage) => {
      const block = first[stage];
      return <li key={name} className={`${block ? "on" : ""}${stage === reached ? " reached" : ""}`}>
        {block ? <button type="button" onClick={() => jump(block)}><i aria-hidden="true" />{name}</button>
          : <span><i aria-hidden="true" />{name}<span className="sr-only"> (not covered)</span></span>}
      </li>;
    })}
  </ol>;
}

type Mark = { event: string; service: string; state: "ran" | "missing" | "error" | "extra" };

/** A run as a constellation: each step a star on a fine line. The first skipped or failed step is the finding, marked
 * with the bindu: a point inside a fine ring. */
export function FlowMap({ marks }: { marks: unknown }) {
  const rows = items<Mark>(marks);
  if (!rows.length) return null;
  const focus = rows.findIndex((mark) => mark.state === "missing" || mark.state === "error");
  return <ol className="flow-map" aria-label="Steps of this run">
    {rows.map((mark, index) => <li key={index} className={`${mark.state}${index === focus ? " focus" : ""}`}>
      <span className="star" aria-hidden="true" />
      <small className="mono">{mark.event}</small>
      <span className="sr-only">{mark.state === "missing" ? "skipped" : mark.state === "extra" ? "unexpected" : mark.state}</span>
      {index === focus && <em aria-hidden="true">{mark.state === "missing" ? "skipped" : "error"}</em>}
    </li>)}
  </ol>;
}

const change = /\b(deploy|deployed|release|rollout|rolled|config|flag|migration|prompt|version)\b/i;

// Timestamps read as a clock time when they carry one.
const clock = (value: string) => /\d\d:\d\d:\d\d/.exec(value)?.[0] ?? value;

/** An incident's timeline drawn along one line. Changes such as deploys and flag flips are dashed. */
export function IncidentLine({ rows }: { rows: unknown }) {
  const list = items<Data>(rows);
  if (!list.length) return null;
  return <ol className="incident-line" style={{ "--points": list.length } as CSSProperties}>
    {list.map((row, index) => <li key={index} className={change.test(str(row.detail)) ? "change" : ""}>
      <span className="point" aria-hidden="true" />
      <time className="mono" dateTime={str(row.ts)}>{clock(str(row.ts))}</time>
      <span>{str(row.detail)}</span>
    </li>)}
  </ol>;
}
