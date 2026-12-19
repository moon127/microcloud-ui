import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import ClusterPage from "./ClusterPage";
import ClustersPage from "./ClustersPage";

afterEach(() => vi.restoreAllMocks());

const node = (name: string, roles: string): api.LiveNode => ({
  name,
  status: "Running",
  location: "m1",
  address: "192.0.2.10",
  ready: "yes",
  version: "v1.37.2+k3s1",
  roles,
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
  nodes_live: [node("dev-1", "control-plane,etcd"), node("dev-2", "")],
  agent_names: ["dev-2"],
};
const at = { url: "/kubernetes/lab", path: "/kubernetes/:project" };

describe("k3s nodes added and removed (D102, K5g)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 0, error: "", services: [], next: null, why: "" });
    vi.spyOn(api, "fetchKubeconfigs").mockResolvedValue({ kubeconfigs: [], role: "cluster-admin" });
  });

  it("adds a worker, makes it highly available, removes a worker", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    const add = vi.spyOn(api, "addNodes").mockResolvedValue({ status: "adding" });
    const remove = vi.spyOn(api, "removeNode").mockResolvedValue({ status: "removing" });
    renderAt(<ClusterPage />, { ...at, s: session() });
    const t = within(await screen.findByRole("table", { name: "Nodes" }));
    expect(t.getByText("worker")).toBeInTheDocument();
    expect(t.getAllByRole("button", { name: "Remove" })).toHaveLength(1); // the worker only
    fireEvent.click(screen.getByRole("button", { name: "Add a worker node" }));
    let d = within(screen.getByRole("dialog"));
    expect(d.getByText(/2 CPU, 4 GiB, 20 GiB on remote/)).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("lab", "agent"));
    fireEvent.click(screen.getByRole("button", { name: "Make it highly available" }));
    d = within(screen.getByRole("dialog"));
    expect(d.getByText(/three in all/)).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("lab", "servers"));
    fireEvent.click(t.getByRole("button", { name: "Remove" }));
    d = within(screen.getByRole("dialog"));
    expect(d.getByText(/drained/)).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Cancel" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(t.getByRole("button", { name: "Remove" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("lab", "dev-2"));
  });

  it("offers nothing while busy, three servers no HA button, a viewer nothing", async () => {
    const f = vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, state: "growing", step: "making dev-3" } });
    let view = renderAt(<ClusterPage />, { ...at, s: session() });
    expect(await screen.findByText(/changing its nodes/)).toBeInTheDocument();
    expect(screen.getByText(/making dev-3…/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add a worker node" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    view.unmount();
    f.mockResolvedValue({ cluster: { ...CLUSTER, nodes: 3 } });
    view = renderAt(<ClusterPage />, { ...at, s: session() });
    await screen.findByRole("button", { name: "Add a worker node" });
    expect(screen.queryByRole("button", { name: "Make it highly available" })).toBeNull();
    view.unmount();
    f.mockResolvedValue({ cluster: CLUSTER });
    renderAt(<ClusterPage />, { ...at, s: session({ user: { username: "vic", role: "viewer" } }) });
    await screen.findByRole("table", { name: "Nodes" });
    expect(screen.queryByRole("button", { name: "Add a worker node" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("keeps the apps while growing, says its shape, and what HA does without an API address (review)", async () => {
    const f = vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, state: "growing", step: "making dev-3" } });
    let view = renderAt(<ClusterPage />, { ...at, s: session() });
    expect(await screen.findByText(/one server \(development\) and 1 worker/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apps" })); // still there while it grows
    expect(await screen.findByRole("region", { name: "Apps" })).toBeInTheDocument();
    view.unmount();
    f.mockResolvedValue({ cluster: { ...CLUSTER, api_address: "", nodes: 2 } });
    view = renderAt(<ClusterPage />, { ...at, s: session() });
    expect(await screen.findByText(/Two servers: less safe than one/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Make it highly available" }));
    const d = within(screen.getByRole("dialog"));
    expect(d.getByText(/One more server/)).toBeInTheDocument();
    expect(d.getByText(/the API isn't highly available/)).toBeInTheDocument();
    fireEvent.click(d.getByRole("button", { name: "Cancel" }));
    view.unmount();
    // the upgrade says a worker is drained though there's one server
    f.mockResolvedValue({ cluster: { ...CLUSTER, upgrades: ["v1.38.2+k3s1"] } });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=maintenance", path: at.path, s: session() });
    fireEvent.click(await screen.findByRole("button", { name: "Upgrade to v1.38.2+k3s1" }));
    expect(within(screen.getByRole("dialog")).getByText(/drained: its pods move/)).toBeInTheDocument();
  });

  it("lists a cluster's workers", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([{ ...CLUSTER, nodes: 3, agent_names: ["dev-4", "dev-5"] }, { ...CLUSTER, project: "two", agent_names: [] }]);
    vi.spyOn(api, "fetchUplinks").mockResolvedValue([]);
    vi.spyOn(api, "fetchNetworks").mockResolvedValue([]);
    vi.spyOn(api, "fetchDns").mockResolvedValue({ dns: null });
    renderAt(<ClustersPage />, { url: "/kubernetes", path: "/kubernetes", s: session() });
    expect(await screen.findByText("3 (HA) + 2 workers")).toBeInTheDocument();
    expect(screen.getByText("1 (development)")).toBeInTheDocument();
  });
});
