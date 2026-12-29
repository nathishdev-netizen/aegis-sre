import { useSyncExternalStore } from "react";

// White-label branding. A deployment ships public/brand.json; the Appearance panel lets an
// operator preview other looks, and keeps their choice in this browser only.

export type PresetId = "electric" | "sunrise" | "lagoon" | "berry" | "graphite" | "harbor" | "pine" | "atandra";
/** `logoDark` is shown on dark themes, `wordmark` means the logo already spells the name, `mark` draws the assistant's
 * tile (a sparkle, or Atandra's A and bindu), and `favicon` replaces the browser tab icon. `texture` is drawn behind the
 * home page question, `reportName` is what the one-page output is called, and `splash`/`splashDark` show while starting. */
export type Brand = { name: string; tagline: string; preset: PresetId; accent?: string; accent2?: string; logo?: string;
  logoDark?: string; wordmark?: boolean; mark?: "sparkle" | "bindu"; favicon?: string; texture?: "waves" | "seismograph";
  reportName?: string; splash?: string; splashDark?: string };

type Tokens = Record<string, string>;
type Status = { good: string; warn: string; bad: string; solid: string };
/** A brand kit preset also brings its own status colours, exact tokens, and identity: name, logo and mark. A tonal
 * preset keeps its own page colours instead of tinting them with the accent. */
type Preset = { label: string; description: string; accent: string; accent2?: string; darkAccent?: string; vibrant?: boolean;
  tonal?: boolean; light: Tokens; dark: Tokens; status?: { light: Status; dark: Status }; exact?: { light: Tokens; dark: Tokens };
  kit?: Partial<Brand> };

const neutrals = (page: string, panel: string, raised: string, hover: string, line: string, lineStrong: string, text: string,
  muted: string, dim: string, soft: string, softStrong: string, code: string, codeLine: string, neutral: string, neutralBg: string, neutralLine: string): Tokens => ({
  page, panel, "panel-raised": raised, hover, line, "line-strong": lineStrong, text, muted, dim, soft, "soft-strong": softStrong,
  "code-bg": code, "code-line": codeLine, neutral, "neutral-bg": neutralBg, "neutral-line": neutralLine,
});

const crisp = neutrals("#f8f9fc", "#ffffff", "#fbfbfe", "#f1f3f9", "#e5e8f0", "#d0d5e2", "#0f1222", "#4f566b", "#646b80",
  "#eef0f7", "#e4e7f1", "#f9fafd", "#e5e8f0", "#495067", "#f1f3f8", "#e1e5ee");
const night = neutrals("#0d0f17", "#141722", "#191c29", "#1f2331", "#272b3c", "#363b50", "#eceef6", "#a5abc0", "#878da4",
  "#1f2232", "#282c3e", "#10121b", "#242838", "#b2b8cc", "#1c1f2d", "#2c3043");

