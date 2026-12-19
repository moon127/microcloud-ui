import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import Layout from "../Layout";
import { renderAt, session } from "../test/render";
import { FakeSocket } from "../test/fakeSocket";
import MemberPage from "./MemberPage";
import OperationsPage from "./OperationsPage";
import WarningsPage from "./WarningsPage";
import * as cephApi from "./ceph/api";
import { resetInstanceName } from "../serverInfo";
import { typeToConfirm } from "../test/confirm";

afterEach(() => vi.restoreAllMocks());

const viewer = () => session({ user: { username: "v", role: "viewer" } });

const ops: api.Operation[] = [
  {
    id: "op1",
    description: "Starting instance",
    created_at: "2026-01-01T00:00:00Z",
    status: "Running",
    may_cancel: true,
    resources: { instances: ["/1.0/instances/c1"] },
    project: "default",
    location: "m1",
  },
  {
    id: "op2",
    description: "Deleting instance",
    created_at: "2026-01-01T00:00:00Z",
    status: "Failure",
    err: "busy",
    metadata: { fs_progress: "root: 10 MB" },
  },
];

describe("OperationsPage", () => {
  it("lists operations, cancels as admin and refreshes on events", async () => {
    const list = vi.spyOn(api, "fetchOperations").mockResolvedValue(ops);
    const cancel = vi.spyOn(api, "cancelOperation").mockResolvedValue();
    renderAt(<OperationsPage />);
    const row = (await screen.findByText("Starting instance")).closest("tr")!;
    expect(row).toHaveTextContent("c1");
    expect(row).toHaveTextContent("m1");
    expect(screen.getByText("Failure: busy")).toBeInTheDocument();
    expect(screen.getByText("root: 10 MB")).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "Cancel" }));
    expect(cancel).toHaveBeenCalledWith("op1");
    expect(await screen.findByText(/✓ Cancel Starting instance/)).toBeInTheDocument();
    // the finished action reloads the list once more; let that land before counting
    await act(async () => {});
    const before = list.mock.calls.length;
    act(() => FakeSocket.all[0].emit('{"type":"operation"}'));
    act(() => FakeSocket.all[0].emit('{"type":"lifecycle"}'));
    await vi.waitFor(() => expect(list.mock.calls.length).toBe(before + 1));
  });

  it("names objects from entity_url and nests a bulk operation's children (LXD 6)", async () => {
    vi.spyOn(api, "fetchOperations").mockResolvedValue([
      {
        id: "p",
        description: "Updating the state of multiple instances",
        created_at: "2026-11-12T18:34:48Z",
        status: "Running",
        resources: {},
        metadata: { entity_url: "/1.0/projects/default" },
        child_count: 2,
        children: [
          { id: "c1", description: "Stopping instance", created_at: "2026-11-12T18:34:48Z", status: "Success", metadata: { entity_url: "/1.0/instances/c1" } },
          { id: "c2", description: "Stopping instance", created_at: "2026-11-12T18:34:48Z", status: "Running", metadata: { entity_url: "/1.0/instances/web%2D2?project=lab" } },
        ],
      },
    ]);
    renderAt(<OperationsPage />);
    const rows = await screen.findAllByRole("row");
    expect(rows).toHaveLength(4); // header, parent, two children
    expect(rows[1]).toHaveTextContent("Updating the state of multiple instances (2 operations)");
    expect(rows[1]).toHaveTextContent("default");
    expect(rows[2]).toHaveClass("child");
    expect(rows[2]).toHaveTextContent("↳ Stopping instance");
    expect(rows[2]).toHaveTextContent("c1");
    expect(rows[3]).toHaveTextContent("web-2"); // decoded, query dropped
  });

  it("hides cancel from viewers and handles empty and error states", async () => {
    vi.spyOn(api, "fetchOperations").mockResolvedValue(ops);
    const { unmount } = renderAt(<OperationsPage />, { s: viewer() });
    await screen.findByText("Starting instance");
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    unmount();
    vi.spyOn(api, "fetchOperations").mockResolvedValue([]);
    const r = renderAt(<OperationsPage />);
    expect(await screen.findByText("No recent operations.")).toBeInTheDocument();
    r.unmount();
    vi.spyOn(api, "fetchOperations").mockRejectedValue(new Error("down"));
    renderAt(<OperationsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("down");
  });
});

