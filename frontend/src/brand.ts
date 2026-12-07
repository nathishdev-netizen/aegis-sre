import { useSyncExternalStore } from "react";

// White-label branding. A deployment ships public/brand.json; the Appearance panel lets an
// operator preview other looks, and keeps their choice in this browser only.

export type PresetId = "electric" | "sunrise" | "lagoon" | "berry" | "graphite" | "harbor" | "pine";
export type Brand = { name: string; tagline: string; preset: PresetId; accent?: string; accent2?: string; logo?: string };

type Tokens = Record<string, string>;
type Preset = { label: string; description: string; accent: string; accent2?: string; darkAccent?: string; vibrant?: boolean; light: Tokens; dark: Tokens };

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
};

const fallback: Brand = { name: "Aegis", tagline: "Reliability agent", preset: "electric" };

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
    "accent-2-bg": toHex(mix(partner, panel, dark ? .82 : .9)),
    "on-accent": onAccent,
    gradient: second
      ? `linear-gradient(135deg, ${toHex(accent)} 0%, ${toHex(mix(accent, partner, .5))} 50%, ${toHex(partner)} 100%)`
      : `linear-gradient(140deg, ${toHex(mix(accent, white, .28))} 0%, ${toHex(accent)} 55%, ${toHex(mix(accent, black, .18))} 100%)`,
  };
}

export function themeTokens(brand: Brand, dark: boolean): Tokens {
  const preset = presets[brand.preset] ?? presets.graphite;
  const base = dark ? preset.dark : preset.light;
  const accent = brand.accent || (dark && preset.darkAccent) || preset.accent;
  const second = brand.accent ? brand.accent2 : brand.accent2 || preset.accent2;
  const tokens = { ...base, ...accentTokens(accent, second, dark, base.panel) };
  // Coloured themes tint the page and the bubbles with their accent, so the screen isn't plain grey.
  const color = hex(tokens["accent-solid"]);
  if (color && brand.preset !== "graphite") {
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

// Store: the client's file, then this browser's override.
const overrideKey = "aegis.brand";
let clientBrand: Brand = fallback;
let override: Partial<Brand> = {};
try { override = JSON.parse(localStorage.getItem(overrideKey) || "{}") as Partial<Brand>; } catch { /* no saved look */ }
let current: Brand = { ...clientBrand, ...override };
const listeners = new Set<() => void>();
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

const isDark = () => document.documentElement.dataset.theme === "dark"
  || (!document.documentElement.dataset.theme && darkQuery.matches);

function apply() {
  const style = document.documentElement.style;
  for (const [name, value] of Object.entries(themeTokens(current, isDark()))) style.setProperty(`--${name}`, value);
  document.title = `${current.name} · Operations workspace`;
}

function update() {
  current = { ...clientBrand, ...override };
  if (!presets[current.preset]) current.preset = "graphite";
  apply();
  listeners.forEach((listener) => listener());
}

export function loadBrand() {
  apply();
  new MutationObserver(apply).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  darkQuery.addEventListener("change", apply);
  void fetch("/brand.json", { cache: "no-store" }).then((response) => response.ok ? response.json() : {}).then((file: Partial<Brand>) => {
    clientBrand = { ...fallback, ...file };
    update();
  }).catch(() => undefined);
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

export function useBrand(): Brand {
  return useSyncExternalStore((listener) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  }, () => current);
}
