import { ArrowUp, BookmarkCheck, BookmarkPlus, ChevronLeft, ChevronRight, ChevronUp, Copy, FileText, Mic, Printer, Square, Trash2, Volume2, VolumeX, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAgentStore, type Block, type Turn } from "./agent-store";
import { str, type Data } from "./api";
import { Activity, BlockView, Outcome, RunStrip } from "./blocks";
import { toMarkdown, useReport } from "./report";
import { reportName, useBrand } from "./brand";
import { useSession } from "./session";
import { Seismograph, StageRail } from "./sre";
import { Mark, Notice, Reveal, Typing, Waves } from "./ui";
import { useDictation, useSpeaker } from "./voice";

/** The question line. Used centred on an empty case file and pinned under an answer. */
export function AskBar({ large = false, placeholder = "Ask about runs, incidents or what to fix…" }: { large?: boolean; placeholder?: string }) {
  const agent = useAgentStore();
  const [input, setInput] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);
  const { name } = useBrand();
  const speaker = useSpeaker();
  const dictation = useDictation({ onInterim: setInput, onFinish: (text) => { setInput(""); agent.send(text, { voice: true }); } });
  const canSend = Boolean(input.trim()) && agent.ready && !agent.running && !dictation.listening;
  const send = () => { if (canSend) { agent.send(input); setInput(""); setSuggesting(false); } };
  const suggestions = matchSuggestions(useSuggestions(), input);
  const [suggesting, setSuggesting] = useState(false);
  // The home page has its own starters; under an answer the suggestions stay available, whatever is happening.
  const canSuggest = !large && suggestions.length > 0;
  const note = suggestionNote(agent.ready, agent.running, name);
  useEffect(() => { if (large) field.current?.focus(); }, [large]);
  return <div className="ask-stack">
    {canSuggest && suggesting && <section className="agent-quick suggest-pop" aria-label="Suggestions">
      {note && <p className="suggest-note">{note}</p>}
      <div className="prompts">{suggestions.map((item) => <button type="button" key={item.prompt} disabled={Boolean(note) || dictation.listening}
        onClick={() => { setSuggesting(false); setInput(""); agent.send(item.prompt); }}>{item.label}</button>)}</div>
    </section>}
    {canSuggest && <div className="agent-suggestions"><button type="button" className="suggestion-toggle" aria-expanded={suggesting}
      onClick={() => setSuggesting((value) => !value)}><ChevronUp size={15} /> Suggestions</button></div>}
    <form className={`ask-bar${large ? " large" : ""}`} data-listening={dictation.listening || undefined}
    data-typing={Boolean(input.trim()) || undefined} data-running={agent.running || undefined}
    onSubmit={(event) => { event.preventDefault(); send(); }}>
    <span className="orb ask-orb" aria-hidden="true">{dictation.listening
      ? <span className="voice-wave"><i /><i /><i /><i /></span> : <Mark size={large ? 20 : 17} />}</span>
    <label className="sr-only" htmlFor="ask-field">Ask {name}</label>
    <textarea id="ask-field" ref={field} rows={1} maxLength={2000} value={input} readOnly={dictation.listening}
      placeholder={dictation.listening ? "Listening…" : agent.ready ? placeholder : `Connecting to ${name}…`}
      onChange={(event) => setInput(event.target.value)}
      onKeyDown={(event) => {
        if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); send(); }
      }} />
    {dictation.supported && <button type="button" className="icon-btn mic" aria-pressed={dictation.listening}
      aria-label={dictation.listening ? "Stop listening" : "Ask by voice"} title={dictation.listening ? "Stop listening" : "Ask by voice"}
      disabled={!agent.ready || agent.running} onClick={() => { speaker.stop(); dictation.toggle(); }}><Mic size={18} /></button>}
    {agent.running ? <button type="button" className="icon-btn send" aria-label="Stop the answer" title="Stop" onClick={agent.stop}><Square size={13} fill="currentColor" /></button>
      : <button className="icon-btn send" aria-label="Ask" title="Ask" disabled={!canSend}><ArrowUp size={19} /></button>}
    {dictation.error && <p className="ask-error" role="alert">{dictation.error}</p>}
  </form></div>;
}

export type Insight = { id: string; tone: "warn" | "bad"; text: string; prompt: string };

