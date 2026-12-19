import { fireEvent } from "@testing-library/react";

/** Types what a dialog's "Type <name> to confirm" asks for (Confirm's typeToConfirm). */
export function typeToConfirm(dialog: HTMLElement): string {
  for (const label of Array.from(dialog.querySelectorAll("label[for]"))) {
    const m = /^Type (.+) to confirm$/.exec(label.textContent ?? "");
    const input = m && dialog.ownerDocument.getElementById(label.getAttribute("for") ?? "");
    if (m && input) {
      fireEvent.change(input, { target: { value: m[1] } });
      return m[1];
    }
  }
  throw new Error("no 'Type … to confirm' in this dialog");
}
