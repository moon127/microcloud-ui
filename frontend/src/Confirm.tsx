import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useModal } from "./modal";

interface Props {
  title: string;
  children?: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  /** e.g. while a field in it isn't valid */
  confirmDisabled?: boolean;
  /** For the few actions that are hard to undo across the cluster (D115, U1.4): the
   *  confirm button waits until this is typed exactly. */
  typeToConfirm?: string;
  onConfirm: () => void;
  onCancel: () => void;
}

/** A small modal confirmation: focus starts on Cancel and stays inside; Escape cancels from
 *  anywhere; focus goes back where it was afterwards (D115 U4.20). */
export default function Confirm({ title, children, confirmLabel, danger, confirmDisabled, typeToConfirm, onConfirm, onCancel }: Props) {
  const cancel = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  useModal(box, onCancel);
  const [typed, setTyped] = useState("");
  const typedId = useId();
  const typedOk = !typeToConfirm || typed === typeToConfirm;
  useEffect(() => cancel.current?.focus(), []);
  return (
    <div className="backdrop">
      <div ref={box} role="dialog" aria-modal="true" aria-label={title} className="dialog">
        <h2>{title}</h2>
        {children}
        {typeToConfirm && (
          <p>
            <label htmlFor={typedId}>
              Type <strong>{typeToConfirm}</strong> to confirm
            </label>
            <br />
            <input
              id={typedId}
              value={typed}
              autoComplete="off"
              spellCheck={false}
              onChange={(e) => setTyped(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && typedOk && !confirmDisabled) onConfirm();
              }}
            />
          </p>
        )}
        <div className="dialog-buttons">
          <button type="button" ref={cancel} onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className={danger ? "danger" : "primary"} disabled={confirmDisabled || !typedOk} onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
