import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { fetchInstances, fetchMembers, type Project } from "./api";
import { instancePath } from "./paths";
import { useApi } from "./useApi";
import { isMac, isShortcut, match, type Target } from "./jump";

/** Go to a page, an instance, a project or a member by typing part of its name
 *  (D115 U3.18). Opened with Ctrl+K (⌘K) anywhere, or the header's button. */
export default function JumpBox({ pages, projects, members }: { pages: Target[]; projects: Project[]; members: boolean }) {
  const [open, setOpen] = useState(false);
  const back = useRef<HTMLElement | null>(null);
  const mac = isMac();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!isShortcut(e)) return;
      // not over another dialog: the box would open beneath it, holding the focus; pressed
      // again while the box is open, nothing (it would become its own place to go back to) (review)
      const modal = document.querySelector('[aria-modal="true"]');
      if (modal) {
        if (modal.classList.contains("jump")) e.preventDefault();
        return;
      }
      e.preventDefault();
      back.current = document.activeElement as HTMLElement | null;
      setOpen(true);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const close = () => {
    setOpen(false);
    back.current?.focus?.();
  };
  return (
    <>
      <button
        type="button"
        className="jump-open"
        aria-keyshortcuts={mac ? "Meta+K" : "Control+K"}
        onClick={(e) => {
          back.current = e.currentTarget;
          setOpen(true);
        }}
      >
        Go to… <kbd>{mac ? "⌘K" : "Ctrl+K"}</kbd>
      </button>
      {open && <Box pages={pages} projects={projects} members={members} onClose={close} />}
    </>
  );
}

function Box({ pages, projects, members, onClose }: { pages: Target[]; projects: Project[]; members: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const id = useId();
  // loaded when the box opens, not on every page
  const instances = useApi("jump:instances", fetchInstances);
  const memberList = useApi("jump:members", () => (members ? fetchMembers() : Promise.resolve([])));
  const targets = useMemo<Target[]>(
    () => [
      ...pages,
      ...(instances.data ?? []).map((i) => ({ to: instancePath(i.project, i.name), label: i.name, kind: `Instance in ${i.project}` })),
      ...projects.map((p) => ({ to: `/projects/${encodeURIComponent(p.name)}`, label: p.name, kind: "Project" })),
      ...(memberList.data ?? []).map((m) => ({ to: `/members/${encodeURIComponent(m.name)}`, label: m.name, kind: "Member" })),
    ],
    [pages, instances.data, projects, memberList.data],
  );
  const found = useMemo(() => match(targets, q), [targets, q]);
  const cur = Math.min(at, Math.max(found.length - 1, 0));
  // the highlighted match stays in sight in a list that scrolls (review)
  // (in braces: a browser's scrollIntoView may return a promise, which React would take for
  // the effect's cleanup and call)
  useEffect(() => {
    document.getElementById(`${id}-${cur}`)?.scrollIntoView?.({ block: "nearest" });
  }, [id, cur, found]);
  const go = (t: Target | undefined) => {
    if (!t) return;
    onClose();
    navigate(t.to);
  };
  return (
    <div
      className="backdrop"
      onClick={(e) => e.target === e.currentTarget && onClose()}
      // Escape from anywhere in it; Tab stays in it, the one field (review)
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          onClose();
        } else if (e.key === "Tab") e.preventDefault();
      }}
    >
      <div role="dialog" aria-modal="true" aria-label="Go to" className="dialog jump">
        <input
          autoFocus
          role="combobox"
          aria-label="Go to: a page, instance, project or member"
          aria-expanded={found.length > 0}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          aria-activedescendant={found.length ? `${id}-${cur}` : undefined}
          placeholder="Type part of a name"
          value={q}
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => {
            setQ(e.target.value);
            setAt(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setAt(Math.min(cur + 1, found.length - 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setAt(Math.max(cur - 1, 0));
            } else if (e.key === "Enter" && !e.nativeEvent.isComposing) {
              e.preventDefault();
              go(found[cur]);
            }
          }}
        />
        <ul role="listbox" id={`${id}-list`} aria-label="Matches">
          {found.map((t, i) => (
            <li
              key={`${t.kind}:${t.to}`}
              id={`${id}-${i}`}
              role="option"
              aria-selected={i === cur}
              className={i === cur ? "current" : undefined}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => go(t)}
            >
              {t.label} <span className="muted">{t.kind}</span>
            </li>
          ))}
        </ul>
        {/* read out as the list changes (review) */}
        <p className="muted" role="status">
          {found.length === 0 ? `Nothing matches “${q}”.` : q.trim() ? `${found.length} ${found.length === 1 ? "match" : "matches"}` : ""}
          {(instances.error || memberList.error) && ` Some names couldn't be loaded: ${instances.error ?? memberList.error}`}
        </p>
      </div>
    </div>
  );
}
