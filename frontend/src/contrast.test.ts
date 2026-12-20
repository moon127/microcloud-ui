/// <reference types="node" />
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// The theme's colours meet WCAG AA in both themes (D115 U4.19): 4.5:1 for text, 3:1 for
// focus rings and borders. Read from index.css, so a changed token is checked here (as a
// file: Vitest hands CSS imports over empty).
const css = readFileSync("src/index.css", "utf8");

function tokens(block: string): Record<string, string> {
  // #fff is #ffffff
  const long = (h: string) => (h.length === 4 ? "#" + Array.from(h.slice(1), (c) => c + c).join("") : h).toLowerCase();
  return Object.fromEntries(Array.from(block.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3})\b/g), (m) => [m[1], long(m[2])]));
}
const light = tokens(css.slice(css.indexOf(":root {"), css.indexOf("}", css.indexOf(":root {"))));
const darkStart = css.indexOf(':root[data-theme="dark"] {');
const dark = { ...light, ...tokens(css.slice(darkStart, css.indexOf("}", darkStart))) };
// the dark block under prefers-color-scheme says the same
const media = css.slice(css.indexOf("@media (prefers-color-scheme: dark)"), darkStart);

const rgb = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const lum = (h: string) => {
  const [r, g, b] = rgb(h).map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a: string, b: string) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
};
/** ``a`` mixed into ``b`` at ``p`` (CSS color-mix in srgb). */
const mix = (a: string, b: string, p: number) =>
  "#" + rgb(a).map((v, i) => Math.round(v * p + rgb(b)[i] * (1 - p)).toString(16).padStart(2, "0")).join("");

describe.each([
  ["light", light],
  ["dark", dark],
])("contrast, %s theme (D115 U4.19)", (_, t) => {
  const text: [string, string, string][] = [
    ["text", t.fg, t.bg],
    ["muted text", t.muted, t.bg],
    ["links", t.accent, t.bg],
    ["errors", t.error, t.bg],
    ["warnings", t.warning, t.bg],
    ["ok (the health tiles' ✓)", t.ok, t.bg],
    ["white on a primary button", "#ffffff", t["accent-fill"]],
    ["a critical badge", t["on-error"], t.error],
    ["a warning badge", t["on-warning"], t.warning],
    ["an info badge", t["on-info"], t.info],
    ["an ok badge", t["on-ok"], t.ok],
    ["the bell's count", t.bg, t.muted],
    ["muted text on the alert banner", t.muted, mix(t.error, t.bg, 0.08)],
    ["the alert banner's text", t.error, mix(t.error, t.bg, 0.08)],
    ["text on the alert banner (its links)", t.fg, mix(t.error, t.bg, 0.08)],
    ["muted text on a selected row", t.muted, mix(t.accent, t.bg, 0.08)],
    ["muted text on the jump box's highlight", t.muted, mix("#7f7f7f", t.bg, 0.12)],
    // a beta badge in the menu takes the text colour, on the active entry's tint (review)
    ["a badge on the active menu entry", t.fg, mix(t.accent, t.bg, 0.1)],
    ["muted text on a notice", t.muted, mix(t.warning, t.bg, 0.1)],
  ];
  it.each(text)("%s is 4.5:1 or better", (_name, fg, bg) => {
    expect(ratio(fg, bg)).toBeGreaterThanOrEqual(4.5);
  });
  it("focus rings, the menu's marker and text fields' edges are 3:1 or better, tints too", () => {
    expect(ratio(t.brand, t.bg)).toBeGreaterThanOrEqual(3);
    // a ring on a selected row, the banner, the active menu entry (review)
    for (const tint of [mix(t.accent, t.bg, 0.08), mix(t.error, t.bg, 0.08), mix(t.accent, t.bg, 0.1)])
      expect(ratio(t.brand, tint)).toBeGreaterThanOrEqual(3);
    expect(ratio(t["field-border"], t.bg)).toBeGreaterThanOrEqual(3);
  });
});

it("the dark theme is the same whether the system or the user asks for it", () => {
  const picked = tokens(css.slice(darkStart, css.indexOf("}", darkStart)));
  expect(tokens(media)).toEqual(picked); // both ways (review)
  expect(Object.keys(picked).length).toBeGreaterThan(10);
});

// the rules, not only the tokens (review): a new rule can't undo the above unnoticed
describe("the stylesheet's rules (D115 U4.19)", () => {
  const rules = css.split("}").map((r) => r.replace(/\/\*[\s\S]*?\*\//g, ""));
  it("puts white text only on the fills made for it", () => {
    const bad = rules.filter((r) => /color:\s*#fff\b/.test(r) && /background:\s*var\(--(accent|brand|error|warning|info|muted)\)/.test(r));
    expect(bad).toEqual([]);
  });
  it("gives everything focusable the brand ring, and text fields a 3:1 edge", () => {
    expect(rules.some((r) => /(^|\n):focus-visible\s*\{[^]*outline:\s*2px solid var\(--brand\)/.test(r))).toBe(true);
    expect(rules.find((r) => /\ninput \{/.test(r))).toMatch(/border: 1px solid var\(--field-border\)/);
    expect(rules.find((r) => /\.yaml textarea \{/.test(r))).toMatch(/var\(--field-border\)/);
    expect(css).toMatch(/accent-color: var\(--accent-fill\)/);
  });
  it("keeps orange text off the tints, and links underlined", () => {
    const tint = rules.find((r) => r.includes(".alert-banner, tr.selected td"));
    for (const s of [".notice", ".sidebar nav a", "button.link", ".beta-badge", ".experimental-badge"]) expect(tint).toContain(s);
    expect(rules.find((r) => /(^|\n)a \{/.test(r))).not.toMatch(/text-decoration/);
  });
});
