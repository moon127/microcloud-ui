import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { typeToConfirm } from "../../test/confirm";
import * as core from "../../api";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import ClusterPage from "./ClusterPage";
import ClustersPage from "./ClustersPage";

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  vi.spyOn(api, "fetchKubeconfigs").mockResolvedValue({ kubeconfigs: [], role: "cluster-admin" });
  // the cluster page's Apps section (K3a; its own tests are in apps.test.tsx)
  vi.spyOn(api, "fetchApps").mockResolvedValue([]);
  vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
  vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 0, error: "", services: [], next: null, why: "" });
});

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
  it("puts creating first, with what's ready, and the addresses on their own tab (D115 U2.10)", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([]);
    vi.spyOn(api, "fetchUplinks").mockResolvedValue([{ name: "UP", missing: false, error: "", pools: [] }] as api.Uplink[]);
    vi.spyOn(api, "fetchNetworks").mockResolvedValue([]);
    vi.spyOn(api, "fetchDns").mockResolvedValue({ dns: null });
    vi.spyOn(core, "fetchProjects").mockResolvedValue([{ name: "lab" }] as core.Project[]);
    renderAt(<ClustersPage />, { url: "/kubernetes" });
    const ready = await screen.findByRole("list", { name: "Ready for a cluster" });
    expect(ready).toHaveTextContent("✗ An address pool for clusters' APIs (recommended)");
    expect(ready).toHaveTextContent("– DNS for Let's Encrypt certificates (optional)");
    expect(screen.getByText(/Choose a project first/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Set up addresses" }));
    expect(screen.getByRole("button", { name: "Addresses and DNS" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("region", { name: "Create a cluster" })).toBeNull();
  });

  it("lists clusters and starts one in a project without", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([CLUSTER]);
    vi.spyOn(api, "fetchUplinks").mockResolvedValue([]);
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
    expect(form.queryByLabelText(/next free one/)).toBeNull(); // no range on the uplink
    expect(form.getByLabelText(/None: the API/)).toBeChecked();
    fireEvent.click(form.getByLabelText(/This one/));
    fireEvent.change(form.getByLabelText("API address"), { target: { value: "192.0.2.20" } });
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
    expect(form.queryByRole("group", { name: /The API's address/ })).toBeNull();
    fireEvent.click(form.getByRole("button", { name: "Make the cluster" }));
    await waitFor(() => expect(make).toHaveBeenCalledTimes(2));
    expect(make.mock.calls[1][1]).toEqual(expect.objectContaining({ network: "lxdbr0", api_address: "" }));
  });

  it("picks the API's address from the uplink's pools, or takes one typed", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: null });
    vi.spyOn(api, "fetchOptions").mockResolvedValue({
      ...OPTIONS,
      networks: [
        { name: "ovn0", type: "ovn", next_address: null, next_note: "uplink UP has no api pool" },
        { name: "ovn1", type: "ovn", next_address: "192.0.2.11", next_note: "" },
      ],
    });
    vi.spyOn(api, "fetchVersions").mockResolvedValue({ default: "v1.37.2+k3s1", channels: {} });
    const make = vi.spyOn(api, "createCluster").mockResolvedValue({ cluster: CLUSTER });
    at();
    const form = within(await screen.findByRole("form", { name: "Make a cluster" }));
    // the first network has no pool: none, and why
    expect(form.getByLabelText(/None: the API/)).toBeChecked();
    expect(form.getByText(/No address to pick: uplink UP has no api pool/)).toBeInTheDocument();
    // another network with one: picked by default there too (D102 review)
    fireEvent.change(form.getByLabelText(/^Network/), { target: { value: "ovn1" } });
    expect(form.getByLabelText(/next free one.*now 192.0.2.11/)).toBeChecked();
    // tabbing through the text box doesn't switch to it; typing does (D102 review)
    fireEvent.focus(form.getByLabelText("API address"));
    expect(form.getByLabelText(/next free one/)).toBeChecked();
    fireEvent.click(form.getByRole("button", { name: "Make the cluster" }));
    await waitFor(() => expect(make).toHaveBeenCalled());
    expect(make.mock.calls[0][1]).toEqual(expect.objectContaining({ network: "ovn1", api_address: api.AUTO }));
    fireEvent.change(form.getByLabelText("API address"), { target: { value: "192.0.2.30" } });
    expect(form.getByLabelText(/This one/)).toBeChecked();
    fireEvent.click(form.getByRole("button", { name: "Make the cluster" }));
    await waitFor(() => expect(make).toHaveBeenCalledTimes(2));
    expect(make.mock.calls[1][1]).toEqual(expect.objectContaining({ api_address: "192.0.2.30" }));
  });

  it("lets a cluster admin add and delete an uplink's pools", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([]);
    vi.spyOn(core, "fetchProjects").mockResolvedValue([{ name: "lab" }] as core.Project[]);
    const p: api.Pool = { id: 1, uplink: "UP", first: "192.0.2.11", last: "192.0.2.49", use: "api", project: "", created_by: "admin", next: "192.0.2.12", error: "" };
    const up: api.Uplink = { name: "UP", missing: false, error: "", gateway: "192.0.2.1", subnet: "192.0.2.0/24", ovn_ranges: "192.0.2.50-192.0.2.254", routes: "192.0.2.0/24, 198.51.100.0/24", bgp: true, pools: [p, { ...p, id: 2, first: "198.51.100.1", last: "198.51.100.14", use: "services", project: "lab", next: null, error: "overlaps the OVN routers' range" }] };
    vi.spyOn(api, "fetchUplinks").mockResolvedValue([up, { name: "OLD", missing: true, error: "this uplink is gone", pools: [{ ...p, id: 3, uplink: "OLD" }] }]);
    const add = vi.spyOn(api, "addPool").mockResolvedValue({ id: 4 });
    vi.spyOn(api, "fetchNetworks").mockResolvedValue([
      { project: "default", name: "blue", error: "", subnet: "198.51.100.0/24", router: "198.51.100.1", nat: false, dhcp: true, dhcp_ranges: "198.51.100.100-198.51.100.199", uplink: "UP", suggest: "198.51.100.2", pools: [{ ...p, id: 5, first: "198.51.100.10", last: "198.51.100.19", next: "198.51.100.10" }] },
      { project: "lab", name: "green", error: "", subnet: "10.0.0.0/24", nat: false, dhcp: false, dhcp_ranges: "", suggest: "10.0.0.2", pools: [] },
      { project: "lab", name: "nat", error: "", subnet: "10.0.0.0/24", nat: true, dhcp: true, dhcp_ranges: "", suggest: null, pools: [] },
      { project: "default", name: "full", error: "", subnet: "10.9.0.0/24", nat: false, dhcp: true, dhcp_ranges: "", suggest: null, pools: [] },
      { project: "default", name: "odd", error: "its IPv4 settings can't be read", pools: [] },
    ]);
    const addNet = vi.spyOn(api, "addNetworkPool").mockResolvedValue({ id: 6 });
    const del = vi.spyOn(api, "deletePool").mockResolvedValue({ status: "deleted" });
    const view = renderAt(<ClustersPage />, { url: "/kubernetes?tab=setup" });
    const table = within(await screen.findByRole("table", { name: "Pools on UP" }));
    const rows = table.getAllByRole("row");
    expect(rows[1]).toHaveTextContent("192.0.2.11–192.0.2.49Kubernetes APIsall192.0.2.12");
    expect(rows[2]).toHaveTextContent("Serviceslab");
    expect(within(rows[2]).getByRole("alert")).toHaveTextContent("overlaps");
    expect(screen.getByText(/routes 192.0.2.0\/24, 198.51.100.0\/24 · BGP/)).toBeInTheDocument();
    // a gone uplink's pools can still be deleted, but no more added
    expect(screen.getByText("this uplink is gone")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Add a pool on OLD" })).toBeNull();
    const form = within(screen.getByRole("form", { name: "Add a pool on UP" }));
    fireEvent.change(form.getByLabelText("Addresses"), { target: { value: "198.51.100.64/26" } });
    fireEvent.change(form.getByLabelText("For"), { target: { value: "services" } });
    fireEvent.change(form.getByLabelText("Cluster"), { target: { value: "lab" } });
    fireEvent.click(form.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("UP", { addresses: "198.51.100.64/26", use: "services", project: "lab" }));
    await waitFor(() => expect(form.getByLabelText("Addresses")).toHaveValue("")); // ready for the next
    fireEvent.click(within(rows[1]).getByRole("button", { name: "Delete" }));
    expect(del).not.toHaveBeenCalled(); // asks first (U1.5)
    expect(screen.getByRole("dialog")).toHaveTextContent("Clusters keep the addresses they already have from it");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(1));
    // inside OVN networks (K4c)
    const blue = within(screen.getByRole("group", { name: "Pools on blue" }));
    expect(blue.getByText(/198.51.100.0\/24 · no NAT · DHCP 198.51.100.100-198.51.100.199/)).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Pools on green (lab)" })).getByText(/no DHCP/)).toBeInTheDocument();
    // the rest on one line, with why
    expect(screen.getByText(/Without room for a pool: nat \(lab\) \(NAT'd\), full \(DHCP has the whole subnet\), odd \(its settings can't be read\)/)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Pools on nat (lab)" })).toBeNull();
    const gf = within(screen.getByRole("form", { name: "Add a pool on green (lab)" }));
    fireEvent.change(gf.getByLabelText("Addresses"), { target: { value: "10.0.0.20-" } });
    fireEvent.click(gf.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(addNet).toHaveBeenCalledWith("lab", "green", { addresses: "10.0.0.20-", use: "api", project: "" }));
    const nf = within(screen.getByRole("form", { name: "Add a pool on blue" }));
    expect(nf.getByLabelText("Addresses")).toHaveAttribute("placeholder", "e.g. 198.51.100.2-");
    fireEvent.change(nf.getByLabelText("Addresses"), { target: { value: "198.51.100.20-" } });
    fireEvent.click(nf.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(addNet).toHaveBeenCalledWith("default", "blue", { addresses: "198.51.100.20-", use: "api", project: "" }));
    fireEvent.click(within(blue.getByRole("table")).getByRole("button", { name: "Delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith(5));
    view.unmount();
    renderAt(<ClustersPage />, { url: "/kubernetes", s: session({ user: { username: "ann", role: "project", grants: { lab: "admin" } } }) });
    await screen.findByText("No clusters yet.");
    expect(screen.queryByRole("region", { name: "Load balancer address pools" })).toBeNull(); // cluster admins only
  });

  it("says why it can't: a restricted project, too few members, no right", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: null });
    const opts = vi.spyOn(api, "fetchOptions").mockResolvedValue({ ...OPTIONS, restricted: true });
    vi.spyOn(api, "fetchVersions").mockResolvedValue({ default: "v1.37.2+k3s1", channels: {} });
    const view = at();
    expect(await screen.findByRole("alert")).toHaveTextContent("restricted project");
    view.unmount();
    // an LXD too old for clusters' volumes (MicroCloud 2.x) says so, before anything else
    opts.mockResolvedValue({ ...OPTIONS, unsupported: "This LXD is too old for Kubernetes clusters", restricted: true });
    const old = at();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This LXD is too old for Kubernetes clusters. See “Before you start” in the Kubernetes guide.",
    );
    old.unmount();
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
    fireEvent.click(screen.getByRole("button", { name: "kubectl" })); // the page's tabs (U2.10)
    expect(await screen.findByRole("link", { name: "The cluster's admin kubeconfig" })).toHaveAttribute("href", "/api/kubernetes/projects/lab/cluster/kubeconfig");
    fireEvent.click(screen.getByRole("button", { name: "Maintenance" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete the cluster" }));
    const d = within(screen.getByRole("dialog"));
    fireEvent.click(d.getByLabelText(/Keep its volumes/)); // off: they go too
    typeToConfirm(screen.getByRole("dialog"));
    fireEvent.click(d.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("lab", false));
  });

  it("says on Maintenance what a busy cluster is doing, with its error above the tabs (review)", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, state: "upgrading", step: "draining dev-2", error: "dev-2 didn't come back" } });
    renderAt(<ClusterPage />, { url: "/kubernetes/lab?tab=maintenance", path: "/kubernetes/:project" });
    expect(await screen.findByText(/The cluster is being upgraded: draining dev-2/)).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("dev-2 didn't come back");
    expect(screen.queryByText(/No upgrade is available/)).toBeNull();
  });

  it("tells someone who manages no project why they can't make one", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([]);
    vi.spyOn(core, "fetchProjects").mockResolvedValue([{ name: "lab" }] as core.Project[]);
    renderAt(<ClustersPage />, { url: "/kubernetes", s: session({ user: { username: "vic", role: "viewer" } }) });
    expect(await screen.findByText("Making a cluster needs the right to manage a project.")).toBeInTheDocument();
  });

  it("offers upgrades, explains them, and follows one", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, upgrades: ["v1.37.4+k3s1", "v1.38.2+k3s1"] } });
    const up = vi.spyOn(api, "upgradeCluster").mockResolvedValue({ status: "upgrading" });
    const view = at();
    expect(await screen.findByText(/k3s v1.38.2\+k3s1 is available: see/)).toBeInTheDocument(); // said on Overview
    fireEvent.click(screen.getByRole("button", { name: "Maintenance" }));
    const box = within(await screen.findByRole("region", { name: "Upgrades" }));
    expect(box.getByText(/k3s v1.38.2\+k3s1 available/)).toBeInTheDocument();
    fireEvent.click(box.getByRole("button", { name: "Upgrade to v1.38.2+k3s1" }));
    const d = within(screen.getByRole("dialog"));
    expect(d.getByText(/etcd snapshot, kept on dev-1/)).toBeInTheDocument();
    expect(d.getByText(/drained/)).toBeInTheDocument(); // three nodes
    const fetched = vi.mocked(api.fetchCluster).mock.calls.length;
    fireEvent.click(d.getByRole("button", { name: "Upgrade" }));
    await waitFor(() => expect(up).toHaveBeenCalledWith("lab", "v1.38.2+k3s1"));
    await waitFor(() => expect(vi.mocked(api.fetchCluster).mock.calls.length).toBeGreaterThan(fetched)); // shown at once
    view.unmount();
    // while it runs: its progress, no buttons even with upgrades listed, the API still there
    vi.spyOn(api, "fetchCluster").mockResolvedValue({
      cluster: { ...CLUSTER, state: "upgrading", step: "draining dev-2", upgrades: ["v1.38.2+k3s1"] },
    });
    const v2 = at();
    expect(await screen.findByText(/being upgraded/)).toBeInTheDocument();
    expect(screen.getByText(/draining dev-2…/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Upgrade to/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Maintenance" }));
    expect(screen.queryByRole("button", { name: /Upgrade to/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete the cluster" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "kubectl" }));
    expect(await screen.findByRole("link", { name: "The cluster's admin kubeconfig" })).toBeInTheDocument();
    v2.unmount();
    // one node: not drained, and the API's pause said
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, nodes: 1, upgrades: ["v1.37.4+k3s1"] } });
    const v3 = at();
    fireEvent.click(await screen.findByRole("button", { name: "Maintenance" }));
    fireEvent.click(await screen.findByRole("button", { name: "Upgrade to v1.37.4+k3s1" }));
    const d1 = within(screen.getByRole("dialog"));
    expect(d1.queryByText(/drained/)).toBeNull();
    expect(d1.getByText(/the API is down while k3s restarts/)).toBeInTheDocument();
    v3.unmount();
    // a viewer sees it's available, can't start it
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: { ...CLUSTER, upgrades: ["v1.37.4+k3s1"] } });
    at(session({ user: { username: "vic", role: "viewer" } }));
    expect(await screen.findByText(/k3s v1.37.4\+k3s1 is available/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Upgrade to/ })).toBeNull();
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
    expect(screen.queryByRole("link", { name: "The cluster's admin kubeconfig" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete the cluster" })).toBeNull();
  });

  it("a viewer of a project with none is just told so", async () => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: null });
    const opts = vi.spyOn(api, "fetchOptions");
    at(session({ user: { username: "vic", role: "viewer" } }));
    expect(await screen.findByText("No cluster in lab.")).toBeInTheDocument();
    expect(opts).not.toHaveBeenCalled(); // the options are for those who may make one
  });

  it("says when there are no OVN networks, or they can't be listed", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([]);
    vi.spyOn(core, "fetchProjects").mockResolvedValue([] as core.Project[]);
    vi.spyOn(api, "fetchUplinks").mockResolvedValue([{ name: "UP", missing: false, error: "", pools: [] }]);
    const nets = vi.spyOn(api, "fetchNetworks").mockResolvedValue([]);
    const view = renderAt(<ClustersPage />, { url: "/kubernetes?tab=setup" });
    expect(await screen.findByText("No OVN networks.")).toBeInTheDocument();
    view.unmount();
    nets.mockRejectedValue(new Error("LXD: busy"));
    renderAt(<ClustersPage />, { url: "/kubernetes?tab=setup" });
    expect(await screen.findByText("LXD: busy")).toBeInTheDocument();
  });

  it("sets the MicroCloud's DNS zone for clusters (K4b-3)", async () => {
    vi.spyOn(api, "fetchClusters").mockResolvedValue([]);
    vi.spyOn(core, "fetchProjects").mockResolvedValue([] as core.Project[]);
    vi.spyOn(api, "fetchUplinks").mockResolvedValue([]);
    const got = vi.spyOn(api, "fetchDns").mockResolvedValue({ dns: null });
    const set = vi.spyOn(api, "setDns").mockResolvedValue({ status: "set" });
    renderAt(<ClustersPage />, { url: "/kubernetes?tab=setup" });
    const r = within(await screen.findByRole("region", { name: "DNS for Let's Encrypt" }));
    expect(await r.findByText("None set.")).toBeInTheDocument();
    fireEvent.click(r.getByRole("button", { name: "Set one" }));
    expect(r.getByLabelText("Zone")).toBeDisabled();
    fireEvent.change(r.getByLabelText(/DNS server/), { target: { value: "192.0.2.53" } });
    fireEvent.change(r.getByLabelText("Zone"), { target: { value: "k3s.example.com" } });
    fireEvent.change(r.getByLabelText(/algorithm/), { target: { value: "hmac-sha512" } });
    got.mockResolvedValue({ dns: { server: "192.0.2.53:53", zone: "k3s.example.com", alg: "hmac-sha512" } });
    fireEvent.click(r.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(set).toHaveBeenCalledWith({ server: "192.0.2.53", zone: "k3s.example.com", alg: "hmac-sha512" }));
    expect(await r.findByText("k3s.example.com, through 192.0.2.53:53 (keys hmac-sha512).")).toBeInTheDocument();
    fireEvent.click(r.getByRole("button", { name: "Change" }));
    fireEvent.click(r.getByRole("button", { name: "Cancel" }));
  });
});