/** What Aegis has noticed in the live state, without being asked. */
export function useInsights(): Insight[] {
  const { snapshot } = useSession();
  const strips = Object.values(snapshot.aegis.run_strips || {});
  const insights: Insight[] = [];
  const skipped = new Map<string, string[]>();
  for (const run of strips) if (run.outcome === "hollow" && run.missing[0]) skipped.set(run.missing[0], [...(skipped.get(run.missing[0]) || []), run.trace_id]);
  for (const [step, runs] of skipped) insights.push({ id: `hollow:${step}`, tone: "warn",
    text: `${runs.length} ${runs.length === 1 ? "run" : "runs"} completed without ${step}, and nothing alerted.`,
    prompt: "Which runs completed without a usual step?" });
  const failed = strips.filter((run) => run.outcome === "failed");
  if (failed.length) insights.push({ id: "failed", tone: "bad", text: `${failed.length} ${failed.length === 1 ? "run" : "runs"} failed.`, prompt: "Show failed runs" });
  const open = (snapshot.aegis.incidents || []).filter((row) => row.status !== "resolved");
  if (open.length) insights.push({ id: "incidents", tone: "bad", text: `${open.length} ${open.length === 1 ? "incident is" : "incidents are"} still open.`, prompt: "incidents" });
  return insights;
}

export type Suggestion = { label: string; prompt: string };

/** Narrows suggestions to the ones that share a word with what is being typed; shows them all when none do. */
export function matchSuggestions(list: Suggestion[], input: string) {
  const typed = input.toLowerCase().split(/\W+/).filter((word) => word.length > 2);
  if (!typed.length) return list;
  const matched = list.filter((item) => typed.some((word) => item.label.toLowerCase().includes(word)));
  return matched.length ? matched : list;
}

/** Why suggestions can't be sent right now, if they can't. */
export const suggestionNote = (ready: boolean, running: boolean, name: string) =>
  !ready ? `Suggestions can be asked once ${name} is connected.` : running ? "Suggestions can be asked when this answer finishes." : "";

/** What to ask next, from what's open and what Aegis has noticed. */
export function useSuggestions(runId?: string, incidentId?: string): Suggestion[] {
  const { snapshot } = useSession();
  const insights = useInsights();
  const brand = useBrand();
  if (!snapshot.aegis.attached) return snapshot.sources.slice(0, 3).map((name) => ({ label: `Watch ${name}`, prompt: `watch ${name}` }));
  const list: Suggestion[] = [];
  if (runId) list.push({ label: `Why did ${runId} turn out this way?`, prompt: `Why did ${runId} turn out this way?` });
  if (incidentId) list.push({ label: `Explain ${incidentId}`, prompt: `incident ${incidentId}` }, { label: `How do I fix ${incidentId}?`, prompt: `How do I fix ${incidentId}?` });
  if (insights.some((item) => item.id.startsWith("hollow:"))) list.push({ label: "Which runs skipped a usual step?", prompt: "Which runs completed without a usual step?" });
  if (insights.some((item) => item.id === "failed")) list.push({ label: "Show failed runs", prompt: "Show failed runs" });
  const write = `Write the ${reportName(brand).toLowerCase()} for the team`;
  list.push({ label: "What's going on right now?", prompt: "What's going on right now?" }, { label: write, prompt: write });
  return list.slice(0, 5);
}

