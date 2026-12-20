import { useEffect, useRef, useState, type RefObject } from "react";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

/** Whether Tab can reach ``el`` in ``box``: not hidden, not inert, not in a disabled
 *  fieldset or a closed <details> (its summary aside), and of a named radio group only the
 *  checked one, or the first when none is (review). CSS-hidden ones aren't known here. */
function reachable(el: HTMLElement, box: HTMLElement): boolean {
  if (el.closest("[hidden], [inert], fieldset[disabled]")) return false;
  const details = el.closest("details");
  if (details && !details.open && !el.closest("summary") && el.tagName !== "SUMMARY") return false;
  if (el instanceof HTMLInputElement && el.type === "radio" && el.name && !el.checked) {
    const group = Array.from(box.querySelectorAll<HTMLInputElement>('input[type="radio"]')).filter((r) => r.name === el.name && !r.disabled);
    return !group.some((r) => r.checked) && group[0] === el;
  }
  return true;
}

// where each open dialog came from, so one opened from another goes back to the first's (review)
const origins = new WeakMap<Element, HTMLElement | null>();

// the page behind open dialogs is inert: not reachable by a screen reader's browse mode,
// clicks or Tab (D115, deferred from U4.20). Dialogs render outside #root (a portal), so
// marking #root leaves them reachable; counted, as one dialog can open over another.
let dialogs = 0;
function behind(on: boolean) {
  const root = document.getElementById("root");
  dialogs += on ? 1 : -1;
  if (!root) return;
  if (dialogs > 0) root.setAttribute("inert", "");
  else root.removeAttribute("inert");
}

/** A modal dialog's keyboard behaviour (D115 U4.20): Tab and Shift+Tab stay inside it,
 *  Escape closes it wherever the focus is, and focus goes back to where it was when the
 *  dialog closes. Only the topmost dialog answers, when one opens over another. */
export function useModal(ref: RefObject<HTMLElement | null>, onClose: () => void) {
  // where the focus was before the dialog took it: read while rendering, before an
  // autoFocus inside the dialog moves it
  const [from] = useState(() => {
    if (typeof document === "undefined") return null;
    const at = document.activeElement as HTMLElement | null;
    // a dialog opened from inside another (its action opened the next) goes back where that one came from
    const under = at?.closest('[aria-modal="true"]');
    if (under) return origins.get(under) ?? null;
    // a click that didn't focus its button (Safari) leaves no origin
    return at && at !== document.body ? at : null;
  });
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const box = ref.current;
      if (!box) return;
      const open = document.querySelectorAll('[aria-modal="true"]');
      if (open[open.length - 1] !== box) return; // another dialog is on top
      if (e.key === "Escape") {
        // not one a field inside used (an input method's, or its own) (review)
        if (e.defaultPrevented || e.isComposing) return;
        e.preventDefault();
        close.current();
      } else if (e.key === "Tab") {
        const items = Array.from(box.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => reachable(el, box));
        if (items.length === 0) return e.preventDefault();
        const first = items[0];
        const last = items[items.length - 1];
        const at = document.activeElement;
        if (!box.contains(at)) {
          e.preventDefault();
          (e.shiftKey ? last : first).focus();
        } else if (e.shiftKey && at === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && at === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    const node = ref.current;
    if (node) origins.set(node, from);
    behind(true);
    return () => {
      document.removeEventListener("keydown", onKey);
      behind(false); // before the focus goes back into the page
      // StrictMode's rehearsal runs this with the dialog still there: not a close (review)
      if (node?.isConnected) return;
      // not if something else took the focus as it closed (an autoFocus it revealed) (review)
      const now = document.activeElement;
      if (now && now !== document.body) return;
      // one closed over another still open: into that one, as the page behind is inert (review)
      const still = document.querySelectorAll<HTMLElement>('[aria-modal="true"]');
      const top = still[still.length - 1];
      if (top) {
        Array.from(top.querySelectorAll<HTMLElement>(FOCUSABLE)).find((el) => reachable(el, top))?.focus();
        return;
      }
      // back where it was; if that's gone (its row was deleted), or there was none, to the page
      if (from?.isConnected) from.focus();
      else document.getElementById("main")?.focus();
    };
  }, [ref, from]);
}
