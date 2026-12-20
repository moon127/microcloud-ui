import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { Route, Routes, useLocation } from "react-router";
import * as api from "./api";
import { match, type Target } from "./jump";
import Layout from "./Layout";
import { renderAt, session } from "./test/render";

afterEach(() => vi.restoreAllMocks());

function Where() {
  const { pathname } = useLocation();
  return <p>at {pathname}</p>;
}

const layout = (s = session()) =>
  renderAt(
    <Routes>
      <Route element={<Layout />}>
        <Route path="*" element={<Where />} />
      </Route>
    </Routes>,
    { url: "/", s },
  );

const inst = (project: string, name: string): api.Instance => ({
  project,
  name,
  type: "container",
  status: "Running",
  location: "m1",
  description: "",
  nics: {},
});

describe("match (D115 U3.18)", () => {
  const t = (label: string, kind = "Page"): Target => ({ to: `/${label}`, label, kind });
  it("puts names starting with the text first, then ones containing it, and caps the list", () => {
    const all = [t("web-db", "Instance in web"), t("Networks"), t("db1", "Instance in lab"), t("Instances")];
    expect(match(all, "db").map((x) => x.label)).toEqual(["db1", "web-db"]);
    expect(match(all, " INST ").map((x) => x.label)).toEqual(["Instances", "web-db", "db1"]); // "Instance in …" matches by kind
    expect(match(all, "").map((x) => x.label)).toEqual(["Networks", "Instances"]); // only pages to start with
    expect(match(Array.from({ length: 30 }, (_, i) => t(`n${i}`)), "n")).toHaveLength(12);
    // every menu page with nothing typed, however many (review)
    expect(match(Array.from({ length: 20 }, (_, i) => t(`p${i}`)), "")).toHaveLength(20);
  });
});

