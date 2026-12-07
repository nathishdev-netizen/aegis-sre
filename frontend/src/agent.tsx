import { CopilotKitProvider } from "@copilotkit/react-core/v2";
import { useAgent, useAgentContext, useCopilotKit } from "@copilotkit/react-core/v2/headless";
import { Check, ClipboardCheck, Volume2, VolumeX } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useMatch } from "react-router-dom";
import { AgentSurface, type AgentView } from "./agent-ui";
import { publishAgent, resetAgent, toTurns, type Turn } from "./agent-store";
import { object, str } from "./api";
import { BlockView } from "./blocks";
import { reportName, useBrand } from "./brand";
import { matchSuggestions, suggestionNote, useSuggestions } from "./casefile";
import { useSession } from "./session";
import { Busy, Mark, Notice, Reveal, Typing } from "./ui";
import { useDictation, useSpeaker } from "./voice";

export default function ConnectedAgent(props: AgentView & { docked: boolean }) {
  return <CopilotKitProvider runtimeUrl="/api/copilotkit" agentId="aegis"
    showIntelligenceIndicator={false} showDevConsole={false} enableInspector={false}>
    <AgentHost {...props} />
  </CopilotKitProvider>;
}

const readAloudKey = "aegis.readAloud";

/** Every turn of the conversation, blocks included, for the side panel. */
function Thread({ turns, running, error }: { turns: Turn[]; running: boolean; error: string }) {
  const doc = reportName(useBrand()).toLowerCase();
  if (!turns.length && !running) return <div className="panel-empty">
    <p>Ask about what's on screen. Answers appear here as findings, runs and next steps you can add to the {doc}.</p>
  </div>;
  return <>{turns.map((turn) => <article key={turn.id} className="panel-turn">
    <p className="panel-question">{turn.prompt}</p>
    <div className="panel-answer"><span className="orb answer-orb" aria-hidden="true"><Mark size={14} /></span>
      <div className="turn-content">
        {turn.narration && <p className="panel-narration"><Reveal id={turn.id} text={turn.narration} /></p>}
        {turn.blocks.filter((block) => block.kind !== "finding").map((block) => <BlockView key={block.id} block={block} source="chat" />)}
      </div></div>
  </article>)}
  {running && <div className="panel-answer"><span className="orb answer-orb thinking" aria-hidden="true"><Mark size={14} /></span><Typing /></div>}
  {error && <Notice error>{error}</Notice>}</>;
}

