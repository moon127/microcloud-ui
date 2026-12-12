import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderAt } from "../../test/render";
import * as cc from "./api";
import MaintenancePage from "./MaintenancePage";
import demo from "./capacity.demo.json";
import health from "./health.demo.json";

const capacity = demo as cc.CephCareCapacity;
const status: cc.CephCareStatus = {
  command: "ceph",
  caps: "mon 'allow r' mgr 'allow command \"osd df\"'",
  keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: true, client: "client.mcui", problem: "" },
  client_version: "20.2.0 tentacle",
  mons: 3,
  connected: true,
  error: "",
  cluster: { fsid: "f-1", health: "HEALTH_WARN", versions: [] },
};
const clipboard = navigator.clipboard;

afterEach(() => {
  vi.restoreAllMocks();
  Object.defineProperty(navigator, "clipboard", { value: clipboard, configurable: true });
});

function mock(c: Partial<cc.CephCareCapacity> = {}) {
  vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
  vi.spyOn(cc, "fetchCephCareHealth").mockResolvedValue(health as cc.CephCareHealth);
  vi.spyOn(cc, "fetchCephCareCapacity").mockResolvedValue({ ...capacity, ...c });
}

describe("Ceph maintenance: suggestions", () => {
  it("lists them in order, each with why, what it changes, its commands and its undo", async () => {
    mock();
    renderAt(<MaintenancePage />);
    expect(await screen.findByRole("heading", { name: "Suggestions" })).toBeInTheDocument();
    const titles = screen.getAllByRole("heading", { level: 4 }).map((h) => h.textContent);
    expect(titles.slice(0, 2)).toEqual(["Turn the balancer off, to move PGs by hand", "Move 3 of lxd_remote's PGs from osd.2 to osd.3 on node-2"]);
    const move = screen.getByRole("article", { name: /Move 3 of lxd_remote/ });
    expect(within(move).getByText(/What it changes:/).closest("p")).toHaveTextContent(/osd\.2 from 82\.0% to about/);
    expect(within(move).getByText("Turn the balancer off first (the suggestion above)", { exact: false })).toBeInTheDocument();
    expect(within(move).getByText("sudo microceph.ceph pg stat").tagName).toBe("CODE");
    const cmds = within(move).getByLabelText(/^Commands: Move/);
    expect(cmds.textContent?.split("\n")).toHaveLength(3);
    expect(cmds).toHaveTextContent(/sudo microceph\.ceph osd pg-upmap-items 1\.\w+ 2 3/);
    expect(within(move).getByLabelText(/^Undo: Move/)).toHaveTextContent(/osd rm-pg-upmap-items/);
    const spare = screen.getByRole("article", { name: /spare space/ });
    expect(within(spare).queryByText("Undo")).toBeNull(); // adding a disk has no one-line undo
  });

  it("copies the commands, or says why it can't", async () => {
    mock();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderAt(<MaintenancePage />);
    const pause = await screen.findByRole("article", { name: /Turn the balancer off/ });
    const copyIt = () => within(pause).getByRole("button", { name: "Copy Commands: Turn the balancer off, to move PGs by hand" });
    await act(async () => fireEvent.click(copyIt()));
    expect(writeText).toHaveBeenCalledWith("sudo microceph.ceph balancer off"); // no newline: nothing runs on paste
    expect(within(pause).getByText("Copied.")).toBeInTheDocument();
    writeText.mockRejectedValue(new Error("denied"));
    await act(async () => fireEvent.click(copyIt()));
    expect(within(pause).getByText(/Couldn't copy/)).toBeInTheDocument();
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
    await act(async () => fireEvent.click(copyIt()));
    expect(within(pause).getByText(/isn't on https/)).toBeInTheDocument();
    expect(within(pause).getByRole("button", { name: /^Copy Undo: Turn the balancer off/ })).toBeInTheDocument();
  });

  it("says nothing when there's nothing to suggest", async () => {
    mock({ suggestions: [] });
    renderAt(<MaintenancePage />);
    expect(await screen.findByRole("heading", { name: "Space and balance" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Suggestions" })).toBeNull();
  });
});
