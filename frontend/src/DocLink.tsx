import type { ReactNode } from "react";
import { useDocsBase } from "./serverInfo";

/** A link to a page of the user guide (``page`` as in docs/, e.g. "HOST-METRICS.md" or
 *  "USERS.md#preparing-a-project"), online at the running version's tag: the app ships
 *  without its docs, so a path such as docs/HOST-METRICS.md meant nothing to someone who
 *  installed it (D115 docs review). It opens in a new tab, and says so. */
export default function DocLink({ page, children }: { page: string; children: ReactNode }) {
  const base = useDocsBase();
  return (
    <a href={base + page} target="_blank" rel="noreferrer">
      {children}{" "}
      <span className="visually-hidden">(opens in a new tab)</span>
    </a>
  );
}
