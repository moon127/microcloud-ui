import { act, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api";
import { renderAt, session } from "../../test/render";
import * as cc from "./api";
import MaintenancePage from "./MaintenancePage";
import demo from "./capacity.demo.json";
import health from "./health.demo.json";

const capacity = demo as cc.CephCareCapacity;
const status: cc.CephCareStatus = {
  command: "ceph",
  caps: "mon 'allow r'",
  keyring: { path: "/etc/mcui/ceph/mcui.keyring", ok: true, client: "client.mcui", problem: "" },
  client_version: "20.2.0 tentacle",
  mons: 3,
  connected: true,
  error: "",
  cluster: { fsid: "f-1", health: "HEALTH_WARN", versions: [] },
};
const KEY = { path: "/etc/mcui/ceph/mcui-act.keyring", ok: true, client: "client.mcui-act", problem: "" };
const ran = (over: Partial<cc.CephAction> = {}): cc.CephAction => ({
  id: 7,
  at: 1_800_000_000,
  username: "alice",
  kind: "move-pgs",
  title: "Move 3 of lxd_remote's PGs from osd.2 to osd.3 on node-2",
  commands: ["sudo microceph.ceph osd pg-upmap-items 1.0 2 3"],
  undo: ["sudo microceph.ceph osd rm-pg-upmap-items 1.0"],
  results: [{ line: "sudo microceph.ceph osd pg-upmap-items 1.0 2 3", ok: true, said: "set 1.0 pg_upmap_items mapping to [2->3]" }],
  ok: true,
  undone_at: null,
  undone_by: null,
  undo_results: null,
  ...over,
});

afterEach(() => vi.restoreAllMocks());

function mock(actions: Partial<cc.CephCareActions> = {}) {
  vi.spyOn(cc, "fetchCephCareStatus").mockResolvedValue(status);
  vi.spyOn(cc, "fetchCephCareHealth").mockResolvedValue(health as cc.CephCareHealth);
  const cap = vi.spyOn(cc, "fetchCephCareCapacity").mockResolvedValue(capacity);
  const list = vi.spyOn(cc, "fetchCephCareActions").mockResolvedValue({ key: KEY, caps: "mon 'allow r, allow command \"osd pg-upmap-items\"'", history: [], ...actions });
  return { cap, list };
}

const card = (name: RegExp) => screen.getByRole("article", { name });

describe("Ceph maintenance: actions", () => {
  it("runs a suggestion after a confirmation that shows its commands", async () => {
    const { cap } = mock();
    const run = vi.spyOn(cc, "runCephCareAction").mockResolvedValue(ran());
    renderAt(<MaintenancePage />);
    await screen.findByText(/On: cluster admins can run a suggestion/);
    // the balancer is on in the demo: moves can't run yet (it would remove them)
    expect(within(card(/Move 3 of lxd_remote/)).queryByRole("button", { name: /Run it/ })).toBeNull();
    const pause = card(/Turn the balancer off/);
    fireEvent.click(within(pause).getByRole("button", { name: "Run it from here…" }));
    const dialog = screen.getByRole("dialog", { name: /Run: Turn the balancer off/ });
    expect(within(dialog).getByText("sudo microceph.ceph balancer off")).toBeInTheDocument();
    expect(within(dialog).getByText(/still gives exactly this suggestion, every placement group is/)).toBeInTheDocument();
    const before = cap.mock.calls.length;
    run.mockResolvedValue(ran({ kind: "balancer-pause", title: "Turn the balancer off, to move PGs by hand" }));
    await act(async () => fireEvent.click(within(dialog).getByRole("button", { name: "Run it" })));
    expect(run).toHaveBeenCalledWith(capacity.suggestions.find((s) => s.kind === "balancer-pause")!.id);
    // the words follow the action: a pause stops data moving (review)
    expect(screen.getByText(/: done\. The balancer stops moving data/)).toHaveAttribute("role", "status");
    expect(cap.mock.calls.length).toBeGreaterThan(before); // asked again
    // by hand only: no Run button
    expect(within(card(/spare space/)).queryByRole("button", { name: /Run it/ })).toBeNull();
  });

  it("says why it didn't run, or where it stopped", async () => {
    mock();
    const run = vi.spyOn(cc, "runCephCareAction").mockRejectedValue(new ApiError(409, "not every placement group is active+clean (3 backfilling): wait until it is"));
    renderAt(<MaintenancePage />);
    await screen.findByText(/On: cluster admins/);
    fireEvent.click(within(card(/Turn the balancer off/)).getByRole("button", { name: "Run it from here…" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Run it" })));
    expect(screen.getByRole("alert")).toHaveTextContent(/: not every placement group is active\+clean/);
    run.mockResolvedValue(ran({ ok: false, results: [{ line: "sudo microceph.ceph balancer off", ok: false, said: "Error EACCES: access denied" }] }));
    fireEvent.click(within(card(/Turn the balancer off/)).getByRole("button", { name: "Run it from here…" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Run it" })));
    expect(screen.getByText(/stopped: sudo microceph\.ceph balancer off said Error EACCES/)).toBeInTheDocument();
    // cancelling runs nothing
    run.mockClear();
    fireEvent.click(within(card(/Turn the balancer off/)).getByRole("button", { name: "Run it from here…" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(run).not.toHaveBeenCalled();
  });

  it("without the actions' key, no Run buttons, and how to make one", async () => {
    mock({ key: { path: "/etc/mcui/ceph/mcui-act.keyring", ok: false, client: "", problem: "no key at …" } });
    renderAt(<MaintenancePage />);
    expect(await screen.findByText(/Off: suggestions are for you to run by hand/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run it from here/ })).toBeNull();
    expect(screen.getByText(/auth get-or-create client\.mcui-act mon 'allow r, allow command "osd pg-upmap-items"' > mcui-act\.keyring/)).toBeInTheDocument();
    expect(screen.getByText(/install -o mcui -g mcui -m 600 mcui-act\.keyring '\/etc\/mcui\/ceph\/mcui-act\.keyring'\s+rm mcui-act\.keyring/)).toBeInTheDocument();
  });

  it("lists past actions, and undoes one after a confirmation", async () => {
    mock({
      history: [
        ran(),
        ran({ id: 6, title: "Turn the balancer off, to move PGs by hand", undone_at: 1_800_000_100, undone_by: "bob" }),
        ran({ id: 5, ok: false, results: [{ line: "x", ok: false, said: "no" }] }),
      ],
    });
    const undo = vi.spyOn(cc, "undoCephCareAction").mockResolvedValue(ran({ undone_at: 1, undone_by: "alice", undo_results: [{ line: "u", ok: true, said: "clear" }] }));
    renderAt(<MaintenancePage />);
    const table = await screen.findByRole("table", { name: "Actions run" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[1]).toHaveTextContent("undone by bob");
    expect(rows[2]).toHaveTextContent("stopped");
    expect(within(rows[1]).queryByRole("button")).toBeNull(); // undone
    expect(within(rows[2]).queryByRole("button")).toBeNull(); // nothing of it ran
    // only the newest action can be undone (review)
    expect(within(table).getAllByRole("button")).toHaveLength(1);
    fireEvent.click(within(rows[0]).getByRole("button", { name: /^Undo: Move 3/ }));
    const dialog = screen.getByRole("dialog", { name: /Undo: Move 3/ });
    expect(within(dialog).getByText(/osd rm-pg-upmap-items 1\.0/)).toBeInTheDocument();
    expect(within(dialog).getByText(/copies the data back/)).toBeInTheDocument();
    await act(async () => fireEvent.click(within(dialog).getByRole("button", { name: "Undo it" })));
    expect(undo).toHaveBeenCalledWith(7);
    expect(screen.getByText(/Undo of Move 3 .*: done/)).toBeInTheDocument();
  });

  it("warns what undoing a pause does, shows what Ceph said, a stopped undo, and key problems", async () => {
    mock({
      key: { path: "/etc/mcui/ceph/mcui-act.keyring", ok: false, client: "", problem: "/etc/mcui/ceph/mcui-act.keyring is readable by group/other: chmod 600 it" },
      history: [ran({ kind: "balancer-pause", title: "Turn the balancer off, to move PGs by hand", undo_results: [{ line: "sudo microceph.ceph balancer on", ok: false, said: "Error ETIMEDOUT" }] })],
    });
    renderAt(<MaintenancePage />);
    expect(await screen.findByText(/there but can't be used: .*chmod 600/)).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Actions run" });
    expect(within(table).getByText("undo stopped")).toBeInTheDocument();
    expect(within(table).getByText(/failed: Error ETIMEDOUT/)).toBeInTheDocument();
    expect(within(table).queryByRole("button")).toBeNull(); // the key isn't usable
  });

  it("the undo of a pause says data starts moving", async () => {
    mock({ history: [ran({ kind: "balancer-pause", title: "Turn the balancer off, to move PGs by hand", undo: ["sudo microceph.ceph balancer on"] })] });
    renderAt(<MaintenancePage />);
    fireEvent.click(await screen.findByRole("button", { name: /^Undo: Turn the balancer off/ }));
    expect(within(screen.getByRole("dialog")).getByText(/starts moving data again, and may remove moves made by hand/)).toBeInTheDocument();
  });

  it("says when the actions can't be read", async () => {
    mock();
    vi.spyOn(cc, "fetchCephCareActions").mockRejectedValue(new Error("boom"));
    renderAt(<MaintenancePage />);
    expect(await screen.findByText(/Couldn't read Ceph maintenance's actions: boom/)).toBeInTheDocument();
  });

  it("isn't there for anyone but cluster admins", async () => {
    const { list } = mock();
    renderAt(<MaintenancePage />, { s: session({ user: { username: "val", role: "viewer" } }) });
    expect(await screen.findByRole("heading", { name: "Suggestions" })).toBeInTheDocument();
    expect(list).not.toHaveBeenCalled();
    expect(screen.queryByRole("heading", { name: "Actions" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Run it/ })).toBeNull();
  });
});

describe("Ceph maintenance: an alert's link", () => {
  it("scrolls to its section once it's drawn", async () => {
    mock();
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll; // jsdom has none
    try {
      renderAt(<MaintenancePage />, { url: "/ceph/maintenance#cc-actions" });
      await screen.findByRole("heading", { name: "Actions" });
      await vi.waitFor(() => expect(scroll).toHaveBeenCalled());
      expect(scroll.mock.contexts.some((el) => (el as HTMLElement).id === "cc-actions")).toBe(true);
    } finally {
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });
});
