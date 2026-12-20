/// <reference types="node" />
import { readFileSync } from "node:fs";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import Confirm from "./Confirm";
import { instanceLevel, memberLevel, resourceLevel } from "./statusLevel";
import { InstanceLink } from "./links";
import ProjectScope from "./ProjectScope";
import { StateBadge } from "./pages/replication/ProjectStatus";
import type { ProjectReplication } from "./api";
import * as api from "./api";
import DocLink from "./DocLink";
import { docsRef, resetInstanceName } from "./serverInfo";
import SeeAlso from "./SeeAlso";
import Status from "./Status";
import { renderAt, session } from "./test/render";

describe("one look for things that mean the same (D115 U4.23)", () => {
  it("shows a state as a dot and its word, the dot hidden from screen readers", () => {
    const { container } = render(<Status level="off">Stopped</Status>);
    expect(container.firstElementChild).toHaveClass("status", "off");
    expect(container.querySelector(".dot")).toHaveAttribute("aria-hidden", "true");
    expect(container).toHaveTextContent("Stopped");
    expect(["Running", "Ready", "Thawed", "Error", "Frozen", "Starting", "Stopping", "Stopped"].map(instanceLevel)).toEqual([
      "ok",
      "ok",
      "ok",
      "critical",
      "warning",
      "warning",
      "warning",
      "off",
    ]);
  });

  it("maps members', networks' and pools' states the same way (D115, deferred)", () => {
    // Blocked: waiting on a rolling upgrade, and Unknown: LXD couldn't tell; both worth a look, not red (review)
    expect(["Online", "Evacuated", "Blocked", "Unknown", "Offline", "Joining"].map(memberLevel)).toEqual(["ok", "warning", "warning", "warning", "critical", "off"]);
    expect(["Created", "Pending", "Unknown", "Errored", "Unavailable", undefined, ""].map(resourceLevel)).toEqual([
      "ok",
      "warning",
      "warning",
      "critical",
      "critical",
      "off",
      "off",
    ]);
  });

  it("closes a dialog whose changes apply at once with one Close, no Cancel", () => {
    const close = vi.fn();
    render(<Confirm title="Projects for pat" closeOnly onCancel={close} />);
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(screen.getByRole("button", { name: "Close" })).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("gives an instance's bare name where a Project column says the project", () => {
    render(
      <MemoryRouter>
        <InstanceLink project="web" name="db" bare />
        <InstanceLink project="web" name="cache" />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "db" })).toHaveAttribute("href", "/instances/web/db");
    expect(screen.getByRole("link", { name: "web/cache" })).toBeInTheDocument();
  });

  it("badges every disaster-recovery state, the good one too, and only that one green", () => {
    const states = ["ok", "none", "failing", "never", "unprotected", "manual", "standby", "unread"];
    for (const state of states) {
      const { container, unmount } = render(<StateBadge p={{ state, late: null } as unknown as ProjectReplication} />);
      expect(container.firstElementChild).toHaveClass("badge");
      expect(container.firstElementChild!.classList.contains("ok")).toBe(state === "ok");
      unmount();
    }
  });

  it("says the same about project scope on every per-project page", () => {
    const a = renderAt(<ProjectScope />);
    expect(screen.getByText(/this page is kept per project/)).toHaveTextContent("Showing default only: this page is kept per project. Choose another under Project at the top.");
    a.unmount();
    // a project chosen at the top: nothing to say
    localStorage.setItem("mcui.project", "web");
    renderAt(<ProjectScope />);
    expect(screen.queryByText(/Kept per project/)).toBeNull();
    localStorage.removeItem("mcui.project");
  });

  it("styles a link that acts as a button as one, and selects as fields", () => {
    const css = readFileSync("src/index.css", "utf8");
    expect(css).toMatch(/^a\.button \{[^}]*border: 1px solid var\(--line\)/m);
    expect(css).toMatch(/^\.field > select \{ justify-self: start;/m);
    expect(css).toMatch(/^select \{[^}]*border: 1px solid var\(--field-border\)/m);
  });

  it("says what it shows when the project chosen at the top isn't one the user has (review)", () => {
    localStorage.setItem("mcui.project", "gone");
    renderAt(<ProjectScope />, { s: session({ user: { username: "pat", role: "project", grants: { web: "viewer" } } }) });
    expect(screen.getByText(/this page is kept per project/)).toHaveTextContent("Showing web only");
    localStorage.removeItem("mcui.project");
  });

  it("puts the focus where a Close-only dialog's child asks, not on Close", () => {
    render(
      <Confirm title="Code" closeOnly onCancel={() => {}}>
        <textarea aria-label="Link code" autoFocus readOnly value="abc" />
      </Confirm>,
    );
    expect(screen.getByRole("textbox", { name: "Link code" })).toHaveFocus();
  });

  it("puts pages that go with this one on a See also line, not among the buttons", () => {
    const { container } = render(
      <MemoryRouter>
        <SeeAlso links={[{ to: "/a", label: "A" }, { to: "/b", label: "B" }]} />
        <SeeAlso links={[]} />
      </MemoryRouter>,
    );
    expect(container.querySelectorAll(".see-also")).toHaveLength(1);
    expect(container.querySelector(".see-also")).toHaveTextContent("See also: A · B");
  });

  it("links the running version's guide online, in a new tab, and says so (D115 docs review)", async () => {
    // a release links its own tag; a development build, or before the server says, main
    expect([docsRef("0.9.0"), docsRef("0.8.1.dev0"), docsRef("")]).toEqual(["v0.9.0", "main", "main"]);
    resetInstanceName();
    vi.spyOn(api, "fetchHealth").mockResolvedValue({ version: "0.9.0", name: "microcloud-ui" } as api.Health);
    render(<DocLink page="HOST-METRICS.md">Host metrics</DocLink>);
    const a = screen.getByRole("link", { name: "Host metrics (opens in a new tab)" });
    await waitFor(() => expect(a).toHaveAttribute("href", "https://github.com/moon127/microcloud-ui/blob/v0.9.0/docs/HOST-METRICS.md"));
    expect(a).toHaveAttribute("target", "_blank");
    expect(a).toHaveAttribute("rel", "noreferrer");
    resetInstanceName();
  });
});
