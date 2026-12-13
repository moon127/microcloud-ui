import { FitAddon } from "@xterm/addon-fit";
import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { streamUrl, type StreamStart } from "../../api";

interface Props {
  /** Start the LXD session for the given terminal size. */
  start: (size: { cols: number; rows: number }) => Promise<StreamStart>;
  label: string;
  /** write "[session ended]" when it closes (off where the server says how it ended) */
  endLine?: boolean;
}

type Status = "connecting" | "connected" | "ended" | "failed";

/** An xterm.js terminal attached to an exec or text-console stream. */
export default function TerminalView({ start, label, endLine = true }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<Status>("connecting");
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  // the latest ``start``, without reconnecting when the parent re-renders
  const begin = useEffectEvent(start);
  const reconnect = () => {
    setStatus("connecting");
    setError(null);
    setAttempt((a) => a + 1);
  };

  useEffect(() => {
    const el = box.current!;
    const term = new Terminal({ cursorBlink: true, convertEol: false, fontSize: 13 });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(el);
    fit.fit();
    let ws: WebSocket | null = null;
    let closed = false;
    const encoder = new TextEncoder();

    begin({ cols: term.cols, rows: term.rows })
      .then((s) => {
        if (closed) return;
        ws = new WebSocket(streamUrl(s.id));
        ws.binaryType = "arraybuffer";
        ws.onopen = () => setStatus("connected");
        // binaryType is arraybuffer, so anything that isn't text is binary output
        ws.onmessage = (m) => term.write(typeof m.data === "string" ? m.data : new Uint8Array(m.data as ArrayBuffer));
        ws.onclose = (e) => {
          if (closed) return;
          setStatus("ended");
          // the server's own reason (4xxx): refused, no longer allowed, the cluster down
          setError(e.code >= 4000 && e.code < 5000 && e.reason ? e.reason : null);
          if (endLine) term.write("\r\n\x1b[2m[session ended]\x1b[0m\r\n");
        };
        term.onData((d) => ws?.readyState === WebSocket.OPEN && ws.send(encoder.encode(d)));
        term.onResize(({ cols, rows }) => {
          if (ws?.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ command: "window-resize", args: { width: String(cols), height: String(rows) } }));
          }
        });
        term.focus();
      })
      .catch((e: unknown) => {
        if (closed) return;
        setStatus("failed");
        setError(e instanceof Error ? e.message : String(e));
      });

    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => fit.fit());
    ro?.observe(el);
    return () => {
      closed = true;
      ro?.disconnect();
      ws?.close();
      term.dispose();
    };
  }, [attempt, endLine]);

  return (
    <section aria-label={label} className="terminal">
      <p className="muted" role="status">
        {status === "connecting" && "Connecting…"}
        {status === "connected" && "Connected."}
        {status === "ended" && (error ? `Session ended: ${error}.` : "Session ended.")}
        {status === "failed" && `Could not start: ${error}`}{" "}
        {(status === "ended" || status === "failed") && (
          <button type="button" onClick={reconnect}>
            Reconnect
          </button>
        )}
      </p>
      <div ref={box} className="xterm-box" data-testid="terminal" />
    </section>
  );
}