function Start() {
  const { snapshot, api, error } = useSession();
  const agent = useAgentStore();
  const attached = snapshot.aegis.attached;
  const project = snapshot.aegis.project || "this source";
  const strips = Object.values(snapshot.aegis.run_strips || {}).slice(-14);
  const insights = useInsights();
  const brand = useBrand();
  const { name } = brand;
  const starters = attached ? [
    "What's going on right now?",
    "Did any run complete without a usual step?",
    "Show failed runs",
    `Write the ${reportName(brand).toLowerCase()} for the team`,
  ] : snapshot.sources.slice(0, 3).map((name) => `watch ${name}`);
  return <div className="start">
    {brand.texture === "seismograph" ? <Seismograph alert={insights.length > 0} running={agent.running} /> : <Waves />}
    <span className="orb hero-orb" aria-hidden="true"><Mark size={30} /></span>
    <h1>{attached ? `What do you want to know about ${project}?` : `Which logs should ${name} read?`}</h1>
    <p className="start-sub">{attached
      ? "Ask in your own words. The answer is built here as findings, the runs behind them and what to do next."
      : `Pick a configured source. ${name} asks for your approval before it starts reading.`}</p>
    <AskBar large placeholder={attached ? `Ask about ${project}…` : "Type watch and a source name…"} />
    {error && !api && <Notice error>{error}</Notice>}
    <div className="starters">{starters.map((prompt) =>
      <button type="button" key={prompt} disabled={!agent.ready || agent.running} onClick={() => agent.send(prompt)}>
        {prompt.startsWith("watch ") ? `Watch ${prompt.slice(6)}` : prompt}</button>)}</div>
    {insights.length > 0 && <section className="noticed" aria-label={`${name} noticed`}>
      <h2><span className="live-dot" aria-hidden="true" /> {name} noticed</h2>
      <ul>{insights.map((insight) => <li key={insight.id} className={insight.tone}>
        <span>{insight.text}</span>
        <button type="button" className="button compact primary" disabled={!agent.ready || agent.running} onClick={() => agent.send(insight.prompt)}>Look into it</button>
      </li>)}</ul>
    </section>}
    {strips.length > 0 && <section className="ambient" aria-label="Latest runs">
      <h2>Latest runs</h2>
      <ul>{strips.map((run) => <li key={run.trace_id}>
        <Link className="mono" to={`/runs/${encodeURIComponent(run.trace_id)}`}>{run.trace_id}</Link>
        <RunStrip marks={run.marks} /><Outcome value={run.outcome} /></li>)}</ul>
    </section>}
  </div>;
}

function TurnView({ turn, live }: { turn: Turn; live: boolean }) {
  // The first finding usually says what the narration says; keep only its caveat.
  const lead = turn.blocks.find((block) => block.kind === "finding" && str(block.title) === turn.narration);
  const trail = turn.blocks.find((block) => block.kind === "activity");
  const blocks = turn.blocks.filter((block) => block !== lead && block !== trail);
  return <article className="turn">
    <h1 className="turn-question">{turn.prompt}</h1>
    <div className="turn-answer">
      <span className={`orb answer-orb${live ? " thinking" : ""}`} aria-hidden="true"><Mark size={16} /></span>
      <div className="turn-content">
        {trail ? <Activity block={trail} live={live && !turn.narration} /> : live && <Typing />}
        {turn.narration && <p className={`lede ${str(lead?.tone)}`}><Reveal id={turn.id} text={turn.narration} /></p>}
        {str(lead?.detail) && <p className="turn-note">{str(lead?.detail)}</p>}
        <StageRail blocks={turn.blocks} />
        <div className="turn-blocks">{blocks.map((block) => <BlockView key={block.id} block={block} source="chat" />)}</div>
      </div>
    </div>
  </article>;
}

export function CaseFile() {
  const agent = useAgentStore();
  const brand = useBrand();
  const [chosen, setChosen] = useState<number>();
  const count = agent.turns.length;
  useEffect(() => { setChosen(undefined); }, [count]);
  if (!count) return <Start />;
  const index = chosen ?? count - 1;
  const turn = agent.turns[index];
  const live = agent.running && index === count - 1;
  return <div className="case">
    <div className="case-bar">
      <div className="turn-nav">
        <button type="button" className="icon-btn" aria-label="Earlier question" disabled={index === 0} onClick={() => setChosen(index - 1)}><ChevronLeft size={18} /></button>
        <span>Question {index + 1} of {count}</span>
        <button type="button" className="icon-btn" aria-label="Later question" disabled={index === count - 1} onClick={() => setChosen(index + 1)}><ChevronRight size={18} /></button>
      </div>
      <div className="stack-inline">
        {agent.toggleReadAloud && <button type="button" className="icon-btn" aria-pressed={agent.readAloud} onClick={agent.toggleReadAloud}
          aria-label="Read answers aloud" title={agent.readAloud ? "Stop reading answers aloud" : "Read answers aloud"}>
          {agent.readAloud ? <Volume2 size={18} /> : <VolumeX size={18} />}</button>}
        <Link className="button compact" to="/report"><FileText size={15} /> {reportName(brand)}</Link>
      </div>
    </div>
    <TurnView key={turn.id} turn={turn} live={live} />
    {agent.error && index === count - 1 && <Notice error>{agent.error}</Notice>}
    <div className="case-ask"><AskBar placeholder="Ask a follow-up…" /></div>
  </div>;
}

