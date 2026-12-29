import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import { isWorkspaceTurn, useAgentStore } from "./agent-store";
import { Activity, BlockView } from "./blocks";
import { useBrand } from "./brand";
import { useSession } from "./session";
import { Busy, Mark, Notice } from "./ui";

/** Answers augment the current page; its table, controls and scroll position stay mounted. */
export function PageAnswer() {
  const agent = useAgentStore();
  const { snapshot } = useSession();
  const { pathname } = useLocation();
  const { name } = useBrand();
  const [dismissed, setDismissed] = useState("");
  useEffect(() => { setDismissed(""); }, [agent.detailRequest?.requestId]);
  const turn = [...agent.turns].reverse().find((entry) => entry.origin?.path === pathname
    && entry.origin.project === (snapshot.atandra.project ?? "") && isWorkspaceTurn(entry, agent.detailRequest?.turnId));
  if (!turn || turn.id === dismissed || pathname === "/") return null;
  const running = agent.running && agent.turns.at(-1)?.id === turn.id;
  const activity = turn.blocks.find((block) => block.kind === "activity");
  const updates = turn.blocks.filter((block) => block.kind === "view_update").map((block) => agent.viewUpdates[block.id]);
  const compact = turn.presentation?.layout === "compact" && agent.detailRequest?.turnId !== turn.id;
  const blocks = turn.blocks.filter((block) => !["view_update", "activity", "finding", "followups"].includes(block.kind)
    && (!compact || ["explanation", "review"].includes(block.kind)));
  return <section className="page-answer" data-turn-id={turn.id} data-working={running || undefined} aria-label={`${name} page response`} aria-busy={running}>
    <header><span className="page-answer-mark" aria-hidden="true"><Mark size={18} /></span>
      <div><strong>{name}</strong><p>{turn.prompt}</p></div>
      {!running && <button className="icon-btn" aria-label="Dismiss page response" onClick={() => setDismissed(turn.id)}><X size={17} /></button>}
    </header>
    <div className="page-answer-summary" role="status">
      {running && <Busy label={`Checking the data for this page…`} />}
      {turn.narration && <p className="answer-headline">{turn.narration}</p>}
      {updates.includes("stale") && <p className="muted small">Your current filters were kept because you changed the view while this answer was being prepared.</p>}
      {updates.includes("invalid") && <Notice error>The display update was invalid. Your filters were kept.</Notice>}
      {!running && updates.includes("applied") && <span className="page-answer-applied">Filters updated</span>}
      {agent.error && agent.turns.at(-1)?.id === turn.id && <Notice error>{agent.error}</Notice>}
    </div>
    {!!blocks.length && <div className="page-answer-blocks">{blocks.map((block) => <BlockView key={block.id} block={block} source="chat" summaryShown={turn.narration} />)}</div>}
    {activity && !running && <Activity block={activity} />}
  </section>;
}
