import { ArrowUpRight, ChevronDown, X } from "lucide-react";
import { useId, useRef } from "react";

type Question = { label: string; prompt: string };

/** Displays the backend's questions in an explicit, keyboard-accessible disclosure. */
export function Suggestions({ items, open, onOpenChange, onChoose, note, disabled = false }: {
  items: Question[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onChoose: (prompt: string) => void;
  note?: string;
  disabled?: boolean;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  if (!items.length) return null;
  const close = () => { onOpenChange(false); trigger.current?.focus(); };
  return <div className="suggestions-disclosure" data-expanded={open} onKeyDown={(event) => {
    if (open && event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); }
  }}>
    <button type="button" ref={trigger} className="suggestion-toggle" aria-expanded={open} aria-controls={id}
      onClick={() => onOpenChange(!open)}><ChevronDown size={15} /> Suggestions</button>
    <div className="suggestions-reveal" inert={!open} aria-hidden={!open}>
      <div className="suggestions-clip"><section id={id} className="suggestions-sheet" aria-label="Suggested questions">
        <header><div><strong>Try asking</strong><p>Questions for your current workspace</p></div>
          <button type="button" className="icon-btn" aria-label="Collapse suggestions" onClick={close}><X size={17} /></button>
        </header>
        {note && <p className="suggest-note">{note}</p>}
        <div className="suggestions-items">{items.map((item) => <button type="button" key={item.prompt}
          disabled={disabled || Boolean(note)} onClick={() => { close(); onChoose(item.prompt); }}>
          <span>{item.label}</span><ArrowUpRight size={16} aria-hidden="true" /></button>)}</div>
      </section></div>
    </div>
  </div>;
}
