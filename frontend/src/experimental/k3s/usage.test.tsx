import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as root from "../../api";
import { renderAt, session } from "../../test/render";
import { plots } from "../../test/uplotMock";
import * as api from "./api";
import ClusterPage from "./ClusterPage";

afterEach(() => {
  vi.restoreAllMocks();
  END = 1060;
});

const GIB = 1024 ** 3;
const node = (name: string): api.LiveNode => ({
  name,
  status: "Running",
  location: "m1",
  address: "192.0.2.10",
  ready: "yes",
  version: "v1.37.2+k3s1",
  roles: "control-plane,etcd",
});
const CLUSTER: api.Cluster = {
  project: "lab",
  name: "dev",
  nodes: 1,
  cpu: 2,
  memory_gib: 4,
  disk_gib: 20,
  pool: "remote",
  network: "ovn1",
  version: "v1.37.2+k3s1",
  dns: [],
  api_address: "192.0.2.20",
  state: "ready",
  step: "",
  error: "",
  note: "",
  kubeconfig_set: true,
  created_by: "admin",
  created_at: 0,
  nodes_live: [node("dev-1"), node("dev-2")],
  agent_names: [],
};
const at = { url: "/kubernetes/lab", path: "/kubernetes/:project" };

/** Per-VM values for each metric the page asks; dev-2 has no filesystem figures (no agent). */
const VALUES: Record<string, Record<string, number[]>> = {
  mcui_instance_cpu_busy_seconds_total: { "dev-1": [0.2, 0.5], "dev-2": [1.8], other: [2] },
  mcui_instance_cpus: { "dev-1": [2, 2], "dev-2": [2] },
  mcui_instance_memory_used_bytes: { "dev-1": [GIB, 2 * GIB], "dev-2": [3.6 * GIB] },
  lxd_memory_MemTotal_bytes: { "dev-1": [4 * GIB, 4 * GIB], "dev-2": [4 * GIB] },
  mcui_instance_rootfs_size_bytes: { "dev-1": [20 * GIB, 20 * GIB] },
  mcui_instance_rootfs_avail_bytes: { "dev-1": [15 * GIB, 14 * GIB] },
};
let END = 1060; // the query's end: the latest points are fresh

function answer(q: root.MetricQuery): Promise<root.QueryResult> {
  const series = Object.entries(VALUES[q.name] ?? {}).map(([name, vs]) => ({
    labels: { name },
    points: vs.map((v, i) => [1000 + 60 * i, v] as root.Point),
  }));
  return Promise.resolve({ name: q.name, kind: "gauge", resolution: 60, fn: q.fn ?? "value", start: 0, end: END, series });
}

describe("k3s node VMs' use of their resources (D102, K5j)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 0, error: "", services: [], next: null, why: "" });
    vi.spyOn(api, "fetchKubeconfigs").mockResolvedValue({ kubeconfigs: [], role: "cluster-admin" });
  });

  it("shows each node's CPU, memory and disk now, in its project, and links its VM", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    const q = vi.spyOn(root, "queryMetric").mockImplementation(answer);
    renderAt(<ClusterPage />, { ...at, s: session() });
    const t = within(await screen.findByRole("table", { name: "Nodes" }));
    expect(await t.findByText("25.0%")).toBeInTheDocument(); // dev-1: 0.5 of 2 CPUs, its latest
    expect(t.getByRole("meter", { name: "dev-1 CPU" })).toHaveValue(25);
    expect(t.getByText("90.0%")).toBeInTheDocument(); // dev-2
    expect(t.getByText("2.0 GiB / 4.0 GiB")).toBeInTheDocument();
    expect(t.getByRole("meter", { name: "dev-2 memory" })).toHaveValue(90);
    expect(t.getByText("6.0 GiB / 20.0 GiB")).toBeInTheDocument(); // dev-1's /: size less available
    expect(t.queryByRole("meter", { name: "dev-2 disk" })).toBeNull(); // nothing to say: a dash
    expect(t.getByRole("link", { name: "dev-1" })).toHaveAttribute("href", "/instances/lab/dev-1");
    // a project user may only ask about their project; the root filesystem as stored (D62)
    for (const [x] of q.mock.calls) expect(x.match).toEqual({ project: "lab" });
    expect(q.mock.calls.map(([x]) => x.name)).toContain("mcui_instance_rootfs_size_bytes");
    expect(screen.queryByText(/metrics can't say/)).toBeNull();
  });

  it("draws a line per node, never another VM in the project", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(root, "queryMetric").mockImplementation(answer);
    renderAt(<ClusterPage />, { ...at, s: session() });
    await screen.findByRole("table", { name: "Nodes" });
    await waitFor(() => expect(root.queryMetric).toHaveBeenCalledTimes(6)); // the table's
    expect(screen.queryAllByTestId("uplot")).toHaveLength(0); // closed: nothing asked (review)
    const d = screen.getByText("Graphs").closest("details")!;
    d.open = true;
    fireEvent(d, new Event("toggle"));
    await waitFor(() => expect(screen.getAllByTestId("uplot")).toHaveLength(3));
    expect(plots.map((p) => p.opts.series.slice(1).map((x) => x.label))).toEqual([
      ["dev-1", "dev-2"],
      ["dev-1", "dev-2"],
      ["dev-1", "dev-2"],
    ]);
    expect(plots[0].data[1]).toEqual([10, 25]); // dev-1's CPU, %
  });

  it("says nothing when the metrics can't, and asks nothing for a cluster not running", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(root, "queryMetric").mockRejectedValue(new Error("no store"));
    const view = renderAt(<ClusterPage />, { ...at, s: session() });
    const t = within(await screen.findByRole("table", { name: "Nodes" }));
    expect(await screen.findByText(/The metrics can't say now: no store/)).toBeInTheDocument();
    expect(t.queryAllByRole("meter")).toHaveLength(0);
    view.unmount();
    vi.restoreAllMocks();
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 0, error: "", services: [], next: null, why: "" });
    vi.spyOn(api, "fetchKubeconfigs").mockResolvedValue({ kubeconfigs: [], role: "cluster-admin" });
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, state: "failed" } });
    const q = vi.spyOn(root, "queryMetric");
    renderAt(<ClusterPage />, { ...at, s: session() });
    await screen.findByRole("table", { name: "Nodes" });
    expect(q).not.toHaveBeenCalled();
    expect(screen.queryByText("Graphs")).toBeNull();
  });

  it("leaves out a stopped VM and figures gone stale (review)", async () => {
    const stopped = { ...node("dev-2"), status: "Stopped" };
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, nodes_live: [node("dev-1"), stopped] } });
    END = 1060 + 120; // the latest points are two minutes old
    const q = vi.spyOn(root, "queryMetric").mockImplementation(answer);
    renderAt(<ClusterPage />, { ...at, s: session() });
    const t = within(await screen.findByRole("table", { name: "Nodes" }));
    await waitFor(() => expect(q).toHaveBeenCalledTimes(6));
    await waitFor(() => expect(t.getAllByText("—").length).toBeGreaterThanOrEqual(6));
    expect(t.queryAllByRole("meter")).toHaveLength(0);
  });
});
