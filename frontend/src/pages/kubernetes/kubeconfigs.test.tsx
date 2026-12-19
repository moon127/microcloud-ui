import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderAt, session } from "../../test/render";
import * as api from "./api";
import ClusterPage from "./ClusterPage";

afterEach(() => vi.restoreAllMocks());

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
  nodes_live: [],
};
const at = { url: "/kubernetes/lab?tab=access", path: "/kubernetes/:project" };
const T = 1765000000;

describe("k3s per-user kubeconfigs (D102, K5f)", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchCluster").mockResolvedValue({ cluster: CLUSTER });
    vi.spyOn(api, "fetchApps").mockResolvedValue([]);
    vi.spyOn(api, "fetchStacks").mockResolvedValue([]);
    vi.spyOn(api, "fetchAddresses").mockResolvedValue({ at: 0, error: "", services: [], next: null, why: "" });
  });

  it("gives a viewer their own, read-only, and revokes it", async () => {
    vi.spyOn(api, "fetchKubeconfigs").mockResolvedValue({ kubeconfigs: [{ username: "vic", role: "view", issued_at: T, expires_at: T + 86400 }], role: "view" });
    const mine = vi.spyOn(api, "myKubeconfig").mockResolvedValue({ kubeconfig: "apiVersion: v1\n", file: "lab-vic-kubeconfig.yaml" });
    const revoke = vi.spyOn(api, "revokeKubeconfig").mockResolvedValue({ status: "revoked" });
    const created = vi.fn(() => "blob:x");
    const revoked = vi.fn();
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: revoked });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    renderAt(<ClusterPage />, { ...at, s: session({ user: { username: "vic", role: "viewer" } }) });
    const s = within(await screen.findByRole("region", { name: "Kubeconfigs" }));
    expect(await s.findByText(/read the app's stacks/)).toBeInTheDocument();
    expect(s.getByText(/Yours last until/)).toBeInTheDocument();
    expect(s.queryByRole("link", { name: "The cluster's admin kubeconfig" })).toBeNull();
    expect(s.queryByRole("table")).toBeNull();
    fireEvent.change(s.getByLabelText(/Valid for/), { target: { value: "7" } });
    fireEvent.click(s.getByRole("button", { name: "Get my kubeconfig" }));
    await waitFor(() => expect(mine).toHaveBeenCalledWith("lab", 7));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(created).toHaveBeenCalled();
    await waitFor(() => expect(revoked).toHaveBeenCalledWith("blob:x"), { timeout: 2000 });
    fireEvent.click(s.getByRole("button", { name: "Revoke mine" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("lab", "vic"));
  });

  it("shows a cluster admin everyone's, to revoke, and the shared admin kubeconfig", async () => {
    vi.spyOn(api, "fetchKubeconfigs").mockResolvedValue({
      kubeconfigs: [
        { username: "alice", role: "cluster-admin", issued_at: T, expires_at: T + 86400 },
        { username: "vic", role: "view", issued_at: T, expires_at: T + 86400 },
        { username: "ops", role: "cluster-admin", issued_at: T, expires_at: T + 86400 },
      ],
      role: "cluster-admin",
    });
    const revoke = vi.spyOn(api, "revokeKubeconfig").mockResolvedValue({ status: "revoked" });
    renderAt(<ClusterPage />, { ...at, s: session() });
    const s = within(await screen.findByRole("region", { name: "Kubeconfigs" }));
    expect(await s.findByText(/everything \(Kubernetes' cluster-admin\)/)).toBeInTheDocument();
    expect(s.getByRole("link", { name: "The cluster's admin kubeconfig" })).toBeInTheDocument();
    const t = within(s.getByRole("table", { name: "Kubeconfigs" }));
    expect(t.getByText("read the stacks")).toBeInTheDocument();
    expect(t.queryByText("alice")).toBeNull(); // one's own is above
    fireEvent.click(t.getAllByRole("button", { name: "Revoke" })[0]);
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("lab", "vic"));
  });

  it("says when the list can't be had, and offers none to someone without a role", async () => {
    vi.spyOn(api, "fetchKubeconfigs").mockRejectedValue(new Error("the cluster can't be reached"));
    const view = renderAt(<ClusterPage />, { ...at, s: session() });
    const s = within(await screen.findByRole("region", { name: "Kubeconfigs" }));
    expect(await s.findByRole("alert")).toHaveTextContent("can't be reached");
    expect(s.getByRole("link", { name: "The cluster's admin kubeconfig" })).toBeInTheDocument(); // the fallback
    view.unmount();
    vi.spyOn(api, "fetchKubeconfigs").mockResolvedValue({ kubeconfigs: [], role: null });
    renderAt(<ClusterPage />, { ...at, s: session() });
    await screen.findByRole("region", { name: "Kubeconfigs" });
    expect(screen.queryByRole("button", { name: "Get my kubeconfig" })).toBeNull();
  });
});
