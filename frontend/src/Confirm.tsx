import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useModal } from "./modal";

interface Base {
  title: string;
  children?: ReactNode;
  danger?: boolean;
  /** e.g. while a field in it isn't valid */
  confirmDisabled?: boolean;
  /** For the few actions that are hard to undo across the cluster (D115, U1.4): the
   *  confirm button waits until this is typed exactly. */
  typeToConfirm?: string;
  onCancel: () => void;
}
// a dialog that confirms something, or (closeOnly) one whose changes apply as they're made:
// a single Close button, no Cancel and nothing to confirm (D115 U4.23)
type Props = Base & ({ closeOnly?: false; confirmLabel: string; onConfirm: () => void } | { closeOnly: true; confirmLabel?: never; onConfirm?: never });

/** A small modal confirmation: focus starts on Cancel and stays inside; Escape cancels from
 *  anywhere; focus goes back where it was afterwards (D115 U4.20). */
export default function Confirm({ title, children, confirmLabel, danger, confirmDisabled, typeToConfirm, onConfirm, onCancel, closeOnly }: Props) {
  const confirm = () => onConfirm?.();
  const cancel = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  useModal(box, onCancel);
  const [typed, setTyped] = useState("");
  const typedId = useId();
  const typedOk = !typeToConfirm || typed === typeToConfirm;
  // Cancel (or Close) first, unless something inside asked for the focus itself (autoFocus):
  // the link code, read out and selected, not the button that loses it (review)
  useEffect(() => {
    if (!box.current?.contains(document.activeElement)) cancel.current?.focus();
  }, []);
  // outside #root, which is inert while a dialog is open (D115)
  return createPortal(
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
                if (e.key === "Enter" && typedOk && !confirmDisabled) confirm();
              }}
            />
          </p>
        )}
        <div className="dialog-buttons">
          {closeOnly ? (
            <button type="button" ref={cancel} onClick={onCancel}>
              Close
            </button>
          ) : (
            <>
              <button type="button" ref={cancel} onClick={onCancel}>
                Cancel
              </button>
              <button type="button" className={danger ? "danger" : "primary"} disabled={confirmDisabled || !typedOk} onClick={confirm}>
                {confirmLabel}
              </button>
            </>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