export const presets: Record<PresetId, Preset> = {
  electric: { label: "Electric", description: "Blue into cyan. Bright, techy and clean.", accent: "#2563eb", accent2: "#06b6d4", vibrant: true, light: crisp, dark: night },
  sunrise: { label: "Sunrise", description: "Rose into amber. Warm and energetic.", accent: "#e11d48", accent2: "#f59e0b", vibrant: true, light: crisp, dark: night },
  lagoon: { label: "Lagoon", description: "Teal into green. Fresh and upbeat.", accent: "#0891b2", accent2: "#22c55e", vibrant: true, light: crisp, dark: night },
  berry: { label: "Berry", description: "Pink into purple. Bold and playful.", accent: "#db2777", accent2: "#9333ea", vibrant: true, light: crisp, dark: night },
  graphite: {
    label: "Graphite", description: "Black and soft grey. Quiet and neutral, fits any client's brand.",
    accent: "#18181b", darkAccent: "#f4f4f5",
    light: neutrals("#f7f7f8", "#ffffff", "#fafafa", "#f1f1f3", "#e6e6e9", "#d2d2d7", "#111113", "#5b5b64", "#6e6e78",
      "#f0f0f2", "#e6e6ea", "#fafafa", "#e8e8eb", "#52525b", "#f2f2f4", "#e2e2e6"),
    dark: neutrals("#111113", "#18181b", "#1d1d21", "#232328", "#2a2a30", "#3a3a42", "#f2f2f4", "#a6a6b0", "#8b8b95",
      "#242428", "#2e2e34", "#141417", "#26262b", "#b4b4bd", "#212126", "#303037"),
  },
  harbor: {
    label: "Harbor", description: "Crisp white with an electric azure. Bright and confident.",
    accent: "#2563eb",
    light: neutrals("#f5f7fa", "#ffffff", "#f9fafc", "#eef1f6", "#e2e7ee", "#cdd5e0", "#0f172a", "#506074", "#647388",
      "#edf1f6", "#e2e8f0", "#f8fafc", "#e2e8f0", "#475569", "#f1f5f9", "#e2e8f0"),
    dark: neutrals("#0e1218", "#151a22", "#1a2029", "#202733", "#273041", "#364156", "#e8edf4", "#a3aec0", "#8592a6",
      "#1f2632", "#283142", "#11161d", "#242c3a", "#b0bccd", "#1d2430", "#2c3546"),
  },
  pine: {
    label: "Pine", description: "Fresh mint-white with a vivid teal. Lively and calm.",
    accent: "#0d9488",
    light: neutrals("#f5f7f6", "#ffffff", "#f9fbfa", "#eef3f1", "#e1e8e5", "#cbd6d1", "#0f1a17", "#4d5e58", "#61716b",
      "#ecf2ef", "#e0e9e5", "#f8faf9", "#e1e8e5", "#45554f", "#eff4f2", "#dde6e2"),
    dark: neutrals("#0d1312", "#141b19", "#19211f", "#1f2826", "#26312e", "#34423e", "#e7efec", "#a0b0aa", "#84958f",
      "#1d2725", "#26322f", "#101715", "#232e2b", "#aebdb7", "#1b2422", "#2a3632"),
  },
  // From the Atandra brand kit (frontend/ds/atandra-brand): aubergine ink on lilac paper, with the kit's Mauve and
  // Lilac grey as the second colour. Red, orange and green mark incident status only. Fonts are in brands/atandra/atandra.css.
  atandra: {
    label: "Atandra Dusk", description: "Aubergine into mauve on lilac paper, with serif headings.",
    accent: "#2a2230", accent2: "#6e6279", darkAccent: "#edeaf0", tonal: true,
    light: neutrals("#edeaf0", "#f8f6f9", "#f8f6f9", "#e4dfe9", "#d8d1de", "#c3b9cb", "#2a2230", "#6e6279", "#6e6279",
      "#e4dfe9", "#d8d1de", "#f8f6f9", "#d8d1de", "#6e6279", "#e8e4ec", "#d8d1de"),
    dark: neutrals("#2a2230", "#362c3e", "#3b3043", "#3f3448", "#4f4459", "#5f536a", "#edeaf0", "#a79bb3", "#a79bb3",
      "#3b3043", "#45394f", "#1e1824", "#4f4459", "#a79bb3", "#32283a", "#4f4459"),
    status: {
      light: { good: "#17704b", warn: "#a64a1a", bad: "#b8323a", solid: "#b8323a" },
      // The kit's #f2555a and #e8743b, lifted slightly so small status text reads on dark cards (4.5:1).
      dark: { good: "#3dbe8b", warn: "#e97b45", bad: "#f46e73", solid: "#b8323a" },
    },
    exact: {
      // The kit's tonal ramp: Aubergine, Slate, Mauve, Lilac grey and Haze, light to dark.
      light: { "on-accent": "#edeaf0", "accent-2": "#6e6279", "accent-3": "#a79bb3", "tone-1": "#d8d1de", "tone-2": "#a79bb3",
        gradient: "linear-gradient(135deg, #2a2230 0%, #4f4459 55%, #6e6279 100%)",
        "page-glow": "radial-gradient(900px 560px at 100% 0%, #d8d1deb3, transparent 70%), radial-gradient(820px 520px at 0% 100%, #a79bb347, transparent 70%), radial-gradient(640px 420px at 32% 0%, #6e62791a, transparent 70%)" },
      dark: { "on-accent": "#2a2230", "accent-2": "#a79bb3", "accent-3": "#6e6279", "tone-1": "#4f4459", "tone-2": "#6e6279",
        gradient: "linear-gradient(135deg, #edeaf0 0%, #d8d1de 50%, #a79bb3 100%)",
        "page-glow": "radial-gradient(900px 560px at 100% 0%, #6e627947, transparent 70%), radial-gradient(820px 520px at 0% 100%, #a79bb324, transparent 70%), radial-gradient(640px 420px at 32% 0%, #4f445966, transparent 70%)" },
    },
    kit: { name: "Atandra", tagline: "From alert to answer.", logo: "/brands/atandra/wordmark-light.svg",
      logoDark: "/brands/atandra/wordmark-dark.svg", wordmark: true, mark: "bindu", favicon: "/brands/atandra/favicon.svg", texture: "seismograph", reportName: "Handoff",
      splash: "/brands/atandra/wordmark-animated-light.svg", splashDark: "/brands/atandra/wordmark-animated-dark.svg" },
  },
};

