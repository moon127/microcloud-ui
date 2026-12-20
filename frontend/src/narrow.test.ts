/// <reference types="node" />
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// The narrow-screen rules (D115 U4.21): jsdom applies no media queries, so the stylesheet is
// read and the rules this work depends on are checked to be where they must be.
const css = readFileSync("src/index.css", "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** The bodies of every @media block whose condition contains ``cond``, joined. */
function media(cond: string): string {
  const out: string[] = [];
  let at = css.indexOf("@media");
  while (at >= 0) {
    const open = css.indexOf("{", at);
    let depth = 1;
    let i = open + 1;
    for (; depth > 0 && i < css.length; i++) depth += css[i] === "{" ? 1 : css[i] === "}" ? -1 : 0;
    if (css.slice(at, open).includes(cond)) out.push(css.slice(open + 1, i - 1));
    at = css.indexOf("@media", i);
  }
  return out.join("\n");
}

describe("narrow screens (D115 U4.21)", () => {
  const tablet = media("max-width: 900px");
  const phone = media("max-width: 600px");
  it("fold the menu behind its button, and show it when opened", () => {
    expect(tablet).toMatch(/\.menu-toggle \{ display: inline-block; \}/);
    expect(tablet).toMatch(/\.sidebar nav \{ display: none;/);
    expect(tablet).toMatch(/\.sidebar nav\.open \{ display: flex; \}/);
    expect(css).toMatch(/^\.menu-toggle \{ display: none; \}/m);
  });
  it("hide the top bar's labels from sight only, not from screen readers", () => {
    const rule = tablet.match(/\.topbar \.label-text \{[^}]*\}/)?.[0] ?? "";
    expect(rule).toMatch(/clip-path: inset\(50%\)/);
    expect(rule).not.toMatch(/display: none|visibility: hidden/);
  });
  it("stack the tables marked for it, with their labels, and move the toasts to the bottom", () => {
    expect(phone).toMatch(/table\.stack tr \{ display: block;/);
    expect(phone).toMatch(/table\.stack \.stack-label \{ display: inline;/);
    expect(css).toMatch(/^\.stack-label \{ display: none; \}/m);
    expect(phone).toMatch(/\.alert-toasts \{ top: auto; bottom:/);
    expect(phone).toMatch(/main \{ padding-bottom:/);
  });
  it("keep fields at 16px, so iOS doesn't zoom in, and touch controls big enough", () => {
    expect(css).toMatch(/button, input, select, textarea \{ font: inherit; \}/);
    expect(phone).toMatch(/\.yaml textarea \{ font-size: 16px; \}/);
    expect(media("pointer: coarse")).toMatch(/min-height: 2\.75rem/);
  });
  it("has one td.wrap rule", () => {
    expect(css.match(/^td\.wrap \{/gm)).toHaveLength(1);
  });
});