export function ReportPage() {
  const { snapshot } = useSession();
  const agent = useAgentStore();
  const navigate = useNavigate();
  const project = snapshot.aegis.project || "";
  const report = useReport(project);
  const brand = useBrand();
  const { name } = brand;
  const title = reportName(brand), doc = title.toLowerCase();
  const [copied, setCopied] = useState(false);
  const markdown = () => [`# ${project || name} ${doc}`, `_${new Date().toLocaleString()}_`,
    ...report.pins.map((pin) => toMarkdown(pin.block))].filter(Boolean).join("\n\n");
  const copy = () => void navigator.clipboard?.writeText(markdown()).then(() => {
    setCopied(true); setTimeout(() => setCopied(false), 1600);
  });
  if (!report.pins.length) return <div className="report-empty">
    <h1>Nothing in the {doc} yet</h1>
    <p>Use Add to {doc} on any finding, run, incident or answer, from the case file or from Runs and Incidents. Or have {name} draft it from what it has seen.</p>
    <button type="button" className="button primary" disabled={!agent.ready || agent.running}
      onClick={() => { agent.send(`Write the ${doc} for the team`); navigate("/"); }}>Draft the {doc}</button>
  </div>;
  return <div className="report-page">
    <header className="report-bar">
      <div><h1>{project ? `${project} ${doc}` : title}</h1>
        <p className="muted">{report.pins.length} {report.pins.length === 1 ? "item" : "items"}, {report.pins.filter((pin) => pin.source === "dashboard").length} added from the dashboard</p></div>
      <div className="stack-inline">
        <button type="button" className="button compact" onClick={copy}><Copy size={15} /> {copied ? "Copied" : "Copy as Markdown"}</button>
        <button type="button" className="button compact primary" onClick={() => window.print()}><Printer size={15} /> Print or save as PDF</button>
        <button type="button" className="icon-btn" aria-label={`Clear the ${doc}`} title={`Clear the ${doc}`}
          onClick={() => { if (confirm(`Remove every item from this ${doc}?`)) report.clear(); }}><Trash2 size={17} /></button>
      </div>
    </header>
    <div className="report-body">
      <p className="print-only">{project} {doc}, {new Date().toLocaleString()}</p>
      {report.pins.map((pin) => <div key={pin.id} className="report-item">
        <BlockView block={pin.block} source={pin.source} />
        <button type="button" className="icon-btn remove" aria-label={`Remove from ${doc}`} title={`Remove from ${doc}`} onClick={() => report.remove(pin.id)}><X size={15} /></button>
      </div>)}
    </div>
  </div>;
}

/** Builds the same block the chat would, for Add to report on the dashboard views. */
function usePinFromDashboard(kind: "run" | "incident", target: string) {
  const { api, snapshot } = useSession();
  const report = useReport(snapshot.aegis.project || "");
  const id = `${kind}:${target}`;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return {
    pinned: report.has(id), busy, error,
    toggle: async () => {
      if (report.has(id)) { report.remove(id); return; }
      if (!api) return;
      setBusy(true); setError("");
      try {
        const block = await api.query<Data>("block", { kind, target });
        if (block.ok === false) setError(str(block.detail));
        else report.toggle({ ...block, kind: str(block.kind), id } as Block, "dashboard");
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "This could not be added to the report.");
      } finally { setBusy(false); }
    },
  };
}

export function PinButton({ kind, target }: { kind: "run" | "incident"; target: string }) {
  const pin = usePinFromDashboard(kind, target);
  const doc = reportName(useBrand()).toLowerCase();
  return <>
    <button type="button" className="button compact" aria-pressed={pin.pinned} disabled={pin.busy} onClick={() => void pin.toggle()}>
      {pin.pinned ? <BookmarkCheck size={15} /> : <BookmarkPlus size={15} />}{pin.pinned ? `In ${doc}` : `Add to ${doc}`}</button>
    {pin.error && <span className="voice-error" role="alert">{pin.error}</span>}
  </>;
}
