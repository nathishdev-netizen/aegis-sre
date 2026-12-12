import { useSyncExternalStore } from "react";
import { items, object, str, type Data } from "./api";

// The agent host (lazy, inside CopilotKit) publishes here; the case file, the side panel
// and the dashboard views read from here. One conversation, many places to see it.

export type Block = Data & { kind: string; id: string };
export type TurnOrigin = { path: string; viewKey: string; project: string };
export type Presentation = { target: "chat" | "workspace"; layout: "compact" | "full"; expandable: boolean; chatSummary: string };
export type Turn = { id: string; prompt: string; narration: string; blocks: Block[]; origin?: TurnOrigin; presentation?: Presentation };
export const isWorkspaceTurn = (turn: Turn, expandedId?: string) => turn.presentation?.target === "workspace" || expandedId === turn.id;
export type AgentSnapshot = {
  ready: boolean;
  running: boolean;
  error: string;
  turns: Turn[];
  approvalId: string;
  listening: boolean;
  activity: string;
  viewUpdates: Record<string, import("./workspace").UpdateStatus>;
  detailRequest: { turnId: string; requestId: number } | null;
  showDetails: (turnId: string) => void;
  readAloud: boolean;
  toggleReadAloud?: () => void;
  send: (prompt: string, options?: { voice?: boolean }) => void;
  stop: () => void;
};

const idle: AgentSnapshot = {
  ready: false, running: false, error: "", turns: [], approvalId: "", listening: false, activity: "", readAloud: false, viewUpdates: {},
  detailRequest: null, showDetails: () => undefined,
  send: () => undefined, stop: () => undefined,
};
let current = idle;
const listeners = new Set<() => void>();

export function publishAgent(next: Partial<AgentSnapshot>) {
  current = { ...current, ...next };
  listeners.forEach((listener) => listener());
}

export function resetAgent() {
  publishAgent(idle);
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function useAgentStore() {
  return useSyncExternalStore(subscribe, () => current);
}

type Message = { id: string; role: string; content?: unknown; toolCalls?: unknown };

/** Folds AG-UI messages into turns: a question, the narration, and the blocks drawn for it. */
export function toTurns(messages: Message[]): Turn[] {
  const turns: Turn[] = [];
  for (const message of messages) {
    const text = typeof message.content === "string" ? message.content
      : items(message.content).map((part) => str(part.text)).filter(Boolean).join("\n");
    if (message.role === "user") {
      turns.push({ id: message.id, prompt: text, narration: "", blocks: [] });
      continue;
    }
    const turn = turns.at(-1);
    if (!turn || message.role !== "assistant") continue;
    if (text) turn.narration = turn.narration ? `${turn.narration}\n${text}` : text;
    for (const call of items(message.toolCalls)) {
      const fn = object(call.function);
      const name = str(fn.name);
      if (!name.startsWith("show_")) continue;
      const argumentsJson = str(fn.arguments).trim();
      // TOOL_CALL_START arrives before its arguments. Publishing an empty
      // view_update here would consume its ID before the real filters arrive.
      if (!argumentsJson) continue;
      try {
        const block = object(JSON.parse(argumentsJson));
        if (!Object.keys(block).length) continue;
        if (name === "show_presentation") {
          if (block.target === "chat" || block.target === "workspace") turn.presentation = {
            target: block.target, layout: block.layout === "compact" ? "compact" : "full",
            expandable: block.expandable === true, chatSummary: str(block.chat_summary),
          };
          continue;
        }
        turn.blocks.push({ ...block, kind: str(block.kind) || name.slice(5), id: str(call.id) });
      } catch {
        // A block whose arguments are still streaming is drawn on the next update.
      }
    }
  }
  return turns;
}
