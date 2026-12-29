import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import { useAgent, useAgentContext, useCopilotKit } from "@copilotkit/react-core/v2/headless";
import { ClipboardCheck, Volume2, VolumeX } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useLocation, useMatch, useNavigate } from "react-router-dom";
import { AgentSurface, type AgentView } from "./agent-ui";
import { isWorkspaceTurn, publishAgent, resetAgent, toTurns, useAgentStore, type Turn, type TurnOrigin } from "./agent-store";
import { object, str } from "./api";
import { Activity, BlockView } from "./blocks";
import { reportName, useBrand } from "./brand";
import { matchSuggestions, suggestionNote, useSuggestions } from "./casefile";
import { useSession } from "./session";
import { Busy, Mark, Notice, Reveal, Typing } from "./ui";
import { useDictation, useSpeaker } from "./voice";
import { Suggestions } from "./suggestions";
import { applyViewUpdate, useWorkspace, type Page, type UpdateStatus } from "./workspace";

export default function ConnectedAgent(props: AgentView & { docked: boolean }) {
  return <CopilotKitProvider runtimeUrl="/api/copilotkit" agentId="atandra"
    showIntelligenceIndicator={false} showDevConsole={false} enableInspector={false}>
    <AgentHost {...props} />
  </CopilotKitProvider>;
}

const readAloudKey = "atandra.readAloud";

/** Every turn of the conversation, blocks included, for the side panel. */
function Thread({ turns, running, error }: { turns: Turn[]; running: boolean; error: string }) {
  const shared = useAgentStore();
  const doc = reportName(useBrand()).toLowerCase();
  if (!turns.length && !running) return <div className="panel-empty">
    <p>Ask about what's on screen. Answers appear here as findings, runs and next steps you can add to the {doc}.</p>
  </div>;
  return <>{turns.map((turn) => {
    const onPage = isWorkspaceTurn(turn, shared.detailRequest?.turnId);
    return <article key={turn.id} className="panel-turn">
    <p className="panel-question">{turn.prompt}</p>
    <div className="panel-answer"><span className="orb answer-orb" aria-hidden="true"><Mark size={14} /></span>
      <div className="turn-content">
        {turn.narration && <p className="panel-narration"><Reveal id={turn.id} text={onPage ? turn.presentation?.chatSummary || "The details are on this page." : turn.narration} /></p>}
        {!onPage && turn.blocks.filter((block) => block.kind === "explanation").map((block) => <p key={block.id} className="answer-context">{str(block.text)}</p>)}
        {!onPage && turn.blocks.filter((block) => ["review", "followups", "sources", "solution"].includes(block.kind)).map((block) => <BlockView key={block.id} block={block} source="chat" />)}
        {turn.presentation?.expandable && <button type="button" className="text-button answer-details-link" onClick={() => shared.showDetails(turn.id)}>{onPage ? "View on page" : "Show details on page"}</button>}
        {!onPage && turn.blocks.filter((block) => block.kind === "activity").map((block) => <Activity key={block.id} block={block} />)}
      </div></div>
  </article>; })}
  {running && <div className="panel-answer"><span className="orb answer-orb thinking" aria-hidden="true"><Mark size={14} /></span><Typing label={shared.activity} /></div>}
  {error && <Notice error>{error}</Notice>}</>;
}