describe("the jump box (D115 U3.18)", () => {
  it("opens with Ctrl+K, finds an instance and goes there with the keyboard", async () => {
    vi.spyOn(api, "fetchInstances").mockResolvedValue([inst("web", "db1"), inst("lab", "db2")]);
    vi.spyOn(api, "fetchProjects").mockResolvedValue([{ name: "web", description: "", config: {}, used_by: [] }]);
    const members = vi.spyOn(api, "fetchMembers").mockResolvedValue([]);
    layout();
    const opener = screen.getByRole("button", { name: /Go to/ });
    opener.focus();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const box = screen.getByRole("combobox", { name: /^Go to:/ });
    expect(box).toHaveFocus();
    // the pages first
    expect(within(screen.getByRole("listbox")).getAllByRole("option")[0]).toHaveTextContent("Overview Page");
    fireEvent.change(box, { target: { value: "db" } });
    await waitFor(() => expect(within(screen.getByRole("listbox")).getAllByRole("option")).toHaveLength(2));
    expect(within(screen.getByRole("listbox")).getAllByRole("option")[0]).toHaveAttribute("aria-selected", "true");
    expect(box).toHaveAttribute("aria-activedescendant", within(screen.getByRole("listbox")).getAllByRole("option")[0].id);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "ArrowDown" }); // stops at the last
    fireEvent.keyDown(box, { key: "ArrowUp" });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(within(screen.getByRole("listbox")).getAllByRole("option")[1]).toHaveTextContent("db2 Instance in lab");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(screen.getByText("at /instances/lab/db2")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(opener).toHaveFocus(); // focus goes back where it was
    expect(members).toHaveBeenCalled(); // a cluster role sees members
  });

  it("opens from the header with a click, picks a project, says when nothing matches, and closes on Escape", async () => {
    vi.spyOn(api, "fetchInstances").mockRejectedValue(new Error("down"));
    vi.spyOn(api, "fetchProjects").mockResolvedValue([{ name: "lab", description: "", config: {}, used_by: [] }]);
    const members = vi.spyOn(api, "fetchMembers").mockResolvedValue([]);
    layout(session({ user: { username: "pat", role: "project", grants: {} } }));
    fireEvent.click(screen.getByRole("button", { name: /Go to/ }));
    expect(await screen.findByText(/Some names couldn't be loaded: down/)).toBeInTheDocument();
    expect(members).not.toHaveBeenCalled(); // a project user can't read the members
    fireEvent.change(screen.getByRole("combobox", { name: /^Go to:/ }), { target: { value: "zzz" } });
    expect(screen.getByRole("status")).toHaveTextContent("Nothing matches “zzz”."); // read out (review)
    fireEvent.keyDown(screen.getByRole("combobox", { name: /^Go to:/ }), { key: "Enter" }); // nothing to go to
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: /^Go to:/ }), { target: { value: "lab" } });
    await waitFor(() => expect(within(screen.getByRole("listbox")).getByRole("option", { name: /lab/ })).toBeInTheDocument());
    fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: /lab/ }));
    expect(screen.getByText("at /projects/lab")).toBeInTheDocument();
    fireEvent.keyDown(window, { code: "KeyK", key: "л", ctrlKey: true }); // another layout's letter in K's place
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Tab" }); // Tab stays in the box
    fireEvent.keyDown(screen.getByRole("combobox", { name: /^Go to:/ }), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    // other keys, and a click on the box itself, do nothing; a click outside closes it
    fireEvent.keyDown(window, { key: "k", ctrlKey: true, shiftKey: true });
    fireEvent.keyDown(window, { key: "j", ctrlKey: true });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.click(screen.getByRole("dialog"));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("dialog").parentElement!);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("the jump box's shortcut, with the review's cases (D115 U3.18)", () => {
  const quiet = () => {
    vi.spyOn(api, "fetchInstances").mockResolvedValue([]);
    vi.spyOn(api, "fetchProjects").mockResolvedValue([]);
    vi.spyOn(api, "fetchMembers").mockResolvedValue([]);
  };

  it("pressed twice, then closed, focus still goes back; Escape from the list closes it; the match count is read out", async () => {
    quiet();
    layout();
    const opener = screen.getByRole("button", { name: /Go to/ });
    opener.focus();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    const again = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true, cancelable: true });
    window.dispatchEvent(again);
    expect(again.defaultPrevented).toBe(true); // the browser's own Ctrl+K doesn't take it
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    fireEvent.change(screen.getByRole("combobox", { name: /^Go to:/ }), { target: { value: "set" } });
    expect(screen.getByRole("status")).toHaveTextContent("1 match");
    fireEvent.keyDown(screen.getByRole("listbox"), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(opener).toHaveFocus();
  });

  it("keeps the highlighted match in sight", async () => {
    quiet();
    // as in a browser now, it returns a promise: not to be mistaken for the effect's cleanup
    const seen = vi.fn(() => Promise.resolve());
    const before = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = seen;
    onTestFinished(() => {
      Element.prototype.scrollIntoView = before;
    });
    layout();
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    fireEvent.keyDown(screen.getByRole("combobox", { name: /^Go to:/ }), { key: "ArrowDown" });
    const second = within(screen.getByRole("listbox")).getAllByRole("option")[1];
    expect(seen.mock.contexts.at(-1)).toBe(second);
    fireEvent.keyDown(screen.getByRole("combobox", { name: /^Go to:/ }), { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull(); // closing it didn't throw
  });

  it("doesn't open over another dialog, for a key already taken, or while composing", () => {
    quiet();
    layout();
    const other = document.createElement("div");
    other.setAttribute("aria-modal", "true");
    document.body.append(other);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(screen.queryByRole("combobox", { name: /^Go to:/ })).toBeNull();
    other.remove();
    // the VGA console sends Ctrl+K to the VM, and says so by preventing the default
    const taken = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true, cancelable: true });
    taken.preventDefault();
    window.dispatchEvent(taken);
    fireEvent.keyDown(window, { key: "k", ctrlKey: true, isComposing: true });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("is ⌘K on a Mac, leaving Ctrl+K to text fields there", () => {
    quiet();
    vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)");
    layout();
    expect(screen.getByRole("button", { name: /Go to/ })).toHaveAttribute("aria-keyshortcuts", "Meta+K");
    expect(screen.getByRole("button", { name: /Go to/ })).toHaveTextContent("⌘K");
    const ctrl = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true, cancelable: true });
    window.dispatchEvent(ctrl);
    expect(ctrl.defaultPrevented).toBe(false);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(screen.getByRole("dialog", { name: "Go to" })).toBeInTheDocument();
  });
});