function AgentHost({ docked, ...view }: AgentView & { docked: boolean }) {
  const [threadId] = useState(() => crypto.randomUUID());
  const { agent, isReady } = useAgent({ agentId: `aegis-chat-${threadId}`, runtimeAgentId: "aegis", threadId });
  const { copilotkit } = useCopilotKit();
  const { refreshApprovals, review, approvals, snapshot } = useSession();
  const location = useLocation();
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
  const turns = useMemo(() => toTurns(agent.messages), [agent.messages]);
  const suggestions = matchSuggestions(useSuggestions(runId, incidentId), input);
  const latest = turns.at(-1);
  const approvalId = str(object(object(agent.state).pending_approval).id);
  const approval = approvals.find((entry) => entry.id === approvalId);

  // What the operator has open travels with every question, so "why did this fail?" means this run.
  useAgentContext({
    description: "aegis_focus",
    value: { view: location.pathname, run_id: runId ?? "", incident_id: incidentId ?? "", project: snapshot.aegis.project ?? "" },
  });

  async function send(prompt: string, options: { voice?: boolean } = {}) {
    if (!prompt.trim() || running || !isReady) return;
    voiceTurn.current = Boolean(options.voice);
    speaker.stop();
    setError(""); setInput(""); setSending(true); setPreview(true); setSuggesting(false);
    try {
      agent.addMessage({ id: crypto.randomUUID(), role: "user", content: prompt.trim() });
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
      ready: isReady, running, error, turns, approvalId, listening: dictation.listening,
      send: (prompt, options) => void sendRef.current(prompt, options), stop: () => agent.abortRun(),
      readAloud, toggleReadAloud: speaker.supported ? () => toggleRef.current() : undefined,
    });
  }, [isReady, running, error, turns, approvalId, dictation.listening, agent, readAloud, speaker.supported]);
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

  if (!docked) return null;

  const needsReview = Boolean(approvalId && (!approval || approval.status === "pending"));
  const reviewButton = needsReview && <button type="button" className="text-button" onClick={() => review(approvalId)}>
    <ClipboardCheck size={15} /> Review action</button>;
  const status = !isReady ? <Busy label={`Connecting to ${name}…`} />
    : dictation.listening ? <span className="listening">Listening. Stop talking to send.</span>
    : dictation.error ? <span className="voice-error">{dictation.error}</span>
    : preview ? null : running ? <Busy label={`${name} is working…`} /> : reviewButton;
  const findings = latest?.blocks.filter((block) => !["followups", "activity", "finding"].includes(block.kind)).length ?? 0;
  const steps = latest?.blocks.find((block) => block.kind === "activity");
  const newChat = () => { agent.setMessages([]); agent.setState({}); setError(""); setPreview(false); speaker.stop(); };
  // The Suggestions button stays put; what can't be sent yet is shown disabled, with the reason.
  const note = suggestionNote(isReady, running, name);
  const suggestView = suggesting && suggestions.length ? { kind: "suggestions" as const, close: () => setSuggesting(false), content: <>
    {note && <p className="suggest-note">{note}</p>}
    <div className="prompts">{suggestions.map((item) => <button type="button" key={item.prompt} disabled={Boolean(note) || dictation.listening}
      onClick={() => void send(item.prompt)}>{item.label}</button>)}</div></> } : undefined;
  const quickView = suggestView ?? (preview && latest ? { kind: "reply" as const, close: () => setPreview(false),
    onHistory: turns.length > 1 ? () => view.setMode("conversation") : undefined, onNewChat: newChat, content:
    <div className="quick-reply" role="log" aria-label="Latest answer" tabIndex={0}>
      <p className="quick-question">{latest.prompt}</p>
      {!running && (steps || findings > 0) && <div className="chips">
        {steps && <span className="status-chip"><Check size={14} strokeWidth={2.6} />Worked through {Array.isArray(steps.steps) ? steps.steps.length : 0} steps</span>}
        {findings > 0 && <Link className="status-chip" to="/"><Check size={14} strokeWidth={2.6} />{findings} {findings === 1 ? "result" : "results"} shown
          <span className="chip-aside">· see main page</span></Link>}
      </div>}
      {latest.narration && <p><Reveal id={latest.id} text={latest.narration} /></p>}
      {running && <Typing />}
      {error && <Notice error>{error}</Notice>}
      {!running && reviewButton}
    </div> } : undefined);
  const headerActions = speaker.supported && <button type="button" className="icon-btn" aria-pressed={readAloud}
    aria-label="Read answers aloud" title={readAloud ? "Stop reading answers aloud" : "Read answers aloud"} onClick={toggleReadAloud}>
    {readAloud ? <Volume2 size={18} /> : <VolumeX size={18} />}</button>;

  return <AgentSurface {...view} status={status} quickView={quickView} headerActions={headerActions}
    toggleSuggestions={suggestions.length ? () => setSuggesting((value) => !value) : undefined}
    placeholder={runId ? `Ask about ${runId}…` : incidentId ? `Ask about ${incidentId}…` : undefined}
    composer={{
      input, inputRef: composer, canSend: Boolean(input.trim()) && isReady && !running && !dictation.listening,
      onActivate: () => { if (!input.trim() && !(preview && latest)) setSuggesting(true); }, onInput: setInput, onSend: () => void send(input),
      onStop: running ? () => agent.abortRun() : undefined,
      voice: dictation.supported ? { listening: dictation.listening, disabled: !isReady || running,
        onToggle: () => { speaker.stop(); dictation.toggle(); } } : undefined,
    }}>
    <div className="agent-messages" ref={transcript} role="log" aria-label="Conversation" tabIndex={0}>
      <Thread turns={turns} running={running} error={error} />
    </div>
  </AgentSurface>;
}
