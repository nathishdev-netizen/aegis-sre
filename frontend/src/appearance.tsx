import { ArrowUp, Check, Copy, Mic, RotateCcw, Sparkles } from "lucide-react";
import { useState, type CSSProperties } from "react";
import { clientDefault, presets, resetBrand, setBrand, themeTokens, useBrand, type PresetId } from "./brand";
import { Dialog } from "./ui";

/** A miniature question bar drawn in a theme's own colours. */
function Swatch({ preset, accent }: { preset: PresetId; accent?: string }) {
  const brand = useBrand();
  const tokens = themeTokens({ ...brand, preset, accent, accent2: undefined }, false);
  const vars = Object.fromEntries(Object.entries(tokens).map(([name, value]) => [`--${name}`, value])) as CSSProperties;
  return <span className="swatch" style={vars} aria-hidden="true">
    <span className="swatch-bubble" />
    <span className="swatch-bar"><span className="swatch-tile"><Sparkles size={11} /></span><span className="swatch-line" />
      <span className="swatch-mic"><Mic size={10} /></span><span className="swatch-send"><ArrowUp size={11} /></span></span>
  </span>;
}

export function AppearanceDialog({ close }: { close: () => void }) {
  const brand = useBrand();
  const client = clientDefault();
  const [copied, setCopied] = useState(false);
  const accent = brand.accent || presets[brand.preset].accent;
  const accent2 = brand.accent ? brand.accent2 || "" : brand.accent2 || presets[brand.preset].accent2 || "";
  const json = JSON.stringify({ name: brand.name, tagline: brand.tagline, preset: brand.preset,
    ...(brand.accent ? { accent: brand.accent } : {}), ...(brand.accent && brand.accent2 ? { accent2: brand.accent2 } : {}),
    ...(brand.logo ? { logo: brand.logo } : {}) }, null, 2);
  const copy = () => void navigator.clipboard?.writeText(json).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1600); });

  return <Dialog title="Appearance" close={close}><div className="dialog-body appearance">
    <fieldset className="themes">
      <legend>Theme</legend>
      {(Object.keys(presets) as PresetId[]).map((id) => <label key={id} className={`theme-card${brand.preset === id && !brand.accent ? " selected" : ""}`}>
        <input type="radio" name="preset" className="sr-only" checked={brand.preset === id && !brand.accent}
          onChange={() => setBrand({ preset: id, accent: undefined, accent2: undefined })} />
        <Swatch preset={id} />
        <span className="theme-name">{presets[id].label}{brand.preset === id && !brand.accent && <Check size={15} />}</span>
        <small>{presets[id].description}</small>
      </label>)}
    </fieldset>

    <div className="field-row">
      <label className="field" htmlFor="brand-accent">Accent colour
        <span className="accent-input">
          <input id="brand-accent" type="color" value={accent} onChange={(event) => setBrand({ accent: event.target.value, accent2: brand.accent ? brand.accent2 : accent2 || undefined })} />
          <input aria-label="Accent colour as hex" value={accent} maxLength={7} spellCheck={false}
            onChange={(event) => { if (/^#[0-9a-f]{6}$/i.test(event.target.value)) setBrand({ accent: event.target.value }); }} />
        </span>
      </label>
      <label className="field" htmlFor="brand-accent2">Second colour <span className="muted small">Optional. Blends with the accent.</span>
        <span className="accent-input">
          <input id="brand-accent2" type="color" value={accent2 || accent} onChange={(event) => setBrand({ accent: accent, accent2: event.target.value })} />
          {accent2 && <button type="button" className="button compact" onClick={() => setBrand({ accent, accent2: undefined })}>No second colour</button>}
        </span>
      </label>
      {brand.accent && <button type="button" className="button compact" onClick={() => setBrand({ accent: undefined, accent2: undefined })}>Use the theme's colours</button>}
    </div>

    <div className="field-row">
      <label className="field">Product name
        <input value={brand.name} maxLength={40} onChange={(event) => setBrand({ name: event.target.value || client.name })} /></label>
      <label className="field">Tagline
        <input value={brand.tagline} maxLength={60} onChange={(event) => setBrand({ tagline: event.target.value })} /></label>
    </div>
    <label className="field">Logo URL <span className="muted small">Optional. Replaces the mark in the sidebar.</span>
      <input value={brand.logo || ""} placeholder="https://…/logo.svg" onChange={(event) => setBrand({ logo: event.target.value || undefined })} /></label>

    <details className="brand-file"><summary>brand.json for this look</summary>
      <p className="muted small">Put this in <code>frontend/public/brand.json</code> to make it the default for a client's deployment.</p>
      <pre className="data-view">{json}</pre></details>

    <div className="dialog-actions">
      <button type="button" className="button" onClick={resetBrand}><RotateCcw size={15} /> Reset to the client default</button>
      <button type="button" className="button" onClick={copy}><Copy size={15} /> {copied ? "Copied" : "Copy brand.json"}</button>
      <button type="button" className="button primary" onClick={close}>Done</button>
    </div>
  </div></Dialog>;
}
