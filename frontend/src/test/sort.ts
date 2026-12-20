import { fireEvent, within } from "@testing-library/react";
import { expect } from "vitest";

/** Sorts a table by each of its columns in turn, both ways (D115 U3.12): the header says
 *  so, and where the column has two real values, the first row changes (review). */
export function sortEach(table: HTMLElement) {
  const column = (th: HTMLElement) => {
    const i = Array.from(th.parentElement!.children).indexOf(th);
    return Array.from(table.querySelectorAll("tbody tr")).map((r) => r.children[i]?.textContent ?? "");
  };
  for (const b of within(table).getAllByRole("button").filter((e) => e.classList.contains("sort"))) {
    const th = b.closest("th")!;
    fireEvent.click(b);
    expect(th).toHaveAttribute("aria-sort", "ascending");
    const up = column(th);
    fireEvent.click(b);
    expect(th).toHaveAttribute("aria-sort", "descending");
    const down = column(th);
    // blanks ("–") stay last either way, so only columns with two real values must flip
    if (new Set(up.filter((v) => v && v !== "–")).size > 1) expect(down[0], `sorting by ${b.textContent}`).not.toBe(up[0]);
  }
}
