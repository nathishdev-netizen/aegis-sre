import { ArrowUp, ChevronDown, PanelRightOpen, Sparkles, Square, X } from "lucide-react";
import { useLayoutEffect, useRef, type FormEvent, type ReactNode, type Ref } from "react";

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
};

export function AgentSurface({ mode, overlay, setMode, scope, children, composer, placeholder, context, status, quickView, toggleSuggestions }: AgentView & {
  children: ReactNode;
  composer?: ComposerProps;
  placeholder?: string;
  context?: ReactNode;
  status?: ReactNode;
  quickView?: { kind: "suggestions" | "reply"; content: ReactNode; close: () => void };
  toggleSuggestions?: () => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  const launcher = useRef<HTMLButtonElement>(null);
  const expand = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const previousMode = useRef<AgentMode | undefined>(undefined);
  const open = mode === "conversation";
  const suggestionsOpen = quickView?.kind === "suggestions";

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
      aria-label="Open Aegis" title="Open Aegis" aria-expanded={false} aria-controls="agent-dock" onClick={() => setMode("composer")}>
      <Sparkles size={24} />
    </button>
    <section id="agent-panel" className="agent-panel" hidden={!open} aria-labelledby="agent-title">
      <header className="agent-head">
        <span className="agent-mark"><Sparkles size={18} /></span>
        <div><h2 id="agent-title" tabIndex={-1} ref={title}>Aegis conversation</h2><p>{scope || "Local workspace"}</p></div>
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
      {!open && quickView && <section id="agent-quick" className="agent-quick" aria-label={suggestionsOpen ? "Suggestions" : "Aegis reply"}>
        {!suggestionsOpen && <header><h2><Sparkles size={15} /> Aegis reply</h2>
          <button type="button" className="icon-btn" aria-label="Dismiss preview" onClick={quickView.close}><X size={16} /></button>
        </header>}
        {quickView.content}
      </section>}
      {!open && toggleSuggestions && <div className="agent-suggestions">
        <button type="button" className="suggestion-toggle" aria-expanded={suggestionsOpen} aria-controls={suggestionsOpen ? "agent-quick" : undefined}
          onClick={toggleSuggestions}><ChevronDown size={15} /> Suggestions</button>
      </div>}
      <form className="composer-wrap" aria-label="Message Aegis" onSubmit={submit} ref={form}>
        {context && <div className="composer-meta">{context}</div>}
        {!open && status && <div className="composer-meta" aria-live="polite">{status}</div>}
        <div className="composer" data-running={Boolean(composer?.onStop) || undefined}>
          <span className="composer-mark" aria-hidden="true"><Sparkles size={19} /></span>
          <label className="composer-field"><span className="sr-only">Message Aegis</span>
            <textarea ref={composer?.inputRef} placeholder={placeholder ?? (context ? "Send the request or ask…" : "Ask Aegis…")}
              rows={1} value={composer?.input ?? ""} maxLength={2000} disabled={!composer}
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
