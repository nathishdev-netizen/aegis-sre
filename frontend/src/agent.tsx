import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import { useAgent, useCopilotKit } from "@copilotkit/react-core/v2/headless";
import { Activity, BookOpen, ClipboardCheck, ListFilter, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useMatch } from "react-router-dom";
import { AgentSurface, type AgentView } from "./agent-ui";
import { items, object, str } from "./api";
import { useSession } from "./session";
import { Busy, DataView, Evidence, Notice, Status } from "./ui";

export type AgentDraft = { prompt: string; label: string; key: string };

export default function ConnectedAgent(props: AgentChatProps) {
  return <CopilotKitProvider runtimeUrl="/api/copilotkit" agentId="aegis"
    showIntelligenceIndicator={false} showDevConsole={false} enableInspector={false}>
    <AgentChat {...props} />
  </CopilotKitProvider>;
}

type AgentChatProps = AgentView & { draft?: AgentDraft };

function MessageBody({ content, prompt }: { content: string; prompt: string }) {
  let result: unknown;
  try { result = JSON.parse(content); } catch { return <p>{content}</p>; }
  if (Array.isArray(result)) {
    const rows = items(result).map(object);
    if (rows.length && rows.every((row) => row.line || row.text || row.message)) {
      const trace = prompt.startsWith("run ") ? prompt.slice(4).trim() : "";
      return <div className="chat-result">
        <strong>Run evidence</strong>
        {trace && <Link className="text-button" to={`/runs/${encodeURIComponent(trace)}`}>Open {trace}</Link>}
        <ul className="chat-log">{rows.slice(0, 5).map((row, index) => <li key={index}>
          <small>{[str(row.ts || row.timestamp), str(row.level)].filter(Boolean).join(" · ")}</small>
          <code>{str(row.line || row.text || row.message)}</code>
        </li>)}</ul>
        {rows.length > 5 && <small>{rows.length - 5} more events in the result</small>}
        <details><summary>Full result</summary><DataView value={result} /></details>
      </div>;
    }
    if (rows.length && rows.every((row) => row.id && (row.severity || row.status))) {
      return <div className="chat-result"><strong>Recent incidents</strong><ul className="chat-log">{rows.slice(0, 8).map((row) => (
        <li key={str(row.id)}><Link className="text-button" to={`/incidents/${encodeURIComponent(str(row.id))}`}>{str(row.id)}</Link>
          <div className="stack-inline"><Status value={str(row.severity)} /><Status value={str(row.status)} /></div></li>
      ))}</ul><Link className="text-button" to="/incidents">View incident queue</Link></div>;
    }
    if (!rows.length) return <p>No matching records were found.</p>;
  }
  const record = object(result);
  if (typeof record.attached === "boolean") {
    if (!record.attached) return <p>No source is attached. Choose a source to start watching telemetry.</p>;
    return <div className="chat-result"><strong>{str(record.project) || "Current source"}</strong>
      <dl className="details">{items<[string, number]>(record.funnel).map(([name, value]) =>
        <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl></div>;
  }
  const detail = str(record.detail || record.error);
  if (record.ok === false || record.error) return <p>{detail || "Aegis could not complete this request."}</p>;
  return typeof result === "string" ? <p>{result}</p> : <DataView value={result} />;
}

function AgentChat({ draft, ...view }: AgentChatProps) {
  const open = view.mode === "conversation";
  const [threadId] = useState(() => crypto.randomUUID());
  const { agent, isReady } = useAgent({ agentId: `aegis-chat-${threadId}`, runtimeAgentId: "aegis", threadId });
  const { copilotkit } = useCopilotKit();
  const { review, refreshApprovals, snapshot, approvals } = useSession();
  const runId = useMatch("/runs/:id")?.params.id;
  const incidentId = useMatch("/incidents/:id")?.params.id;
  const [input, setInput] = useState("");
  const [selected, setSelected] = useState<AgentDraft>();
  const [preview, setPreview] = useState<"suggestions" | "reply" | null>(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const running = agent.isRunning || sending;
  const transcript = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const composer = useRef<HTMLTextAreaElement>(null);
  const previousDraft = useRef("");
  const state = object(agent.state);
  const approvalId = str(object(state.pending_approval).id);
  const approval = approvals.find((entry) => entry.id === approvalId);
  const investigation = object(state.investigation);
  const messages = agent.messages.filter((item) => item.role === "user" || item.role === "assistant").map((message) => ({
    ...message,
    text: typeof message.content === "string" ? message.content : items(message.content).map((part) => str(part.text)).filter(Boolean).join("\n"),
  }));
  const latestReply = messages.at(-1);
  const latestQuestion = messages.findLast((message) => message.role === "user");
  const showReply = preview === "reply" && Boolean(running || error || latestReply?.role === "assistant");

  useEffect(() => {
    if (draft && previousDraft.current !== draft.key) {
      previousDraft.current = draft.key;
      setSelected(draft);
      setInput("");
      composer.current?.focus();
      setPreview(null);
    }
  }, [draft]);
  useEffect(() => { if (approvalId) refreshApprovals(); }, [approvalId, refreshApprovals]);
  useLayoutEffect(() => {
    const container = transcript.current;
    if (open && follow.current && container) container.scrollTop = container.scrollHeight;
  });
  useEffect(() => {
    const subscription = agent.subscribe({ onRunErrorEvent: ({ event }) => setError(event.message) });
    return () => subscription.unsubscribe();
  }, [agent]);

  async function send(prompt: string) {
    if (!prompt.trim() || running || !isReady) return;
    follow.current = true;
    setError(""); setInput(""); setSelected(undefined); setSending(true);
    setPreview("reply");
    try {
      agent.addMessage({ id: crypto.randomUUID(), role: "user", content: prompt.trim() });
      await copilotkit.runAgent({ agent });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "The agent did not finish the request.");
    } finally { setSending(false); }
  }

  const contextual = runId ? { icon: BookOpen, label: "Inspect this run", command: `run ${runId}` }
    : incidentId ? { icon: BookOpen, label: "Show incident evidence", command: `incident ${incidentId}` }
    : !snapshot.aegis.attached && snapshot.sources[0]
      ? { icon: BookOpen, label: `Watch ${snapshot.sources[0]}`, command: `watch ${snapshot.sources[0]}` } : undefined;
  const suggested = [
    ...(contextual ? [contextual] : []),
    { icon: Activity, label: "Summarize the workspace", command: "overview" },
    { icon: ListFilter, label: "Show recent incidents", command: "incidents" },
  ];
  const prompts = suggested.map(({ icon: Icon, command, label }) => <button type="button" key={command}
    disabled={!isReady || running} onClick={(event) => {
      if (event.detail === 0 && !open) composer.current?.focus();
      void send(command);
    }}><Icon size={15} />{label}</button>);
  const prompt = input.trim() || selected?.prompt || "";
  const needsReview = Boolean(approvalId && (!approval || approval.status === "pending"));
  const reviewButton = needsReview && <button type="button" className="text-button" onClick={() => review(approvalId)}><ClipboardCheck size={15} /> Review action</button>;
  const collapsedStatus = !isReady ? <Busy label="Connecting to the agent…" /> : showReply ? null
    : running ? <Busy label="Aegis is working…" /> : reviewButton || (error &&
      <button type="button" className="text-button" onClick={() => setPreview("reply")}>View message error</button>);
  const closePreview = () => {
    composer.current?.focus();
    setPreview(null);
  };
  const canSuggest = !showReply && !prompt && isReady && !running;
  const quickView = showReply ? { kind: "reply" as const, close: closePreview, content:
    <div className="quick-reply" role="log" aria-label="Latest reply" tabIndex={0}>
      {latestQuestion?.text && <p className="quick-question">{latestQuestion.text}</p>}
      {latestReply?.role === "assistant" && latestReply.text && <MessageBody content={latestReply.text} prompt={latestQuestion?.text || ""} />}
      {running && <Busy label="Aegis is working…" />}
      {error && <Notice error>{error}</Notice>}
      {!running && reviewButton}
    </div>,
  } : preview === "suggestions" && canSuggest ? {
    kind: "suggestions" as const, close: closePreview, content: <div className="prompts">{prompts}</div>,
  } : undefined;

  return <AgentSurface {...view} status={collapsedStatus} quickView={quickView}
    toggleSuggestions={canSuggest ? () => setPreview((current) => current === "suggestions" ? null : "suggestions") : undefined} context={selected && <>
    <span>{selected.label}</span><button type="button" className="icon-btn" aria-label="Clear suggested request" onClick={() => {
      setSelected(undefined); composer.current?.focus();
    }}><X size={14} /></button>
  </>} composer={{
    input, inputRef: composer, canSend: Boolean(prompt) && isReady && !running,
    onActivate: () => {
      if (!open && !prompt && !running && preview !== "reply") setPreview("suggestions");
    },
    onInput: (value) => { setInput(value); if (value.trim()) setSelected(undefined); },
    onSend: () => void send(prompt), onStop: running ? () => agent.abortRun() : undefined,
  }}>
    <div className="agent-messages" ref={transcript} role="log" aria-label="Conversation messages" tabIndex={0}
      onScroll={(event) => {
        const el = event.currentTarget;
        follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 90;
      }}>
      {!messages.length && <div className="agent-welcome">
        <h3>Investigate with Aegis</h3><p>Ask about the current run, or start with one of these requests.</p>
        <div className="prompts">{prompts}</div>
      </div>}
      {messages.map((message, index) => {
        if (!message.text) return null;
        const prior = messages.slice(0, index).findLast((item) => item.role === "user");
        return <article key={message.id} className={`message ${message.role}`}>
          <span className="message-author">{message.role === "user" ? "You" : "Aegis"}</span>
          {message.role === "assistant" ? <MessageBody content={message.text} prompt={prior?.text || ""} /> : <p>{message.text}</p>}</article>;
      })}
      {!!items(investigation.evidence_refs ?? investigation.evidence).length &&
        <details className="agent-evidence"><summary>Investigation evidence</summary><Evidence lines={investigation.evidence_refs ?? investigation.evidence} /></details>}
      {approvalId && <button className="agent-review" onClick={() => review(approvalId)}><ClipboardCheck size={20} /><span>
        <strong>Action review</strong><small>{approval && approval.status !== "pending" ? `Status: ${approval.status}` : "Review this request before it runs"}</small></span></button>}
      {running && <Busy label="Aegis is working…" />}
      {error && <Notice error>{error}</Notice>}
    </div>
  </AgentSurface>;
}
