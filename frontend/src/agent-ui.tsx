import { ArrowUp, ChevronDown, ChevronUp, Mic, PanelRightOpen, Square, X } from "lucide-react";
import { useLayoutEffect, useRef, type FormEvent, type ReactNode, type Ref } from "react";
import { useBrand } from "./brand";
import { Mark } from "./ui";

export type AgentMode = "closed" | "composer" | "conversation";

export type AgentView = {
  mode: AgentMode;
  overlay: boolean;
  setMode: (mode: AgentMode) => void;
  scope: string;
};

type ComposerProps = {
  input: string;
  onInput: (input: string) => void;
  onActivate: () => void;
  inputRef: Ref<HTMLTextAreaElement>;
  canSend: boolean;
  onSend: () => void;
  onStop?: () => void;
  voice?: { listening: boolean; disabled: boolean; onToggle: () => void };
};

export function AgentSurface({ mode, overlay, setMode, scope, children, composer, placeholder, context, status, quickView, toggleSuggestions, headerActions }: AgentView & {
  children: ReactNode;
  composer?: ComposerProps;
  placeholder?: string;
  context?: ReactNode;
  status?: ReactNode;
  quickView?: { kind: "suggestions" | "reply"; content: ReactNode; close: () => void; onHistory?: () => void; onNewChat?: () => void };
  toggleSuggestions?: () => void;
  headerActions?: ReactNode;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  const launcher = useRef<HTMLButtonElement>(null);
  const expand = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const previousMode = useRef<AgentMode | undefined>(undefined);
  const open = mode === "conversation";
  const suggestionsOpen = quickView?.kind === "suggestions";
  const listening = Boolean(composer?.voice?.listening);
  const { name } = useBrand();

  useLayoutEffect(() => {
    const previous = previousMode.current;
    if (mode === "conversation") title.current?.focus();
    else if (mode === "composer") {
      const field = form.current?.querySelector<HTMLTextAreaElement>("textarea:enabled");
      (previous === "conversation" ? expand.current : field ?? expand.current)?.focus();
    } else if (previous) launcher.current?.focus();
    previousMode.current = mode;
  }, [mode]);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (composer?.canSend) composer.onSend();
  }

  return <div className="agent-area" role={open && overlay ? "dialog" : undefined}
    aria-modal={open && overlay ? true : undefined} aria-labelledby={open && overlay ? "agent-title" : undefined}>
    <button type="button" className="agent-launch" ref={launcher} hidden={mode !== "closed"}
      aria-label={`Open ${name}`} title={`Open ${name}`} aria-expanded={false} aria-controls="agent-dock" onClick={() => setMode("composer")}>
      <Mark size={24} />
    </button>
    <section id="agent-panel" className="agent-panel" hidden={!open} aria-labelledby="agent-title">
      <header className="agent-head">
        <span className="agent-mark"><Mark size={17} /></span>
        <div><h2 id="agent-title" tabIndex={-1} ref={title}>{name}</h2><p>{scope || "Local workspace"}</p></div>
        {headerActions}
        <button type="button" className="icon-btn" aria-label="Collapse conversation" aria-expanded={open} aria-controls="agent-panel"
          title="Collapse conversation" onClick={() => setMode("composer")}><X size={19} /></button>
      </header>
      {children}
    </section>
    <div id="agent-dock" className="agent-dock" hidden={mode === "closed"} onKeyDown={(event) => {
      if (!open && quickView && event.key === "Escape") {
        event.stopPropagation();
        quickView.close();
      }
    }}>
      {!open && quickView && <section id="agent-quick" className="agent-quick" aria-label={suggestionsOpen ? "Suggestions" : `${name} reply`}>
        {!suggestionsOpen && <header className="quick-head"><h2 className="agent-label"><i aria-hidden="true" />{name}</h2>
          <div className="quick-actions">
            {quickView.onHistory && <button type="button" className="quiet-button" onClick={quickView.onHistory}>History</button>}
            {quickView.onNewChat && <button type="button" className="quiet-button" onClick={quickView.onNewChat}>New chat</button>}
            <button type="button" className="icon-btn" aria-label="Collapse the answer" title="Collapse" onClick={quickView.close}><ChevronDown size={18} /></button>
          </div>
        </header>}
        {quickView.content}
      </section>}
      {!open && toggleSuggestions && <div className="agent-suggestions">
        <button type="button" className="suggestion-toggle" aria-expanded={suggestionsOpen} aria-controls={suggestionsOpen ? "agent-quick" : undefined}
          onClick={toggleSuggestions}><ChevronUp size={15} /> Suggestions</button>
      </div>}
      <form className="composer-wrap" aria-label={`Message ${name}`} onSubmit={submit} ref={form}>
        {context && <div className="composer-meta">{context}</div>}
        {!open && status && <div className="composer-meta" aria-live="polite">{status}</div>}
        <div className="composer" data-running={Boolean(composer?.onStop) || undefined} data-listening={listening || undefined}
          data-typing={Boolean(composer?.input.trim()) || undefined}>
          <span className="composer-mark" aria-hidden="true">{listening ? <span className="voice-wave"><i /><i /><i /><i /></span> : <Mark size={19} />}</span>
          <label className="composer-field"><span className="sr-only">Message {name}</span>
            <textarea ref={composer?.inputRef} placeholder={listening ? "Listening…" : placeholder ?? (context ? "Send the request or ask…" : `Ask ${name} anything…`)}
              rows={1} value={composer?.input ?? ""} maxLength={2000} disabled={!composer} readOnly={listening}
              aria-description="Enter sends the message. Shift plus Enter inserts a new line."
              onFocus={composer?.onActivate} onClick={composer?.onActivate}
              onChange={(event) => composer?.onInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  event.currentTarget.form?.requestSubmit();
                }
              }} />
          </label>
          {!open &&
            <button type="button" className="icon-btn conversation-expand" ref={expand}
              aria-label="Expand conversation" aria-expanded={false} aria-controls="agent-panel" title="Expand conversation" onClick={() => setMode("conversation")}>
              <PanelRightOpen size={18} />
            </button>}
          {composer?.voice && <button type="button" className="icon-btn mic" aria-pressed={listening} disabled={composer.voice.disabled}
            aria-label={listening ? "Stop listening" : "Ask by voice"} title={listening ? "Stop listening" : "Ask by voice"} onClick={composer.voice.onToggle}>
            <Mic size={18} />
          </button>}
          {composer?.onStop ? <button type="button" className="icon-btn send" aria-label="Stop receiving response" onClick={composer.onStop}><Square fill="currentColor" size={14} /></button>
            : <button className="icon-btn send" aria-label="Send message" title="Send message" disabled={!composer?.canSend}><ArrowUp size={20} /></button>}
          {!open && <button type="button" className="icon-btn" aria-label="Hide message bar" title="Hide message bar" onClick={() => setMode("closed")}>
            <X size={19} />
          </button>}
        </div>
      </form>
    </div>
  </div>;
}