/** The identity fields a brand kit preset can set. */
const kitKeys = ["name", "tagline", "logo", "logoDark", "wordmark", "mark", "favicon", "texture", "reportName", "splash", "splashDark"] as const;

const fallback: Brand = { name: "Atandra", tagline: "From alert to answer.", preset: "atandra" };

// Colour helpers for deriving every accent token from one hex value.
type RGB = [number, number, number];
const hex = (value: string): RGB | null => {
  const match = /^#?([0-9a-f]{6})$/i.exec(value.trim());
  if (!match) return null;
  const n = parseInt(match[1], 16);
  return [n >> 16 & 255, n >> 8 & 255, n & 255];
};
const toHex = ([r, g, b]: RGB) => "#" + [r, g, b].map((v) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, "0")).join("");
const mix = (a: RGB, b: RGB, amount: number): RGB => [0, 1, 2].map((i) => a[i] + (b[i] - a[i]) * amount) as RGB;
const luminance = (c: RGB) => {
  const [r, g, b] = c.map((v) => { const s = v / 255; return s <= .03928 ? s / 12.92 : ((s + .055) / 1.055) ** 2.4; });
  return .2126 * r + .7152 * g + .0722 * b;
};
const contrast = (a: RGB, b: RGB) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + .05) / (lo + .05);
};
/** Moves a colour towards black or white until it reads on the given background. */
function readable(color: RGB, background: RGB, target = 4.5): RGB {
  const toward: RGB = luminance(background) > .4 ? [0, 0, 0] : [255, 255, 255];
  let step = 0, current = color;
  while (contrast(current, background) < target && step < 20) current = mix(color, toward, ++step * .05);
  return current;
}

function accentTokens(value: string, second: string | undefined, dark: boolean, panelHex: string): Tokens {
  let accent = hex(value) ?? [24, 24, 27];
  const panel = hex(panelHex)!;
  // A near-black accent vanishes on dark surfaces, and a near-white one on light surfaces.
  if (dark && contrast(accent, panel) < 3) accent = readable(accent, panel, 3);
  if (!dark && contrast(accent, panel) < 3) accent = readable(accent, panel, 3);
  const white: RGB = [255, 255, 255], black: RGB = [0, 0, 0];
  const text = readable(accent, panel);
  let partner = (second && hex(second)) || mix(accent, white, .35);
  if (contrast(partner, panel) < 2) partner = readable(partner, panel, 2);
  const onAccent = contrast(white, accent) >= contrast(black, accent) ? "#ffffff" : "#111113";
  return {
    "accent-solid": toHex(accent),
    "accent-solid-hover": toHex(mix(accent, dark ? white : black, .12)),
    accent: toHex(text),
    "accent-dark": toHex(mix(text, dark ? white : black, .18)),
    "accent-bg": toHex(mix(accent, panel, dark ? .82 : .92)),
    "accent-line": toHex(mix(accent, panel, dark ? .62 : .72)),
    halo: toHex(mix(accent, panel, dark ? .76 : .86)),
    glow: toHex(accent) + "26",
    "accent-shadow": toHex(accent) + "80",
    "accent-2": toHex(partner),
    // A third, lighter shade of the pair for comets, edges and glows.
    "accent-3": toHex(mix(partner, white, dark ? .22 : .38)),
    "tone-1": toHex(mix(accent, panel, dark ? .8 : .9)),
    "tone-2": toHex(mix(partner, panel, dark ? .72 : .8)),
    "accent-2-bg": toHex(mix(partner, panel, dark ? .82 : .9)),
    "on-accent": onAccent,
    gradient: second
      ? `linear-gradient(135deg, ${toHex(accent)} 0%, ${toHex(mix(accent, partner, .5))} 50%, ${toHex(partner)} 100%)`
      : `linear-gradient(140deg, ${toHex(mix(accent, white, .28))} 0%, ${toHex(accent)} 55%, ${toHex(mix(accent, black, .18))} 100%)`,
  };
}