function AgentHost({ docked, ...view }: AgentView & { docked: boolean }) {
  const [threadId] = useState(() => crypto.randomUUID());
  const { agent, isReady: agentReady } = useAgent({ agentId: `atandra-chat-${threadId}`, runtimeAgentId: "atandra", threadId });
  const { copilotkit } = useCopilotKit();
  const { refreshApprovals, review, approvals, snapshot, connection } = useSession();
  const isReady = agentReady && connection === "live";
  const location = useLocation();
  const navigate = useNavigate();
  const workspace = useWorkspace();
  const viewIdentity = useRef({ key: location.key, token: crypto.randomUUID() });
  if (viewIdentity.current.key !== location.key) viewIdentity.current = { key: location.key, token: crypto.randomUUID() };
  const viewKey = viewIdentity.current.token;
  const origins = useRef(new Map<string, TurnOrigin>());
  const consumedUpdates = useRef(new Set<string>());
  const [viewUpdates, setViewUpdates] = useState<Record<string, UpdateStatus>>({});
  const [detailRequest, setDetailRequest] = useState<{ turnId: string; requestId: number } | null>(null);
  const detailsRef = useRef<(id: string) => void>(() => undefined);
  const runId = useMatch("/runs/:id")?.params.id;
  const incidentId = useMatch("/incidents/:id")?.params.id;
  const [input, setInput] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [preview, setPreview] = useState(false);
  const [suggesting, setSuggesting] = useState(false);
  const [readAloud, setReadAloud] = useState(() => {
    try { return localStorage.getItem(readAloudKey) === "on"; } catch { return false; }
  });
  const running = agent.isRunning || sending;
  const transcript = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const voiceTurn = useRef(false);
  const spoken = useRef("");
  const sendRef = useRef<(prompt: string, options?: { voice?: boolean }) => Promise<void>>(async () => undefined);
  const toggleRef = useRef(() => undefined as void);
  const speaker = useSpeaker();
  const { name } = useBrand();
  const dictation = useDictation({
    onInterim: setInput,
    onFinish: (text) => { void sendRef.current(text, { voice: true }); },
  });
  const turns = useMemo(() => toTurns(agent.messages).map((turn) => ({ ...turn, origin: origins.current.get(turn.id) })), [agent.messages]);
  const suggestions = matchSuggestions(useSuggestions(runId, incidentId), input);
  const latest = turns.at(-1);
  detailsRef.current = (id) => {
    const turn = turns.find((entry) => entry.id === id);
    if (!turn?.presentation?.expandable || turn.origin?.project !== (snapshot.atandra.project ?? "")) return;
    setDetailRequest((previous) => ({ turnId: id, requestId: (previous?.requestId ?? 0) + 1 }));
    if (turn.origin.path !== location.pathname) navigate(turn.origin.path);
    setPreview(false);
    view.setMode("composer");
  };
  const approvalId = str(object(object(agent.state).pending_approval).id);
  const activity = running ? str(object(object(agent.state).conversation).activity) : "";
  const approval = approvals.find((entry) => entry.id === approvalId);

  // What the operator has open travels with every question, so "why did this fail?" means this run.
  useAgentContext({
    description: "atandra_focus",
    value: { view: location.pathname, view_key: viewKey, revision: workspace.revision,
      filters: workspace.pages[location.pathname as Page] ?? {},
      run_id: runId ?? "", incident_id: incidentId ?? "", project: snapshot.atandra.project ?? "" },
  });

  async function send(prompt: string, options: { voice?: boolean } = {}) {
    if (!prompt.trim() || running || !isReady) return;
    voiceTurn.current = Boolean(options.voice);
    speaker.stop();
    setError(""); setInput(""); setSending(true); setPreview(true); setSuggesting(false);
    try {
      const id = crypto.randomUUID();
      origins.current.set(id, { path: location.pathname, viewKey, project: snapshot.atandra.project ?? "" });
      agent.addMessage({ id, role: "user", content: prompt.trim() });
      await copilotkit.runAgent({ agent });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : `${name} did not finish the request.`);
    } finally { setSending(false); }
  }
  sendRef.current = send;
  toggleRef.current = toggleReadAloud;

  function toggleReadAloud() {
    setReadAloud(!readAloud);
    if (readAloud) speaker.stop();
    try { localStorage.setItem(readAloudKey, readAloud ? "off" : "on"); } catch { /* optional preference */ }
  }

  useEffect(() => () => resetAgent(), []);
  useEffect(() => {
    publishAgent({
      ready: isReady, running, error, turns, approvalId, activity, listening: dictation.listening, viewUpdates, detailRequest,
      showDetails: (id) => detailsRef.current(id),
      send: (prompt, options) => void sendRef.current(prompt, options), stop: () => agent.abortRun(),
      readAloud, toggleReadAloud: speaker.supported ? () => toggleRef.current() : undefined,
    });
  }, [isReady, running, error, turns, approvalId, activity, dictation.listening, agent, readAloud, speaker.supported, viewUpdates, detailRequest]);
  useEffect(() => {
    for (const turn of turns) for (const block of turn.blocks) {
      if (block.kind !== "view_update" || consumedUpdates.current.has(block.id)) continue;
      consumedUpdates.current.add(block.id);
      const result = turn.origin?.viewKey === viewKey && turn.origin.project === workspace.project
        ? applyViewUpdate(block, location.pathname, viewKey) : "stale";
      setViewUpdates((previous) => ({ ...previous, [block.id]: result }));
      setPreview(false);
    }
  }, [turns, viewKey, location.pathname, workspace.project]);
  useEffect(() => { if (approvalId) refreshApprovals(); }, [approvalId, refreshApprovals]);
  useEffect(() => {
    const subscription = agent.subscribe({ onRunErrorEvent: ({ event }) => setError(event.message) });
    return () => subscription.unsubscribe();
  }, [agent]);
  // Read each finished answer once: always after a spoken question, otherwise when read-aloud is on.
  useEffect(() => {
    if (running || !latest?.narration || spoken.current === latest.id) return;
    spoken.current = latest.id;
    if (readAloud || voiceTurn.current) speaker.speak(latest.id, latest.narration);
    voiceTurn.current = false;
  }, [running, latest, readAloud, speaker]);
  useLayoutEffect(() => {
    const container = transcript.current;
    if (view.mode === "conversation" && container) container.scrollTop = container.scrollHeight;
  }, [view.mode, turns, running]);
  useEffect(() => { setSuggesting(false); }, [view.mode, location.pathname]);

  if (!docked) return null;

  const needsReview = Boolean(approvalId && (!approval || approval.status === "pending"));
  const reviewButton = needsReview && <button type="button" className="text-button" onClick={() => review(approvalId)}>
    <ClipboardCheck size={15} /> Review action</button>;
  const status = !isReady ? <Busy label={`Connecting to ${name}…`} />
    : dictation.listening ? <span className="listening">Listening. Stop talking to send.</span>
    : dictation.error ? <span className="voice-error">{dictation.error}</span>
    : preview ? null : running ? <Busy label={`${name} is working…`} /> : reviewButton;
  const onPage = latest ? isWorkspaceTurn(latest, detailRequest?.turnId) : false;
  const steps = latest?.blocks.find((block) => block.kind === "activity");
  const explanation = latest?.blocks.find((block) => block.kind === "explanation");
  const newChat = () => {
    origins.current.clear(); consumedUpdates.current.clear(); setViewUpdates({}); setDetailRequest(null);
    agent.setMessages([]); agent.setState({}); setError(""); setPreview(false); speaker.stop();
  };
  // The Suggestions button stays put; what can't be sent yet is shown disabled, with the reason.
  const note = suggestionNote(isReady, running, name);
  const quickView = !suggesting && preview && latest ? { kind: "reply" as const, close: () => setPreview(false),
    onHistory: turns.length > 1 ? () => view.setMode("conversation") : undefined, onNewChat: newChat, content:
    <div className="quick-reply" role="log" aria-label="Latest answer" tabIndex={0}>
      <p className="quick-question">{latest.prompt}</p>
      {latest.narration && <p className="answer-headline"><Reveal id={latest.id} text={onPage ? latest.presentation?.chatSummary || "The details are on this page." : latest.narration} /></p>}
      {!onPage && str(explanation?.text) && <p className="answer-context">{str(explanation?.text)}</p>}
      {running && <Typing label={activity} />}
      {error && <Notice error>{error}</Notice>}
      {!running && reviewButton}
      {!running && !onPage && latest.blocks.filter((block) => block.kind === "solution").map((block) => <BlockView key={block.id} block={block} source="chat" />)}
      {!running && latest.presentation?.expandable && <button type="button" className="text-button answer-details-link" onClick={() => detailsRef.current(latest.id)}>{onPage ? "View on page" : "Show details on page"}</button>}
      {!running && !onPage && steps && <Activity block={steps} />}
    </div> } : undefined;
  const headerActions = speaker.supported && <button type="button" className="icon-btn" aria-pressed={readAloud}
    aria-label="Read answers aloud" title={readAloud ? "Stop reading answers aloud" : "Read answers aloud"} onClick={toggleReadAloud}>
    {readAloud ? <Volume2 size={18} /> : <VolumeX size={18} />}</button>;

  return <AgentSurface {...view} status={status} quickView={quickView} headerActions={headerActions}
    suggestions={<Suggestions items={suggestions} open={suggesting} onOpenChange={(open) => { setSuggesting(open); if (open) setPreview(false); }}
      note={note} disabled={dictation.listening} onChoose={(prompt) => void send(prompt)} />}
    placeholder={runId ? `Ask about ${runId}…` : incidentId ? `Ask about ${incidentId}…` : undefined}
    composer={{
      input, inputRef: composer, canSend: Boolean(input.trim()) && isReady && !running && !dictation.listening,
      onInput: setInput, onSend: () => void send(input),
      onStop: running ? () => agent.abortRun() : undefined,
      voice: dictation.supported ? { listening: dictation.listening, disabled: !isReady || running,
        onToggle: () => { speaker.stop(); dictation.toggle(); } } : undefined,
    }}>
    <div className="agent-messages" ref={transcript} role="log" aria-label="Conversation" tabIndex={0}>
      <Thread turns={turns} running={running} error={error} />
    </div>
  </AgentSurface>;
}
