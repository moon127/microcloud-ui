import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { startPodShell, type PodRow } from "./api";

const TerminalView = lazy(() => import("../instance/TerminalView"));

/** What a debug container runs unless another image is named (the server's default). */
export const DEBUG_IMAGE = "busybox:1.37";

/** A shell in one of an app's pods (D112): in one of its containers, or in a debug
 *  container beside it, for images with no shell. The terminal is the instance one. */
export default function PodShell({
  project,
  stack,
  app,
  pod,
  onClose,
}: {
  project: string;
  stack: string;
  app: string;
  pod: PodRow;
  onClose: () => void;
}) {
  const [container, setContainer] = useState(pod.containers[0] ?? "");
  const [debug, setDebug] = useState(false);
  const [image, setImage] = useState("");
  // what the open terminal was started with: changing the form doesn't restart it
  const [open, setOpen] = useState<{ container: string; debug: boolean; image: string; n: number } | null>(null);
  const label = `Shell in ${pod.name}`;
  const heading = useRef<HTMLHeadingElement>(null);
  // a start under way (a debug container's pull can take a minute): leaving now would
  // leave its container running with nobody attached (review)
  const [starting, setStarting] = useState(false);
  useEffect(() => heading.current?.focus(), []); // it opens below the table: go there
  return (
    <section aria-label={label}>
      <h2 ref={heading} tabIndex={-1}>
        Shell in {pod.name}
      </h2>
      <button type="button" onClick={onClose} disabled={starting}>
        Close
      </button>
      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          setOpen({ container, debug, image: image.trim(), n: (open?.n ?? 0) + 1 });
        }}
      >
        {pod.containers.length > 1 && (
          <label className="field">
            Container
            <select value={container} onChange={(e) => setContainer(e.target.value)}>
              {pod.containers.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          <input type="checkbox" checked={debug} aria-describedby="pod-shell-help" onChange={(e) => setDebug(e.target.checked)} /> In a
          debug container
        </label>
        {debug && (
          <label className="field">
            Image
            <input value={image} placeholder={DEBUG_IMAGE} aria-describedby="pod-shell-help" onChange={(e) => setImage(e.target.value)} />
          </label>
        )}
        <button type="submit" disabled={starting}>
          {open ? "Open another" : "Open shell"}
        </button>
      </form>
      <p className="muted" id="pod-shell-help">
        {debug
          ? `A debug container runs ${image.trim() || DEBUG_IMAGE} beside ${container}, seeing its processes. Its files are under /proc/<pid>/root when the debug image runs as the same user as the app (Permission denied otherwise). It stops when you type exit (closing this page ends its shell only at the prompt), and stays listed in the pod until the pod is replaced.`
          : "bash if the container has it, else sh. An image with neither (distroless, scratch) needs a debug container."}{" "}
        Opening one is recorded in the audit log.
      </p>
      {open && (
        <Suspense fallback={<p className="muted">Loading the terminal…</p>}>
          <TerminalView
            key={open.n}
            label={`Terminal in ${pod.name}`}
            endLine={false}
            start={(size) => {
              setStarting(true);
              return startPodShell(project, stack, app, pod.name, {
                container: open.container,
                debug: open.debug,
                debug_image: open.image,
                ...size,
              }).finally(() => setStarting(false));
            }}
          />
        </Suspense>
      )}
    </section>
  );
}