function statusTokens(status: Status, dark: boolean, panelHex: string): Tokens {
  const panel = hex(panelHex)!;
  const tone = (value: string, amount: number) => toHex(mix(hex(value)!, panel, amount));
  const solid = hex(status.solid)!;
  return {
    mint: status.good, "good-bg": tone(status.good, dark ? .84 : .9), "good-line": tone(status.good, dark ? .64 : .74),
    warn: status.warn, "warn-bg": tone(status.warn, dark ? .84 : .9), "warn-line": tone(status.warn, dark ? .64 : .74),
    bad: status.bad, "bad-bg": tone(status.bad, dark ? .84 : .9), "bad-line": tone(status.bad, dark ? .64 : .74),
    "bad-solid": status.solid, "bad-solid-hover": toHex(mix(solid, [0, 0, 0], .14)),
  };
}

export function themeTokens(brand: Brand, dark: boolean): Tokens {
  const preset = presets[brand.preset] ?? presets.graphite;
  const base = dark ? preset.dark : preset.light;
  const accent = brand.accent || (dark && preset.darkAccent) || preset.accent;
  const second = brand.accent ? brand.accent2 : brand.accent2 || preset.accent2;
  const tokens = { ...base, ...accentTokens(accent, second, dark, base.panel) };
  if (preset.status) Object.assign(tokens, statusTokens(dark ? preset.status.dark : preset.status.light, dark, base.panel));
  if (preset.exact && !brand.accent) {
    // A second colour chosen in Appearance replaces the kit's own pair.
    const { "accent-2": _, gradient: __, ...rest } = dark ? preset.exact.dark : preset.exact.light;
    Object.assign(tokens, brand.accent2 ? rest : dark ? preset.exact.dark : preset.exact.light);
  }
  // Coloured themes tint the page and the bubbles with their accent, so the screen isn't plain grey.
  const color = hex(tokens["accent-solid"]);
  if (color && brand.preset !== "graphite" && !preset.tonal) {
    const tint = (value: string, amount: number) => toHex(mix(hex(value)!, color, amount));
    Object.assign(tokens, { page: tint(base.page, dark ? .05 : .04), soft: tint(base.soft, dark ? .14 : .1),
      "soft-strong": tint(base["soft-strong"], dark ? .18 : .14), hover: tint(base.hover, .06) });
    // A second colour lights the page from the other corner.
    const partner = hex(tokens["accent-2"]);
    if (partner && second) tokens["page-glow"] = `radial-gradient(900px 520px at 100% 0%, ${toHex(partner)}${dark ? "1f" : "1a"}, transparent 70%), radial-gradient(800px 500px at 0% 100%, ${toHex(color)}${dark ? "1a" : "14"}, transparent 70%)`;
  }
  if (!tokens["page-glow"]) tokens["page-glow"] = "none";
  return tokens;
}

