import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import More from "./More";
import RestrictedHelp from "./RestrictedHelp";
import Restrictions from "./pages/manage/Restrictions";

describe("less text per visit (D115 U4.22)", () => {
  it("shows one line and keeps the rest behind its label", () => {
    const { container } = render(
      <More lead="The short of it." label="Why?">
        <p>The long of it.</p>
      </More>,
    );
    expect(screen.getByText("The short of it.")).toBeVisible();
    const details = container.querySelector("details")!;
    expect(details.open).toBe(false);
    fireEvent.click(screen.getByText("Why?"));
    expect(details.open).toBe(true);
    expect(screen.getByText("The long of it.")).toBeInTheDocument();
  });

  it("can be the detail alone, with no line before it", () => {
    const { container } = render(
      <More>
        <p>Columns.</p>
      </More>,
    );
    expect(container.querySelector("p.muted")).toBeNull();
    expect(screen.getByText("More")).toBeInTheDocument();
  });

  it("explains a restricted project in one place, with what wants one", () => {
    const { container } = render(<RestrictedHelp />);
    expect(screen.getByText("What's a restricted project?")).toBeInTheDocument();
    const text = container.textContent ?? "";
    for (const part of ["refuses, by default", "can be allowed again", "Snapshots and backups", "Project operator or admin", "Kubernetes", "of its own", "Disaster recovery"])
      expect(text).toContain(part);
  });

  it("names what each More is about, so several on a page differ (review)", () => {
    render(
      <More about="address pools">
        <p>x</p>
      </More>,
    );
    expect(screen.getByText("More").closest("summary")).toHaveTextContent("More about address pools");
  });
});

describe("a project's restrictions (D115 U4.22)", () => {
  it("shows the common ones and folds the rest under Advanced, open when one of those is set", () => {
    const a = render(<Restrictions config={{ restricted: "true" }} onChange={() => {}} disabled={false} />);
    expect(screen.getByRole("combobox", { name: "Snapshots" })).toBeVisible();
    const advanced = a.container.querySelector("details.advanced") as HTMLDetailsElement;
    expect(advanced.open).toBe(false);
    expect(advanced).toContainElement(screen.getByRole("combobox", { name: "GPU devices" }));
    expect(advanced).not.toContainElement(screen.getByRole("combobox", { name: "Backups" }));
    expect(screen.getByText(/Advanced: what may reach the host \(\d+ more\)/)).toBeInTheDocument();
    a.unmount();
    const b = render(<Restrictions config={{ restricted: "true", "restricted.devices.gpu": "allow" }} onChange={() => {}} disabled={false} />);
    expect((b.container.querySelector("details.advanced") as HTMLDetailsElement).open).toBe(true);
    expect(screen.getByText(/, 1 set\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByText(/Advanced: what may reach the host/));
    expect((b.container.querySelector("details.advanced") as HTMLDetailsElement).open).toBe(false);
    b.unmount();
    // one set later (the YAML below) opens it; LXD's default written out doesn't count (review)
    const c = render(<Restrictions config={{ restricted: "true", "restricted.devices.gpu": "block" }} onChange={() => {}} disabled={false} />);
    const fold = () => c.container.querySelector("details.advanced") as HTMLDetailsElement;
    expect(fold().open).toBe(false);
    c.rerender(<Restrictions config={{ restricted: "true", "restricted.devices.usb": "allow" }} onChange={() => {}} disabled={false} />);
    expect(fold().open).toBe(true);
  });

  it("links the guide's section on preparing a project when a choice reaches the host (D115 docs review)", () => {
    render(<Restrictions config={{ restricted: "true", "restricted.containers.nesting": "allow" }} onChange={() => {}} disabled={false} />);
    expect(screen.getByRole("link", { name: /^Preparing a project/ })).toHaveAttribute("href", expect.stringMatching(/\/docs\/USERS\.md#preparing-a-project$/));
  });
});
