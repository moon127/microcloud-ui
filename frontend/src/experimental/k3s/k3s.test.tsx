import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as core from "../../api";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import ClusterPage from "./ClusterPage";
import ClustersPage from "./ClustersPage";

afterEach(() => vi.restoreAllMocks());

const OPTIONS: api.Options = {
  restricted: false,
  pools: [
    { name: "remote", driver: "ceph" },
    { name: "remote-fs", driver: "cephfs" },
  ],
  networks: [
    { name: "ovn1", type: "ovn" },
    { name: "lxdbr0", type: "bridge" },
  ],
  members: 3,
  presets: { small: { cpu: 2, memory_gib: 4, disk_gib: 20 }, medium: { cpu: 4, memory_gib: 8, disk_gib: 50 } },
  has_cluster: false,
};

const CLUSTER: api.Cluster = {
  project: "lab",
  name: "dev",
  nodes: 3,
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
  created_by: "alice",
  created_at: 0,
  nodes_live: [
    { name: "dev-1", status: "Running", location: "node-1", address: "192.0.2.10", ready: "yes", version: "v1.37.2+k3s1", roles: "control-plane,etcd" },
    { name: "dev-2", status: "Running", location: "node-2", address: "192.0.2.11", ready: "no", version: "", roles: "" },
  ],
};

const at = (s = session()) => renderAt(<ClusterPage />, { url: "/kubernetes/lab", path: "/kubernetes/:project", s });

describe("k3s clusters (D102)", () => {
  it("lists clusters and starts one in a project without", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([CLUSTER]);
    vi.spyOn(core, "fetchProjects").mockResolvedValue([{ name: "lab" }, { name: "web" }] as core.Project[]);
    renderAt(<ClustersPage />, { url: "/kubernetes" });
    const row = (await screen.findByRole("link", { name: "lab" })).closest("tr")!;
    expect(row).toHaveTextContent("3 (HA)") ;
    expect(row).toHaveTextContent("ready");
    const pick = screen.getByRole("combobox", { name: "Project" });
    expect(within(pick).queryByRole("option", { name: "lab" })).toBeNull(); // has one
    fireEvent.change(pick, { target: { value: "web" } });
    expect(screen.getByRole("button", { name: "Continue" })).toBeEnabled();
  });

  it("makes one: shape, size, API address only on OVN, DNS", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: null });
    vi.spyOn(api, "fetchOptions").mockResolvedValue(OPTIONS);
    vi.spyOn(api, "fetchVersions").mockResolvedValue({ default: "v1.37.2+k3s1", channels: { stable: "v1.37.2+k3s1", "v1.36": "v1.36.9+k3s1" } });
    const make = vi.spyOn(api, "createCluster").mockResolvedValue({ cluster: CLUSTER });
    at();
    const form = within(await screen.findByRole("form", { name: "Make a cluster" }));
    expect(form.queryByRole("option", { name: /remote-fs/ })).toBeNull(); // CephFS can't be a root disk
    expect(form.getByText(/etcd on Ceph works/)).toBeInTheDocument();
    fireEvent.click(form.getByLabelText(/High availability/));
    fireEvent.change(form.getByLabelText(/Node size/), { target: { value: "custom" } });
    fireEvent.change(form.getByLabelText("CPU"), { target: { value: "3" } });
    fireEvent.change(form.getByLabelText(/The API's address/), { target: { value: "192.0.2.20" } });
    fireEvent.change(form.getByLabelText(/DNS servers/), { target: { value: "192.0.2.53, 1.1.1.1" } });
    fireEvent.click(form.getByRole("button", { name: "Make the cluster" }));
    await waitFor(() => expect(make).toHaveBeenCalled());
    expect(make.mock.calls[0]).toEqual([
      "lab",
      // custom starts from Small's values: only the CPU was changed
      expect.objectContaining({ nodes: 3, preset: "custom", cpu: 3, memory_gib: 4, disk_gib: 20, api_address: "192.0.2.20", dns: ["192.0.2.53", "1.1.1.1"], network: "ovn1" }),
    ]);
    // on a bridge: no load balancer, so no address field and none sent
    fireEvent.change(form.getByLabelText(/^Network/), { target: { value: "lxdbr0" } });
    expect(form.queryByLabelText(/The API's address/)).toBeNull();
    fireEvent.click(form.getByRole("button", { name: "Make the cluster" }));
    await waitFor(() => expect(make).toHaveBeenCalledTimes(2));
    expect(make.mock.calls[1][1]).toEqual(expect.objectContaining({ network: "lxdbr0", api_address: "" }));
  });

  it("says why it can't: a restricted project, too few members, no right", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: null });
    const opts = vi.spyOn(api, "fetchOptions").mockResolvedValue({ ...OPTIONS, restricted: true });
    vi.spyOn(api, "fetchVersions").mockResolvedValue({ default: "v1.37.2+k3s1", channels: {} });
    const view = at();
    expect(await screen.findByRole("alert")).toHaveTextContent("restricted project");
    view.unmount();
    opts.mockResolvedValue({ ...OPTIONS, members: 2 });
    at();
    fireEvent.click(await screen.findByLabelText(/High availability/));
    expect(screen.getByRole("alert")).toHaveTextContent("three cluster members");
    expect(screen.getByRole("button", { name: "Make the cluster" })).toBeDisabled();
  });

  it("shows a cluster: its nodes, the kubeconfig for admins, delete", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    const del = vi.spyOn(api, "deleteCluster").mockResolvedValue({ status: "deleting" });
    at();
    const nodes = await screen.findByRole("table", { name: "Nodes" });
    expect(nodes).toHaveTextContent("Ready, v1.37.2+k3s1");
    expect(nodes).toHaveTextContent("not Ready");
    expect(screen.getByText("https://192.0.2.20:6443")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download kubeconfig" })).toHaveAttribute("href", "/api/experimental/k3s/projects/lab/cluster/kubeconfig");
    fireEvent.click(screen.getByRole("button", { name: "Delete the cluster" }));
    const d = within(screen.getByRole("dialog"));
    fireEvent.click(d.getByLabelText(/Keep its volumes/)); // off: they go too
    fireEvent.click(d.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", false));
  });

  it("follows one being made, and a failure; a viewer sees, can't act", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({
      cluster: { ...CLUSTER, nodes: 1, state: "creating", step: "installing k3s v1.37.2+k3s1 on dev-1", nodes_live: [] },
    });
    const view = at();
    expect(await screen.findByText(/installing k3s v1.37.2\+k3s1 on dev-1…/)).toBeInTheDocument();
    expect(screen.getByText(/no high availability/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete the cluster" })).toBeNull(); // busy
    view.unmount();
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, state: "failed", error: "installing k3s on dev-1 failed (exit 1)" } });
    at(session({ user: { username: "vic", role: "viewer" } }));
    expect(await screen.findByRole("alert")).toHaveTextContent("failed (exit 1)");
    expect(screen.queryByRole("link", { name: "Download kubeconfig" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete the cluster" })).toBeNull();
  });

  it("a viewer of a project with none is just told so", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: null });
    const opts = vi.spyOn(api, "fetchOptions");
    at(session({ user: { username: "vic", role: "viewer" } }));
    expect(await screen.findByText("No cluster in lab.")).toBeInTheDocument();
    expect(opts).not.toHaveBeenCalled(); // the options are for those who may make one
  });
});
