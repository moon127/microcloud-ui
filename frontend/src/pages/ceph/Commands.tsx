import { useState } from "react";

/** Commands to copy. The clipboard is only there on https (or localhost): say so. */
export default function Commands({ lines, label }: { lines: string[]; label: string }) {
  const [said, setSaid] = useState("");
  const copy = () => {
    setSaid(""); // so a second copy is announced again
    if (!navigator.clipboard) return setSaid("Can't copy here (the page isn't on https): select the text instead.");
    // no newline at the end: nothing runs on paste until you press Enter (review)
    navigator.clipboard.writeText(lines.join("\n")).then(
      () => setSaid("Copied."),
      () => setSaid("Couldn't copy: select the text instead."),
    );
  };
  return (
    <div role="group" aria-label={label}>
      <pre className="log">{lines.join("\n")}</pre>
      <button type="button" onClick={copy} aria-label={`Copy ${label}`}>
        Copy
      </button>{" "}
      <span role="status" className="muted">
        {said}
      </span>
    </div>
  );
}
