/** The jump box's matching (D115 U3.18). */
export interface Target {
  to: string;
  label: string;
  /** what it is: "Page", "Instance in web", "Project", "Member" */
  kind: string;
}

const MAX = 12;
/** A Mac (or iPad) takes ⌘K: there Ctrl+K deletes to the end of the line in a text field (review). */
export const isMac = () => typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);

/** Whether a keydown is the shortcut: ⌘K on a Mac, Ctrl+K elsewhere, by key or by its place
 *  (another layout's letter there counts), and not one another handler already took (the
 *  VGA console sends Ctrl+K to the VM) or one composing text (review). */
export function isShortcut(e: KeyboardEvent): boolean {
  if (e.defaultPrevented || e.isComposing || e.altKey || e.shiftKey) return false;
  const mod = isMac() ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
  return mod && (e.code === "KeyK" || e.key.toLowerCase() === "k");
}

/** The best matches for ``q``: names starting with it first, then containing it. */
export function match(targets: Target[], q: string): Target[] {
  const s = q.trim().toLowerCase();
  if (!s) return targets.filter((t) => t.kind === "Page"); // every menu page, as the menu (review)
  const starts: Target[] = [];
  const has: Target[] = [];
  for (const t of targets) {
    const l = t.label.toLowerCase();
    if (l.startsWith(s)) starts.push(t);
    else if (l.includes(s) || t.kind.toLowerCase().includes(s)) has.push(t);
  }
  return [...starts, ...has].slice(0, MAX);
}