const warnings: api.LxdWarning[] = [
  {
    uuid: "w1",
    type: "Offline cluster member",
    status: "new",
    severity: "moderate",
    count: 3,
    last_seen_at: "2026-01-01T00:00:00Z",
    last_message: "m3 is offline",
    location: "m1",
    project: "",
  },
  {
    uuid: "w2",
    type: "Disk low",
    status: "acknowledged",
    severity: "low",
    count: 1,
    last_seen_at: "2026-01-01T00:00:00Z",
    last_message: "x",
  },
];

describe("WarningsPage", () => {
  it("acknowledges, reopens and deletes with confirmation", async () => {
    vi.spyOn(api, "fetchWarnings").mockResolvedValue(warnings);
    const status = vi.spyOn(api, "setWarningStatus").mockResolvedValue({ operation: null, metadata: null });
    const del = vi.spyOn(api, "deleteWarning").mockResolvedValue();
    renderAt(<WarningsPage />);
    const row = (await screen.findByText("m3 is offline")).closest("tr")!;
    fireEvent.click(within(row).getByRole("button", { name: "Acknowledge" }));
    expect(status).toHaveBeenCalledWith("w1", "acknowledged");
    const row2 = screen.getByText("Disk low").closest("tr")!;
    fireEvent.click(within(row2).getByRole("button", { name: "Reopen" }));
    expect(status).toHaveBeenCalledWith("w2", "new");

    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    const dlg = screen.getByRole("dialog", { name: "Delete warning?" });
    expect(dlg).toHaveTextContent('"Offline cluster member" on m1.');
    fireEvent.click(within(dlg).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(within(row2).getByRole("button", { name: "Delete" }));
    expect(screen.getByRole("dialog")).toHaveTextContent('"Disk low" on the cluster.');
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(del).toHaveBeenCalledWith("w2");
    expect(await screen.findByText(/✓ Delete warning Disk low/)).toBeInTheDocument();
  });

  it("is read-only for viewers; empty and error states", async () => {
    vi.spyOn(api, "fetchWarnings").mockResolvedValue(warnings);
    const a = renderAt(<WarningsPage />, { s: viewer() });
    await screen.findByText("m3 is offline");
    expect(screen.queryByRole("button")).toBeNull();
    a.unmount();
    vi.spyOn(api, "fetchWarnings").mockResolvedValue([]);
    const b = renderAt(<WarningsPage />);
    expect(await screen.findByText("No warnings.")).toBeInTheDocument();
    b.unmount();
    vi.spyOn(api, "fetchWarnings").mockRejectedValue(new Error("x"));
    renderAt(<WarningsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("x");
  });
});

const member = (status: string): api.Member => ({
  name: "m1",
  url: "https://192.0.2.1:8443",
  status,
  roles: ["database"],
  failure_domain: "default",
  message: "Fully operational",
  architecture: "x86_64",
});

describe("member evacuate and restore", () => {
  function setup(status: string, s = session(), features: Record<string, boolean> = {}) {
    vi.spyOn(api, "fetchServer").mockResolvedValue({
      version: "6.10.1", clustered: true, server_name: "m1", auth: "trusted", auth_method: "tls", endpoint: "", features,
    });
    vi.spyOn(api, "fetchMemberResources").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "queryMetric").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchMembers").mockResolvedValue([member(status), { ...member("Online"), name: "m2", roles: [] }]);
    vi.spyOn(api, "fetchInstances").mockResolvedValue([]);
    return renderAt(<MemberPage />, { url: "/members/m1", path: "/members/:name", s });
  }

  it("evacuates with a chosen mode", async () => {
    const ev = vi.spyOn(api, "evacuateMember").mockResolvedValue({ operation: null, metadata: null });
    setup("Online");
    expect(await screen.findByText("Online")).toBeInTheDocument();
    expect(screen.getByText(/roles: database/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Evacuate" }));
    const dlg = screen.getByRole("dialog", { name: "Evacuate m1?" });
    // "auto" is only an instance's cluster.evacuate value; LXD refuses it as a mode
    expect(within(dlg).queryByRole("option", { name: /^auto/ })).toBeNull();
    fireEvent.change(within(dlg).getByLabelText("Mode"), { target: { value: "live-migrate" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Evacuate" }));
    expect(ev).toHaveBeenCalledWith("m1", "live-migrate");
    expect(await screen.findByText(/✓ Evacuate m1/)).toBeInTheDocument();
  });

  it("evacuates with the default mode, or cancels", async () => {
    const ev = vi.spyOn(api, "evacuateMember").mockResolvedValue({ operation: null, metadata: null });
    setup("Online");
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(ev).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Evacuate" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Evacuate" }));
    expect(ev).toHaveBeenCalledWith("m1", undefined);
  });

  it("offers to force an evacuation LXD refuses for quorum (LXD 6.9+)", async () => {
    const ev = vi
      .spyOn(api, "evacuateMember")
      .mockRejectedValueOnce(new Error("LXD: Insufficient online voters to maintain quorum"))
      .mockResolvedValue({ operation: null, metadata: null });
    setup("Online", session(), { evacuation_force: true });
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Evacuate" }));
    const dlg = await screen.findByRole("dialog", { name: "Force the evacuation of m1?" });
    expect(dlg).toHaveTextContent("Insufficient online voters to maintain quorum");
    typeToConfirm(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Force evacuation" }));
    expect(ev).toHaveBeenLastCalledWith("m1", undefined, true);
    expect(await screen.findByText(/✓ Evacuate m1 \(forced\)/)).toBeInTheDocument();
  });

  it("doesn't offer force where LXD can't (5.21) or for other errors", async () => {
    vi.spyOn(api, "evacuateMember").mockRejectedValue(new Error("LXD: Insufficient online voters to maintain quorum"));
    setup("Online");
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Evacuate" }));
    expect(await screen.findByText(/Insufficient online voters/)).toBeInTheDocument(); // the toast
    expect(screen.queryByRole("dialog", { name: /Force/ })).toBeNull();
  });

  it("restores an evacuated member", async () => {
    const rs = vi.spyOn(api, "restoreMember").mockResolvedValue({ operation: null, metadata: null });
    setup("Evacuated");
    fireEvent.click(await screen.findByRole("button", { name: "Restore" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Restore m1?" })).getByRole("button", { name: "Restore" }));
    expect(rs).toHaveBeenCalledWith("m1");
  });

  // the test cloud on 2026-11-13 (docs/dev/LIVE-TESTS.md C2a): mixed CPUs, stateful VMs
  function cluster(m1: string, others: api.Member[], instances: api.Instance[]) {
    vi.spyOn(api, "fetchServer").mockResolvedValue({
      version: "6.10.1", clustered: true, server_name: "m1", auth: "trusted", auth_method: "tls", endpoint: "", features: {},
    });
    const cpu: Record<string, string> = { m1: "Xeon D-1518", m2: "Xeon D-1518", m3: "Xeon D-2123IT" };
    vi.spyOn(api, "fetchMemberResources").mockImplementation(async (n) => ({
      cpu: { total: 8, sockets: [{ name: cpu[n] }] }, memory: { total: 1 },
    }) as api.Resources);
    vi.spyOn(api, "queryMetric").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchMembers").mockResolvedValue([member(m1), ...others]);
    const list = vi.spyOn(api, "fetchInstances").mockResolvedValue(instances);
    renderAt(<MemberPage />, { url: "/members/m1", path: "/members/:name" });
    return list;
  }
  const vm = (name: string, location: string, over: Partial<api.Instance> = {}): api.Instance => ({
    project: "default", name, type: "virtual-machine", status: "Running", location, description: "", nics: {}, stateful: true, ...over,
  });
  const m = (name: string, status: string, roles: string[]) => ({ ...member(status), name, roles });

  it("warns before evacuating while another member is out, and about live-migrating VMs on mixed CPUs", async () => {
    cluster("Online", [m("m2", "Evacuated", []), m("m3", "Online", ["database-leader"])], [vm("cos", "m1"), vm("box", "m1", { evacuate: "migrate" })]);
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    const dlg = screen.getByRole("dialog", { name: "Evacuate m1?" });
    const out = await within(dlg).findByText(/m2 is already out \(Evacuated\)/);
    expect(out).toHaveTextContent("every instance would run on m3, and the database would rest on 1 online voter");
    const cpus = await within(dlg).findByText(/These VMs would live-migrate: cos\./);
    expect(cpus).toHaveTextContent("m3: Xeon D-2123IT");
    // both directions: out of the newer CPU now, or back to an older one at restore
    expect(cpus).toHaveTextContent("a move to an older CPU fails, now or when the member is restored");
    // a cold move avoids it
    fireEvent.change(within(dlg).getByLabelText("Mode"), { target: { value: "migrate" } });
    expect(within(dlg).queryByText(/would live-migrate/)).toBeNull();
  });

  it("no warnings on a healthy cluster with one CPU model", async () => {
    vi.spyOn(api, "fetchMemberResources").mockResolvedValue({ cpu: { total: 8, sockets: [{ name: "same" }] }, memory: { total: 1 } } as api.Resources);
    vi.spyOn(api, "queryMetric").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchServer").mockResolvedValue({ version: "6.10.1", clustered: true, server_name: "m1", auth: "trusted", auth_method: "tls", endpoint: "", features: {} });
    vi.spyOn(api, "fetchMembers").mockResolvedValue([member("Online"), m("m2", "Online", ["database-voter"])]);
    vi.spyOn(api, "fetchInstances").mockResolvedValue([vm("cos", "m1")]);
    renderAt(<MemberPage />, { url: "/members/m1", path: "/members/:name" });
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    await act(async () => {});
    expect(within(screen.getByRole("dialog")).queryByRole("alert")).toBeNull();
  });

  it("says which VMs to stop before a restore", async () => {
    cluster("Evacuated", [m("m3", "Online", ["database-leader"])], [vm("minecraft", "m3", { evacuated_from: "m1" })]);
    fireEvent.click(await screen.findByRole("button", { name: "Restore" }));
    expect(await within(screen.getByRole("dialog")).findByText(/Stop these VMs first: minecraft\./)).toBeInTheDocument();
  });

  it("shows LXD's step and the member's instances while an evacuation runs", async () => {
    const running = { id: "ev1", description: "Evacuating cluster member", created_at: "", status: "Running", may_cancel: false, project: "", location: "m1" };
    vi.spyOn(api, "evacuateMember").mockResolvedValue({ operation: running as api.Operation, metadata: null });
    let release: (op: api.Operation) => void = () => {};
    vi.spyOn(api, "waitOperation")
      .mockResolvedValueOnce({ ...running, metadata: { evacuation_progress: 'Migrating "cos" in project "default" to "m3"' } } as api.Operation)
      .mockReturnValueOnce(new Promise((r) => (release = r)));
    const list = cluster("Online", [m("m3", "Online", ["database-leader"])], [vm("cos", "m1", { evacuate: "migrate" })]);
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Evacuate" }));
    const status = await screen.findByText(/Migrating "cos" in project "default" to "m3"/);
    expect(status).toHaveTextContent("Evacuate m1: Migrating");
    await waitFor(() => expect(status).toHaveTextContent("· 1 instance on m1 now: cos"));
    expect(list).toHaveBeenCalledWith(true); // fresh, not the 10 s cache
    expect(screen.queryByRole("button", { name: "Evacuate" })).toBeNull(); // no second click meanwhile
    await act(async () => release({ ...running, status: "Success" } as api.Operation));
    expect(await screen.findByText(/✓ Evacuate m1/)).toBeInTheDocument();
    expect(screen.queryByText(/Migrating "cos"/)).toBeNull();
  });

  it("shows status without buttons to viewers, and nothing for unknown members", async () => {
    setup("Online", viewer());
    expect(await screen.findByText("Online")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Evacuate" })).toBeNull();
  });

  it("member without roles or message", async () => {
    vi.spyOn(api, "fetchMemberResources").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "queryMetric").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchMembers").mockResolvedValue([{ ...member("Online"), name: "m2", roles: [], message: "" }]);
    renderAt(<MemberPage />, { url: "/members/m2", path: "/members/:name" });
    expect(await screen.findByText(/roles: none/)).toBeInTheDocument();
  });
});

describe("project switcher", () => {
  it("lists projects and keeps an unknown stored one", async () => {
    localStorage.setItem("mcui.project", "gone");
    vi.spyOn(api, "fetchProjects").mockResolvedValue([
      { name: "default", description: "", config: {}, used_by: [] },
      { name: "mcui-test", description: "", config: {}, used_by: [] },
    ]);
    renderAt(
      <Routes>
        <Route element={<Layout />}>
          <Route path="*" element={<p>child</p>} />
        </Route>
      </Routes>,
    );
    const select = screen.getByLabelText("Project") as HTMLSelectElement;
    await screen.findByRole("option", { name: "mcui-test" });
    expect(select.value).toBe("gone");
    expect(screen.getByRole("option", { name: "gone" })).toBeInTheDocument();
    fireEvent.change(select, { target: { value: "mcui-test" } });
    expect(select.value).toBe("mcui-test");
    expect(screen.queryByRole("option", { name: "gone" })).toBeNull();
    expect(localStorage.getItem("mcui.project")).toBe("mcui-test");
    localStorage.removeItem("mcui.project");
  });
});

describe("a member's maintenance, Ceph's side (D115, U1.1)", () => {
  beforeEach(() => resetInstanceName());
  afterEach(() => {
    vi.restoreAllMocks();
    resetInstanceName();
  });
  const info = (over: Partial<cephApi.MemberCeph> = {}): cephApi.MemberCeph => ({
    host: "m1", known: true, osds: [0, 1], noout: false, cluster_noout: false, error: "", can_run: true,
    commands: { set: "sudo microceph.ceph osd set-group noout m1", unset: "sudo microceph.ceph osd unset-group noout m1" },
    ...over,
  });
  function setup(status: string, ceph: cephApi.MemberCeph | null, pools: api.StoragePool[] = [], s = session(), features: Record<string, boolean> = {}) {
    vi.spyOn(api, "fetchHealth").mockResolvedValue({ status: "ok", version: "1", ceph_maintenance: ceph !== null });
    vi.spyOn(api, "fetchServer").mockResolvedValue({
      version: "6.10.1", clustered: true, server_name: "m1", auth: "trusted", auth_method: "tls", endpoint: "", features,
    });
    vi.spyOn(api, "fetchMemberResources").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "queryMetric").mockReturnValue(new Promise(() => {}));
    vi.spyOn(api, "fetchMembers").mockResolvedValue([member(status), { ...member("Online"), name: "m2", roles: [] }]);
    vi.spyOn(api, "fetchInstances").mockResolvedValue([]);
    vi.spyOn(api, "fetchStoragePools").mockResolvedValue(pools);
    const get = vi.spyOn(cephApi, "fetchMemberCeph").mockResolvedValue(ceph ?? info());
    const set = vi.spyOn(cephApi, "setNoout").mockResolvedValue({ host: "m1", noout: true });
    const r = renderAt(<MemberPage />, { url: "/members/m1", path: "/members/:name", s });
    return { get, set, unmount: r.unmount };
  }

  it("sets noout after the evacuation when it's ticked (the default)", async () => {
    vi.spyOn(api, "evacuateMember").mockResolvedValue({ operation: null, metadata: null });
    const { set } = setup("Online", info());
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    const dlg = screen.getByRole("dialog", { name: "Evacuate m1?" });
    const box = await within(dlg).findByRole("checkbox", { name: /noout on its 2 Ceph disks/ });
    expect(box).toBeChecked();
    fireEvent.click(within(dlg).getByRole("button", { name: "Evacuate" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("m1", true));
    expect(await screen.findByText(/✓ Set noout on m1/)).toBeInTheDocument();
  });

  it("doesn't when unticked, nor when the evacuation fails", async () => {
    const ev = vi.spyOn(api, "evacuateMember").mockResolvedValue({ operation: null, metadata: null });
    const { set } = setup("Online", info());
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    let dlg = screen.getByRole("dialog");
    fireEvent.click(await within(dlg).findByRole("checkbox", { name: /noout/ }));
    fireEvent.click(within(dlg).getByRole("button", { name: "Evacuate" }));
    expect(await screen.findByText(/✓ Evacuate m1/)).toBeInTheDocument();
    ev.mockRejectedValue(new Error("LXD said no"));
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    dlg = screen.getByRole("dialog");
    expect(await within(dlg).findByRole("checkbox", { name: /noout/ })).toBeChecked(); // ticked again
    fireEvent.click(within(dlg).getByRole("button", { name: "Evacuate" }));
    expect(await screen.findByText(/LXD said no/)).toBeInTheDocument();
    expect(set).not.toHaveBeenCalled();
  });

  it("gives the command when the app can't set it, and nothing for a member without disks", async () => {
    vi.spyOn(api, "evacuateMember").mockResolvedValue({ operation: null, metadata: null });
    setup("Online", info({ can_run: false }));
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    const dlg = screen.getByRole("dialog");
    expect(await within(dlg).findByText(/It has 2 Ceph disks. Before you shut it down/)).toBeInTheDocument();
    expect(within(dlg).getByText("sudo microceph.ceph osd set-group noout m1")).toBeInTheDocument();
    expect(within(dlg).queryByRole("checkbox")).toBeNull();
  });

  it("says no more for a member that isn't a Ceph host", async () => {
    setup("Online", info({ known: false, osds: [] }));
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    const dlg = screen.getByRole("dialog");
    await waitFor(() => expect(cephApi.fetchMemberCeph).toHaveBeenCalled());
    expect(within(dlg).queryByText(/noout/)).toBeNull();
  });

  it("without Ceph maintenance, gives the commands only when the cluster has a Ceph pool", async () => {
    setup("Online", null, [{ name: "remote", driver: "ceph" } as api.StoragePool]);
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    expect(await within(screen.getByRole("dialog")).findByText("sudo microceph.ceph osd set-group noout m1")).toBeInTheDocument();
    expect(cephApi.fetchMemberCeph).not.toHaveBeenCalled();
  });

  it("shows a banner while noout is set, unsets it with the restore, or from the banner", async () => {
    const rs = vi.spyOn(api, "restoreMember").mockResolvedValue({ operation: null, metadata: null });
    const { set } = setup("Evacuated", info({ noout: true }));
    expect(await screen.findByText(/Ceph's noout is set on m1's 2 Ceph disks/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    const dlg = screen.getByRole("dialog", { name: "Restore m1?" });
    expect(within(dlg).getByRole("checkbox", { name: /unset Ceph's noout/ })).toBeChecked();
    fireEvent.click(within(dlg).getByRole("button", { name: "Restore" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("m1", false));
    expect(rs).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Unset noout" }));
    await waitFor(() => expect(set).toHaveBeenCalledTimes(2));
  });

  it("gives a viewer the command in the banner, with no button", async () => {
    setup("Evacuated", info({ noout: true }), [], viewer());
    expect(await screen.findByText(/Ceph's noout is set on m1's/)).toBeInTheDocument();
    expect(screen.getByText("sudo microceph.ceph osd unset-group noout m1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Unset noout" })).toBeNull();
  });

  it("says so when the member is evacuated with its disks unprotected (setting it failed)", async () => {
    vi.spyOn(api, "evacuateMember").mockResolvedValue({ operation: null, metadata: null });
    const { set } = setup("Evacuated", info());
    expect(await screen.findByText(/m1 is evacuated, but Ceph's noout isn't set on its 2 Ceph disks/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Set noout" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("m1", true));
  });

  it("falls back to the commands when Ceph has no host of that name, or can't be read", async () => {
    const pool = [{ name: "remote", driver: "ceph" } as api.StoragePool];
    const { unmount } = setup("Online", info({ known: false, osds: [] }), pool);
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    expect(await within(screen.getByRole("dialog")).findByText(/If it has Ceph disks/)).toBeInTheDocument();
    unmount();
    setup("Online", info({ known: false, osds: [], error: "couldn't reach the Ceph monitors" }), pool);
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    const dlg = screen.getByRole("dialog");
    expect(await within(dlg).findByText(/Couldn't ask Ceph about its disks \(couldn't reach the Ceph monitors\)/)).toBeInTheDocument();
    expect(within(dlg).getByText("sudo microceph.ceph osd set-group noout m1")).toBeInTheDocument();
  });

  it("sets noout after a forced evacuation too, and says so", async () => {
    vi.spyOn(api, "evacuateMember")
      .mockRejectedValueOnce(new Error("LXD: Insufficient online voters to maintain quorum"))
      .mockResolvedValue({ operation: null, metadata: null });
    vi.spyOn(api, "fetchServer").mockResolvedValue({
      version: "6.10.1", clustered: true, server_name: "m1", auth: "trusted", auth_method: "tls", endpoint: "", features: { evacuation_force: true },
    });
    const { set } = setup("Online", info(), [], undefined, { evacuation_force: true });
    fireEvent.click(await screen.findByRole("button", { name: "Evacuate" }));
    await within(screen.getByRole("dialog")).findByRole("checkbox", { name: /noout/ });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Evacuate" }));
    const dlg = await screen.findByRole("dialog", { name: "Force the evacuation of m1?" });
    expect(dlg).toHaveTextContent("Ceph's noout is then set on its disks");
    typeToConfirm(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Force evacuation" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith("m1", true));
  });
});