// Store: the client's file, then this browser's override. A brand kit preset fills in any identity they leave out.
const overrideKey = "atandra.brand";
let clientFile: Partial<Brand> = {};
let override: Partial<Brand> = {};
try { override = JSON.parse(localStorage.getItem(overrideKey) || "{}") as Partial<Brand>; } catch { /* no saved look */ }
const compose = (...layers: Partial<Brand>[]): Brand => {
  const chosen: Partial<Brand> = Object.assign({}, ...layers);
  const preset = chosen.preset && presets[chosen.preset] ? chosen.preset : chosen.preset ? "graphite" : fallback.preset;
  return { ...fallback, ...presets[preset].kit, ...chosen, preset };
};
let clientBrand = compose(clientFile);
let current = compose(clientFile, override);
const listeners = new Set<() => void>();
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
let applied: string[] = [];

const isDark = () => document.documentElement.dataset.theme === "dark"
  || (!document.documentElement.dataset.theme && darkQuery.matches);

function apply() {
  const root = document.documentElement;
  const tokens = themeTokens(current, isDark());
  // Status colours are only set by some presets; clear what the previous look set and this one doesn't.
  for (const name of applied) if (!(name in tokens)) root.style.removeProperty(`--${name}`);
  for (const [name, value] of Object.entries(tokens)) root.style.setProperty(`--${name}`, value);
  applied = Object.keys(tokens);
  root.dataset.brand = current.preset;
  root.dataset.scheme = isDark() ? "dark" : "light";
  let icon = document.querySelector<HTMLLinkElement>("link[rel=icon]");
  if (current.favicon) {
    icon ??= Object.assign(document.createElement("link"), { rel: "icon" });
    icon.href = current.favicon;
    document.head.append(icon);
  } else icon?.remove();
  document.title = `${current.name} · Operations workspace`;
}

function update() {
  clientBrand = compose(clientFile);
  current = compose(clientFile, override);
  apply();
  listeners.forEach((listener) => listener());
}

export function loadBrand() {
  apply();
  new MutationObserver(apply).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  darkQuery.addEventListener("change", apply);
  void fetch("/brand.json", { cache: "no-store" }).then((response) => response.ok ? response.json() : {}).then((file: Partial<Brand>) => {
    clientFile = file;
    update();
  }).catch(() => undefined);
}

/** Switches theme. A brand kit brings its name, logo and mark; leaving one drops them again. */
export function choosePreset(id: PresetId) {
  const leaving = Object.fromEntries(Object.keys(presets[current.preset].kit ?? {}).map((key) => [key, undefined]));
  setBrand({ ...leaving, preset: id, accent: undefined, accent2: undefined, ...presets[id].kit });
}

/** The fields to put in brand.json for the current look, leaving out what its preset already supplies. */
export function brandFile(brand: Brand): Partial<Brand> {
  const kit = presets[brand.preset].kit ?? {};
  const file: Partial<Brand> = { name: brand.name, tagline: brand.tagline, preset: brand.preset };
  if (brand.accent) Object.assign(file, { accent: brand.accent }, brand.accent2 ? { accent2: brand.accent2 } : {});
  for (const key of kitKeys) if (key !== "name" && key !== "tagline" && brand[key] !== undefined && brand[key] !== kit[key]) Object.assign(file, { [key]: brand[key] });
  if (kit.name === brand.name && kit.tagline === brand.tagline) { delete file.name; delete file.tagline; }
  return file;
}

export function setBrand(next: Partial<Brand>) {
  override = { ...override, ...next };
  for (const key of Object.keys(override) as (keyof Brand)[]) if (override[key] === undefined) delete override[key];
  try { localStorage.setItem(overrideKey, JSON.stringify(override)); } catch { /* applies to this visit */ }
  update();
}

export function resetBrand() {
  override = {};
  try { localStorage.removeItem(overrideKey); } catch { /* nothing saved */ }
  update();
}

export const clientDefault = () => clientBrand;

/** What the one-page output is called: "Report" unless the brand names it. */
export const reportName = (brand: Brand) => brand.reportName || "Report";

export function useBrand(): Brand {
  return useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  }, () => current);
}
