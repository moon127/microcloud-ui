import { type ReactNode } from "react";
import { tabId } from "./tabPanel";

export interface Tab {
  id: string;
  label: ReactNode;
}

/** Tabs as the ARIA pattern has them (D115 U4.20): a tablist whose tabs say which is
 *  selected, one tab stop (the selected one), the arrow keys, Home and End moving between
 *  them and Enter or Space opening one. The panel is the page's: give it
 *  ``tabPanel(name, current)``. Not for links between pages: those are a nav. */
export default function Tabs({
  name,
  label,
  tabs,
  current,
  onSelect,
}: {
  name: string;
  label: string;
  tabs: readonly Tab[];
  current: string;
  onSelect: (id: string) => void;
}) {
  // manual activation (review): the arrows only move the focus, Enter or Space opens the
  // tab. Opening one can start things (the console's shell, data to load), and each opening
  // is a step in the browser's history
  const move = (to: number) => {
    const t = tabs[(to + tabs.length) % tabs.length];
    document.getElementById(tabId(name, t.id))?.focus();
  };
  const at = tabs.findIndex((t) => t.id === current);
  const focused = () => {
    const i = tabs.findIndex((t) => document.activeElement?.id === tabId(name, t.id));
    return i < 0 ? Math.max(at, 0) : i;
  };
  return (
    <div
      className="tabs"
      role="tablist"
      aria-label={label}
      onKeyDown={(e) => {
        if (e.altKey || e.ctrlKey || e.metaKey) return; // Alt+Left is the browser's Back
        const here = focused();
        const keys: Record<string, number> = { ArrowRight: here + 1, ArrowLeft: here - 1, Home: 0, End: tabs.length - 1 };
        if (!Object.hasOwn(keys, e.key)) return;
        const step = keys[e.key];
        e.preventDefault();
        move(step);
      }}
    >
      {tabs.map((t) => (
        <button
          key={t.id}
          id={tabId(name, t.id)}
          type="button"
          role="tab"
          aria-selected={t.id === current}
          aria-controls={`${name}-panel`}
          tabIndex={t.id === current || (at < 0 && t === tabs[0]) ? 0 : -1}
          onClick={() => onSelect(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}
