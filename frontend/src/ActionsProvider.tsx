import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router";
import { ActionsContext, type Item, type RunOptions } from "./actions";
import { waitOperation, type Operation, type Started } from "./api";

export interface Toast {
  id: number;
  label: string;
  state: "running" | "done" | "failed";
  message?: string;
  link?: string;
}

/** How long a success stays (D115 U3.17); one with a link longer, to reach it (review);
 * failures and warnings stay until dismissed. */
export const DONE_MS = 6000;
export const LINK_MS = 20_000;

const ACTIVE = new Set(["Pending", "Running", "Ready", "Started", "Freezing", "Cancelling"]);

/** Short waits when someone is showing progress, so it updates as it goes. */
const PROGRESS_WAIT = 2;

async function finish(op: Operation, onProgress?: (op: Operation) => void): Promise<Operation> {
  let cur = op;
  onProgress?.(cur);
  while (ACTIVE.has(cur.status)) {
    cur = await waitOperation(cur.id, onProgress ? PROGRESS_WAIT : undefined);
    onProgress?.(cur);
  }
  return cur;
}

/** How many changes of a bulk action run at once. */
export const BULK_AT_ONCE = 4;

export default function ActionsProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [version, setVersion] = useState(0);
  const next = useRef(1);
  // a toast being read (pointer over the list, or focus in it) waits until it isn't; focus is
  // read when the timer fires, as a removed focused button fires no blur (review)
  const hover = useRef(false);
  const list = useRef<HTMLUListElement>(null);
  const timers = useRef(new Set<number>());
  const gone = useRef(false);
  useEffect(() => {
    const all = timers.current;
    gone.current = false;
    return () => {
      gone.current = true; // a run finishing after sign-out starts no timer (review)
      all.forEach((t) => window.clearTimeout(t));
      all.clear();
    };
  }, []);

  const update = (id: number, patch: Partial<Toast>) =>
    setToasts((ts) => ts.map((t) => (t.id === id ? { ...t, ...patch } : t)));
  const dismiss = (id: number) => setToasts((ts) => ts.filter((t) => t.id !== id));
  const later = useCallback((id: number, linked = false) => {
    const wait = (ms: number) => {
      if (gone.current) return;
      const t = window.setTimeout(() => {
        timers.current.delete(t);
        const focused = !!list.current?.contains(document.activeElement);
        if (hover.current || focused) wait(1000);
        else setToasts((ts) => ts.filter((x) => x.id !== id));
      }, ms);
      timers.current.add(t);
    };
    wait(linked ? LINK_MS : DONE_MS);
  }, []);
  // the pointer over a list that emptied under it (× clicked) fires no mouseleave (review)
  useEffect(() => {
    if (toasts.length === 0) hover.current = false;
  }, [toasts.length]);

  const run = useCallback(
    async (label: string, start: (progress: (message: string) => void) => Promise<Started | void>, opts: RunOptions = {}) => {
      const id = next.current++;
      setToasts((ts) => [...ts, { id, label, state: "running" }]);
      try {
        const st = await start((message) => update(id, { message }));
        const op = st?.operation ? await finish(st.operation, opts.onProgress) : null;
        if (op && op.status !== "Success") throw new Error(op.err || op.status);
        update(id, { state: "done", message: st?.warning, link: opts.link });
        if (!st?.warning) later(id, !!opts.link);
        return true;
      } catch (e) {
        const message = e instanceof Error ? e.message : String(e);
        update(id, { state: "failed", message });
        opts.onError?.(message);
        return false;
      } finally {
        setVersion((v) => v + 1);
      }
    },
    [later],
  );

  const runAll = useCallback(async (label: string, items: Item[]) => {
    const id = next.current++;
    const total = items.length;
    let finished = 0;
    const failed: string[] = [];
    setToasts((ts) => [...ts, { id, label, state: "running", message: `0 of ${total} done` }]);
    // a few at a time (D115, U1.3): fifty VMs starting at once load LXD and Ceph together
    let at = 0;
    const one = async (item: Item) => {
        try {
          const st = await item.start();
          const op = st?.operation ? await finish(st.operation) : null;
          if (op && op.status !== "Success") throw new Error(op.err || op.status);
        } catch (e) {
          failed.push(`${item.name} (${e instanceof Error ? e.message : String(e)})`);
        } finally {
          finished += 1;
          update(id, { message: `${finished} of ${total} done` });
          setVersion((v) => v + 1); // lists refresh as each one lands
        }
    };
    await Promise.all(
      Array.from({ length: Math.min(BULK_AT_ONCE, items.length) }, async () => {
        while (at < items.length) await one(items[at++]);
      }),
    );
    update(
      id,
      failed.length
        ? { state: "failed", message: `${failed.length} of ${total} failed: ${failed.sort().join("; ")}` }
        : { state: "done", message: undefined },
    );
    if (!failed.length) later(id);
    return failed.length === 0;
  }, [later]);

  const running = toasts.filter((t) => t.state === "running").length;
  const value = useMemo(() => ({ run, runAll, version, running }), [run, runAll, version, running]);
  return (
    <ActionsContext.Provider value={value}>
      {children}
      {/* outside #root, like the dialogs: a dialog makes #root inert, and a change it starts
          must still be heard and its toast closed (D115 review) */}
      {createPortal(
      <ul
        className="toasts"
        aria-live="polite"
        aria-label="Actions"
        ref={list}
        onMouseEnter={() => (hover.current = true)}
        onMouseLeave={() => (hover.current = false)}
      >
        {toasts.map((t) => (
          <li key={t.id} className={`toast ${t.state}`}>
            <span>
              {t.state === "running" ? "⏳" : t.state === "done" ? "✓" : "✗"} {t.label}
              {t.message ? `: ${t.message}` : ""}
              {t.state === "done" && t.link && (
                <>
                  {" "}
                  <Link to={t.link}>Open</Link>
                </>
              )}
            </span>
            {t.state !== "running" && (
              <button type="button" aria-label={`Dismiss ${t.label}`} onClick={() => dismiss(t.id)}>
                ×
              </button>
            )}
          </li>
        ))}
      </ul>,
        document.body,
      )}
    </ActionsContext.Provider>
  );
}

