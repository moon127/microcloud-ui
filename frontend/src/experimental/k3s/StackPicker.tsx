import { useState } from "react";

export const STACK_NAME = "[a-z]([a-z0-9\\-]{0,61}[a-z0-9])?";
const NEW = "\u0000new";

/** A stack: one of the cluster's, chosen from a list, or a new one named here (K5c part 3:
 * a typed box with suggestions looked like a plain text box). */
export default function StackPicker({
  stacks,
  value,
  onChange,
  label = "Stack",
}: {
  stacks: string[];
  value: string;
  onChange: (stack: string) => void;
  label?: string;
}) {
  // new unless it's one of the cluster's; the list loads after the first render, so it
  // is looked at again when it arrives (review)
  const [typing, setTyping] = useState(!stacks.includes(value));
  // only when the list changes: a name being typed stays in the box
  const known = stacks.join("\n");
  const [seen, setSeen] = useState(known);
  if (seen !== known) {
    setSeen(known);
    if (stacks.includes(value)) setTyping(false);
  }
  const isNew = typing || !stacks.includes(value);
  return (
    <>
      <label className="field">
        {label}
        <select
          value={isNew ? NEW : value}
          onChange={(e) => {
            if (e.target.value === NEW) {
              setTyping(true);
              onChange("");
            } else {
              setTyping(false);
              onChange(e.target.value);
            }
          }}
        >
          {stacks.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
          <option value={NEW}>New stack…</option>
        </select>
      </label>
      {isNew && (
        <label className="field">
          New stack&apos;s name
          <input value={value} pattern={STACK_NAME} maxLength={63} required onChange={(e) => onChange(e.target.value)} />
          {stacks.includes(value) && <span className="muted"> {value} exists already: it&apos;s that stack.</span>}
        </label>
      )}
    </>
  );
}
