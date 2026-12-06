import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import StackPicker from "./StackPicker";

function Host({ stacks, start }: { stacks: string[]; start: string }) {
  const [v, setV] = useState(start);
  return <StackPicker stacks={stacks} value={v} onChange={setV} />;
}

describe("StackPicker (K5c part 3)", () => {
  it("shows the stack chosen once the list arrives late, and says a typed name exists (review)", () => {
    const view = render(<Host stacks={[]} start="media" />);
    expect(screen.getByLabelText("New stack's name")).toHaveValue("media"); // no list yet
    view.rerender(<Host stacks={["media", "tv"]} start="media" />);
    expect(screen.getByLabelText("Stack")).toHaveValue("media");
    expect(screen.queryByLabelText("New stack's name")).toBeNull();
    fireEvent.change(screen.getByLabelText("Stack"), { target: { value: "\u0000new" } });
    const box = screen.getByLabelText(/New stack's name/);
    expect(box).toHaveValue("");
    fireEvent.change(box, { target: { value: "tv" } });
    expect(screen.getByLabelText(/New stack's name/)).toHaveValue("tv"); // still typing
    expect(screen.getByText(/tv exists already: it's that stack/)).toBeInTheDocument();
  });
});
