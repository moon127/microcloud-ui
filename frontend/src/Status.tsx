import type { ReactNode } from "react";

/** One look for a state across the app (D115 U4.23): a dot in its colour and the word, so
 *  "Stopped" doesn't read like "Running" and nothing rests on colour alone. */
export type StatusLevel = "ok" | "warning" | "critical" | "off";

export default function Status({ level, children }: { level: StatusLevel; children: ReactNode }) {
  return (
    <span className={`status ${level}`}>
      <span className="dot" aria-hidden="true" />
      {children}
    </span>
  );
}
